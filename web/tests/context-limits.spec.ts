import { expect, test, type Page } from '@playwright/test';
import { openReview } from './support/review';

const origin = { origin: process.env.SMOK_CONTEXT_TEST_ORIGIN || 'http://127.0.0.1:38765' };
const selector = 'local/gui-test';

function limits(overrides: Record<string, unknown> = {}) {
  return {
    model_max_tokens: null,
    model_max_source: null,
    runtime_context_tokens: null,
    runtime_source: null,
    runtime_configured_tokens: null,
    runtime_configured_source: null,
    max_output_tokens: null,
    output_source: null,
    effective_context_percent: null,
    working_tokens: 32768,
    output_reserve_tokens: 4096,
    mode: 'auto',
    source: 'Fallback budget',
    notes: ['The model has not reported a context capacity.'],
    requested_context_tokens: null,
    ...overrides,
  };
}

async function start(page: Page) {
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toHaveCount(1);
  await page.getByRole('button', { name: 'New session', exact: true }).click();
  await expect(page.getByLabel('Active model', { exact: true })).toBeEnabled();
}

async function settingsCard(page: Page) {
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  const field = page.getByRole('textbox', { name: 'Model selector 1', exact: true });
  await expect(field).toHaveValue(selector);
  return page.locator('.form-card').filter({ has: field });
}

test.afterEach(async ({ page }) => {
  const selected = await page
    .locator('.session-row.selected')
    .getAttribute('data-session-id')
    .catch(() => null);
  const response = await page.request.get('/api/sessions');
  if (!response.ok()) return;
  for (const session of await response.json())
    if (session.owned && session.id !== selected)
      await page.request.delete(`/api/sessions/${session.id}`, { headers: origin });
});

test('context display separates exact model capacity, runtime allocation and working budget after switching', async ({
  page,
}) => {
  const knownLocal = limits({
    model_max_tokens: 262144,
    model_max_source: 'Ollama model metadata',
    runtime_context_tokens: 32768,
    runtime_source: 'Ollama loaded model',
    runtime_configured_tokens: 65536,
    runtime_configured_source: 'Ollama model configuration',
    working_tokens: 131072,
    requested_context_tokens: 131072,
    source: 'Automatic local request',
    notes: ['The next request sets its context without changing global settings.'],
  });
  const account = limits({
    model_max_tokens: 1048576,
    model_max_source: 'Official CLI model metadata',
    max_output_tokens: 32768,
    output_source: 'Official CLI model metadata',
    effective_context_percent: 95,
    runtime_configured_tokens: 272000,
    runtime_configured_source: 'Installed Codex model catalog: context_window',
    working_tokens: 996147,
    requested_context_tokens: 1048576,
    output_reserve_tokens: 8192,
    source: 'Official CLI allocation',
    notes: [],
  });
  const choices = [
    { selector, source: 'local', engine: 'smok', context_limits: knownLocal },
    {
      selector: 'native:codex:gpt-context-fixture',
      source: 'native',
      engine: 'codex',
      context_limits: account,
    },
    {
      selector: 'local/unknown-context-fixture',
      source: 'local',
      engine: 'smok',
      context_limits: limits(),
    },
  ].map((row) => ({
    ...row,
    name: row.selector,
    model: row.selector,
    label: row.selector,
    provider: row.engine,
    available: true,
    selectable: true,
    availability: 'listed',
  }));
  await page.route('**/api/model-catalog**', (route) =>
    route.fulfill({ json: { models: choices, sources: [] } }),
  );
  const enrich = (data: any) => {
    if (data.context && data.state) {
      const chosen = choices.find((row) => row.selector === data.state.model)?.context_limits;
      if (chosen)
        data.context = {
          ...data.context,
          input_tokens: 12345,
          working_context_limit: chosen.working_tokens,
          output_allowance: chosen.output_reserve_tokens,
          fraction_with_output: (12345 + chosen.output_reserve_tokens) / chosen.working_tokens,
          context_limits: chosen,
        };
    }
    return data;
  };
  await page.routeWebSocket('**/api/sessions/*/events', (socket) => {
    const server = socket.connectToServer();
    server.onMessage((message) => {
      const event = JSON.parse(String(message));
      if (event.type === 'snapshot' || event.type === 'metadata') enrich(event.data);
      socket.send(JSON.stringify(event));
    });
  });
  await page.route('**/api/sessions**', async (route) => {
    const response = await route.fetch();
    const data = enrich(await response.json());
    await route.fulfill({ response, json: data });
  });
  await start(page);
  const panel = await openReview(page, 'Context');
  await expect(panel.getByRole('heading', { name: 'Working context', exact: true })).toBeVisible();
  await panel.getByText('Context limits and sources', { exact: true }).click();
  await expect(panel.locator('.context-number')).toContainText('12,345');
  await expect(panel.locator('.context-number')).toContainText('131,072');
  const row = (label: string) =>
    panel
      .locator('dl > div')
      .filter({ has: page.locator('dt').filter({ hasText: new RegExp(`^${label}$`) }) });
  await expect(row('Model capacity')).toContainText('262,144 tokens');
  await expect(row('Last reported allocation')).toContainText('32,768 tokens');
  await expect(row('Runtime configured')).toContainText('65,536 tokens');
  await expect(row('Requested for next call')).toContainText('131,072 tokens');
  await page.screenshot({
    path: test.info().outputPath('context-limits-known.png'),
    fullPage: true,
  });
  await page
    .getByLabel('Active model', { exact: true })
    .selectOption('native:codex:gpt-context-fixture');
  await expect(row('Model capacity')).toContainText('1,048,576 tokens');
  await expect(row('Last reported allocation')).toContainText('Unknown');
  await expect(row('Smok working budget')).toContainText('996,147 tokens');
  await expect(row('CLI default context')).toContainText('272,000 tokens');
  await expect(row('Requested for next call')).toContainText('1,048,576 tokens');
  await expect(row('Model output maximum')).toContainText('32,768 tokens');
  await expect(panel).toContainText('95%');
  await page
    .getByLabel('Active model', { exact: true })
    .selectOption('local/unknown-context-fixture');
  await expect(row('Model capacity')).toContainText('Unknown');
  await expect(row('Smok working budget')).toContainText('32,768 tokens');
  await expect(panel).toContainText('Fallback budget');
  await expect(panel).toContainText('The model has not reported a context capacity.');
  await expect(row('Requested for next call')).toHaveCount(0);
  await page.screenshot({
    path: test.info().outputPath('context-limits-desktop.png'),
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(panel).toBeInViewport();
  const bounds = await panel.boundingBox();
  expect(bounds!.x).toBeGreaterThanOrEqual(0);
  expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(390);
  await page.screenshot({
    path: test.info().outputPath('context-limits-mobile.png'),
    fullPage: true,
  });
});

test('manual legacy limits survive other edits and can switch explicitly to automatic and back', async ({
  page,
}) => {
  await start(page);
  const original = await page.request.get('/api/settings').then((response) => response.json());
  const seed = await page.request.put('/api/settings', {
    headers: origin,
    data: {
      profiles: {
        ...original.profiles,
        [selector]: { context_window: 65536, max_output_tokens: 256, compact_at: 0.75 },
      },
    },
  });
  expect(seed.ok()).toBe(true);
  await page.route('**/api/settings', async (route) => {
    if (route.request().method() !== 'GET') return route.continue();
    const response = await route.fetch();
    const data = await response.json();
    // A manual ceiling can exceed the current runtime allocation. Display the
    // original manual value while keeping the effective budget clearly separate.
    if (data.profiles[selector]?.context_window === 65536) {
      for (const collection of ['models', 'all_models'])
        for (const model of data[collection] || [])
          if (model.name === selector) {
            model.context_window = 32768;
            model.context_limits = limits({
              mode: 'manual',
              manual_context_tokens: 65536,
              working_tokens: 32768,
              source: 'Runtime allocation',
              notes: ['The manual ceiling is limited by the reported runtime allocation.'],
            });
          }
    }
    await route.fulfill({ response, json: data });
  });
  try {
    let card = await settingsCard(page);
    await expect(card.getByLabel('Context mode', { exact: true })).toHaveValue('manual');
    await expect(card.getByLabel('Manual context limit', { exact: true })).toHaveValue('65536');
    await card.getByText('Context limits and sources', { exact: true }).click();
    await expect(
      card
        .locator('dl > div')
        .filter({ has: page.locator('dt').filter({ hasText: /^Manual ceiling$/ }) }),
    ).toContainText('65,536 tokens');
    await expect(
      card
        .locator('dl > div')
        .filter({ has: page.locator('dt').filter({ hasText: /^Smok working budget$/ }) }),
    ).toContainText('32,768 tokens');
    await expect(card).toContainText(
      'The manual ceiling is limited by the reported runtime allocation.',
    );
    await card.getByLabel('Output limit', { exact: true }).fill('512');
    await page.getByRole('button', { name: 'Save settings', exact: true }).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    let saved = await page.request.get('/api/settings').then((response) => response.json());
    expect(saved.profiles[selector]).toEqual({
      context_window: 65536,
      max_output_tokens: 512,
      compact_at: 0.75,
    });
    card = await settingsCard(page);
    await card.getByLabel('Context mode', { exact: true }).selectOption('auto');
    await expect(card.getByLabel('Manual context limit', { exact: true })).toHaveCount(0);
    await page.getByRole('button', { name: 'Save settings', exact: true }).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    saved = await page.request.get('/api/settings').then((response) => response.json());
    expect(saved.profiles[selector]).toEqual({
      context_mode: 'auto',
      max_output_tokens: 512,
      compact_at: 0.75,
    });
    card = await settingsCard(page);
    await expect(card.getByLabel('Context mode', { exact: true })).toHaveValue('auto');
    await card.getByLabel('Context mode', { exact: true }).selectOption('manual');
    await card.getByLabel('Manual context limit', { exact: true }).fill('49152');
    await page.getByRole('button', { name: 'Save settings', exact: true }).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    saved = await page.request.get('/api/settings').then((response) => response.json());
    expect(saved.profiles[selector]).toEqual({
      context_mode: 'manual',
      context_window: 49152,
      max_output_tokens: 512,
      compact_at: 0.75,
    });
  } finally {
    const restored = await page.request.put('/api/settings', {
      headers: origin,
      data: { profiles: original.profiles },
    });
    expect(restored.ok()).toBe(true);
  }
});

test('saving another model preference leaves automatic context and its discovered values unsaved', async ({
  page,
}) => {
  await start(page);
  const original = await page.request.get('/api/settings').then((response) => response.json());
  const seed = await page.request.put('/api/settings', {
    headers: origin,
    data: { profiles: { ...original.profiles, [selector]: { max_output_tokens: 256 } } },
  });
  expect(seed.ok()).toBe(true);
  try {
    const card = await settingsCard(page);
    await expect(card.getByLabel('Context mode', { exact: true })).toHaveValue('auto');
    await card.getByLabel('Output limit', { exact: true }).fill('512');
    await page.getByRole('button', { name: 'Save settings', exact: true }).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    const saved = await page.request.get('/api/settings').then((response) => response.json());
    expect(saved.profiles[selector]).toEqual({ max_output_tokens: 512 });
    await settingsCard(page);
    await expect(card.getByLabel('Context mode', { exact: true })).toHaveValue('auto');
    await page.getByRole('button', { name: 'Close dialog', exact: true }).click();
  } finally {
    const restored = await page.request.put('/api/settings', {
      headers: origin,
      data: { profiles: original.profiles },
    });
    expect(restored.ok()).toBe(true);
  }
});
