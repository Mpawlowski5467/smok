import { expect, test, type Page } from '@playwright/test';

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
  }));
  snapshot.runs = [];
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
      if (body.api_key)
        snapshot.settings.secrets = snapshot.settings.secrets.map((secret: any) =>
          secret.name === row.api_key_env ? { ...secret, configured: true } : secret,
        );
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
  await page.getByRole('button', { name: 'Model connections', exact: true }).click();
  await expect(page.getByLabel('API provider', { exact: true })).toBeEnabled();
  return {
    calls,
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
      if (login.provider === 'openrouter')
        snapshot.settings.secrets = snapshot.settings.secrets.map((secret: any) =>
          secret.name === 'OPENROUTER_API_KEY' ? { ...secret, configured: true } : secret,
        );
    },
  };
}

test('OpenAI sign-in starts once and selects its model in the existing chat', async ({ page }) => {
  const fixture = await connectionFixture(page);
  expect(fixture.authorizations()).toHaveLength(0);
  await expect(page.getByLabel('OPENAI_API_KEY', { exact: true })).toHaveCount(0);
  await page.getByRole('button', { name: 'Sign in with OpenAI', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Cancel sign-in', exact: true })).toBeVisible();
  expect(fixture.authorizations()).toEqual([
    {
      path: '/api/connections/providers/openai/authorize',
      method: 'POST',
      body: { method: 'account' },
    },
  ]);
  await page.getByRole('button', { name: 'Open sign-in page', exact: true }).click();
  expect(fixture.calls.filter((call) => call.path.endsWith('/open'))).toHaveLength(1);
  await expect(page.getByRole('button', { name: 'Cancel sign-in', exact: true })).toBeEnabled();
  await page.screenshot({
    path: test.info().outputPath('account-signin-desktop.png'),
    fullPage: true,
  });
  fixture.complete([...fixture.logins.values()][0]);
  await page.getByRole('button', { name: 'Use connected model', exact: true }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.getByLabel('Active model', { exact: true })).toHaveValue(
    'native:codex:fixture-model',
  );
  await expect(page.getByRole('textbox', { name: 'Message Smok', exact: true })).toBeVisible();
  expect(fixture.authorizations()).toHaveLength(1);
  expect(fixture.calls.filter((call) => call.path === '/api/connections/runs')).toHaveLength(0);
});

test('selecting Anthropic starts its account sign-in and preserves the API key alternative', async ({
  page,
}) => {
  const fixture = await connectionFixture(page);
  await page.getByLabel('API provider', { exact: true }).selectOption('anthropic');
  await expect(page.getByRole('button', { name: 'Cancel sign-in', exact: true })).toBeVisible();
  expect(fixture.authorizations()).toHaveLength(1);
  expect(fixture.authorizations()[0]).toMatchObject({
    path: '/api/connections/providers/anthropic/authorize',
    body: { method: 'account' },
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByLabel('Official sign-in status').scrollIntoViewIfNeeded();
  await page.screenshot({
    path: test.info().outputPath('account-signin-mobile.png'),
    fullPage: true,
  });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.getByRole('button', { name: 'Cancel sign-in', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Cancel sign-in', exact: true })).toHaveCount(0);
  await page.getByRole('button', { name: 'API key', exact: true }).click();
  await expect(page.getByLabel('ANTHROPIC_API_KEY', { exact: true })).toBeVisible();
  expect(fixture.authorizations()[1]).toMatchObject({
    path: '/api/connections/providers/anthropic/authorize',
    body: { method: 'api_key' },
  });
  expect([...fixture.logins.values()][0].status).toBe('cancelled');
});

test('closing Connections while account models load does not switch the active workspace later', async ({
  page,
}) => {
  const fixture = await connectionFixture(page);
  const initial = await page.getByLabel('Active model', { exact: true }).inputValue();
  await page.getByRole('button', { name: 'Sign in with OpenAI', exact: true }).click();
  fixture.complete([...fixture.logins.values()][0]);
  await expect(page.getByLabel('Official sign-in status')).toContainText('Account connected');
  await expect
    .poll(() => fixture.catalogControl.completed === fixture.catalogControl.requests)
    .toBe(true);
  let release!: () => void;
  fixture.catalogControl.gate = new Promise<void>((resolve) => (release = resolve));
  const previous = fixture.catalogControl.requests;
  await page.getByRole('button', { name: 'Use connected model', exact: true }).click();
  try {
    await expect.poll(() => fixture.catalogControl.requests).toBeGreaterThan(previous);
    await page.getByRole('button', { name: 'Close dialog', exact: true }).click();
  } finally {
    release();
  }
  await expect
    .poll(() => fixture.catalogControl.completed === fixture.catalogControl.requests)
    .toBe(true);
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.getByLabel('Active model', { exact: true })).toHaveValue(initial);
  await expect(
    page.getByRole('textbox', { name: 'Message connected model', exact: true }),
  ).toHaveCount(0);
  expect(fixture.calls.filter((call) => call.path === '/api/connections/runs')).toHaveLength(0);
});

test('a connected account with no discovered models shows an actionable error outside the dialog', async ({
  page,
}) => {
  const fixture = await connectionFixture(page);
  const initial = await page.getByLabel('Active model', { exact: true }).inputValue();
  await page.getByRole('button', { name: 'Sign in with OpenAI', exact: true }).click();
  fixture.complete([...fixture.logins.values()][0]);
  await expect(page.getByLabel('Official sign-in status')).toContainText('Account connected');
  fixture.catalogControl.unavailable = true;
  await page.getByRole('button', { name: 'Use connected model', exact: true }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.getByRole('alert')).toBeVisible();
  await expect(page.getByRole('alert')).toContainText(
    'No usable models were returned for this connection.',
  );
  await expect(page.getByRole('button', { name: 'Refresh models', exact: true })).toBeEnabled();
  await expect(page.getByLabel('Active model', { exact: true })).toHaveValue(initial);
  await expect(
    page.getByRole('textbox', { name: 'Message connected model', exact: true }),
  ).toHaveCount(0);
  expect(fixture.calls.filter((call) => call.path === '/api/connections/runs')).toHaveLength(0);
});

test('a provider console opens on selection but only saving a key configures API access', async ({
  page,
}) => {
  const fixture = await connectionFixture(page);
  await page.getByLabel('API provider', { exact: true }).selectOption('gemini');
  const key = page.getByLabel('GEMINI_API_KEY', { exact: true });
  await expect(key).toBeVisible();
  await expect(key).not.toHaveAttribute('placeholder', /Configured/);
  expect(fixture.authorizations()[0]).toMatchObject({
    path: '/api/connections/providers/gemini/authorize',
    body: { method: 'api_key' },
  });
  await key.fill('fixture-gemini-key');
  await page.getByLabel('Model ID', { exact: true }).fill('fixture-gemini');
  await page.getByRole('button', { name: 'Save API connection', exact: true }).click();
  await expect(key).toHaveValue('');
  await expect(key).toHaveAttribute('placeholder', /Configured/);
  expect(fixture.calls.find((call) => call.path.endsWith('/gemini/connect'))?.body).toMatchObject({
    api_key: 'fixture-gemini-key',
    model: 'fixture-gemini',
    make_default: false,
  });
  expect(fixture.logins.size).toBe(0);
});

test('missing official tools show a useful error while allowing API key setup', async ({
  page,
}) => {
  const fixture = await connectionFixture(page);
  fixture.failures.set(
    'anthropic',
    'Claude Code is not installed. Install the official Claude Code CLI and try again.',
  );
  await page.getByLabel('API provider', { exact: true }).selectOption('anthropic');
  await expect(page.getByRole('alert')).toContainText('Claude Code is not installed');
  await expect(
    page.getByRole('button', { name: 'Sign in with Anthropic', exact: true }),
  ).toBeEnabled();
  fixture.failures.delete('anthropic');
  await page.getByRole('button', { name: 'API key', exact: true }).click();
  await expect(page.getByLabel('ANTHROPIC_API_KEY', { exact: true })).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(0);
  expect(fixture.logins.size).toBe(0);
});

for (const provider of ['openai', 'anthropic', 'openrouter']) {
  test(`reopening resumes a waiting ${provider} login without another authorization`, async ({
    page,
  }) => {
    const fixture = await connectionFixture(page);
    if (provider === 'openai')
      await page.getByRole('button', { name: 'Sign in with OpenAI', exact: true }).click();
    else await page.getByLabel('API provider', { exact: true }).selectOption(provider);
    await expect(page.getByRole('button', { name: 'Cancel sign-in', exact: true })).toBeVisible();
    const login = [...fixture.logins.values()][0];
    await page.getByRole('button', { name: 'Close dialog', exact: true }).click();
    await page.getByRole('button', { name: 'Model connections', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Cancel sign-in', exact: true })).toBeVisible();
    await expect(page.getByLabel('API provider', { exact: true })).toHaveValue(provider);
    expect(fixture.authorizations()).toHaveLength(1);
    fixture.complete(login);
    await expect(page.getByLabel('Official sign-in status')).toContainText('Account connected');
    expect(fixture.authorizations()).toHaveLength(1);
  });
}

test('switching provider or authentication method cancels the previous login before opening another', async ({
  page,
}) => {
  const fixture = await connectionFixture(page);
  await page.getByRole('button', { name: 'Sign in with OpenAI', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Cancel sign-in', exact: true })).toBeVisible();
  const first = [...fixture.logins.values()][0];
  await page.getByLabel('API provider', { exact: true }).selectOption('anthropic');
  await expect(page.getByLabel('API provider', { exact: true })).toHaveValue('anthropic');
  await expect(page.getByRole('button', { name: 'Cancel sign-in', exact: true })).toBeEnabled();
  const second = [...fixture.logins.values()][1];
  expect(first.status).toBe('cancelled');
  await page.getByRole('button', { name: 'API key', exact: true }).click();
  await expect(page.getByLabel('ANTHROPIC_API_KEY', { exact: true })).toBeVisible();
  expect(second.status).toBe('cancelled');
  expect(
    fixture.calls
      .filter((call) => /\/(authorize|cancel)$/.test(call.path))
      .map((call) => call.path),
  ).toEqual([
    '/api/connections/providers/openai/authorize',
    `/api/connections/logins/${first.id}/cancel`,
    '/api/connections/providers/anthropic/authorize',
    `/api/connections/logins/${second.id}/cancel`,
    '/api/connections/providers/anthropic/authorize',
  ]);
});

test('failed cancellation keeps the original login available and does not start a second provider', async ({
  page,
}) => {
  const fixture = await connectionFixture(page);
  await page.getByRole('button', { name: 'Sign in with OpenAI', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Cancel sign-in', exact: true })).toBeVisible();
  const login = [...fixture.logins.values()][0];
  fixture.cancellationFailures.set(
    login.id,
    'Could not cancel the active login. Retry cancellation.',
  );
  await page.getByLabel('API provider', { exact: true }).selectOption('anthropic');
  await expect(page.getByRole('alert')).toContainText('Could not cancel the active login');
  await expect(page.getByLabel('API provider', { exact: true })).toHaveValue('openai');
  await expect(page.getByRole('button', { name: 'Cancel sign-in', exact: true })).toBeEnabled();
  expect(fixture.authorizations()).toHaveLength(1);
  fixture.cancellationFailures.delete(login.id);
  await page.getByRole('button', { name: 'Cancel sign-in', exact: true }).click();
  await expect(page.getByLabel('Official sign-in status')).toContainText('Sign-in cancelled');
});

test('a temporary login status failure recovers without restarting authentication', async ({
  page,
}) => {
  const fixture = await connectionFixture(page);
  await page.getByRole('button', { name: 'Sign in with OpenAI', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Cancel sign-in', exact: true })).toBeVisible();
  const login = [...fixture.logins.values()][0];
  fixture.pollFailures.set(login.id, 1);
  await expect.poll(() => fixture.pollFailures.get(login.id)).toBe(0);
  fixture.complete(login);
  await expect(
    page.getByRole('button', { name: 'Use connected model', exact: true }),
  ).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(0);
  expect(fixture.authorizations()).toHaveLength(1);
});

test('changing the native agent cancels a pending provider sign-in before switching', async ({
  page,
}) => {
  const fixture = await connectionFixture(page);
  await page.getByRole('button', { name: 'Sign in with OpenAI', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Cancel sign-in', exact: true })).toBeVisible();
  const login = [...fixture.logins.values()][0];
  await page.getByRole('button', { name: 'Native agent runs', exact: true }).click();
  await page.getByLabel('Coding agent', { exact: true }).selectOption('claude-code');
  await expect(page.getByLabel('Coding agent', { exact: true })).toHaveValue('claude-code');
  await expect(
    page.getByRole('button', { name: 'Sign in with official tool', exact: true }),
  ).toBeEnabled();
  expect(login.status).toBe('cancelled');
  expect(fixture.authorizations()).toHaveLength(1);
});

test('a delayed browser-reopen response cannot replace a completed sign-in with waiting status', async ({
  page,
}) => {
  const fixture = await connectionFixture(page);
  await page.getByRole('button', { name: 'Sign in with OpenAI', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Cancel sign-in', exact: true })).toBeVisible();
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
    await page.getByRole('button', { name: 'Open sign-in page', exact: true }).click();
    await entered;
    fixture.complete(login);
    await expect(page.getByLabel('Official sign-in status')).toContainText('Account connected');
  } finally {
    release();
  }
  await expect(
    page.getByRole('button', { name: 'Use connected model', exact: true }),
  ).toBeEnabled();
  await expect(page.getByRole('button', { name: 'Cancel sign-in', exact: true })).toHaveCount(0);
  expect(fixture.authorizations()).toHaveLength(1);
});

test('OpenRouter authorization refreshes saved API credentials and exposes model setup', async ({
  page,
}) => {
  const fixture = await connectionFixture(page);
  await page.getByLabel('API provider', { exact: true }).selectOption('openrouter');
  await expect(page.getByRole('button', { name: 'Cancel sign-in', exact: true })).toBeVisible();
  expect(fixture.authorizations()[0]).toMatchObject({
    path: '/api/connections/providers/openrouter/authorize',
    body: { method: 'account' },
  });
  fixture.complete([...fixture.logins.values()][0]);
  const key = page.getByLabel('OPENROUTER_API_KEY', { exact: true });
  await expect(key).toHaveAttribute('placeholder', /Configured/);
  await expect(key).toHaveValue('');
  await expect(page.getByLabel('Model ID', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Use connected model', exact: true })).toHaveCount(
    0,
  );
  expect(fixture.calls.filter((call) => call.path === '/api/connections').length).toBeGreaterThan(
    1,
  );
  expect(fixture.authorizations()).toHaveLength(1);
});

test('an authorized key that is waiting to be saved says so instead of asking for the browser', async ({
  page,
}) => {
  const fixture = await connectionFixture(page);
  await page.getByLabel('API provider', { exact: true }).selectOption('openrouter');
  const card = page.getByLabel('Official sign-in status', { exact: true });
  await expect(card.getByText('Waiting for browser sign-in', { exact: true })).toBeVisible();
  await expect(card.getByRole('button', { name: 'Open sign-in page', exact: true })).toBeVisible();
  await expect(card).toContainText('after you finish in your browser');

  // The browser step is over, but a running chat turn delays saving the key.
  const login = [...fixture.logins.values()][0];
  const message =
    'OpenRouter authorized Smok. The new key is saved as soon as the current action finishes; keep Smok open.';
  Object.assign(login, { pending_save: true, url: null, message });
  await expect(card.getByText('Authorized · saving your key', { exact: true })).toBeVisible();
  await expect(card.getByRole('status')).toHaveText(message);
  await expect(card.getByText('Waiting for browser sign-in', { exact: true })).toHaveCount(0);
  await expect(card.getByRole('button', { name: 'Open sign-in page', exact: true })).toHaveCount(0);
  await expect(card).not.toContainText('after you finish in your browser');
  await expect(card).toContainText('Nothing more is needed in your browser.');

  Object.assign(login, { pending_save: false });
  fixture.complete(login);
  await expect(card.getByText('Authorized · saving your key', { exact: true })).toHaveCount(0);
  await expect(page.getByLabel('OPENROUTER_API_KEY', { exact: true })).toHaveAttribute(
    'placeholder',
    /Configured/,
  );
});
