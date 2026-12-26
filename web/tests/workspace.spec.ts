import { test, expect } from '@playwright/test';
import { waitForIdleSessions } from './support/live-session';
import { closeReview, openReview } from './support/review';

test.afterEach(async ({ page }) => {
  // The fixture server spans tests; release old writer sessions so unrelated
  // scenarios do not exhaust the product's twelve-session ownership limit.
  const selected = await page
    .locator('.session-row.selected')
    .getAttribute('data-session-id')
    .catch(() => null);
  const response = await page.request.get('/api/sessions');
  if (!response.ok()) return;
  const sessions = await response.json();
  for (const session of sessions) {
    if (session.owned && session.id !== selected) {
      const released = await page.request.delete(`/api/sessions/${session.id}`, {
        headers: { origin: 'http://127.0.0.1:38765' },
      });
      expect(released.ok()).toBe(true);
    }
  }
});

test('chat streams, diff approval survives reconnect, context, settings, and read-only share', async ({
  page,
  context,
}) => {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await page.goto('/#token=browser-test');
  // Earlier scenarios can leave the newest saved chat released and read-only.
  await page.getByRole('button', { name: 'New session', exact: true }).click();
  await expect(page.getByRole('textbox', { name: 'Message Smok' })).toBeEnabled();
  await expect(page.getByRole('heading', { name: 'Give your next idea a spark.' })).toBeVisible();
  await page.getByRole('button', { name: 'Check setup', exact: true }).click();
  await expect(page.getByLabel('Setup results')).toContainText('Connection was not checked.');
  await expect(page.getByLabel('Setup results')).toContainText('Model profile');
  await expect(
    page.getByRole('button', { name: 'Check model connection', exact: true }),
  ).toBeInViewport();
  await page.screenshot({ path: 'test-results/setup-desktop.png', fullPage: true });
  const offlineReport = await page.request
    .post('/api/diagnostics', {
      headers: { origin: 'http://127.0.0.1:38765' },
      data: {},
    })
    .then((r) => r.json());
  await page.route('**/api/diagnostics', async (route) => {
    expect(route.request().postDataJSON().probe).toBe(true);
    await route.fulfill({
      json: {
        ...offlineReport,
        ok: false,
        probe_requested: true,
        checks: offlineReport.checks.map((c: any) =>
          c.id === 'connection'
            ? {
                ...c,
                status: 'error',
                detail: 'Fixture model server is offline.',
                remedy: 'Start the model server and check its endpoint.',
              }
            : c,
        ),
      },
    });
  });
  await page.getByRole('button', { name: 'Check model connection', exact: true }).click();
  await expect(page.getByLabel('Setup results')).toContainText('Fixture model server is offline.');
  await page.unroute('**/api/diagnostics');
  await page.getByRole('button', { name: 'Open model settings', exact: true }).click();
  await expect(page.getByRole('dialog')).toContainText('Models');
  await page.getByRole('button', { name: 'Close dialog', exact: true }).click();
  await page.screenshot({ path: 'test-results/workspace-desktop.png', fullPage: true });
  await page
    .getByRole('textbox', { name: 'Message Smok' })
    .fill('Please edit hello.py from before to after.');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Accept change', exact: true })).toBeVisible();
  await expect(page.getByLabel('Proposed changes').last()).toContainText('+after');
  await page.reload();
  await expect(page.getByRole('button', { name: 'Accept change', exact: true })).toBeVisible();
  const diffBox = await page.getByLabel('Proposed changes').last().boundingBox();
  const addedBox = await page.locator('.pending-change .added').first().boundingBox();
  expect(addedBox!.y + addedBox!.height).toBeLessThanOrEqual(diffBox!.y + diffBox!.height);
  await page.screenshot({ path: 'test-results/approval-desktop.png', fullPage: true });
  await page.getByRole('button', { name: 'Always allow this file', exact: true }).click();
  await expect(page.getByText('The workspace is ready.', { exact: true }).last()).toBeVisible();
  await expect(page.getByRole('button', { name: 'Stop turn', exact: true })).toHaveCount(0);
  await openReview(page, 'Context');
  await page.getByRole('button', { name: 'Set run budget', exact: true }).click();
  await page.getByLabel('Turn time limit in seconds', { exact: true }).fill('180');
  await page.getByRole('button', { name: 'Set limits', exact: true }).click();
  await page.getByRole('button', { name: 'Set run budget', exact: true }).click();
  await expect(page.getByLabel('Turn time limit in seconds', { exact: true })).toHaveValue('180');
  await page.screenshot({ path: 'test-results/turn-limits.png', fullPage: true });
  await page.getByRole('button', { name: 'Close dialog', exact: true }).click();
  await page.getByRole('textbox', { name: 'Pin file path' }).fill('hello.py');
  await page.getByRole('button', { name: 'Pin file', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Drop hello.py', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  await page.getByRole('button', { name: 'Permissions', exact: true }).click();
  await expect(page.getByText('file_edit', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Models', exact: true }).click();
  await page.getByLabel('Prompt style', { exact: true }).first().selectOption('lean');
  await page.getByLabel('Reasoning effort', { exact: true }).first().selectOption('none');
  await page.getByLabel('Temperature', { exact: true }).first().fill('0');
  await page.getByLabel('Top-p', { exact: true }).first().fill('0.95');
  await page.getByLabel('Tool set', { exact: true }).first().selectOption('coding');
  await page.getByLabel('Edit format', { exact: true }).first().selectOption('exact');
  await page.screenshot({ path: 'test-results/settings-tuning.png', fullPage: true });
  await page.getByRole('button', { name: 'API keys', exact: true }).click();
  await page.getByLabel('OPENAI_API_KEY', { exact: true }).fill('browser-fixture-key');
  await page.getByRole('button', { name: 'Save settings', exact: true }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  await expect(page.getByLabel('Prompt style', { exact: true }).first()).toHaveValue('lean');
  await expect(page.getByLabel('Reasoning effort', { exact: true }).first()).toHaveValue('none');
  await expect(page.getByLabel('Temperature', { exact: true }).first()).toHaveValue('0');
  await expect(page.getByLabel('Top-p', { exact: true }).first()).toHaveValue('0.95');
  await expect(page.getByLabel('Tool set', { exact: true }).first()).toHaveValue('coding');
  await expect(page.getByLabel('Edit format', { exact: true }).first()).toHaveValue('exact');
  await page.getByRole('button', { name: 'Close dialog', exact: true }).click();
  await page.getByRole('button', { name: 'Share session', exact: true }).click();
  await page.getByRole('button', { name: 'Preview transcript', exact: true }).click();
  await page.getByRole('button', { name: 'Create link for this transcript', exact: true }).click();
  const link = await page.locator('.created-link a').getAttribute('href');
  expect(link).toBeTruthy();
  const shared = await context.newPage();
  await shared.goto(link!);
  await expect(shared.getByText('READ ONLY', { exact: true })).toBeVisible();
  await expect(shared.getByRole('textbox')).toHaveCount(0);
  await expect(shared.getByText('The workspace is ready.', { exact: true }).last()).toBeVisible();
  await shared.close();
  await page.getByRole('button', { name: 'Revoke share', exact: true }).last().click();
  await page.getByRole('button', { name: 'Close dialog', exact: true }).click();
  const review = await openReview(page, 'Changes');
  await expect(review.locator('.file-change')).toContainText('hello.py');
  await expect(
    page.getByRole('button', { name: 'Undo latest changes…', exact: true }),
  ).toBeVisible();
  await openReview(page, 'Checks');
  await expect(review.getByText('No checks set', { exact: true })).toBeVisible();
  await page
    .getByRole('textbox', { name: 'Acceptance criterion', exact: true })
    .fill('Review the changed file');
  await page.getByRole('button', { name: 'Add item', exact: true }).click();
  await page.getByRole('checkbox', { name: 'Review the changed file', exact: true }).check();
  await page
    .getByRole('textbox', { name: 'Remaining work', exact: true })
    .fill('Run the project tests.');
  await expect(page.getByText('Notes saved in this project.', { exact: true })).toBeVisible();
  await closeReview(page);
  const acceptanceSession = await page
    .locator('.session-row.selected')
    .getAttribute('data-session-id');
  const savedAcceptance = await page.request
    .get(`/api/sessions/${acceptanceSession}/acceptance`)
    .then((r) => r.json());
  expect(savedAcceptance.stored).toBe(true);
  expect(savedAcceptance.items).toEqual([{ text: 'Review the changed file', done: true }]);
  expect(savedAcceptance.remaining).toBe('Run the project tests.');
  await page.evaluate((id) => localStorage.removeItem('smok:acceptance:' + id), acceptanceSession);
  await openReview(page, 'Checks');
  await expect(
    page.getByRole('checkbox', { name: 'Review the changed file', exact: true }),
  ).toBeChecked();
  await expect(page.getByRole('textbox', { name: 'Remaining work', exact: true })).toHaveValue(
    'Run the project tests.',
  );
  await openReview(page, 'Changes');
  await page.getByText('Go back to a checkpoint', { exact: false }).click();
  await expect(page.getByRole('button', { name: 'Restore', exact: true }).first()).toBeEnabled();
  await page.getByRole('button', { name: 'Branch', exact: true }).first().click();
  await expect(page.locator('.session-heading h1')).toContainText('Branch');
  expect(errors).toEqual([]);
});

test('acceptance notes migrate safely and conflicting edits remain visible without overwriting saved notes', async ({
  page,
}) => {
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toBeVisible();
  const previous = await page.locator('.session-row.selected').getAttribute('data-session-id');
  await page.getByRole('button', { name: 'New session', exact: true }).click();
  await expect(page.locator('.session-row.selected')).not.toHaveAttribute(
    'data-session-id',
    previous!,
  );
  const id = await page.locator('.session-row.selected').getAttribute('data-session-id');
  const path = `/api/sessions/${id}/acceptance`;
  await page.evaluate(
    (identifier) =>
      localStorage.setItem(
        'smok:acceptance:' + identifier,
        JSON.stringify({
          items: [{ text: 'Imported criterion', done: true }],
          remaining: 'Old browser note',
        }),
      ),
    id,
  );
  await openReview(page, 'Checks');
  await expect(
    page.getByRole('checkbox', { name: 'Imported criterion', exact: true }),
  ).toBeChecked();
  await expect(page.getByText('Notes saved in this project.', { exact: true })).toBeVisible();
  expect(
    await page.evaluate((identifier) => localStorage.getItem('smok:acceptance:' + identifier), id),
  ).toBeNull();
  const saved = await page.request.get(path).then((response) => response.json());
  expect(saved.stored).toBe(true);
  const other = await page.request.put(path, {
    headers: { origin: 'http://127.0.0.1:38765' },
    data: { items: saved.items, remaining: 'Saved by another window', revision: saved.revision },
  });
  expect(other.ok()).toBe(true);
  await page
    .getByRole('textbox', { name: 'Remaining work', exact: true })
    .fill('Keep this unsaved draft');
  await expect(page.getByRole('alert')).toContainText('Acceptance notes changed in another window');
  await expect(page.getByRole('textbox', { name: 'Remaining work', exact: true })).toHaveValue(
    'Keep this unsaved draft',
  );
  expect((await page.request.get(path).then((response) => response.json())).remaining).toBe(
    'Saved by another window',
  );
  // The draft outlives the panel, and is still not written over the other window's notes.
  await closeReview(page);
  await openReview(page, 'Checks');
  await expect(page.getByRole('textbox', { name: 'Remaining work', exact: true })).toHaveValue(
    'Keep this unsaved draft',
  );
  await expect(page.getByRole('alert')).toContainText('Acceptance notes changed in another window');
  await page.getByRole('button', { name: 'Discard unsaved notes and reload', exact: true }).click();
  await expect(page.getByRole('textbox', { name: 'Remaining work', exact: true })).toHaveValue(
    'Saved by another window',
  );
  await closeReview(page);
  await openReview(page, 'Checks');
  await expect(page.getByRole('textbox', { name: 'Remaining work', exact: true })).toHaveValue(
    'Saved by another window',
  );
});

test('delayed session updates and navigation never replace another session or its draft', async ({
  page,
}) => {
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toBeVisible();
  const create = async () => {
    const previous = await page.locator('.session-row.selected').getAttribute('data-session-id');
    await page.getByRole('button', { name: 'New session', exact: true }).click();
    await expect(page.locator('.session-row.selected')).not.toHaveAttribute(
      'data-session-id',
      previous!,
    );
    return (await page.locator('.session-row.selected').getAttribute('data-session-id'))!;
  };
  const row = (id: string) => page.locator(`[data-session-id="${id}"]`);
  const a = await create();
  await page.getByRole('textbox', { name: 'Message Smok' }).fill('Draft for A');
  const b = await create();
  await page.getByRole('textbox', { name: 'Message Smok' }).fill('Draft for B');
  await row(a).click();
  await expect(page.getByRole('textbox', { name: 'Message Smok' })).toHaveValue('Draft for A');
  let release!: () => void;
  let captured!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const entered = new Promise<void>((resolve) => {
    captured = resolve;
  });
  await page.route(`**/api/sessions/${a}`, async (route) => {
    if (route.request().method() !== 'PATCH') return route.continue();
    const response = await route.fetch();
    captured();
    await gate;
    await route.fulfill({ response });
  });
  await page.getByRole('button', { name: 'Plan', exact: true }).click();
  await entered;
  await row(b).click();
  await expect(row(b)).toHaveClass(/selected/);
  const response = page.waitForResponse(
    (response) =>
      response.url().endsWith('/sessions/' + a) && response.request().method() === 'PATCH',
  );
  release();
  await (await response).finished();
  await page.evaluate(
    () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
  );
  await expect(page.locator('.mode-switch .active')).toHaveText('Build');
  await expect(page.getByRole('textbox', { name: 'Message Smok' })).toHaveValue('Draft for B');
  await page.unroute(`**/api/sessions/${a}`);
  await row(a).click();
  await expect(page.locator('.mode-switch .active')).toHaveText('Plan');
  await expect(page.getByRole('textbox', { name: 'Message Smok' })).toHaveValue('Draft for A');
  await row(b).click();
  let finishSelection!: () => void;
  let selectionCaptured!: () => void;
  const selectionGate = new Promise<void>((resolve) => {
    finishSelection = resolve;
  });
  const selectionEntered = new Promise<void>((resolve) => {
    selectionCaptured = resolve;
  });
  await page.route(`**/api/sessions/${a}`, async (route) => {
    const response = await route.fetch();
    selectionCaptured();
    await selectionGate;
    await route.fulfill({ response });
  });
  await row(a).click();
  await selectionEntered;
  await row(b).click();
  await expect(page.getByRole('textbox', { name: 'Message Smok' })).toBeEnabled();
  const selectedResponse = page.waitForResponse((response) =>
    response.url().endsWith('/sessions/' + a),
  );
  finishSelection();
  await (await selectedResponse).finished();
  await page.evaluate(
    () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
  );
  await expect(row(b)).toHaveClass(/selected/);
  await expect(page.getByRole('textbox', { name: 'Message Smok' })).toHaveValue('Draft for B');
  await page.unrouteAll({ behavior: 'wait' });
});

test('a delayed submission preserves drafts typed afterward and in other sessions', async ({
  page,
}) => {
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toBeVisible();
  const previous = await page.locator('.session-row.selected').getAttribute('data-session-id');
  await page.getByRole('button', { name: 'New session', exact: true }).click();
  await expect(page.locator('.session-row.selected')).not.toHaveAttribute(
    'data-session-id',
    previous!,
  );
  const a = (await page.locator('.session-row.selected').getAttribute('data-session-id'))!;
  const row = (id: string) => page.locator(`[data-session-id="${id}"]`);
  let release!: () => void;
  let captured!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const entered = new Promise<void>((resolve) => {
    captured = resolve;
  });
  await page.route(`**/api/sessions/${a}/actions`, async (route) => {
    const response = await route.fetch();
    captured();
    await gate;
    await route.fulfill({ response });
  });
  await page.getByRole('textbox', { name: 'Message Smok' }).fill('First submitted task');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await entered;
  await page.getByRole('textbox', { name: 'Message Smok' }).fill('Next draft for A');
  await page.getByRole('button', { name: 'New session', exact: true }).click();
  await expect(row(a)).not.toHaveClass(/selected/);
  await page.getByRole('textbox', { name: 'Message Smok' }).fill('Separate draft for B');
  release();
  await expect(page.getByRole('textbox', { name: 'Message Smok' })).toHaveValue(
    'Separate draft for B',
  );
  await page.unrouteAll({ behavior: 'wait' });
  await row(a).click();
  await expect(page.getByRole('textbox', { name: 'Message Smok' })).toHaveValue('Next draft for A');
});

test('blank prices remain unknown and hidden models stay hidden after saving', async ({ page }) => {
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toBeVisible();
  await waitForIdleSessions(page);
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  await page.getByRole('button', { name: 'Add model', exact: true }).click();
  await page
    .getByLabel(/Model selector/)
    .last()
    .fill('openai/price-fixture');
  const card = page.locator('.form-card').last();
  await card.getByLabel('Input $ / million', { exact: true }).fill('5');
  await card.getByLabel('Output $ / million', { exact: true }).fill('10');
  await page.getByRole('button', { name: 'Save settings', exact: true }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  const model = page
    .locator('.form-card')
    .filter({ has: page.locator('input[value="openai/price-fixture"]') });
  await model.getByLabel('Input $ / million', { exact: true }).fill('');
  await model.getByLabel('Output $ / million', { exact: true }).fill('');
  await page.getByRole('button', { name: 'Save settings', exact: true }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  const settings = await page.request.get('/api/settings').then((response) => response.json());
  expect(settings.models.find((m: any) => m.name === 'openai/price-fixture').prices).toEqual({});
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  await page.getByRole('button', { name: 'Hide model openai/price-fixture', exact: true }).click();
  await page.getByRole('button', { name: 'Save settings', exact: true }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Hidden models', exact: true })).toBeVisible();
  await expect(page.locator('input[value="openai/price-fixture"]')).toHaveCount(0);
  await page.getByRole('button', { name: 'Show model', exact: true }).click();
  await expect(page.locator('input[value="openai/price-fixture"]')).toBeVisible();
});
test('mobile layout, model forms, image input, and dictation compatibility', async ({ page }) => {
  await page.addInitScript(() => {
    (window as any).SpeechRecognition = class {
      onresult: any;
      onend: any;
      start() {
        setTimeout(() => {
          this.onresult?.({ results: [[{ transcript: 'Draft a small parser.' }]] });
          this.onend?.();
        }, 0);
      }
      stop() {
        this.onend?.();
      }
      abort() {}
    };
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/#token=browser-test');
  await page.getByRole('button', { name: 'Open sessions', exact: true }).click();
  await page.getByRole('button', { name: 'New session', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Give your next idea a spark.' })).toBeVisible();
  await page.screenshot({ path: 'test-results/workspace-mobile.png', fullPage: true });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.getByRole('button', { name: 'Check setup', exact: true }).click();
  await expect(page.getByLabel('Setup results')).toContainText('Connection was not checked.');
  await page.screenshot({ path: 'test-results/setup-mobile.png', fullPage: true });
  await expect(
    page.getByRole('button', { name: 'Check model connection', exact: true }),
  ).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.getByRole('button', { name: 'Close dialog', exact: true }).click();
  await page.getByRole('button', { name: 'Open sessions', exact: true }).click();
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  await page.getByLabel('Vision input', { exact: true }).first().check();
  await page.getByRole('button', { name: 'Save settings', exact: true }).click();
  await page.getByRole('button', { name: 'Close sessions', exact: true }).click();
  await page.locator('input[type=file]').setInputFiles('../assets/dragon_mascot_512.png');
  await expect(page.locator('.attachments img')).toBeVisible();
  await page.getByRole('button', { name: 'Remove dragon_mascot_512.png', exact: true }).click();
  await page.getByRole('button', { name: 'Voice input', exact: true }).click();
  await expect(
    page.getByText('Your browser may use an online speech service', { exact: false }),
  ).toBeVisible();
  await page.getByRole('button', { name: 'Start dictation', exact: true }).click();
  await expect(page.getByRole('textbox', { name: 'Message Smok' })).toHaveValue(
    'Draft a small parser.',
  );
  await expect(page.getByRole('button', { name: 'Stop turn', exact: true })).toHaveCount(0);
});

test('credential migration requires an explicit click and saved form state', async ({ page }) => {
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toBeVisible();
  let migrated = false;
  let migrations = 0;
  const settings = await page.request.get('/api/settings').then((response) => response.json());
  const storage = () => ({
    ...settings,
    credential_storage: {
      mode: migrated ? 'keyring' : 'file',
      available: true,
      backend: 'fixture',
      detail: 'Fixture credential store.',
    },
  });
  await page.route('**/api/settings', (route) => route.fulfill({ json: storage() }));
  await page.route('**/api/settings/credentials/migrate', async (route) => {
    expect(route.request().postDataJSON().revision).toBe(settings.revision);
    migrations += 1;
    migrated = true;
    await route.fulfill({ json: storage() });
  });
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  await page.getByRole('button', { name: 'API keys', exact: true }).click();
  const migrate = page.getByRole('button', {
    name: 'Move saved keys to OS credential store',
    exact: true,
  });
  await expect(migrate).toBeEnabled();
  expect(migrations).toBe(0);
  await page.getByLabel('OPENAI_API_KEY', { exact: true }).fill('unsaved-fixture');
  await expect(migrate).toBeDisabled();
  await page.getByRole('button', { name: 'Cancel', exact: true }).click();
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  await page.getByRole('button', { name: 'API keys', exact: true }).click();
  await migrate.click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  expect(migrations).toBe(1);
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  await page.getByRole('button', { name: 'API keys', exact: true }).click();
  await expect(page.getByRole('dialog')).toContainText('Saved keys use your OS credential store.');
  await expect(migrate).toHaveCount(0);
});

test('API connection discovery selects a model in the current chat and preserves credential state', async ({
  page,
}) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.route('**/api/connections/providers/*/authorize', (route) =>
    route.fulfill({
      json: { kind: 'api_key', opened: true, message: 'Fixture provider setup opened.' },
    }),
  );
  await page.route('**/api/connections/native/status', (route) =>
    route.fulfill({ json: { connections: [], logins: [] } }),
  );
  await page.route('**/api/connections/providers/openai/models', (route) => {
    expect(route.request().postDataJSON()).toEqual({ api_key: 'fixture-openai-key' });
    return route.fulfill({ json: { models: [{ id: 'connection-fixture' }], truncated: false } });
  });
  const saved: any[] = [];
  await page.route('**/api/connections/providers/*/connect', async (route) => {
    saved.push(route.request().postDataJSON());
    const response = await route.fetch();
    expect(response.ok()).toBe(true);
    await route.fulfill({ response });
  });
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toBeVisible();
  const previous = await page.locator('.session-row.selected').getAttribute('data-session-id');
  await page
    .getByRole('textbox', { name: 'Message Smok', exact: true })
    .fill('Keep this API-switch draft.');
  await page.getByRole('button', { name: 'Model connections', exact: true }).click();
  await page.getByRole('button', { name: 'API key', exact: true }).click();
  await page.getByLabel('OPENAI_API_KEY', { exact: true }).fill('fixture-openai-key');
  await page.getByRole('button', { name: 'Discover models', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: '1 models returned' })).toBeVisible();
  await expect(page.locator('#provider-model-options option')).toHaveAttribute(
    'value',
    'connection-fixture',
  );
  await page.getByLabel('Model ID', { exact: true }).fill('connection-fixture');
  await page.getByRole('button', { name: 'Save API connection', exact: true }).click();
  await expect(page.getByLabel('OPENAI_API_KEY', { exact: true })).toHaveValue('');
  await expect(page.getByLabel('OPENAI_API_KEY', { exact: true })).toHaveAttribute(
    'placeholder',
    /Configured/,
  );
  await page.screenshot({ path: 'test-results/connections-api-desktop.png', fullPage: true });
  await page
    .getByRole('button', { name: 'Use model openai/connection-fixture', exact: true })
    .click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.locator('.session-row.selected')).toHaveAttribute('data-session-id', previous!);
  await expect(page.getByRole('combobox', { name: 'Active model', exact: true })).toHaveValue(
    'openai/connection-fixture',
  );
  await expect(page.getByRole('textbox', { name: 'Message Smok', exact: true })).toHaveValue(
    'Keep this API-switch draft.',
  );
  expect(saved[0]).toMatchObject({
    model: 'connection-fixture',
    api_key: 'fixture-openai-key',
    make_default: false,
  });
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  const card = page
    .locator('.form-card')
    .filter({ has: page.locator('input[value="openai/connection-fixture"]') });
  await expect(card.getByLabel('API protocol', { exact: true })).toHaveValue('openai_responses');
  await card.getByLabel('Reasoning effort', { exact: true }).selectOption('low');
  await page.getByRole('button', { name: 'Save settings', exact: true }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await page.getByRole('button', { name: 'Connect a model', exact: true }).click();
  await page.getByLabel('API provider', { exact: true }).selectOption('openai-chat');
  await page.getByRole('button', { name: 'API key', exact: true }).click();
  await expect(page.getByLabel('OPENAI_API_KEY', { exact: true })).toHaveAttribute(
    'placeholder',
    /Configured/,
  );
  await page.getByLabel('API provider', { exact: true }).selectOption('local');
  await page.getByLabel('Model ID', { exact: true }).fill('no-key-fixture');
  await page.getByRole('button', { name: 'Save API connection', exact: true }).click();
  await expect(
    page.getByRole('button', { name: 'Use model local/no-key-fixture', exact: true }),
  ).toBeVisible();
  await expect(page.getByLabel('SMOK_API_KEY', { exact: true })).toHaveAttribute(
    'placeholder',
    'Optional API key',
  );
  expect(saved[1]).not.toHaveProperty('api_key');
  expect(errors).toEqual([]);
});

test('native runs remain active while viewing history and stale polls cannot restore approvals', async ({
  page,
}) => {
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toBeVisible();
  const settings = await page.request.get('/api/settings').then((response) => response.json());
  const completed = {
    id: 'older',
    provider: 'codex',
    status: 'completed',
    cursor: 8,
    created_at: 'Earlier',
    output: 'Older result',
    approvals: [],
  };
  let current = {
    id: 'active',
    provider: 'codex',
    status: 'awaiting_approval',
    cursor: 2,
    created_at: 'Now',
    output: 'Ready to inspect the workspace.',
    approvals: [
      {
        id: 'approval-1',
        reason: 'Run the project check',
        command: 'npm test',
        cwd: '/fixture',
        details: {},
      },
    ],
  };
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  let captured!: () => void;
  const entered = new Promise<void>((resolve) => {
    captured = resolve;
  });
  let polls = 0;
  let starts = 0;
  let approvals = 0;
  let cancellations = 0;
  await page.route('**/api/connections**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/connections')
      return route.fulfill({ json: { settings, providers: [], runs: [completed] } });
    if (path.endsWith('/native/status'))
      return route.fulfill({
        json: {
          connections: [
            {
              id: 'codex',
              title: 'Codex',
              installed: true,
              version: 'fixture',
              authenticated: true,
              auth_kind: 'subscription',
              ready: true,
            },
          ],
        },
      });
    if (path.endsWith('/native/codex/models'))
      return route.fulfill({
        json: {
          models: [
            {
              id: 'fixture-codex',
              label: 'Fixture Codex',
              available: true,
            },
          ],
        },
      });
    if (path === '/api/connections/runs') {
      starts += 1;
      expect(route.request().postDataJSON()).toMatchObject({
        provider: 'codex',
        model: 'fixture-codex',
        prompt: 'Review this fixture.',
        permission: 'read-only',
        seconds: 300,
        allow_api_billing: false,
      });
      return route.fulfill({ json: current, status: 202 });
    }
    if (path.endsWith('/active/approvals')) {
      approvals += 1;
      expect(route.request().postDataJSON()).toEqual({
        approval_id: 'approval-1',
        decision: 'accept',
      });
      current = {
        ...current,
        status: 'running',
        cursor: 3,
        approvals: [],
        output: 'Approval accepted.',
      };
      return route.fulfill({ json: current });
    }
    if (path.endsWith('/active/cancel')) {
      cancellations += 1;
      current = {
        ...current,
        status: 'cancelled',
        cursor: 5,
        approvals: [],
        output: 'Stopped by you.',
      };
      return route.fulfill({ json: current });
    }
    if (path.endsWith('/runs/active')) {
      const snapshot = { ...current };
      polls += 1;
      if (polls === 1) {
        captured();
        await gate;
      }
      return route.fulfill({ json: snapshot });
    }
    throw new Error('Unexpected connection request: ' + path);
  });
  await page.getByRole('button', { name: 'Model connections', exact: true }).click();
  await page.getByRole('button', { name: 'Native agent runs', exact: true }).click();
  await page.getByRole('button', { name: 'Check account status', exact: true }).click();
  await expect(page.getByLabel('Native account status')).toContainText('Signed in · subscription');
  await page.getByLabel('Agent task', { exact: true }).fill('Review this fixture.');
  await expect(page.getByRole('button', { name: 'Start agent run', exact: true })).toBeDisabled();
  await page.getByRole('button', { name: 'List agent models', exact: true }).click();
  await page.getByLabel('Agent model', { exact: true }).fill('fixture-codex');
  await page.getByRole('button', { name: 'Start agent run', exact: true }).click();
  await entered;
  await page.screenshot({ path: 'test-results/connections-native-approval.png', fullPage: true });
  await page.getByRole('button', { name: 'Approve agent action', exact: true }).click();
  await expect(page.getByLabel('Agent output')).toHaveText('Approval accepted.');
  const stale = page.waitForResponse((response) => response.url().endsWith('/runs/active'));
  release();
  await (await stale).finished();
  await page.evaluate(
    () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
  );
  await expect(page.getByRole('button', { name: 'Approve agent action', exact: true })).toHaveCount(
    0,
  );
  await page.getByLabel('Recent agent runs', { exact: true }).selectOption('older');
  await expect(page.getByLabel('Agent output')).toHaveText('Older result');
  await expect(page.getByRole('button', { name: 'Start agent run', exact: true })).toBeDisabled();
  await expect(
    page.getByRole('button', { name: 'Sign in with official tool', exact: true }),
  ).toBeDisabled();
  current = { ...current, cursor: 4, output: 'Still working while history is selected.' };
  await expect.poll(() => polls).toBeGreaterThan(1);
  await page.getByRole('button', { name: 'Show active agent run', exact: true }).click();
  await expect(page.getByLabel('Agent output')).toHaveText(
    'Still working while history is selected.',
  );
  await expect(page.getByRole('button', { name: 'Approve agent action', exact: true })).toHaveCount(
    0,
  );
  await page.getByRole('button', { name: 'Stop agent run', exact: true }).click();
  await expect(page.getByLabel('Connected agent run')).toContainText('cancelled');
  await page.getByLabel('Recent agent runs', { exact: true }).selectOption('older');
  await page.getByLabel('Recent agent runs', { exact: true }).selectOption('active');
  await expect(page.getByLabel('Agent output')).toHaveText('Stopped by you.');
  await expect(page.getByRole('button', { name: 'Stop agent run', exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Start agent run', exact: true })).toBeEnabled();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByLabel('Agent task', { exact: true }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: 'test-results/connections-native-mobile.png', fullPage: true });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  expect({ starts, approvals, cancellations }).toEqual({
    starts: 1,
    approvals: 1,
    cancellations: 1,
  });
});
