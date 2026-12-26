import { expect, test, type Page } from '@playwright/test';
import { liveSession, releaseIdleSessions } from './support/live-session';
import { closeReview, openReview } from './support/review';
import {
  closeSettings,
  openModelSettings,
  openSettings,
  settingsPage,
  settingsSaved,
} from './support/settings';

const origin = { origin: 'http://127.0.0.1:38765' };
const model = 'local/gui-test';
const modifier = process.platform === 'darwin' ? 'Meta' : 'Control';
const read = (page: Page) => page.request.get('/api/settings').then((response) => response.json());
let original: any;

test.beforeEach(async ({ page }) => {
  await liveSession(page);
  original = await read(page);
});
test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: 'wait' });
  await releaseIdleSessions(page);
  // The fixture server spans tests, so put back what this one changed.
  const { profiles, permissions, allow_rules, mcp_servers, sandbox, default_model, hidden_models } =
    original;
  const restored = await page.request.put('/api/settings', {
    headers: origin,
    data: {
      profiles,
      permissions,
      allow_rules,
      mcp_servers,
      sandbox,
      default_model,
      hidden_models,
      secrets: { BRAVE_SEARCH_API_KEY: null },
    },
  });
  expect(restored.ok()).toBe(true);
});

test('changes save by themselves, in order, while an earlier one is still on its way', async ({
  page,
}) => {
  const bodies: any[] = [];
  let release!: () => void;
  const gate = new Promise<void>((resolve) => (release = resolve));
  await page.route('**/api/settings', async (route) => {
    if (route.request().method() !== 'PUT') return route.continue();
    bodies.push(route.request().postDataJSON());
    const response = await route.fetch();
    if (bodies.length === 1) await gate;
    await route.fulfill({ response });
  });
  const card = await openModelSettings(page, model);
  const answer = card.getByLabel('Longest answer', { exact: true });
  await answer.fill('2048');
  await answer.press('Tab');
  await card.getByLabel('Tool set', { exact: true }).selectOption('minimal');
  await card.getByLabel('Edits', { exact: true }).selectOption('exact');
  const status = settingsPage(page).getByRole('status', { name: 'Saving', exact: true });
  await expect(status).toHaveText('Saving…');
  // The controls already show the choices, and nothing is locked meanwhile.
  await expect(answer).toBeEnabled();
  await expect(card.getByLabel('Tool set', { exact: true })).toHaveValue('minimal');
  expect(bodies).toHaveLength(1);
  release();
  await expect(status).toHaveText('Saved');
  expect(bodies).toHaveLength(3);
  // Each one builds on the settings the one before it left.
  expect(new Set(bodies.map((body) => body.revision)).size).toBe(3);
  expect((await read(page)).profiles[model]).toMatchObject({
    max_output_tokens: 2048,
    tool_set: 'minimal',
    edit_format: 'exact',
  });
  await expect(answer).toHaveValue('2,048');
  await card.getByRole('button', { name: /^Reset / }).click();
  await card.getByRole('button', { name: 'Reset it', exact: true }).click();
  await expect(card.getByLabel('Tool set', { exact: true })).toHaveValue('full');
  await settingsSaved(page);
  expect((await read(page)).profiles).not.toHaveProperty(model);
});

test('a change made during a task waits for it, also after going back to the chat', async ({
  page,
}) => {
  let busy = true;
  let refused = 0;
  await page.route('**/api/settings', async (route) => {
    if (route.request().method() !== 'PUT' || !busy) return route.continue();
    refused += 1;
    await route.fulfill({
      status: 409,
      json: { detail: 'Wait for the active action or stop it first.' },
    });
  });
  await openSettings(page, 'Permissions');
  await page.getByRole('radio', { name: 'Edit files freely' }).click();
  await expect(page.getByRole('status', { name: 'Saving', exact: true })).toHaveText(
    'A task is running. This saves as soon as it ends.',
  );
  await expect(page.getByRole('radio', { name: 'Edit files freely' })).toBeChecked();
  await expect(page.getByRole('alert')).toHaveCount(0);
  await closeSettings(page);
  await expect.poll(() => refused).toBeGreaterThan(1);
  expect((await read(page)).permissions).toBe(original.permissions);
  busy = false;
  await expect.poll(async () => (await read(page)).permissions).toBe('auto-edit');
});

test('a change made in another window is kept', async ({ page }) => {
  const card = await openModelSettings(page, model);
  // Opening the page reads the settings; let that finish before the other window writes.
  await settingsSaved(page);
  const other = await page.request.put('/api/settings', {
    headers: origin,
    data: { allow_rules: [{ tool: 'run_shell', command: 'make test', match: 'exact' }] },
  });
  expect(other.ok()).toBe(true);
  await card.getByLabel('Tool set', { exact: true }).selectOption('coding');
  await settingsSaved(page);
  const saved = await read(page);
  expect(saved.profiles[model].tool_set).toBe('coding');
  expect(saved.allow_rules).toEqual([
    expect.objectContaining({ tool: 'run_shell', command: 'make test' }),
  ]);
  await openSettings(page, 'Permissions');
  await expect(page.getByRole('list', { name: 'Always allowed' })).toContainText('make test');
});

test('a value that cannot be used stays beside its reason, and Escape brings the saved one back', async ({
  page,
}) => {
  const card = await openModelSettings(page, model);
  const answer = card.getByLabel('Longest answer', { exact: true });
  const before = await answer.inputValue();
  await answer.fill('a lot');
  await answer.press('Enter');
  await expect(card.getByRole('alert')).toHaveText('Use a whole number, 1 or more.');
  await expect(answer).toHaveAttribute('aria-invalid', 'true');
  await expect(answer).toHaveValue('a lot');
  expect((await read(page)).revision).toBe(original.revision);
  await answer.press('Escape');
  await expect(answer).toHaveValue(before);
  await expect(card.getByRole('alert')).toHaveCount(0);
  // Escape belonged to the field, so the page is still here.
  await expect(settingsPage(page)).toBeVisible();

  // The server can refuse a value too.
  const address = card.getByLabel('Address', { exact: true });
  await address.fill('not an address');
  await address.press('Enter');
  await expect(card.getByRole('alert')).toBeVisible();
  await expect(address).toHaveValue('not an address');
  expect((await read(page)).revision).toBe(original.revision);
});

test('Settings leaves the chat as it was and returns to the same place', async ({ page }) => {
  const composer = page.getByRole('textbox', { name: 'Message Smok', exact: true });
  await composer.fill('Keep this draft.');
  await page.keyboard.press(`${modifier}+,`);
  await expect(page.getByRole('heading', { level: 1, name: 'Models', exact: true })).toBeFocused();
  await expect(composer).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(settingsPage(page)).toHaveCount(0);
  await expect(composer).toBeFocused();
  await expect(composer).toHaveValue('Keep this draft.');
  // Another chat is a click away, and choosing one leaves Settings.
  await openSettings(page, 'Setup');
  await page.locator('.session-row.selected').click();
  await expect(settingsPage(page)).toHaveCount(0);
  await openSettings(page, 'Tools');
  await page.getByRole('button', { name: 'New session', exact: true }).click();
  await expect(settingsPage(page)).toHaveCount(0);
  await expect(page.getByRole('textbox', { name: 'Message Smok', exact: true })).toBeEnabled();
});

test('Settings fills the window, also over an open Review panel', async ({ page }) => {
  const review = await openReview(page, 'Context');
  const composer = page.getByRole('textbox', { name: 'Message Smok', exact: true });
  for (const width of [1440, 1100, 900, 390]) {
    await page.setViewportSize({ width, height: 860 });
    // A narrow window shows the panel over the chat, or closes it.
    const open = await review.isVisible();
    if (!open || width < 1000) {
      if (open) await closeReview(page);
      await expect(composer).toBeVisible();
    }
    const settings = await openSettings(page, 'Permissions');
    const box = (await settings.boundingBox())!;
    expect(box.height, `${width} wide`).toBeGreaterThan(820);
    expect(box.x + box.width, `${width} wide`).toBeGreaterThan(width - 16);
    await expect(review).toHaveCount(0);
    await closeSettings(page);
    await expect(composer).toBeVisible();
    if (width >= 1000) await expect(review).toBeVisible();
  }
});

test('Settings says when the chat needs an answer, and Escape does not stop the task', async ({
  page,
}) => {
  const session = await liveSession(page);
  session.start('Tidy the notes.');
  await expect(page.getByRole('button', { name: 'Stop turn', exact: true })).toBeVisible();
  let cancelled = 0;
  await page.route('**/api/sessions/*/cancel', (route) => {
    cancelled += 1;
    return route.fulfill({ json: {} });
  });
  await openSettings(page, 'Setup');
  await expect(settingsPage(page).locator('.settings-waiting')).toHaveCount(0);
  session.emit('approval_pending', {
    request_id: 'r1',
    id: 'c1',
    name: 'run_shell',
    arguments: { command: 'make tidy' },
    backend: 'host',
    hooks: [],
  });
  await expect(settingsPage(page)).toContainText('Smok is waiting for your answer in the chat.');
  await page.keyboard.press('Escape');
  await expect(settingsPage(page)).toHaveCount(0);
  await openSettings(page, 'Setup');
  await page.getByRole('button', { name: 'Answer it', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Run it', exact: true })).toBeVisible();
  expect(cancelled).toBe(0);
});

test('not asking at all takes a second click, and rules can be added and removed', async ({
  page,
}) => {
  await openSettings(page, 'Permissions');
  const ask = page.getByRole('radio', { name: 'Ask every time' });
  const never = page.getByRole('radio', { name: 'Don’t ask' });
  await expect(ask).toBeChecked();
  await never.click();
  await expect(ask).toBeChecked();
  await expect(settingsPage(page)).toContainText('directly on this computer');
  await page.getByRole('button', { name: 'Keep asking', exact: true }).click();
  expect((await read(page)).permissions).toBe('ask');
  await never.click();
  await page.getByRole('button', { name: 'Stop asking', exact: true }).click();
  await expect(never).toBeChecked();
  await settingsSaved(page);
  expect((await read(page)).permissions).toBe('full-auto');
  // Less is allowed again without a question.
  await ask.click();
  await settingsSaved(page);
  expect((await read(page)).permissions).toBe('ask');

  const list = page.getByRole('list', { name: 'Always allowed' });
  await page.getByRole('button', { name: 'Allow something else', exact: true }).click();
  const form = page.getByRole('form', { name: 'Allow something else', exact: true });
  await form.getByLabel('The whole command', { exact: true }).fill('pytest *');
  await form.getByLabel('This is a pattern, such as pytest *', { exact: true }).check();
  await form.getByRole('button', { name: 'Allow it', exact: true }).click();
  await expect(form).toHaveCount(0);
  await expect(list).toContainText('Commands that match');
  await settingsSaved(page);
  expect((await read(page)).allow_rules.at(-1)).toMatchObject({
    tool: 'run_shell',
    command: 'pytest *',
    match: 'argv',
  });
  await page.getByRole('button', { name: 'Remove pytest *', exact: true }).click();
  await expect(list).not.toContainText('pytest *');
  await settingsSaved(page);
  expect((await read(page)).allow_rules).toEqual(original.allow_rules);

  await page.getByLabel('Commands run', { exact: true }).selectOption('docker');
  const network = page.getByLabel('Let the container use the network', { exact: true });
  await network.check();
  await settingsSaved(page);
  expect((await read(page)).sandbox).toMatchObject({ backend: 'docker', network: true });
});

test('an MCP server is added, turned off, changed and removed', async ({ page }) => {
  const servers = async () => {
    await settingsSaved(page);
    return (await read(page)).mcp_servers;
  };
  await openSettings(page, 'Tools');
  await page.getByRole('button', { name: 'Add an MCP server', exact: true }).click();
  const form = page.getByRole('form', { name: 'Add an MCP server', exact: true });
  await form.getByLabel('Name', { exact: true }).fill('fixture');
  await form.getByLabel('Command', { exact: true }).fill('fixture-server');
  await form.getByLabel('Its arguments, one per line', { exact: true }).fill('--quiet\n\n');
  await form.getByRole('button', { name: 'Add it', exact: true }).click();
  await expect(form).toHaveCount(0);
  expect(await servers()).toEqual({ fixture: { command: 'fixture-server', args: ['--quiet'] } });

  const row = page.getByRole('listitem').filter({ hasText: 'fixture-server' });
  await expect(row).toContainText('asks you first');
  await row.getByRole('button', { name: 'Turn off fixture', exact: true }).click();
  await expect(row.getByRole('button', { name: 'Turn on fixture', exact: true })).toBeFocused();
  expect((await servers()).fixture.enabled).toBe(false);

  await row.getByRole('button', { name: 'Change fixture', exact: true }).click();
  const change = page.getByRole('form', { name: 'Change fixture', exact: true });
  await change.getByLabel('Name', { exact: true }).fill('renamed');
  await change.getByRole('button', { name: 'Save changes', exact: true }).click();
  await expect(change).toHaveCount(0);
  // Being off is not on the form, and stays.
  expect(await servers()).toEqual({
    renamed: { command: 'fixture-server', args: ['--quiet'], enabled: false },
  });
  await page.getByRole('button', { name: 'Turn on renamed', exact: true }).click();
  expect(await servers()).toEqual({
    renamed: { command: 'fixture-server', args: ['--quiet'] },
  });
  await page.getByRole('button', { name: 'Change renamed', exact: true }).click();
  await page.getByRole('button', { name: 'Remove renamed', exact: true }).click();
  await page.getByRole('button', { name: 'Remove it', exact: true }).click();
  await expect(row).toHaveCount(0);
  expect(await servers()).toEqual({});
});

test('web search turns on with a key and off again', async ({ page }) => {
  await openSettings(page, 'Tools');
  const row = page.getByRole('listitem').filter({ hasText: 'Web search' });
  await expect(row).toContainText('Off. It needs a Brave Search key');
  await row.getByRole('button', { name: 'Add a key for web search', exact: true }).click();
  await row.getByLabel('Brave Search key', { exact: true }).fill('browser-fixture-key');
  await row.getByRole('button', { name: 'Save key', exact: true }).click();
  await expect(row).toContainText('On, through Brave Search. Smok asks before each search');
  await openSettings(page, 'Accounts and keys');
  await expect(page.getByRole('list', { name: 'API keys', exact: true })).toContainText(
    'Web search',
  );
  await openSettings(page, 'Tools');
  await row.getByRole('button', { name: 'Turn off web search', exact: true }).click();
  await row.getByRole('button', { name: 'Turn it off', exact: true }).click();
  await expect(row).toContainText('Off. It needs a Brave Search key');
});

test('every section fits a phone, with targets large enough to touch', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  for (const section of ['Models', 'Accounts and keys', 'Permissions', 'Tools', 'Setup'] as const) {
    const settings = await openSettings(page, section);
    await expect(page.getByRole('heading', { level: 1 })).toBeInViewport();
    const problems = await settings.evaluate((root) => {
      const found: string[] = [];
      if (document.documentElement.scrollWidth > innerWidth) found.push('The page is too wide');
      const content = root.querySelector('.settings-scroll')!;
      if (content.scrollWidth > content.clientWidth) found.push('The section is too wide');
      for (const button of root.querySelectorAll('.button')) {
        const { height, width } = button.getBoundingClientRect();
        if (height < 44 || width < 44) found.push(`${button.textContent}: ${width}×${height}`);
      }
      return found;
    });
    expect(problems, section).toEqual([]);
  }
  await closeSettings(page);
  await expect(page.getByRole('textbox', { name: 'Message Smok', exact: true })).toBeVisible();
});
