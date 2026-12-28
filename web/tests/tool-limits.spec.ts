import { expect, test } from '@playwright/test';
import { liveSession, releaseIdleSessions } from './support/live-session';

test.afterEach(async ({ page }) => releaseIdleSessions(page));

const model = 'ollama/gemma4:26b';
const state = (tool_set: string) => ({ model, context_settings: { tool_set } });

test('a model with fewer tools says so, and one click turns them all on', async ({
  page,
}, testInfo) => {
  const session = await liveSession(page);
  const notice = page.getByRole('note', { name: 'Tools turned off' });
  await expect(notice).toHaveCount(0);
  session.emit('metadata', { id: session.id, state: state('minimal') });
  await expect(notice).toContainText('Search, extension, MCP and team tools are off');
  await page.screenshot({ path: testInfo.outputPath('tool-limits.png') });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(notice).toBeInViewport();
  await expect(page.getByRole('textbox', { name: 'Message Smok' })).toBeInViewport();
  await page.screenshot({ path: testInfo.outputPath('tool-limits-mobile.png') });

  // Keep the shared fixture's settings untouched; the saved change is what matters here.
  const saved: any[] = [];
  let fail = true;
  await page.route('**/api/settings', async (route) => {
    const settings = await (await route.fetch({ method: 'GET', postData: undefined })).json();
    // Another window changed them since this one looked.
    settings.revision = 'newer';
    settings.profiles = { [model]: { vision: true }, 'local/other': { tool_set: 'coding' } };
    if (route.request().method() !== 'PUT') return route.fulfill({ json: settings });
    const body = route.request().postDataJSON();
    if (body.revision !== 'newer')
      return route.fulfill({
        status: 409,
        json: { detail: 'Settings changed in another client. Reload before saving.' },
      });
    saved.push(body);
    if (fail) return route.fulfill({ status: 409, json: { detail: 'Fixture busy.' } });
    await route.fulfill({ json: settings });
  });
  await page.route(`**/api/sessions/${session.id}`, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback();
    const view = await (await route.fetch()).json();
    await route.fulfill({
      json: { ...view, state: { ...view.state, ...state(fail ? 'minimal' : 'full') } },
    });
  });
  const restore = notice.getByRole('button', { name: 'Use all tools' });
  await restore.click();
  await expect(page.locator('.toast-error')).toContainText('Fixture busy.');
  await expect(notice).toBeVisible();
  fail = false;
  await restore.click();
  await expect(notice).toHaveCount(0);
  expect(Object.keys(saved[1]).sort()).toEqual(['profiles', 'revision']);
  expect(saved[1].profiles).toEqual({
    [model]: { vision: true, tool_set: 'full' },
    'local/other': { tool_set: 'coding' },
  });
});
