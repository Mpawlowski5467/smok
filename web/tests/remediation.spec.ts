import { expect, test, type Page } from '@playwright/test';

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

test('council waits for explicit Git initialization and keeps the task draft', async ({ page }) => {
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
  await page.getByRole('button', { name: 'Tools', exact: true }).click();
  await page.getByLabel('Workflow', { exact: false }).selectOption('council');
  await expect(page.getByRole('status')).toContainText(missingGit.message);
  await page
    .getByRole('textbox', { name: 'Task', exact: true })
    .fill('Compare repairs for the parser.');
  await page.getByLabel('Check command (required)', { exact: true }).fill('python -m pytest');
  await expect(page.getByRole('button', { name: 'Run workflow', exact: true })).toBeDisabled();
  expect(initializations).toBe(0);
  expect(actions).toEqual([]);
  try {
    await page
      .getByRole('button', { name: 'Initialize Git for this project', exact: true })
      .click();
    await expect.poll(() => initializations).toBe(1);
    await expect(
      page.getByRole('button', { name: 'Initialize Git for this project', exact: true }),
    ).toBeDisabled();
    await expect(page.getByRole('button', { name: 'Run workflow', exact: true })).toBeDisabled();
  } finally {
    release();
  }
  await expect(page.getByRole('status')).toContainText('Git is ready.');
  await expect(page.getByRole('textbox', { name: 'Task', exact: true })).toHaveValue(
    'Compare repairs for the parser.',
  );
  await expect(page.getByRole('button', { name: 'Run workflow', exact: true })).toBeEnabled();
  await page.getByRole('button', { name: 'Run workflow', exact: true }).click();
  await expect.poll(() => actions.length).toBe(1);
  expect(actions[0]).toMatchObject({
    action: 'council',
    data: { task: 'Compare repairs for the parser.', check: 'python -m pytest' },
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
  await page.getByRole('button', { name: 'Tools', exact: true }).click();
  await page.getByLabel('Workflow', { exact: false }).selectOption('council');
  await page
    .getByRole('textbox', { name: 'Task', exact: true })
    .fill('Keep this task through setup.');
  await page.getByRole('button', { name: 'Initialize Git for this project', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('A task is running.');
  await expect(page.getByRole('textbox', { name: 'Task', exact: true })).toHaveValue(
    'Keep this task through setup.',
  );
  await expect(page.getByRole('button', { name: 'Run workflow', exact: true })).toBeDisabled();
  await page.getByRole('button', { name: 'Initialize Git for this project', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Run workflow', exact: true })).toBeEnabled();
  await expect(page.getByRole('alert')).toHaveCount(0);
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
              id: 'command-startup',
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
  await page.getByRole('button', { name: 'Setup checks', exact: true }).click();
  await expect(page.getByLabel('Setup results', { exact: true })).toContainText('Local setup');
  expect(requests).toHaveLength(1);
  expect(requests[0].runtime).not.toBe(true);
  try {
    await page.getByRole('button', { name: 'Check command startup', exact: true }).click();
    await expect.poll(() => requests.length).toBe(2);
    await expect(
      page.getByRole('button', { name: 'Check command startup', exact: true }),
    ).toBeDisabled();
    await expect(
      page.getByRole('button', { name: 'Run generation + tool check', exact: true }),
    ).toBeDisabled();
    expect(requests[1]).toMatchObject({ runtime: true, generate: false, probe: false });
  } finally {
    release();
  }
  await expect(page.getByLabel('Setup results', { exact: true })).toContainText('Command startup');
  await expect(page.getByLabel('Setup results', { exact: true })).toContainText(
    'Shell and Python startup completed',
  );
  await expect(
    page.getByRole('button', { name: 'Check command startup', exact: true }),
  ).toBeEnabled();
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
            id: 'tool-check',
            label: 'Tool check',
            status: status === 'failed' ? 'error' : 'ok',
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
  for (const [generation, label] of [
    [1, 'Tools exercised'],
    [2, 'Tool check failed'],
  ] as const) {
    await page.getByRole('button', { name: 'Setup checks', exact: true }).click();
    await expect(page.getByLabel('Setup results', { exact: true })).toContainText(
      'Awaiting an explicit check.',
    );
    await page.getByRole('button', { name: 'Run generation + tool check', exact: true }).click();
    await expect(page.getByLabel('Setup results', { exact: true })).toContainText(
      `Completed explicit check ${generation}.`,
    );
    await page.getByRole('button', { name: 'Close dialog', exact: true }).click();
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
  await page.route('**/api/sessions/*/verification', (route) =>
    route.fulfill({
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
        workers: [],
        busy: false,
      },
    }),
  );
  await page.getByRole('button', { name: 'Changes and verification', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: 'successful command' })).toContainText(
    'Review their assertions and coverage.',
  );
  await expect(page.getByRole('dialog')).toContainText('does not establish test coverage');
  await page.locator('.verification-check summary').click();
  await expect(page.locator('.verification-check')).toContainText('Succeeded');
  await expect(page.locator('.verification-check')).toContainText('does not establish correctness');
  await page.getByRole('button', { name: 'Close dialog', exact: true }).click();
  current = false;
  await page.getByRole('button', { name: 'Changes and verification', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: 'No recorded commands' })).toBeVisible();
  await page.locator('.verification-check summary').click();
  await expect(page.locator('.verification-check')).toContainText('Succeeded');
  await expect(page.locator('.verification-check')).toContainText(
    'source changed after this command',
  );
});
