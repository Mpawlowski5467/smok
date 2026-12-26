import { expect, test, type Page } from '@playwright/test';
import { openReview } from './support/review';
import { startFrom } from './support/work';
import { closeSettings, openSettings } from './support/settings';

async function freshSession(page: Page) {
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toBeVisible();
  const previous = await page.locator('.session-row.selected').getAttribute('data-session-id');
  await page.getByRole('button', { name: 'New session', exact: true }).click();
  await expect(page.locator('.session-row.selected')).not.toHaveAttribute(
    'data-session-id',
    previous!,
  );
}

const missingGit = {
  ready: false,
  can_initialize: true,
  message: 'Initialize Git before running a model council or an edit worker.',
};
const fixtureModel = (name: string) => ({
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
const readyGit = { ready: true, can_initialize: false, message: 'Git is ready.' };

test.afterEach(async ({ page }) => {
  const selected = await page
    .locator('.session-row.selected')
    .getAttribute('data-session-id')
    .catch(() => null);
  const headers = { origin: 'http://127.0.0.1:38765' };
  const sessions = await page.request.get('/api/sessions').then((response) => response.json());
  for (const session of sessions) {
    if (session.id !== selected && session.owned)
      await page.request.delete(`/api/sessions/${session.id}`, { headers });
  }
});

const comparison = async (page: Page, task: string) => {
  await page.route('**/api/model-catalog**', (route) =>
    route.fulfill({ json: { models: ['one', 'two'].map(fixtureModel), sources: [] } }),
  );
  await page.reload();
  const work = await startFrom(page, 'Compare two models');
  await page.getByLabel('What should they do?', { exact: true }).fill(task);
  await page.getByLabel('Which command shows that it works?').fill('python -m pytest');
  for (const name of ['one', 'two'])
    await work.getByRole('checkbox', { name: new RegExp(`^${name}`) }).check();
  return { work, start: work.getByRole('button', { name: 'Compare them', exact: true }) };
};

test('a comparison waits for explicit Git initialization and keeps the draft', async ({ page }) => {
  await freshSession(page);
  let initializations = 0;
  let release!: () => void;
  const initialized = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route('**/api/project/git', async (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: missingGit });
    initializations += 1;
    await initialized;
    return route.fulfill({ json: readyGit });
  });
  const actions: { action: string; data: Record<string, unknown> }[] = [];
  await page.route('**/api/sessions/*/actions', async (route) => {
    actions.push(route.request().postDataJSON());
    await route.fulfill({ status: 202, json: { started: true } });
  });
  const { work, start } = await comparison(page, 'Compare repairs for the parser.');
  await expect(work.getByText(missingGit.message, { exact: true })).toBeVisible();
  await expect(start).toBeDisabled();
  expect(initializations).toBe(0);
  expect(actions).toEqual([]);
  const initialize = page.getByRole('button', {
    name: 'Initialize Git for this project',
    exact: true,
  });
  try {
    await initialize.click();
    await expect.poll(() => initializations).toBe(1);
    await expect(initialize).toBeDisabled();
    await expect(start).toBeDisabled();
  } finally {
    release();
  }
  // Once everything is ready there is nothing left to say about Git.
  await expect(initialize).toHaveCount(0);
  await expect(page.getByLabel('What should they do?', { exact: true })).toHaveValue(
    'Compare repairs for the parser.',
  );
  await expect(start).toBeEnabled();
  await start.click();
  await expect.poll(() => actions.length).toBe(1);
  expect(actions[0]).toEqual({
    action: 'council',
    data: {
      task: 'Compare repairs for the parser.',
      models: ['fixture/one', 'fixture/two'],
      check: 'python -m pytest',
    },
  });
  expect(initializations).toBe(1);
});

test('Git initialization failure preserves inputs and offers an explicit retry', async ({
  page,
}) => {
  await freshSession(page);
  let attempts = 0;
  await page.route('**/api/project/git', async (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: missingGit });
    attempts += 1;
    if (attempts === 1)
      return route.fulfill({
        status: 409,
        json: { detail: 'A task is running. Wait for it to finish, then retry.' },
      });
    return route.fulfill({ json: readyGit });
  });
  const { work, start } = await comparison(page, 'Keep this task through setup.');
  const initialize = page.getByRole('button', {
    name: 'Initialize Git for this project',
    exact: true,
  });
  await initialize.click();
  await expect(work.getByRole('alert')).toContainText('A task is running.');
  await expect(page.getByLabel('What should they do?', { exact: true })).toHaveValue(
    'Keep this task through setup.',
  );
  await expect(start).toBeDisabled();
  await initialize.click();
  await expect(start).toBeEnabled();
  await expect(work.getByRole('alert')).toHaveCount(0);
  expect(attempts).toBe(2);
});

test('Git prerequisite applies to edit workers without blocking exploration or planning', async ({
  page,
}) => {
  await freshSession(page);
  let reads = 0;
  await page.route('**/api/project/git', async (route) => {
    expect(route.request().method()).toBe('GET');
    reads += 1;
    await route.fulfill({ json: missingGit });
  });
  await page.getByRole('button', { name: 'Tools', exact: true }).click();
  await page.getByLabel('Workflow', { exact: false }).selectOption('delegate');
  await expect(page.getByRole('button', { name: 'Run workflow', exact: true })).toBeEnabled();
  expect(reads).toBe(0);
  await page.getByRole('combobox', { name: 'Role', exact: true }).selectOption('edit');
  await expect(page.getByRole('status')).toContainText(missingGit.message);
  await expect(page.getByRole('button', { name: 'Run workflow', exact: true })).toBeDisabled();
  await page.getByRole('combobox', { name: 'Role', exact: true }).selectOption('plan');
  await expect(page.getByRole('button', { name: 'Run workflow', exact: true })).toBeEnabled();
  await expect(
    page.getByRole('button', { name: 'Initialize Git for this project', exact: true }),
  ).toHaveCount(0);
});

test('command startup check is explicit and does not request model generation', async ({
  page,
}) => {
  await freshSession(page);
  const requests: Record<string, unknown>[] = [];
  let release!: () => void;
  const checked = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route('**/api/diagnostics', async (route) => {
    const request = route.request().postDataJSON();
    requests.push(request);
    if (request.runtime) {
      await checked;
      return route.fulfill({
        json: {
          checks: [
            {
              id: 'command_runtime',
              label: 'Command startup',
              status: 'ok',
              detail: 'Shell and Python startup completed in the selected project.',
            },
          ],
        },
      });
    }
    return route.fulfill({
      json: {
        checks: [
          {
            id: 'local',
            label: 'Local setup',
            status: 'ok',
            detail: 'Ready for an explicit check.',
          },
        ],
      },
    });
  });
  await openSettings(page, 'Setup');
  await expect(page.getByLabel('Setup results', { exact: true })).toContainText('Local setup');
  const startup = page.getByRole('button', { name: 'Check how commands start', exact: true });
  expect(requests).toHaveLength(1);
  expect(requests[0].runtime).not.toBe(true);
  try {
    await startup.click();
    await expect.poll(() => requests.length).toBe(2);
    await expect(startup).toBeDisabled();
    await expect(page.getByRole('button', { name: /^Test it: / })).toBeDisabled();
    expect(requests[1]).toMatchObject({ runtime: true, generate: false, probe: false });
  } finally {
    release();
  }
  await expect(page.getByLabel('Setup results', { exact: true })).toContainText(
    'Shell and Python startup completed',
  );
  await expect(startup).toBeEnabled();
});

test('rechecking Git clears the earlier lookup error when readiness recovers', async ({ page }) => {
  await freshSession(page);
  let reads = 0;
  await page.route('**/api/project/git', async (route) => {
    expect(route.request().method()).toBe('GET');
    reads += 1;
    if (reads === 1)
      return route.fulfill({
        status: 503,
        json: { detail: 'Git status temporarily unavailable.' },
      });
    return route.fulfill({ json: readyGit });
  });
  await page.getByRole('button', { name: 'Tools', exact: true }).click();
  await page.getByLabel('Workflow', { exact: false }).selectOption('delegate');
  await page.getByRole('combobox', { name: 'Role', exact: true }).selectOption('edit');
  await expect(page.getByRole('alert')).toContainText('Git status temporarily unavailable.');
  await expect(page.getByRole('button', { name: 'Run workflow', exact: true })).toBeDisabled();
  await page.getByRole('combobox', { name: 'Role', exact: true }).selectOption('explore');
  await page.getByRole('combobox', { name: 'Role', exact: true }).selectOption('edit');
  await expect(page.getByRole('status')).toContainText('Git is ready.');
  await expect(page.getByRole('alert')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Run workflow', exact: true })).toBeEnabled();
  expect(reads).toBe(2);
});

test('explicit generation checks immediately refresh picker readiness for success and failure', async ({
  page,
}) => {
  let status = 'untested';
  let generations = 0;
  const catalogReads: { path: string; generation: number }[] = [];
  await page.route('**/api/model-catalog**', async (route) => {
    const response = await route.fetch();
    const catalog = await response.json();
    catalogReads.push({ path: new URL(route.request().url()).pathname, generation: generations });
    for (const model of catalog.models)
      model.runtime = { status, source: 'setup_check', checked_at: '2026-11-29T16:00:00Z' };
    await route.fulfill({ response, json: catalog });
  });
  await page.route('**/api/diagnostics', async (route) => {
    const request = route.request().postDataJSON();
    if (request.generate) {
      generations += 1;
      status = generations === 1 ? 'tools_tested' : 'failed';
    }
    await route.fulfill({
      json: {
        checks: [
          {
            id: request.generate ? 'tool_use' : 'workspace',
            label: request.generate ? 'Tool check' : 'Workspace',
            status: request.generate && status === 'failed' ? 'error' : 'ok',
            detail: request.generate
              ? `Completed explicit check ${generations}.`
              : 'Awaiting an explicit check.',
          },
        ],
      },
    });
  });
  await freshSession(page);
  await expect(page.getByLabel('Model readiness', { exact: true })).toHaveText('Tools untested');
  expect(generations).toBe(0);
  for (const [generation, label, before, after] of [
    [1, 'Tools exercised', 'isn’t tested yet. It takes up to 45 seconds', 'tested just now'],
    [2, 'Tool check failed', 'already used in this project', 'Completed explicit check 2.'],
  ] as const) {
    await openSettings(page, 'Setup');
    const results = page.getByLabel('Setup results', { exact: true });
    await expect(results).toContainText(before);
    await page.getByRole('button', { name: /^Test (it|again): / }).click();
    await expect(results).toContainText(after);
    await closeSettings(page);
    await expect(page.getByLabel('Model readiness', { exact: true })).toHaveText(label);
    expect(
      catalogReads.some(
        (read) => read.generation === generation && read.path === '/api/model-catalog',
      ),
    ).toBe(true);
    expect(generations).toBe(generation);
  }
});

test('verification distinguishes successful commands from current file attribution', async ({
  page,
}) => {
  await freshSession(page);
  let current = true;
  await page.route('**/api/sessions/*/verification', async (route) => {
    const chat = await page.request.get(route.request().url().replace('/verification', ''));
    const { workspace } = await chat.json();
    const worker = { changed_files: [], diff: '', complete: true };
    await route.fulfill({
      json: {
        checkpoint: null,
        checkpoints: [],
        changed_files: [],
        diff: '',
        completion: 'complete',
        final_bytes_verified: false,
        current_file_checks: current ? 1 : 0,
        detail: 'Matching before and after observations do not establish correctness.',
        checks: [
          {
            command: 'printf done',
            ok: true,
            output: 'done',
            source: 'shell',
            workspace: '/fixture',
            matches_current_files: current,
            attribution: current
              ? 'Observed snapshots match. This does not establish correctness.'
              : 'No current file attribution: source changed after this command.',
          },
        ],
        workers: [
          { ...worker, id: 'reader', workspace },
          { ...worker, id: 'editor', workspace: '/fixture/copy' },
        ],
        busy: false,
      },
    });
  });
  const review = await openReview(page, 'Checks');
  await expect(review.getByRole('status').filter({ hasText: 'successful command' })).toContainText(
    'Read what they test before you rely on them.',
  );
  await expect(review).toContainText('does not establish test coverage');
  await page.locator('.verification-check summary').click();
  await expect(page.locator('.verification-check')).toContainText('Succeeded');
  await expect(page.locator('.verification-check')).toContainText('does not establish correctness');
  current = false;
  await review.getByRole('button', { name: 'Compare with the files now', exact: true }).click();
  await expect(
    review.getByRole('status').filter({ hasText: 'No recorded command matches' }),
  ).toBeVisible();
  await expect(page.locator('.verification-check')).toContainText('Succeeded');
  await expect(page.locator('.verification-check')).toContainText(
    'source changed after this command',
  );
  // A helper that only read worked in the project itself, so it has no copy to show.
  await review.getByRole('tab', { name: /^Changes/ }).click();
  await expect(review.getByText('/fixture/copy', { exact: true })).toBeVisible();
  // Earlier tests can have left checkpoints, which have a section of their own.
  const copies = review.locator('section').filter({ hasText: '/fixture/copy' });
  await expect(copies.locator('.review-fold')).toHaveCount(1);
});
