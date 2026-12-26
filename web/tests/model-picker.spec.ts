import { expect, test, type Page } from '@playwright/test';

function choice(selector: string, overrides: Record<string, unknown> = {}) {
  return {
    selector,
    name: selector,
    model: selector.replace(/^[^/]+\//, ''),
    label: selector,
    provider: 'ollama',
    provider_label: 'Ollama',
    engine: 'smok',
    source: 'local',
    available: true,
    selectable: true,
    local: true,
    ...overrides,
  };
}

async function pickerFixture(page: Page) {
  const models = [
    choice('local/gui-test', { provider: 'local', provider_label: 'Saved local endpoint' }),
    choice('ollama/qwen-fixture:3b'),
    choice('ollama/hf.co/team/model:Q4_K_M'),
    choice('ollama/embedding-fixture:latest', {
      selectable: false,
      kind: 'embedding',
      reason: 'Embedding-only model; unavailable for chat.',
    }),
    choice('native:codex:gpt-fixture', {
      model: 'gpt-fixture',
      label: 'GPT fixture',
      provider: 'codex',
      provider_label: 'OpenAI account',
      engine: 'codex',
      source: 'native',
      local: false,
      auth_kind: 'subscription',
      requires_api_billing: false,
    }),
    choice('native:claude-code:sonnet', {
      model: 'sonnet',
      label: 'Sonnet',
      provider: 'claude-code',
      provider_label: 'Anthropic account',
      engine: 'claude-code',
      source: 'native',
      local: false,
      auth_kind: 'subscription',
      requires_api_billing: false,
    }),
    choice('native:codex:api-only-fixture', {
      model: 'api-only-fixture',
      label: 'API billing account',
      provider: 'codex',
      provider_label: 'OpenAI account',
      engine: 'codex',
      source: 'native',
      local: false,
      auth_kind: 'api',
      requires_api_billing: true,
      selectable: false,
    }),
    choice('openrouter/vendor/api-fixture', {
      model: 'vendor/api-fixture',
      label: 'API fixture',
      provider: 'openrouter',
      provider_label: 'OpenRouter',
      source: 'api',
      local: false,
    }),
  ];
  const catalog = {
    models,
    sources: [
      { id: 'ollama', label: 'Ollama', status: 'ready', count: 4 },
      { id: 'native:codex', label: 'OpenAI account', status: 'ready', count: 2 },
      { id: 'native:claude-code', label: 'Anthropic account', status: 'ready', count: 1 },
      {
        id: 'local',
        label: 'LM Studio',
        status: 'unavailable',
        count: 0,
        error: 'LM Studio is not running.',
      },
    ],
    updated_at: '2026-11-29T15:00:00Z',
  };
  const calls: { path: string; method: string; body: any }[] = [];
  const fixture = {
    catalog,
    calls,
    refreshFailure: '',
    actionFailure: '',
    patchFailure: '',
    id: '',
    actionGate: undefined as Promise<void> | undefined,
    patchGate: undefined as Promise<void> | undefined,
  };
  await page.route('**/api/model-catalog**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    calls.push({ path, method: route.request().method(), body: undefined });
    if (path.endsWith('/refresh') && fixture.refreshFailure)
      return route.fulfill({ status: 503, json: { detail: fixture.refreshFailure } });
    return route.fulfill({ json: catalog });
  });
  await page.route('**/api/sessions/*', async (route) => {
    const request = route.request();
    if (request.method() === 'PATCH') {
      calls.push({
        path: new URL(request.url()).pathname,
        method: request.method(),
        body: request.postDataJSON(),
      });
      await fixture.patchGate;
      if (fixture.patchFailure)
        return route.fulfill({ status: 409, json: { detail: fixture.patchFailure } });
    }
    await route.continue();
  });
  await page.route('**/api/sessions/*/actions', async (route) => {
    const request = route.request();
    calls.push({
      path: new URL(request.url()).pathname,
      method: request.method(),
      body: request.postDataJSON(),
    });
    await fixture.actionGate;
    if (fixture.actionFailure)
      return route.fulfill({ status: 409, json: { detail: fixture.actionFailure } });
    // The test server's fake Model receives every selector; no account CLI or real inference runs.
    await route.continue();
  });
  await page.route('**/api/connections/runs**', async (route) => {
    const request = route.request();
    calls.push({
      path: new URL(request.url()).pathname,
      method: request.method(),
      body: request.postDataJSON(),
    });
    return route.fulfill({
      status: 409,
      json: { detail: 'Main chat must not create a separate native run.' },
    });
  });
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toHaveCount(1);
  // The server refuses a model change while any chat in the project is working. A chat
  // from an earlier scenario still is for a moment after its answer appears, while its
  // changes are verified.
  await expect
    .poll(
      async () => {
        const rows = await page.request.get('/api/sessions').then((response) => response.json());
        return rows.filter((row: any) => row.busy).map((row: any) => row.id);
      },
      { message: 'chats still working from an earlier scenario', timeout: 10_000 },
    )
    .toEqual([]);
  const previous = await page.locator('.session-row.selected').getAttribute('data-session-id');
  if ((page.viewportSize()?.width || 1280) < 680)
    await page.getByRole('button', { name: 'Open sessions', exact: true }).click();
  await page.getByRole('button', { name: 'New session', exact: true }).click();
  await expect(page.locator('.session-row.selected')).not.toHaveAttribute(
    'data-session-id',
    previous!,
  );
  fixture.id = (await page.locator('.session-row.selected').getAttribute('data-session-id'))!;
  await expect(page.getByLabel('Active model', { exact: true })).toBeEnabled();
  await expect(page.getByLabel('Active model', { exact: true }).locator('option')).toHaveCount(
    models.length,
  );
  return fixture;
}

test.afterEach(async ({ page }) => {
  const current = await page
    .locator('.session-row.selected')
    .getAttribute('data-session-id')
    .catch(() => null);
  const response = await page.request.get('/api/sessions');
  if (!response.ok()) return;
  const sessions = await response.json();
  for (const row of sessions.sessions || sessions) {
    if (row.owned && row.id !== current)
      await page.request.delete(`/api/sessions/${row.id}`, {
        headers: { origin: 'http://127.0.0.1:38765' },
      });
  }
});

test('the picker lists every local model and account without warning about unused optional servers', async ({
  page,
}) => {
  const fixture = await pickerFixture(page);
  const picker = page.getByLabel('Active model', { exact: true });
  for (const label of ['Local models', 'Connected accounts', 'API models'])
    await expect(picker.locator(`optgroup[label="${label}"]`)).toHaveCount(1);
  for (const model of fixture.catalog.models)
    await expect(picker.locator('option').filter({ hasText: model.label })).toHaveCount(1);
  await expect(picker.locator('option[value="ollama/embedding-fixture:latest"]')).toBeDisabled();
  await expect(picker.locator('option[value="native:codex:api-only-fixture"]')).toBeDisabled();
  await expect(page.getByLabel('Model discovery status', { exact: true })).toHaveCount(0);
  for (const selector of ['ollama/hf.co/team/model:Q4_K_M', 'openrouter/vendor/api-fixture']) {
    await picker.selectOption(selector);
    await expect(picker).toHaveValue(selector);
    expect(fixture.calls.filter((call) => call.method === 'PATCH').at(-1)?.body).toEqual({
      model: selector,
    });
    await expect(page.getByRole('textbox', { name: 'Message Smok', exact: true })).toBeVisible();
  }
  expect(fixture.calls.filter((call) => call.path === '/api/connections/runs')).toHaveLength(0);
  await page.screenshot({ path: test.info().outputPath('models-desktop.png'), fullPage: true });
});

test('picker distinguishes advertised capabilities from actual runtime tool results', async ({
  page,
}) => {
  const fixture = await pickerFixture(page);
  const model = fixture.catalog.models.find((row) => row.selector === 'native:codex:gpt-fixture')!;
  Object.assign(model, { availability: 'listed', vision: true, runtime: { status: 'untested' } });
  fixture.catalog.models.push(
    choice('ollama/text-only', {
      availability: 'installed',
      tools: false,
      selectable: false,
    }),
  );
  fixture.catalog.models.push(
    choice('ollama/not-installed', {
      availability: 'missing',
      available: false,
      selectable: false,
    }),
  );
  await page.getByRole('button', { name: 'Refresh models', exact: true }).click();
  const picker = page.getByLabel('Active model', { exact: true });
  await expect(picker.locator('option[value="ollama/text-only"]')).toBeDisabled();
  await expect(picker.locator('option[value="ollama/text-only"]')).toContainText(
    'tools unsupported',
  );
  await expect(picker.locator('option[value="ollama/not-installed"]')).toContainText(
    'not installed',
  );
  await picker.selectOption(model.selector);
  const readiness = page.getByLabel('Model readiness', { exact: true });
  await expect(readiness).toHaveText('Access unverified');
  await readiness.click();
  await expect(page.getByText('Images enabled for this model.', { exact: true })).toBeVisible();
  await expect(page.locator('.model-readiness')).toContainText('confirmed only when you use it');
  Object.assign(model, { runtime: { status: 'tools_tested', checked_at: '2026-11-29T10:00:00Z' } });
  await page.getByRole('button', { name: 'Refresh models', exact: true }).click();
  await expect(readiness).toHaveText('Tools exercised');
  await expect(page.locator('.model-readiness')).toContainText('does not certify the accuracy');
  Object.assign(model, { runtime: { status: 'unavailable', checked_at: '2026-11-29T11:00:00Z' } });
  await page.getByRole('button', { name: 'Refresh models', exact: true }).click();
  await expect(readiness).toHaveText('Access unavailable');
  await expect(picker.locator(`option[value="${model.selector}"]`)).toBeEnabled();
  await expect(picker).toHaveValue(model.selector);
  // Refreshing readiness is metadata-only; the user chooses when to spend a request.
  expect(fixture.calls.filter((call) => call.path.endsWith('/actions'))).toHaveLength(0);
});

for (const selector of ['native:codex:gpt-fixture', 'native:claude-code:sonnet']) {
  test(`${selector} uses the existing chat, composer, context, and normal action endpoint`, async ({
    page,
  }) => {
    const fixture = await pickerFixture(page);
    await page.getByLabel('Active model', { exact: true }).selectOption(selector);
    await expect(page.getByLabel('Active model', { exact: true })).toHaveValue(selector);
    await expect(page.locator('.session-row.selected')).toHaveAttribute(
      'data-session-id',
      fixture.id,
    );
    for (const name of [
      'Open workbench',
      'Changes and verification',
      'Share session',
      'Toggle context panel',
      'Tools',
    ])
      await expect(page.getByRole('button', { name, exact: true })).toBeEnabled();
    await expect(page.getByLabel('Session permission mode', { exact: true })).toBeEnabled();
    await expect(page.getByRole('textbox', { name: 'Pin file path', exact: true })).toBeEnabled();
    const prompt = 'Explain the fixture project without changing files.';
    await page.getByRole('textbox', { name: 'Message Smok', exact: true }).fill(prompt);
    await page.getByRole('button', { name: 'Send message', exact: true }).click();
    await expect(page.locator('.message.assistant-message').last()).toContainText(
      'The workspace is ready.',
    );
    expect(fixture.calls.filter((call) => call.path.endsWith('/actions'))).toEqual([
      {
        path: `/api/sessions/${fixture.id}/actions`,
        method: 'POST',
        body: { action: 'prompt', data: { prompt, images: [] } },
      },
    ]);
    const view = await page.request
      .get(`/api/sessions/${fixture.id}`)
      .then((response) => response.json());
    expect(view.state.model).toBe(selector);
    expect(JSON.stringify(view.state.messages)).toContain(prompt);
    expect(fixture.calls.filter((call) => call.path === '/api/connections/runs')).toHaveLength(0);
    await expect(
      page.getByRole('textbox', { name: 'Message connected model', exact: true }),
    ).toHaveCount(0);
  });
}

test('switching providers preserves transcript and draft and offers account models in Workbench', async ({
  page,
}) => {
  const fixture = await pickerFixture(page);
  const composer = page.getByRole('textbox', { name: 'Message Smok', exact: true });
  await composer.fill('Remember this shared conversation marker.');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(page.locator('.message.assistant-message').last()).toContainText(
    'The workspace is ready.',
  );
  await composer.fill('Keep this next draft through provider switches.');
  for (const selector of [
    'native:codex:gpt-fixture',
    'native:claude-code:sonnet',
    'ollama/qwen-fixture:3b',
  ]) {
    await page.getByLabel('Active model', { exact: true }).selectOption(selector);
    await expect(page.getByLabel('Active model', { exact: true })).toHaveValue(selector);
    await expect(composer).toHaveValue('Keep this next draft through provider switches.');
    await expect(page.locator('.session-row.selected')).toHaveAttribute(
      'data-session-id',
      fixture.id,
    );
    await expect(page.locator('.message.user-message').first()).toContainText(
      'Remember this shared conversation marker.',
    );
  }
  await page.getByRole('button', { name: 'Open workbench', exact: true }).click();
  await expect(page.getByLabel('Scope constraints, one per line', { exact: true })).toBeEnabled();
  await page.getByRole('tab', { name: 'Handoff', exact: true }).click();
  await page.getByLabel('Packet purpose', { exact: true }).selectOption('consultation');
  await page
    .getByLabel('Synthetic example and focused question', { exact: true })
    .fill('Explain a small synthetic example.');
  await page.getByRole('button', { name: 'Preview exact payload', exact: true }).click();
  const destination = page.getByLabel('Destination model', { exact: true });
  for (const selector of ['native:codex:gpt-fixture', 'native:claude-code:sonnet'])
    await expect(destination.locator(`option[value="${selector}"]`)).toHaveCount(1);
  await expect(destination.locator('option[value="ollama/embedding-fixture:latest"]')).toHaveCount(
    0,
  );
  await page.getByRole('button', { name: 'Close dialog', exact: true }).click();
  await expect(composer).toHaveValue('Keep this next draft through provider switches.');
});

test('refresh discovers local models and exposes a real discovery failure without losing selection', async ({
  page,
}) => {
  const fixture = await pickerFixture(page);
  fixture.catalog.models.push(choice('ollama/newly-installed:latest'));
  await page.getByRole('button', { name: 'Refresh models', exact: true }).click();
  const picker = page.getByLabel('Active model', { exact: true });
  await expect(picker.locator('option[value="ollama/newly-installed:latest"]')).toHaveCount(1);
  await picker.selectOption('native:codex:gpt-fixture');
  fixture.refreshFailure = 'Model discovery temporarily unavailable.';
  await page.getByRole('button', { name: 'Refresh models', exact: true }).click();
  await page.getByLabel('Model discovery status', { exact: true }).click();
  await expect(page.getByText(fixture.refreshFailure, { exact: true })).toBeVisible();
  await expect(picker).toHaveValue('native:codex:gpt-fixture');
  fixture.refreshFailure = '';
  await page.getByRole('button', { name: 'Refresh models', exact: true }).click();
  await expect(page.getByLabel('Model discovery status', { exact: true })).toHaveCount(0);
});

test('a failed account chat request preserves its normal composer draft for retry', async ({
  page,
}) => {
  const fixture = await pickerFixture(page);
  await page.getByLabel('Active model', { exact: true }).selectOption('native:claude-code:sonnet');
  const composer = page.getByRole('textbox', { name: 'Message Smok', exact: true });
  await composer.fill('Keep the request when connection fails.');
  fixture.actionFailure = 'Account temporarily unavailable.';
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText(fixture.actionFailure);
  await expect(composer).toHaveValue('Keep the request when connection fails.');
  fixture.actionFailure = '';
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(page.locator('.message.assistant-message').last()).toContainText(
    'The workspace is ready.',
  );
  await expect(composer).toHaveValue('');
});

test('account chat tools use normal Smok approval and stop controls', async ({ page }) => {
  const fixture = await pickerFixture(page);
  await page.getByLabel('Active model', { exact: true }).selectOption('native:codex:gpt-fixture');
  await page
    .getByRole('textbox', { name: 'Message Smok', exact: true })
    .fill('Please edit hello.py from before to after.');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Accept change', exact: true })).toBeVisible();
  await expect(page.getByLabel('Active model', { exact: true })).toBeDisabled();
  await page.getByRole('button', { name: 'Stop turn', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Accept change', exact: true })).toHaveCount(0);
  await expect(page.getByLabel('Active model', { exact: true })).toBeEnabled();
  const view = await page.request
    .get(`/api/sessions/${fixture.id}`)
    .then((response) => response.json());
  expect(view.pending).toEqual([]);
  expect(view.busy).toBe(false);
  expect(view.state.model).toBe('native:codex:gpt-fixture');
  expect(fixture.calls.filter((call) => call.path === '/api/connections/runs')).toHaveLength(0);
});

test('mobile unified chat preserves a newer draft while a previous request starts', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const fixture = await pickerFixture(page);
  await page.getByLabel('Active model', { exact: true }).selectOption('native:claude-code:sonnet');
  let release!: () => void;
  fixture.actionGate = new Promise<void>((resolve) => (release = resolve));
  const composer = page.getByRole('textbox', { name: 'Message Smok', exact: true });
  await composer.fill('First request.');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  try {
    await expect
      .poll(() => fixture.calls.filter((call) => call.path.endsWith('/actions')).length)
      .toBe(1);
    await expect(page.getByRole('button', { name: 'Send message', exact: true })).toBeDisabled();
    await composer.fill('Keep my next request.');
  } finally {
    release();
  }
  await expect(page.locator('.message.assistant-message').last()).toContainText(
    'The workspace is ready.',
  );
  await expect(composer).toHaveValue('Keep my next request.');
  await expect(composer).toBeInViewport();
  await expect(page.getByLabel('Session permission mode', { exact: true })).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({
    path: test.info().outputPath('unified-account-mobile.png'),
    fullPage: true,
  });
});

test('pending model changes block sends and failed changes retain the current chat and draft', async ({
  page,
}) => {
  const fixture = await pickerFixture(page);
  let release!: () => void;
  fixture.patchGate = new Promise<void>((resolve) => (release = resolve));
  const picker = page.getByLabel('Active model', { exact: true });
  const composer = page.getByRole('textbox', { name: 'Message Smok', exact: true });
  await composer.fill('Keep this unsent draft.');
  await picker.selectOption('native:codex:gpt-fixture');
  try {
    await expect(picker).toBeDisabled();
    await expect(page.getByRole('button', { name: 'Send message', exact: true })).toBeDisabled();
    await composer.press('Enter');
    expect(fixture.calls.filter((call) => call.path.endsWith('/actions'))).toHaveLength(0);
  } finally {
    release();
  }
  await expect(picker).toBeEnabled();
  await expect(picker).toHaveValue('native:codex:gpt-fixture');
  fixture.patchFailure = 'Cannot switch account models right now.';
  await picker.selectOption('native:claude-code:sonnet');
  await expect(page.getByRole('alert')).toContainText(fixture.patchFailure);
  await expect(picker).toHaveValue('native:codex:gpt-fixture');
  await expect(composer).toHaveValue('Keep this unsent draft.');
  await expect(page.locator('.session-row.selected')).toHaveAttribute(
    'data-session-id',
    fixture.id,
  );
});

test('native account defaults and profile tuning survive an ordinary settings save', async ({
  page,
}) => {
  const fixture = await pickerFixture(page);
  const selector = 'native:codex:gpt-fixture';
  const headers = { origin: 'http://127.0.0.1:38765' };
  const original = await page.request.get('/api/settings').then((response) => response.json());
  const seeded = await page.request.put('/api/settings', {
    headers,
    data: {
      profiles: { ...original.profiles, [selector]: { max_output_tokens: 256 } },
      default_model: selector,
    },
  });
  expect(seeded.ok()).toBe(true);
  try {
    await page.getByLabel('Active model', { exact: true }).selectOption(selector);
    await page.getByRole('button', { name: 'Settings', exact: true }).click();
    const card = page
      .locator('.form-card')
      .filter({ has: page.locator(`input[value="${selector}"]`) });
    await expect(card.getByRole('radio', { name: 'Default', exact: true })).toBeChecked();
    await expect(card.getByLabel('Endpoint', { exact: true })).toBeDisabled();
    await expect(card.getByLabel('API protocol', { exact: true })).toBeDisabled();
    await expect(card.getByLabel(/Model selector/)).toHaveAttribute('readonly', '');
    await card.getByLabel('Output limit', { exact: true }).fill('512');
    await page.getByRole('button', { name: 'Save settings', exact: true }).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    const settings = await page.request.get('/api/settings').then((response) => response.json());
    expect(settings.default_model).toBe(selector);
    expect(settings.profiles[selector].max_output_tokens).toBe(512);
    expect(settings.models.find((model: any) => model.name === selector).adapter).toBe(
      'native_cli',
    );
    await expect(page.getByLabel('Active model', { exact: true })).toHaveValue(selector);
    await expect(page.locator('.session-row.selected')).toHaveAttribute(
      'data-session-id',
      fixture.id,
    );
    await page.getByRole('button', { name: 'Settings', exact: true }).click();
    await expect(card.getByLabel('Output limit', { exact: true })).toHaveValue('512');
    await page.getByRole('button', { name: 'Close dialog', exact: true }).click();
  } finally {
    const restored = await page.request.put('/api/settings', {
      headers,
      data: { profiles: original.profiles, default_model: original.default_model },
    });
    expect(restored.ok()).toBe(true);
  }
});
