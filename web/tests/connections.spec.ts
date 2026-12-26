import { expect, test, type Page } from '@playwright/test';
import { closeSettings, openSettings, settingsPage } from './support/settings';

type Login = {
  id: string;
  provider: string;
  kind: string;
  status: string;
  url: string | null;
  command: string;
  message: string;
  error: string | null;
  authenticated: boolean;
  auth_kind: string | null;
  created_at: string;
  updated_at: string;
};

async function connectionFixture(page: Page) {
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toBeVisible();
  const snapshot = await page.request.get('/api/connections').then((response) => response.json());
  // These scenarios must never launch a real login or touch a user's credentials.
  snapshot.settings = structuredClone(snapshot.settings);
  snapshot.settings.secrets = snapshot.settings.secrets.map((secret: any) => ({
    ...secret,
    configured: false,
    saved: false,
  }));
  snapshot.runs = [];
  const saveKey = (name: string, configured = true) => {
    snapshot.settings = {
      ...snapshot.settings,
      revision: snapshot.settings.revision + 1,
      secrets: snapshot.settings.secrets.map((secret: any) =>
        secret.name === name ? { ...secret, configured, saved: configured } : secret,
      ),
    };
  };
  const changes: any[] = [];
  await page.route('**/api/settings', async (route) => {
    if (route.request().method() === 'PUT') {
      const body = route.request().postDataJSON();
      expect(body.revision).toBe(snapshot.settings.revision);
      changes.push(body);
      for (const [name, value] of Object.entries(body.secrets || {})) saveKey(name, !!value);
    }
    await route.fulfill({ json: snapshot.settings });
  });
  const calls: { path: string; method: string; body: any }[] = [];
  const logins = new Map<string, Login>();
  const failures = new Map<string, string>();
  const cancellationFailures = new Map<string, string>();
  const pollFailures = new Map<string, number>();
  const native = ['codex', 'claude-code'].map((id) => ({
    id,
    title: id === 'codex' ? 'Codex' : 'Claude Code',
    installed: true,
    version: 'fixture',
    authenticated: false,
    auth_kind: null as string | null,
    ready: false,
  }));
  const catalogControl = {
    gate: undefined as Promise<void> | undefined,
    requests: 0,
    completed: 0,
    unavailable: false,
  };
  await page.route('**/api/model-catalog**', async (route) => {
    catalogControl.requests += 1;
    await catalogControl.gate;
    await route.fulfill({
      json: {
        models: native
          .filter((account) => account.authenticated && !catalogControl.unavailable)
          .map((account) => ({
            selector: `native:${account.id}:fixture-model`,
            name: `native:${account.id}:fixture-model`,
            model: 'fixture-model',
            label: 'Connected fixture model',
            provider: account.id,
            provider_label: account.title,
            engine: account.id,
            source: 'native',
            available: true,
            selectable: true,
            local: false,
            auth_kind: account.auth_kind,
            requires_api_billing: false,
          })),
        sources: [],
        updated_at: '2026-11-29T12:00:02Z',
      },
    });
    catalogControl.completed += 1;
  });
  const makeLogin = (provider: string) => {
    const existing = [...logins.values()].find(
      (login) => login.provider === provider && login.status === 'waiting',
    );
    if (existing) return existing;
    const login: Login = {
      id: `${provider}-login-${logins.size + 1}`,
      provider,
      kind: 'browser',
      status: 'waiting',
      url: `https://${provider === 'openrouter' ? 'openrouter.ai' : provider === 'codex' ? 'auth.openai.com' : 'claude.ai'}/fixture-authorize`,
      command: '',
      message: 'Complete sign-in in your browser.',
      error: null,
      authenticated: false,
      auth_kind: null,
      created_at: '2026-11-29T12:00:00Z',
      updated_at: '2026-11-29T12:00:00Z',
    };
    logins.set(login.id, login);
    return login;
  };
  await page.route('**/api/connections**', async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const method = request.method();
    const body = request.postData() ? request.postDataJSON() : undefined;
    calls.push({ path, method, body });
    if (path === '/api/connections') return route.fulfill({ json: snapshot });
    if (path.endsWith('/native/status'))
      return route.fulfill({ json: { connections: native, logins: [...logins.values()] } });
    const authorization = path.match(/\/providers\/([^/]+)\/authorize$/);
    if (authorization) {
      const provider = authorization[1];
      const row = snapshot.providers.find((item: any) => item.id === provider);
      if (failures.has(provider))
        return route.fulfill({ status: 409, json: { detail: failures.get(provider) } });
      if (body.method === 'account') {
        const nativeProvider = row.native_provider;
        const login = makeLogin(nativeProvider || provider);
        return route.fulfill({
          json: {
            kind: nativeProvider ? 'native' : 'oauth',
            provider,
            native_provider: nativeProvider,
            login,
            url: login.url,
            opened: true,
            message: login.message,
          },
        });
      }
      return route.fulfill({
        json: {
          kind: row.console_url ? 'api_key' : 'local',
          provider,
          url: row.console_url,
          opened: !!row.console_url,
          message: row.console_url
            ? 'Sign in to the provider console, create an API key, and paste it below.'
            : 'Configure your local endpoint and model.',
        },
      });
    }
    const loginMatch = path.match(/\/logins\/([^/]+)(\/(?:cancel|open))?$/);
    if (loginMatch) {
      const login = logins.get(loginMatch[1]);
      if (!login) throw new Error('Unknown fixture login: ' + path);
      if (loginMatch[2] === '/cancel') {
        if (cancellationFailures.has(login.id))
          return route.fulfill({
            status: 409,
            json: { detail: cancellationFailures.get(login.id) },
          });
        login.status = 'cancelled';
        login.message = 'Sign-in cancelled.';
        login.updated_at = '2026-11-29T12:00:01Z';
      } else if (loginMatch[2] === '/open') {
        return route.fulfill({ json: { ...login, opened: true } });
      } else if (pollFailures.get(login.id)) {
        pollFailures.set(login.id, pollFailures.get(login.id)! - 1);
        return route.fulfill({ status: 503, json: { detail: 'Temporary status failure.' } });
      }
      return route.fulfill({ json: login });
    }
    const connectMatch = path.match(/\/providers\/([^/]+)\/connect$/);
    if (connectMatch) {
      const row = snapshot.providers.find((item: any) => item.id === connectMatch[1]);
      expect(body.revision).toBe(snapshot.settings.revision);
      if (body.api_key) saveKey(row.api_key_env);
      return route.fulfill({
        json: {
          settings: snapshot.settings,
          model: `${row.id}/${body.model}`,
          verified: false,
          message: 'Connection saved. Model availability and tool use require a live check.',
        },
      });
    }
    throw new Error('Unexpected connection request: ' + method + ' ' + path);
  });
  await openSettings(page, 'Accounts and keys');
  await expect(page.getByRole('button', { name: 'Sign in to Codex', exact: true })).toBeEnabled();
  return {
    calls,
    changes,
    logins,
    failures,
    cancellationFailures,
    pollFailures,
    snapshot,
    native,
    catalogControl,
    authorizations: () => calls.filter((call) => call.path.endsWith('/authorize')),
    complete(login: Login) {
      login.status = 'completed';
      login.authenticated = true;
      login.auth_kind = login.provider === 'openrouter' ? 'api_key' : 'subscription';
      login.message = 'Signed in successfully.';
      login.updated_at = '2026-11-29T12:00:02Z';
      const account = native.find((row) => row.id === login.provider);
      if (account)
        Object.assign(account, { authenticated: true, auth_kind: 'subscription', ready: true });
      if (login.provider === 'openrouter') saveKey('OPENROUTER_API_KEY');
    },
  };
}

const signIn = (page: Page, title: string) =>
  page.getByRole('button', { name: 'Sign in to ' + title, exact: true });
const cancelButton = (page: Page) =>
  page.getByRole('button', { name: 'Cancel sign-in', exact: true });
const useAccount = (page: Page, title: string) =>
  page.getByRole('button', { name: 'Use in this chat: ' + title, exact: true });
const keyList = (page: Page) => page.getByRole('list', { name: 'API keys', exact: true });
async function addKey(page: Page, provider?: string) {
  await page.getByRole('button', { name: 'Add a key', exact: true }).click();
  const form = page.getByRole('form', { name: 'Add a key', exact: true });
  if (provider) await form.getByLabel('Provider', { exact: true }).selectOption(provider);
  return form;
}

test('signing in to Codex starts once and uses its model in the chat that is open', async ({
  page,
}) => {
  const fixture = await connectionFixture(page);
  expect(fixture.authorizations()).toHaveLength(0);
  await expect(useAccount(page, 'Codex')).toHaveCount(0);
  await signIn(page, 'Codex').click();
  await expect(cancelButton(page)).toBeVisible();
  await expect(signIn(page, 'Codex')).toHaveCount(0);
  expect(fixture.authorizations()).toEqual([
    {
      path: '/api/connections/providers/openai/authorize',
      method: 'POST',
      body: { method: 'account' },
    },
  ]);
  await page.getByRole('button', { name: 'Open the page again', exact: true }).click();
  expect(fixture.calls.filter((call) => call.path.endsWith('/open'))).toHaveLength(1);
  await expect(cancelButton(page)).toBeEnabled();
  await page.screenshot({
    path: test.info().outputPath('account-signin-desktop.png'),
    fullPage: true,
  });
  fixture.complete([...fixture.logins.values()][0]);
  await expect(page.getByRole('list', { name: 'Accounts', exact: true })).toContainText(
    'Signed in through the Codex app',
  );
  await useAccount(page, 'Codex').click();
  await expect(settingsPage(page)).toHaveCount(0);
  await expect(page.getByLabel('Active model', { exact: true })).toHaveValue(
    'native:codex:fixture-model',
  );
  await expect(page.getByRole('textbox', { name: 'Message Smok', exact: true })).toBeVisible();
  expect(fixture.authorizations()).toHaveLength(1);
  expect(fixture.calls.filter((call) => call.path === '/api/connections/runs')).toHaveLength(0);
});

test('a sign-in fits a phone, can be cancelled, and leaves API keys as the other way in', async ({
  page,
}) => {
  const fixture = await connectionFixture(page);
  await signIn(page, 'Claude Code').click();
  const card = page.getByRole('region', { name: 'Sign-in to Claude Code', exact: true });
  await expect(card).toContainText('Finish signing in, in your browser');
  expect(fixture.authorizations()[0]).toMatchObject({
    path: '/api/connections/providers/anthropic/authorize',
    body: { method: 'account' },
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await card.scrollIntoViewIfNeeded();
  await page.screenshot({
    path: test.info().outputPath('account-signin-mobile.png'),
    fullPage: true,
  });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await cancelButton(page).click();
  await expect(card).toContainText('Sign-in cancelled');
  await expect(cancelButton(page)).toHaveCount(0);
  await expect(signIn(page, 'Claude Code')).toBeEnabled();
  const form = await addKey(page, 'anthropic');
  await expect(form).toContainText('ANTHROPIC_API_KEY');
  // Choosing a provider only shows its form; the browser opens when asked to.
  expect(fixture.authorizations()).toHaveLength(1);
  await form.getByRole('button', { name: 'Get a key', exact: true }).click();
  await expect(form.getByRole('status')).toContainText('create an API key');
  expect(fixture.authorizations()[1]).toMatchObject({
    path: '/api/connections/providers/anthropic/authorize',
    body: { method: 'api_key' },
  });
});

test('leaving Settings while account models load does not switch the chat later', async ({
  page,
}) => {
  const fixture = await connectionFixture(page);
  // The page behind Settings is hidden from people, not from the test.
  const picker = page.locator('select[aria-label="Active model"]');
  const initial = await picker.inputValue();
  await signIn(page, 'Codex').click();
  await expect(cancelButton(page)).toBeVisible();
  fixture.complete([...fixture.logins.values()][0]);
  await expect(useAccount(page, 'Codex')).toBeEnabled();
  await expect
    .poll(() => fixture.catalogControl.completed === fixture.catalogControl.requests)
    .toBe(true);
  let release!: () => void;
  fixture.catalogControl.gate = new Promise<void>((resolve) => (release = resolve));
  const previous = fixture.catalogControl.requests;
  await useAccount(page, 'Codex').click();
  try {
    await expect.poll(() => fixture.catalogControl.requests).toBeGreaterThan(previous);
    await closeSettings(page);
  } finally {
    release();
  }
  await expect
    .poll(() => fixture.catalogControl.completed === fixture.catalogControl.requests)
    .toBe(true);
  await expect(picker).toHaveValue(initial);
  expect(fixture.calls.filter((call) => call.path === '/api/connections/runs')).toHaveLength(0);
});

test('an account without usable models says so in the chat', async ({ page }) => {
  const fixture = await connectionFixture(page);
  // The page behind Settings is hidden from people, not from the test.
  const picker = page.locator('select[aria-label="Active model"]');
  const initial = await picker.inputValue();
  await signIn(page, 'Codex').click();
  await expect(cancelButton(page)).toBeVisible();
  fixture.complete([...fixture.logins.values()][0]);
  await expect(useAccount(page, 'Codex')).toBeEnabled();
  fixture.catalogControl.unavailable = true;
  await useAccount(page, 'Codex').click();
  await expect(settingsPage(page)).toHaveCount(0);
  await expect(page.getByRole('alert')).toContainText('This account returned no usable models.');
  await expect(page.getByRole('button', { name: 'Refresh models', exact: true })).toBeEnabled();
  await expect(picker).toHaveValue(initial);
  expect(fixture.calls.filter((call) => call.path === '/api/connections/runs')).toHaveLength(0);
});

test('a key is saved on its own or together with a model, replaced and removed', async ({
  page,
}) => {
  const fixture = await connectionFixture(page);
  await expect(keyList(page)).toContainText('No keys yet');
  const form = await addKey(page, 'gemini');
  const key = form.getByLabel('API key', { exact: true });
  const save = form.getByRole('button', { name: 'Save key', exact: true });
  await expect(save).toBeDisabled();
  await key.fill('fixture-gemini-key');
  await save.click();
  await expect(form.getByRole('status')).toContainText('Key saved.');
  await expect(key).toHaveValue('');
  await expect(key).toHaveAttribute('placeholder', /Already saved/);
  expect(fixture.changes[0].secrets).toEqual({ GEMINI_API_KEY: 'fixture-gemini-key' });
  await expect(keyList(page)).toContainText('Google Gemini');
  await expect(keyList(page)).toContainText('Saved on this computer');

  // With a model it becomes a connection, and the saved key is not asked for again.
  await form.getByLabel('Model, if you want one now', { exact: true }).fill('fixture-gemini');
  await form.getByRole('button', { name: 'Save connection', exact: true }).click();
  await expect(form.getByRole('button', { name: 'Use in this chat', exact: true })).toBeVisible();
  const connected = fixture.calls.find((call) => call.path.endsWith('/gemini/connect'))?.body;
  expect(connected).toMatchObject({ model: 'fixture-gemini', make_default: false });
  expect(connected).not.toHaveProperty('api_key');
  await form.getByRole('button', { name: 'Done', exact: true }).click();
  await expect(form).toHaveCount(0);

  await page.getByRole('button', { name: 'Replace the key for Google Gemini' }).click();
  await page.getByLabel('New key for Google Gemini', { exact: true }).fill('second-key');
  await page.keyboard.press('Enter');
  await expect.poll(() => fixture.changes.length).toBe(2);
  expect(fixture.changes[1].secrets).toEqual({ GEMINI_API_KEY: 'second-key' });

  const remove = page.getByRole('button', { name: 'Remove the key for Google Gemini' });
  await remove.click();
  await page.getByRole('button', { name: 'Keep it', exact: true }).click();
  await expect(remove).toBeFocused();
  expect(fixture.changes).toHaveLength(2);
  await remove.click();
  await page.getByRole('button', { name: 'Remove it', exact: true }).click();
  await expect(keyList(page)).toContainText('No keys yet');
  expect(fixture.changes[2].secrets).toEqual({ GEMINI_API_KEY: null });
  expect(fixture.logins.size).toBe(0);
});

test('a missing official app is explained while API keys stay possible', async ({ page }) => {
  const fixture = await connectionFixture(page);
  Object.assign(fixture.native[1], { installed: false });
  await page.getByRole('button', { name: 'Check again', exact: true }).click();
  await expect(page.getByRole('list', { name: 'Accounts', exact: true })).toContainText(
    'Not installed. Run npm install -g @anthropic-ai/claude-code',
  );
  fixture.failures.set(
    'anthropic',
    'Claude Code is not installed. Install the official Claude Code CLI and try again.',
  );
  await signIn(page, 'Claude Code').click();
  await expect(page.getByRole('alert')).toContainText('Install the official Claude Code CLI');
  await expect(signIn(page, 'Claude Code')).toBeEnabled();
  const form = await addKey(page, 'anthropic');
  await expect(form.getByLabel('API key', { exact: true })).toBeEnabled();
  expect(fixture.logins.size).toBe(0);
});

for (const [title, provider] of [
  ['Codex', 'openai'],
  ['Claude Code', 'anthropic'],
  ['OpenRouter', 'openrouter'],
]) {
  test(`coming back finds a waiting ${title} sign-in without starting another`, async ({
    page,
  }) => {
    const fixture = await connectionFixture(page);
    await signIn(page, title).click();
    await expect(cancelButton(page)).toBeVisible();
    const login = [...fixture.logins.values()][0];
    await closeSettings(page);
    await openSettings(page, 'Accounts and keys');
    const card = page.getByRole('region', { name: 'Sign-in to ' + title, exact: true });
    await expect(card.getByRole('button', { name: 'Cancel sign-in', exact: true })).toBeVisible();
    fixture.complete(login);
    await expect(card).toHaveCount(0);
    await expect(signIn(page, title)).toHaveCount(0);
    expect(fixture.authorizations().map((call) => call.path)).toEqual([
      `/api/connections/providers/${provider}/authorize`,
    ]);
  });
}

test('starting another sign-in cancels the one that is waiting first', async ({ page }) => {
  const fixture = await connectionFixture(page);
  await signIn(page, 'Codex').click();
  await expect(cancelButton(page)).toBeEnabled();
  const first = [...fixture.logins.values()][0];
  await signIn(page, 'Claude Code').click();
  await expect(
    page.getByRole('region', { name: 'Sign-in to Claude Code', exact: true }),
  ).toBeVisible();
  await expect(page.getByRole('region', { name: 'Sign-in to Codex', exact: true })).toHaveCount(0);
  await expect(signIn(page, 'Codex')).toBeEnabled();
  expect(first.status).toBe('cancelled');
  expect(
    fixture.calls
      .filter((call) => /\/(authorize|cancel)$/.test(call.path))
      .map((call) => call.path),
  ).toEqual([
    '/api/connections/providers/openai/authorize',
    `/api/connections/logins/${first.id}/cancel`,
    '/api/connections/providers/anthropic/authorize',
  ]);
});

test('a sign-in that cannot be cancelled stays, and no second one starts', async ({ page }) => {
  const fixture = await connectionFixture(page);
  await signIn(page, 'Codex').click();
  await expect(cancelButton(page)).toBeEnabled();
  const login = [...fixture.logins.values()][0];
  fixture.cancellationFailures.set(
    login.id,
    'Could not cancel the active login. Retry cancellation.',
  );
  await signIn(page, 'Claude Code').click();
  await expect(page.getByRole('alert')).toContainText('Could not cancel the active login');
  const card = page.getByRole('region', { name: 'Sign-in to Codex', exact: true });
  await expect(card).toBeVisible();
  await expect(cancelButton(page)).toBeEnabled();
  expect(fixture.authorizations()).toHaveLength(1);
  fixture.cancellationFailures.delete(login.id);
  await cancelButton(page).click();
  await expect(card).toContainText('Sign-in cancelled');
});

test('a sign-in recovers from one failed status check', async ({ page }) => {
  const fixture = await connectionFixture(page);
  await signIn(page, 'Codex').click();
  await expect(cancelButton(page)).toBeVisible();
  const login = [...fixture.logins.values()][0];
  fixture.pollFailures.set(login.id, 1);
  await expect.poll(() => fixture.pollFailures.get(login.id)).toBe(0);
  fixture.complete(login);
  await expect(useAccount(page, 'Codex')).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(0);
  expect(fixture.authorizations()).toHaveLength(1);
});

test('a task inside the official app waits for a sign-in that is under way', async ({ page }) => {
  const fixture = await connectionFixture(page);
  await page.getByText('Run a task inside Codex or Claude Code', { exact: true }).click();
  await page.getByLabel('Coding agent', { exact: true }).selectOption('claude-code');
  await page.getByLabel('Agent task', { exact: true }).fill('Review this fixture.');
  const start = page.getByRole('button', { name: 'Start agent run', exact: true });
  await expect(start).toBeEnabled();
  await signIn(page, 'Codex').click();
  await expect(cancelButton(page)).toBeEnabled();
  await expect(start).toBeDisabled();
  await cancelButton(page).click();
  await expect(start).toBeEnabled();
  await expect(page.getByLabel('Agent task', { exact: true })).toHaveValue('Review this fixture.');
  expect(fixture.calls.filter((call) => call.path === '/api/connections/runs')).toHaveLength(0);
});

test('a late answer to “open the page” does not bring back a finished sign-in', async ({
  page,
}) => {
  const fixture = await connectionFixture(page);
  await signIn(page, 'Codex').click();
  await expect(cancelButton(page)).toBeEnabled();
  const login = [...fixture.logins.values()][0];
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  let captured!: () => void;
  const entered = new Promise<void>((resolve) => {
    captured = resolve;
  });
  await page.route(`**/api/connections/logins/${login.id}/open`, async (route) => {
    const stale = { ...login, opened: true };
    captured();
    await gate;
    await route.fulfill({ json: stale });
  });
  try {
    await page.getByRole('button', { name: 'Open the page again', exact: true }).click();
    await entered;
    fixture.complete(login);
    await expect(page.getByRole('list', { name: 'Accounts', exact: true })).toContainText(
      'Signed in through the Codex app',
    );
  } finally {
    release();
  }
  await expect(useAccount(page, 'Codex')).toBeEnabled();
  await expect(cancelButton(page)).toHaveCount(0);
  expect(fixture.authorizations()).toHaveLength(1);
});

test('signing in to OpenRouter lists its key', async ({ page }) => {
  const fixture = await connectionFixture(page);
  await signIn(page, 'OpenRouter').click();
  await expect(cancelButton(page)).toBeVisible();
  expect(fixture.authorizations()[0]).toMatchObject({
    path: '/api/connections/providers/openrouter/authorize',
    body: { method: 'account' },
  });
  fixture.complete([...fixture.logins.values()][0]);
  await expect(keyList(page)).toContainText('OPENROUTER_API_KEY');
  await expect(page.getByRole('list', { name: 'Accounts', exact: true })).toContainText(
    'Connected. Uses your OpenRouter credits',
  );
  await expect(signIn(page, 'OpenRouter')).toHaveCount(0);
  expect(fixture.authorizations()).toHaveLength(1);
});

test('an authorized key that waits to be saved says so instead of asking for the browser', async ({
  page,
}) => {
  const fixture = await connectionFixture(page);
  await signIn(page, 'OpenRouter').click();
  const card = page.getByRole('region', { name: 'Sign-in to OpenRouter', exact: true });
  const open = card.getByRole('button', { name: 'Open the page again', exact: true });
  await expect(card).toContainText('Finish signing in, in your browser');
  await expect(open).toBeVisible();

  // The browser step is over, but a running chat turn delays saving the key.
  const login = [...fixture.logins.values()][0];
  const message =
    'OpenRouter authorized Smok. The new key is saved as soon as the current action finishes; keep Smok open.';
  Object.assign(login, { pending_save: true, url: null, message });
  await expect(card).toContainText('Authorized, saving your key');
  await expect(card.getByRole('status')).toHaveText(message);
  await expect(card).not.toContainText('Finish signing in');
  await expect(open).toHaveCount(0);
  await expect(card).toContainText('Nothing more is needed in your browser.');

  Object.assign(login, { pending_save: false });
  fixture.complete(login);
  await expect(card).toHaveCount(0);
  await expect(keyList(page)).toContainText('OPENROUTER_API_KEY');
});
