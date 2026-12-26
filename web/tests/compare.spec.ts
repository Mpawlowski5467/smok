import { expect, test, type Page } from '@playwright/test';
import { liveSession, releaseIdleSessions } from './support/live-session';
import { backToChat, startFrom, workPage } from './support/work';

test.afterEach(({ page }) => releaseIdleSessions(page));

const row = (name: string) => ({
  selector: `fixture/${name}`,
  name: `fixture/${name}`,
  model: name,
  label: name,
  provider: 'fixture',
  provider_label: 'Fixture',
  engine: 'smok',
  source: 'local',
  available: true,
  selectable: true,
  kind: 'chat',
  tools: true,
  runtime: { status: 'untested' },
});
const models = ['one', 'two', 'three', 'four'];
const run = 'cmp01';
const task = 'Make the total ignore rows without a price.';
const copy = (index: number) => `/p/.smok/team/runs/${run}/candidate-${index}`;
const started = {
  type: 'council_started',
  data: { id: run, task, models: ['fixture/one', 'fixture/two'] },
};
const evidence = (index: number, line: string) => ({
  type: 'worker_evidence',
  data: {
    id: `w${index}`,
    workspace: copy(index),
    changed_files: ['totals.py'],
    complete: true,
    diff: `--- a/totals.py\n+++ b/totals.py\n@@ -1,2 +1,2 @@\n def total(rows):\n-    return sum(rows)\n+${line}\n`,
  },
});
const candidate = (index: number, ok: boolean) => ({
  candidate: index,
  model: `fixture/${models[index]}`,
  reason: 'complete',
  summary: `Version ${index} explains itself.`,
  errors: [],
  denied: false,
  check: { ok, output: ok ? '7 passed' : '1 failed: test_missing' },
  patch_chars: 120,
});
const finished = {
  type: 'council_finished',
  data: {
    id: run,
    task,
    status: 'complete',
    candidates: [candidate(0, true), candidate(1, false)],
  },
};
const results = [
  started,
  evidence(0, '    return sum(row for row in rows if row)'),
  evidence(1, '    return sum(row or 0 for row in rows)'),
  finished,
];
const version = (page: Page, letter: string) =>
  workPage(page).getByRole('region', { name: `Version ${letter}`, exact: true });

async function comparing(page: Page) {
  await page.route('**/api/model-catalog**', (route) =>
    route.fulfill({ json: { models: models.map(row), sources: [] } }),
  );
  await page.route('**/api/project/git', (route) =>
    route.fulfill({ json: { ready: true, can_initialize: false, message: 'Git is ready.' } }),
  );
  const session = await liveSession(page);
  const actions: { action: string; data: Record<string, any> }[] = [];
  await page.route(`**/api/sessions/${session.id}/actions`, async (route) => {
    actions.push(route.request().postDataJSON());
    await route.fulfill({ status: 202, json: { started: true } });
  });
  return { session, actions };
}

test('two models are compared, one version is used, and one step takes it out again', async ({
  page,
}) => {
  const { session, actions } = await comparing(page);
  const work = await startFrom(page, 'Compare two models');
  const start = work.getByRole('button', { name: 'Compare them', exact: true });
  await work.getByLabel('What should they do?', { exact: true }).fill(task);
  await work.getByLabel('Which command shows that it works?', { exact: true }).fill('pytest -q');
  const choice = (name: string) => work.getByRole('checkbox', { name: new RegExp(`^${name}`) });
  await choice('one').check();
  await expect(start).toBeDisabled();
  await choice('two').check();
  await choice('three').check();
  // Three is the most; the rest wait until one is given up.
  await expect(choice('four')).toBeDisabled();
  await choice('three').uncheck();
  await start.click();
  await expect
    .poll(() => actions)
    .toEqual([
      {
        action: 'council',
        data: { task, models: ['fixture/one', 'fixture/two'], check: 'pytest -q' },
      },
    ]);

  session.snapshot([started], true);
  await expect(work.getByRole('heading', { name: 'Two models are working on it' })).toBeVisible();
  await expect(version(page, 'A')).toContainText('Working in its copy…');
  await expect(version(page, 'A').getByRole('button')).toHaveCount(0);
  // They keep going while the chat is open, and the chat says what is happening.
  await backToChat(page);
  await expect(page.getByText('You asked 2 models', { exact: true })).toBeVisible();
  await expect(page.locator('.run-activity')).toContainText('Comparing models');

  session.snapshot(results);
  await page.getByRole('button', { name: 'See the versions', exact: true }).click();
  await expect(
    work.getByRole('heading', { name: 'Two versions are ready. One passed the check.' }),
  ).toBeVisible();
  await expect(version(page, 'A')).toContainText('Check passed');
  await expect(version(page, 'A')).toContainText('1 file, 1 line added, 1 removed');
  await expect(version(page, 'B')).toContainText('Check failed');
  // Only what passed the check can be used; the other can still be looked at.
  await expect(version(page, 'B').getByRole('button', { name: 'Use this version' })).toHaveCount(0);
  await version(page, 'B').getByRole('button', { name: 'See changes', exact: true }).click();
  await expect(version(page, 'B')).toContainText('return sum(row or 0 for row in rows)');
  await version(page, 'B').getByText('What the check printed', { exact: true }).click();
  await expect(version(page, 'B')).toContainText('1 failed: test_missing');

  await version(page, 'A').getByRole('button', { name: 'Use this version', exact: true }).click();
  await expect
    .poll(() => actions.at(-1))
    .toEqual({
      action: 'accept',
      data: { run, candidate: 0 },
    });
  const accepted = { type: 'candidate_accepted', data: { id: run, candidate: 0, checkpoint: 3 } };
  session.snapshot([...results, accepted]);
  await expect(
    work.getByRole('heading', { name: 'Version A is in your files', exact: true }),
  ).toBeVisible();
  await expect(work.getByRole('button', { name: 'Use this version' })).toHaveCount(0);
  await work.getByRole('button', { name: 'Undo and pick again', exact: true }).click();
  await expect.poll(() => actions.at(-1)?.action).toBe('undo');
  session.snapshot([
    ...results,
    accepted,
    { type: 'checkpoint_restored', data: { checkpoint: 3 } },
  ]);
  await expect(version(page, 'A').getByRole('button', { name: 'Use this version' })).toBeEnabled();
});

test('a long list of models is folded, and what you picked stays in view', async ({ page }) => {
  await comparing(page);
  const names = Array.from({ length: 9 }, (_, index) => `m${index + 1}`);
  await page.route('**/api/model-catalog**', (route) =>
    route.fulfill({ json: { models: names.map(row), sources: [] } }),
  );
  await page.reload();
  const work = await startFrom(page, 'Compare two models');
  const boxes = work.getByRole('checkbox');
  await expect(boxes).toHaveCount(6);
  await expect(work.getByLabel('Which command shows that it works?')).toBeVisible();
  await work.getByRole('button', { name: 'Show all 9 models', exact: true }).click();
  await expect(boxes).toHaveCount(9);
  await work.getByRole('checkbox', { name: /^m9/ }).check();
  await backToChat(page);
  await startFrom(page, 'Compare two models');
  await expect(boxes).toHaveCount(7);
  await expect(work.getByRole('checkbox', { name: /^m9/ })).toBeChecked();
});

test('keeping neither goes back to the form with the task still there', async ({ page }) => {
  const { session } = await comparing(page);
  session.snapshot(results);
  const work = await startFrom(page, 'Compare two models');
  await work.getByRole('button', { name: 'Keep neither', exact: true }).click();
  await expect(work.getByLabel('What should they do?', { exact: true })).toHaveValue(task);
  // It stays put away here, and the chat still leads to it.
  await backToChat(page);
  await startFrom(page, 'Compare two models');
  await expect(work.getByRole('button', { name: 'Compare them', exact: true })).toBeVisible();
  await backToChat(page);
  await page.getByRole('button', { name: 'See the versions', exact: true }).click();
  await expect(version(page, 'A')).toBeVisible();
});

test('a permission a version needs is answered on the page and names its own copy', async ({
  page,
}) => {
  const { session } = await comparing(page);
  const answers: any[] = [];
  await page.route(`**/api/sessions/${session.id}/approvals`, async (route) => {
    answers.push(route.request().postDataJSON());
    await route.fulfill({ json: { ok: true } });
  });
  session.snapshot([started], true);
  const work = await startFrom(page, 'Compare two models');
  session.emit('metadata', {
    id: session.id,
    busy: true,
    pending: [
      {
        request_id: 'q1',
        id: 'c1',
        name: 'run_shell',
        arguments: { command: 'pytest -q' },
        workspace: copy(1),
      },
    ],
  });
  const ask = work.getByRole('region', { name: 'Permission requested' });
  await expect(ask).toContainText(
    'Version B asks this for its own copy. Your files stay as they are.',
  );
  await ask.getByRole('button', { name: 'Run it', exact: true }).click();
  await expect.poll(() => answers.length).toBe(1);
  expect(answers[0]).toMatchObject({ request_id: 'q1' });
});

test('a second opinion is asked of the chosen model and answered in both places', async ({
  page,
}) => {
  const { session, actions } = await comparing(page);
  const work = await startFrom(page, 'Get a second opinion');
  const question = 'Is the save path safe if the app closes halfway?';
  const field = work.getByLabel('What do you want to know?', { exact: true });
  const ask = work.getByRole('button', { name: 'Ask', exact: true });
  await field.fill(question);
  await expect(ask).toBeDisabled();
  await work.getByLabel('Who should answer?', { exact: true }).selectOption('fixture/two');
  await ask.click();
  await expect
    .poll(() => actions)
    .toEqual([{ action: 'oracle', data: { question, model: 'fixture/two' } }]);
  await expect(field).toHaveValue('');
  session.emit('metadata', {
    id: session.id,
    busy: true,
    pending: [
      {
        request_id: 'q1',
        id: 'ask-1',
        name: 'oracle',
        arguments: { question },
        extension: { model: 'fixture/two' },
      },
    ],
  });
  const request = work.getByRole('region', { name: 'Permission requested' });
  await expect(
    request.getByRole('heading', { name: 'Ask fixture/two for a second opinion?', exact: true }),
  ).toBeVisible();
  await expect(request.locator('.approval-command')).toHaveText(question);
  await expect(request).toContainText('It can’t change them.');
  const call = {
    type: 'tool_call',
    data: { id: 'ask-1', name: 'oracle', arguments: { question } },
  };
  const opinion = { type: 'worker_started', data: { role: 'oracle', model: 'fixture/two' } };
  session.snapshot([call, opinion], true);
  const answers = work.getByRole('region', { name: 'Answers in this chat' });
  await expect(answers).toContainText('two is looking at it');
  const content = JSON.stringify({ model: 'fixture/two', summary: 'No. Write to a copy first.' });
  session.snapshot([
    call,
    opinion,
    { type: 'tool_result', data: { id: 'ask-1', content, is_error: false } },
    { type: 'action_result', data: { action: 'oracle', content } },
  ]);
  await expect(answers).toContainText('No. Write to a copy first.');
  await backToChat(page);
  await expect(page.getByRole('region', { name: 'Second opinion', exact: true })).toContainText(
    'No. Write to a copy first.',
  );
});

test('a version of an earlier comparison is taken by its own number', async ({ page }) => {
  const { session, actions } = await comparing(page);
  // Comparisons of other chats and of the terminal are listed by the project, not by this chat.
  const earlier = {
    id: 'fixture-council',
    kind: 'council',
    task: 'Repair the parser',
    versions: 3,
  };
  const team = { runs: [earlier] };
  await page.route(new RegExp(`/api/sessions/${session.id}$`), async (route) => {
    if (route.request().method() !== 'GET') return route.fallback();
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...(await response.json()), team } });
  });
  const work = await startFrom(page, 'Compare two models');
  session.emit('metadata', { id: session.id, team });
  await work.getByText('Use a version from an earlier comparison', { exact: true }).click();
  await expect(work.getByLabel('Comparison', { exact: true })).toContainText('Repair the parser');
  for (const [index, name] of ['Version A', 'Version B', 'Version C'].entries()) {
    await work.getByLabel('Version', { exact: true }).selectOption({ label: name });
    await work.getByRole('button', { name: 'Use that version', exact: true }).click();
    await expect.poll(() => actions.length).toBe(index + 1);
  }
  expect(actions).toEqual(
    [0, 1, 2].map((candidate) => ({
      action: 'accept',
      data: { run: 'fixture-council', candidate },
    })),
  );
});

for (const width of [1360, 1000, 800, 390])
  test(`the pages fit and stay readable beside Review at ${width} px`, async ({ page }) => {
    const { session } = await comparing(page);
    session.snapshot(results);
    await page.setViewportSize({ width, height: 844 });
    const check = async (name: string) => {
      const found = await workPage(page).evaluate((element) => {
        const box = element.getBoundingClientRect();
        const review = document.querySelector('.review-panel')?.getBoundingClientRect();
        const small = [...element.querySelectorAll<HTMLElement>('*')]
          .filter((node) =>
            [...node.childNodes].some((item) => item.nodeType === 3 && item.textContent?.trim()),
          )
          .filter((node) => node.getClientRects().length && !node.closest('.screen-reader, option'))
          .filter((node) => parseFloat(getComputedStyle(node).fontSize) < 13)
          .map((node) => node.textContent);
        const scroll = element.querySelector('.settings-scroll')!;
        return {
          small,
          wide: scroll.scrollWidth - scroll.clientWidth,
          outside: Math.max(0, box.right - innerWidth) + Math.max(0, -box.left),
          covered: review && innerWidth > 1200 ? Math.max(0, box.right - review.left) : 0,
        };
      });
      expect(found, name).toEqual({ small: [], wide: 0, outside: 0, covered: 0 });
    };
    for (const name of [
      'Compare two models',
      'Get a second opinion',
      'Run an experiment',
      'Hand off',
    ] as const) {
      await startFrom(page, name);
      await check(name);
      if (width > 1200) {
        await page.getByRole('button', { name: 'Review', exact: true }).click();
        await expect(page.getByRole('complementary', { name: 'Review' })).toBeVisible();
        await check(`${name} beside Review`);
        await page.getByRole('button', { name: 'Close review', exact: true }).click();
      }
      await backToChat(page);
    }
  });
