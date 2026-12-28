import { expect, test, type Page } from '@playwright/test';
import { liveSession, releaseIdleSessions } from './support/live-session';
import { openReview } from './support/review';

test.afterEach(async ({ page }) => releaseIdleSessions(page));

const head = 'a'.repeat(40);
const next = 'b'.repeat(40);
const fileDiff = (path: string) => `--- a/${path}\n+++ b/${path}\n@@ -1 +1 @@\n-old\n+new\n`;
const file = (path: string, more = {}) => ({
  path,
  change: 'changed',
  id: `100644:${path}`,
  partly_staged: false,
  secret: false,
  ...more,
});
const pullRequest = {
  number: 7,
  title: 'Fix the greeting',
  draft: false,
  url: 'https://github.com/ada/tool/pull/7',
};

/** A repository as the server describes it, which each accepted step moves on. */
async function repository(page: Page, id: string, first: Record<string, any> = {}) {
  let view: Record<string, any> = {
    state: 'ready',
    head,
    branch: 'main',
    default_branch: 'main',
    last_commit: { id: head, subject: 'Start' },
    author: 'Ada <ada@example.test>',
    unfinished: null,
    files: [file('app.py'), file('notes.txt'), file('.env', { change: 'added', secret: true })],
    more_files: 0,
    diff: ['app.py', 'notes.txt', '.env'].map(fileDiff).join(''),
    diff_truncated: false,
    hooks: ['pre-commit'],
    remote: {
      name: 'origin',
      url: 'https://github.com/ada/tool.git',
      addresses: 1,
      repository: 'ada/tool',
      exists: true,
      ahead: 0,
      behind: 0,
      commits: [],
      branch_commits: [],
    },
    ...first,
  };
  const sent: { step: string; body: Record<string, any> }[] = [];
  let refusal = '';
  let place: Record<string, any> = {
    state: 'ready',
    targets: [{ repository: 'ada/tool', base: 'main', private: true }],
    url: 'https://github.com/ada/tool/pull/new/fix',
  };
  await page.route(new RegExp(`/api/sessions/${id}/git(/.*)?$`), async (route) => {
    const step = new URL(route.request().url()).pathname.split('/git')[1].slice(1);
    if (route.request().method() === 'GET')
      return route.fulfill({ json: step === 'pull-request' ? place : view });
    const body = route.request().postDataJSON();
    sent.push({ step, body });
    if (refusal) {
      const detail = refusal;
      refusal = '';
      return route.fulfill({ status: 409, json: { detail } });
    }
    const { remote } = view;
    if (step === 'commit') {
      const commits = [{ id: next, subject: body.message.split('\n')[0] }];
      view = {
        ...view,
        head: next,
        branch: body.new_branch || view.branch,
        last_commit: commits[0],
        files: view.files.filter(
          (row: any) => !body.files.some((picked: any) => picked.path === row.path),
        ),
        remote: {
          ...remote,
          exists: !body.new_branch,
          ahead: 1,
          commits,
          branch_commits: commits,
        },
      };
    } else if (step === 'push')
      view = { ...view, remote: { ...remote, exists: true, ahead: 0, commits: [] } };
    return route.fulfill({
      json: step === 'pull-request' ? { repository: 'ada/tool', ...pullRequest } : {},
    });
  });
  return {
    sent,
    refuse: (words: string) => (refusal = words),
    change: (more: Record<string, any>) => (view = { ...view, ...more }),
    answer: (value: Record<string, any>) => (place = value),
  };
}

/** A finished message that changed app.py, with a check that passed. */
async function finishedTask(page: Page, first?: Record<string, any>) {
  const session = await liveSession(page);
  await page.route(`**/api/sessions/${session.id}/verification*`, (route) =>
    route.fulfill({
      json: {
        action: 'prompt',
        changed_files: ['app.py'],
        checks: [],
        diff: fileDiff('app.py'),
        diff_truncated: false,
        standing: [],
        required_checks: [{ command: 'pytest -q', status: 'passed' }],
      },
    }),
  );
  const git = await repository(page, session.id, first);
  session.start('Fix the greeting.');
  session.emit('text_delta', { text: 'Fixed.' });
  session.finish();
  return { session, git };
}
const part = (page: Page, name: string) => page.getByRole('region', { name, exact: true });

test('from changes to a pull request, one approved step at a time', async ({ page }) => {
  const { session, git } = await finishedTask(page);
  const panel = await openReview(page, 'Changes');
  await panel.getByRole('button', { name: 'Commit…', exact: true }).click();
  await expect(panel.getByRole('tab', { name: 'Git' })).toHaveAttribute('aria-selected', 'true');

  const commit = part(page, 'Commit');
  const own = commit.getByRole('group', { name: 'Changed in this task' });
  const others = commit.getByRole('group', { name: 'Other changes in the project' });
  await expect(own.getByRole('checkbox', { name: 'Commit app.py' })).toBeChecked();
  await expect(others.getByRole('checkbox', { name: 'Commit notes.txt' })).not.toBeChecked();
  await expect(others.getByRole('checkbox', { name: 'Commit .env' })).not.toBeChecked();
  await expect(others).toContainText('holds a password or a key');
  await expect(commit).toContainText('Ada <ada@example.test>');
  await expect(commit).toContainText('pre-commit hook runs first');

  // What would go in can be read before it does.
  await own.getByText('app.py', { exact: true }).click();
  await expect(own.locator('.file-change')).toHaveAttribute('open', '');

  // The main branch is left alone unless someone chooses it.
  await expect(commit.getByRole('radio', { name: 'On a new branch' })).toBeChecked();
  await commit.getByLabel('Message').fill('Fix the greeting\n\nIt said the wrong thing.');
  await expect(commit.getByLabel('Name of the new branch')).toHaveValue('fix-the-greeting');
  await others.getByRole('checkbox', { name: 'Commit notes.txt' }).check();
  expect(git.sent).toEqual([]);
  await commit.getByRole('button', { name: 'Commit 2 files to fix-the-greeting' }).click();
  await expect.poll(() => git.sent.length).toBe(1);
  expect(git.sent[0]).toEqual({
    step: 'commit',
    body: {
      head,
      branch: 'main',
      new_branch: 'fix-the-greeting',
      files: [
        { path: 'app.py', id: '100644:app.py' },
        { path: 'notes.txt', id: '100644:notes.txt' },
      ],
      message: 'Fix the greeting\n\nIt said the wrong thing.',
    },
  });

  const push = part(page, 'Push');
  await expect(push).toContainText('bbbbbbb Fix the greeting');
  await expect(push).toContainText('This makes the branch fix-the-greeting there.');
  await expect(part(page, 'Pull request')).toContainText('Push the branch first.');
  expect(git.sent).toHaveLength(1);
  await push.getByRole('button', { name: 'Push 1 commit to ada/tool' }).click();
  await expect(push).toContainText('has every commit');
  expect(git.sent[1]).toEqual({
    step: 'push',
    body: {
      head: next,
      branch: 'fix-the-greeting',
      remote: 'origin',
      url: 'https://github.com/ada/tool.git',
    },
  });

  const pull = part(page, 'Pull request');
  await expect(pull.getByLabel('Merge into')).toHaveValue('main');
  await expect(pull.getByLabel('Title')).toHaveValue('Fix the greeting');
  // It passed with .env in the folder, which is not in the pull request.
  await expect(pull.getByLabel('Description')).toHaveValue(
    /`pytest -q`: passed, in a folder with other changes/,
  );
  await expect(pull).toContainText('Everyone with access to the repository can read it.');
  await pull.getByLabel('Description').fill('It said the wrong thing.');
  await pull.getByRole('checkbox', { name: 'Open it as a draft' }).check();
  expect(git.sent).toHaveLength(2);
  await pull.getByRole('button', { name: 'Open pull request on ada/tool' }).click();
  await expect(pull.getByRole('link', { name: /#7 Fix the greeting/ })).toHaveAttribute(
    'href',
    pullRequest.url,
  );
  expect(git.sent[2]).toEqual({
    step: 'pull-request',
    body: {
      head: next,
      branch: 'fix-the-greeting',
      repository: 'ada/tool',
      base: 'main',
      title: 'Fix the greeting',
      body: 'It said the wrong thing.',
      draft: true,
    },
  });

  // The chat tells what was done, after the result it was done with.
  session.emit('git_step', {
    step: 'commit',
    commit: next,
    subject: 'Fix the greeting',
    branch: 'fix-the-greeting',
    files: 2,
    differs: ['app.py'],
  });
  session.emit('git_step', { step: 'pull_request', repository: 'ada/tool', ...pullRequest });
  const rows = page.getByRole('log', { name: 'Since the last message' });
  await expect(rows).toContainText('You committed 2 files to fix-the-greeting: bbbbbbb');
  await expect(rows).toContainText('A commit hook or another program changed app.py.');
  await expect(rows.getByRole('link', { name: 'pull request #7' })).toBeVisible();
  session.start('Now the farewell.');
  await expect(rows).toHaveCount(0);
  await expect(page.getByRole('log', { name: 'Conversation' })).toContainText('You committed');
});

test('a long request makes a short first line with the whole request below it', async ({
  page,
}) => {
  const { session } = await finishedTask(page);
  const asked =
    'Take the `service` command out again. Remove it from `rides/cli.py` and from the README too.';
  session.emit('git_step', { step: 'commit', head: next, subject: 'Fix the greeting', files: [] });
  session.start(asked);
  session.emit('text_delta', { text: 'It is out.' });
  session.finish();
  await openReview(page, 'Git');
  const commit = part(page, 'Commit');
  await expect(commit.getByLabel('Message')).toHaveValue(
    'Take the `service` command out again\n\n' + asked,
  );
  await expect(commit.getByLabel('Name of the new branch')).toHaveValue(
    'take-the-service-command-out-again',
  );
});

test('a refused step says why and shows what is true now', async ({ page }) => {
  const { git } = await finishedTask(page);
  await openReview(page, 'Git');
  const commit = part(page, 'Commit');
  await commit.getByLabel('Message').fill('My own words');
  git.refuse('The commit was refused.\n\napp.py:1 is not tidy');
  git.change({ diff: fileDiff('app.py').replace('+new', '+newer') });
  await commit.getByRole('button', { name: /^Commit 1 file/ }).click();
  const alert = commit.getByRole('alert');
  await expect(alert.locator('p')).toHaveText('The commit was refused.');
  await expect(alert.locator('pre')).toHaveText('app.py:1 is not tidy');
  await commit.getByText('app.py', { exact: true }).click();
  await expect(commit.locator('.file-change[open]')).toContainText('newer');

  // What was typed is still there, also after a look at another tab.
  await openReview(page, 'Checks');
  await openReview(page, 'Git');
  await expect(commit.getByLabel('Message')).toHaveValue('My own words');
});

test('what stands in the way is said in its place', async ({ page }) => {
  const { git } = await finishedTask(page, {
    unfinished: 'a merge',
    remote: { name: null, several: false },
  });
  await openReview(page, 'Git');
  const again = page.getByRole('button', { name: 'Read the repository again' });
  await expect(part(page, 'Commit')).toContainText('in the middle of a merge');
  await expect(part(page, 'Commit').getByRole('button')).toHaveCount(0);
  await expect(part(page, 'Push')).toContainText('has no remote');

  const remote = {
    name: 'origin',
    url: 'https://github.com/ada/tool.git',
    repository: 'ada/tool',
    exists: true,
    ahead: 1,
    behind: 2,
    commits: [],
    branch_commits: [],
  };
  git.change({
    unfinished: null,
    branch: 'fix',
    files: [file('big.bin', { id: null, obstacle: 'It is larger than 50 MB.' })],
    remote,
  });
  git.answer({
    state: 'by_hand',
    message: 'The gh program is not signed in.',
    url: 'https://github.com/ada/tool/pull/new/fix',
  });
  await again.click();
  await expect(part(page, 'Commit')).toContainText('It is larger than 50 MB.');
  await expect(page.getByRole('checkbox', { name: 'Commit big.bin' })).toBeDisabled();
  await expect(part(page, 'Push')).toContainText('has 2 commits that are not here');
  await expect(part(page, 'Push').getByRole('button')).toHaveCount(0);
  const pull = part(page, 'Pull request');
  await expect(pull).toContainText('not signed in');

  git.change({ remote: { ...remote, ahead: 0, behind: 0 } });
  await again.click();
  await expect(pull.getByRole('link', { name: /Open it on GitHub instead/ })).toHaveAttribute(
    'href',
    'https://github.com/ada/tool/pull/new/fix',
  );
});

test('nothing can be committed while Smok works, and it all fits on a phone', async ({ page }) => {
  const { session } = await finishedTask(page);
  await page.setViewportSize({ width: 375, height: 812 });
  await openReview(page, 'Git');
  await expect(part(page, 'Commit').getByRole('button', { name: /^Commit 1/ })).toBeEnabled();
  for (const selector of ['.review-body', '.review-panel', 'html'])
    expect(
      await page.locator(selector).evaluate((box) => box.scrollWidth - box.clientWidth),
      selector,
    ).toBeLessThanOrEqual(0);
  const tabs = page.getByRole('tablist', { name: /Review/ });
  const width = page.viewportSize()!.width;
  for (const tab of await tabs.getByRole('tab').all()) {
    const box = (await tab.boundingBox())!;
    expect(box.x + box.width).toBeLessThanOrEqual(width);
  }
  session.start('More.');
  await expect(page.getByText('You can commit when it finishes.')).toBeVisible();
  await expect(part(page, 'Commit')).toHaveCount(0);
});
