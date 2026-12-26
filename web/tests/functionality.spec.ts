import { expect, test, type Page } from '@playwright/test';
import { openReview } from './support/review';

async function freshSession(page: Page) {
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toBeVisible();
  const previous = await page.locator('.session-row.selected').getAttribute('data-session-id');
  await page.getByRole('button', { name: 'New session', exact: true }).click();
  await expect(page.locator('.session-row.selected')).not.toHaveAttribute(
    'data-session-id',
    previous!,
  );
  await expect(page.getByRole('heading', { name: 'Give your next idea a spark.' })).toBeVisible();
  return (await page.locator('.session-row.selected').getAttribute('data-session-id'))!;
}

test('a workflow before the first message exposes its approval and completes after approval', async ({
  page,
}) => {
  const id = await freshSession(page);
  const configured = await page.request.patch(`/api/sessions/${id}`, {
    headers: { origin: new URL(page.url()).origin },
    data: { permissions: 'ask', mode: 'build' },
  });
  expect(configured.ok()).toBe(true);
  await page.getByRole('button', { name: 'Tools', exact: true }).click();
  await page.getByLabel('Workflow', { exact: false }).selectOption('start_process');
  await page.getByLabel('Command', { exact: true }).fill('printf smok-workflow-approval');
  await page.getByRole('button', { name: 'Run workflow', exact: true }).click();
  await expect(page.getByLabel('Permission requested', { exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Give your next idea a spark.' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Run it', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Stop turn', exact: true })).toHaveCount(0);
  await page.getByRole('button', { name: 'Output', exact: true }).click();
  await expect(page.getByRole('dialog').locator('pre')).toContainText('smok-workflow-approval');
  const view = await page.request.get(`/api/sessions/${id}`).then((response) => response.json());
  expect(view.pending).toHaveLength(0);
  expect(view.events.some((event: any) => event.type === 'turn_started')).toBe(false);
});

test('run budget stays open until its saved values are available', async ({ page }) => {
  const id = await freshSession(page);
  await openReview(page, 'Context');
  await page.getByRole('button', { name: 'Set run budget', exact: true }).click();
  const timeout = page.getByLabel('Turn time limit in seconds', { exact: true });
  await timeout.fill('180');
  let release!: () => void;
  let entered!: () => void;
  const gate = new Promise<void>((resolve) => (release = resolve));
  const captured = new Promise<void>((resolve) => (entered = resolve));
  await page.route(`**/api/sessions/${id}`, async (route) => {
    if (route.request().method() !== 'PATCH') return route.continue();
    const response = await route.fetch();
    entered();
    await gate;
    await route.fulfill({ response });
  });
  try {
    await page.getByRole('button', { name: 'Set limits', exact: true }).click();
    await captured;
    await expect(page.getByRole('dialog', { name: 'Run budget' })).toBeVisible();
    await expect(timeout).toBeDisabled();
    await expect(page.getByRole('button', { name: 'Set limits', exact: true })).toBeDisabled();
  } finally {
    release();
  }
  await expect(page.getByRole('dialog', { name: 'Run budget' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Set run budget', exact: true }).click();
  await expect(timeout).toHaveValue('180');
});

test('displayed council candidates map to the matching zero-based API index', async ({ page }) => {
  await freshSession(page);
  const received: { run: string; candidate: number }[] = [];
  await page.route('**/api/sessions/*/actions', async (route) => {
    const body = route.request().postDataJSON();
    if (body.action !== 'accept') return route.continue();
    received.push(body.data);
    await route.fulfill({ status: 202, json: { started: true } });
  });
  for (const candidate of [1, 2, 3]) {
    await page.getByRole('button', { name: 'Tools', exact: true }).click();
    await page.getByLabel('Workflow', { exact: false }).selectOption('accept');
    await page.getByLabel('Council run ID', { exact: true }).fill('fixture-council');
    await page.getByLabel('Candidate (1–3)', { exact: true }).fill(String(candidate));
    await page.getByRole('button', { name: 'Run workflow', exact: true }).click();
    await expect.poll(() => received.length).toBe(candidate);
  }
  expect(received).toEqual([
    { run: 'fixture-council', candidate: 0 },
    { run: 'fixture-council', candidate: 1 },
    { run: 'fixture-council', candidate: 2 },
  ]);
});

test('settings cannot accept edits while an earlier save is pending', async ({ page }) => {
  await freshSession(page);
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  const limit = page.getByLabel('Output limit', { exact: true }).first();
  const next = (await limit.inputValue()) === '256' ? '512' : '256';
  await limit.fill(next);
  let release!: () => void;
  let entered!: () => void;
  const gate = new Promise<void>((resolve) => (release = resolve));
  const captured = new Promise<void>((resolve) => (entered = resolve));
  await page.route('**/api/settings', async (route) => {
    if (route.request().method() !== 'PUT') return route.continue();
    const response = await route.fetch();
    entered();
    await gate;
    await route.fulfill({ response });
  });
  try {
    await page.getByRole('button', { name: 'Save settings', exact: true }).click();
    await captured;
    await expect(limit).toBeDisabled();
    await expect(page.getByLabel('Model selector 1', { exact: true })).toBeDisabled();
    await expect(page.getByLabel('Vision input', { exact: true }).first()).toBeDisabled();
    await expect(page.getByRole('button', { name: 'Add model', exact: true })).toBeDisabled();
    await page.getByRole('button', { name: 'Permissions', exact: true }).click();
    await expect(page.getByLabel('Default permission mode', { exact: false })).toBeDisabled();
  } finally {
    release();
  }
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await page.unroute('**/api/settings');
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  await expect(limit).toHaveValue(next);
  await expect(limit).toBeEnabled();
});

test('mobile setup results are reachable by keyboard scrolling', async ({ page }) => {
  await freshSession(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: 'Open sessions', exact: true }).click();
  await page.getByRole('button', { name: 'Setup checks', exact: true }).click();
  const region = page.getByRole('region', { name: 'Setup details', exact: true });
  await expect(page.getByLabel('Setup results', { exact: true })).toBeVisible();
  await expect(
    page.getByRole('button', { name: 'Check model connection', exact: true }),
  ).toBeInViewport();
  expect(await region.evaluate((element) => element.scrollHeight > element.clientHeight)).toBe(
    true,
  );
  await region.focus();
  await region.press('End');
  await expect.poll(() => region.evaluate((element) => element.scrollTop)).toBeGreaterThan(0);
  const last = page.locator('.setup-check').last();
  await expect(last).toContainText('Model connection');
  await expect
    .poll(async () => {
      const outer = await region.boundingBox();
      const inner = await last.boundingBox();
      return inner!.y + inner!.height <= outer!.y + outer!.height + 1;
    })
    .toBe(true);
  await page.screenshot({
    path: test.info().outputPath('setup-mobile-scrolled.png'),
    fullPage: true,
  });
});

test('an invalid image is rejected before the composer draft is cleared', async ({ page }) => {
  const id = await freshSession(page);
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  await page.getByLabel('Vision input', { exact: true }).first().check();
  await page.getByRole('button', { name: 'Save settings', exact: true }).click();
  await expect(page.getByLabel('Attach images', { exact: true })).toHaveAttribute(
    'title',
    'Attach images (or drag and drop)',
  );
  await page.locator('input[type=file]').setInputFiles({
    name: 'invalid-image.png',
    mimeType: 'image/png',
    buffer: Buffer.from('This is deliberately not a PNG image.'),
  });
  await expect(page.locator('.attachments img')).toHaveCount(1);
  const prompt = 'Inspect this attachment and preserve this draft if it cannot be read.';
  await page.getByRole('textbox', { name: 'Message Smok' }).fill(prompt);
  const submitted = page.waitForResponse(
    (response) =>
      response.url().endsWith(`/api/sessions/${id}/actions`) &&
      response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  expect((await submitted).status()).toBe(409);
  await expect(page.getByRole('alert')).toContainText('Invalid image data.');
  await expect(page.getByRole('textbox', { name: 'Message Smok' })).toHaveValue(prompt);
  await expect(page.getByLabel('Remove invalid-image.png', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Send message', exact: true })).toBeEnabled();
  const view = await page.request.get(`/api/sessions/${id}`).then((response) => response.json());
  expect(view.busy).toBe(false);
  expect(view.state.messages).toHaveLength(0);
  expect(view.state.usage.requests).toBe(0);
});
