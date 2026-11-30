import { expect, test, type Page } from '@playwright/test';

async function workspaceProjects(page: Page, host: 'desktop' | 'browser' = 'desktop') {
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toHaveCount(1);
  const response = await page.request.get('/api/bootstrap').then((result) => result.json());
  const current = { path: response.workspace, name: response.workspace.split('/').at(-1) };
  const other = { path: '/Users/fixture/Projects/Ember notes', name: 'Ember notes', exists: true };
  const calls: { path: string; body: any }[] = [];
  await page.route('**/api/projects{,/**}', async (route) => {
    const path = new URL(route.request().url()).pathname;
    const body = route.request().postDataJSON();
    calls.push({ path, body });
    if (path === '/api/projects')
      return route.fulfill({
        json: {
          mode: 'workspace',
          host,
          current,
          recent: [current, other],
          default_parent: '/Users/fixture/Projects',
          can_choose_directory: false,
        },
      });
    if (path === '/api/projects/open' || path === '/api/projects/create')
      return route.fulfill({
        json: {
          project: path.endsWith('/create')
            ? { name: body.name, path: `${body.parent}/${body.name}` }
            : other,
          opened: 'current',
          url: host === 'browser' ? '/__project-workspace-fixture__#token=fixture' : undefined,
        },
      });
    return route.fulfill({ status: 409, json: { detail: `Unexpected project request: ${path}` } });
  });
  await page.route('**/__project-workspace-fixture__*', (route) =>
    route.fulfill({ contentType: 'text/html', body: '<h1>The next project</h1>' }),
  );
  return { current, other, calls };
}

test('Projects is a focused popup over the current chat, preserving the draft and stopping dictation', async ({
  page,
}) => {
  await page.addInitScript(() => {
    (window as any).smokVoiceAborts = 0;
    (window as any).SpeechRecognition = class {
      onend?: () => void;
      start() {}
      abort() {
        (window as any).smokVoiceAborts++;
        this.onend?.();
      }
    };
  });
  await workspaceProjects(page);
  const prior = await page.locator('.session-row.selected').getAttribute('data-session-id');
  await page.getByRole('button', { name: 'New session', exact: true }).click();
  await expect(page.locator('.session-row.selected')).not.toHaveAttribute(
    'data-session-id',
    prior!,
  );
  const id = await page.locator('.session-row.selected').getAttribute('data-session-id');
  const composer = page.getByRole('textbox', { name: 'Message Smok' });
  await composer.fill('Keep my idea here.');
  await page.getByRole('button', { name: 'Voice input', exact: true }).click();
  await page.getByRole('button', { name: 'Start dictation', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Stop dictation' })).toBeVisible();
  await page.getByRole('button', { name: 'Open projects' }).click();
  const dialog = page.getByRole('dialog', { name: 'Projects', exact: true });
  await expect(dialog).toBeVisible();
  await expect(page.locator('.app-shell')).toBeVisible();
  await expect(page.locator('textarea[aria-label="Message Smok"]')).toHaveValue(
    'Keep my idea here.',
  );
  expect(await page.evaluate(() => (window as any).smokVoiceAborts)).toBe(1);
  expect(await dialog.evaluate((node) => node.contains(document.activeElement))).toBe(true);
  const buttons = dialog.getByRole('button');
  await buttons.last().focus();
  await page.keyboard.press('Tab');
  expect(await dialog.evaluate((node) => node.contains(document.activeElement))).toBe(true);
  await buttons.first().focus();
  await page.keyboard.press('Shift+Tab');
  expect(await dialog.evaluate((node) => node.contains(document.activeElement))).toBe(true);
  await page.screenshot({ path: 'test-results/projects-popup-desktop.png', fullPage: true });
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Open projects' })).toBeFocused();
  await expect(composer).toHaveValue('Keep my idea here.');
  await expect(page.getByRole('button', { name: 'Voice input', exact: true })).toBeVisible();
  await expect(page.locator('.session-row.selected')).toHaveAttribute('data-session-id', id!);
  await page.request.delete(`/api/sessions/${id}`, {
    headers: { origin: new URL(page.url()).origin },
  });
});

test('native project selection closes the popup without opening another page and tray reopens it', async ({
  page,
}) => {
  const fixture = await workspaceProjects(page);
  const pagesBefore = page.context().pages().length;
  await page.getByRole('button', { name: 'Open projects' }).click();
  await page.getByRole('button', { name: 'Open Ember notes', exact: true }).click();
  await expect(page.getByRole('dialog', { name: 'Projects', exact: true })).toHaveCount(0);
  await expect(page.locator('.app-shell')).toBeVisible();
  expect(page.context().pages()).toHaveLength(pagesBefore);
  expect(fixture.calls.filter((call) => call.path === '/api/projects/open')).toEqual([
    { path: '/api/projects/open', body: { path: fixture.other.path } },
  ]);
  await page.evaluate(() => window.dispatchEvent(new Event('smok:open-projects')));
  await expect(page.getByRole('dialog', { name: 'Projects', exact: true })).toBeVisible();
  await page.getByRole('button', { name: `Open ${fixture.current.name}`, exact: true }).click();
  await expect(page.getByRole('dialog', { name: 'Projects', exact: true })).toHaveCount(0);
  expect(fixture.calls.filter((call) => call.path === '/api/projects/open')).toHaveLength(1);
});

test('workspace project selection navigates the same browser tab', async ({ page }) => {
  await workspaceProjects(page, 'browser');
  const pagesBefore = page.context().pages().length;
  await page.getByRole('button', { name: 'Open projects' }).click();
  await page.getByRole('button', { name: 'Open Ember notes', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'The next project' })).toBeVisible();
  expect(page.context().pages()).toHaveLength(pagesBefore);
});

test('the project wizard stays inside the mobile popup and creates the chosen brief', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const fixture = await workspaceProjects(page);
  await page.getByRole('button', { name: 'Open sessions', exact: true }).click();
  await page.getByRole('button', { name: 'Open projects', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Projects', exact: true });
  await expect(dialog).toBeVisible();
  const fits = () =>
    dialog.evaluate((node) => {
      const rect = node.getBoundingClientRect();
      const body = node.querySelector('.project-home')!;
      return (
        rect.left >= 0 &&
        rect.right <= innerWidth &&
        rect.top >= 0 &&
        rect.bottom <= innerHeight &&
        body.scrollWidth <= body.clientWidth
      );
    });
  expect(await fits()).toBe(true);
  await page.screenshot({ path: 'test-results/projects-popup-mobile.png', fullPage: true });
  await dialog.getByRole('button', { name: 'Create a project', exact: true }).click();
  await dialog.getByLabel('Project name', { exact: true }).fill('Quiet garden');
  await dialog.getByRole('button', { name: 'Continue', exact: true }).click();
  await expect(dialog.getByRole('heading', { name: 'Tell us about the idea.' })).toBeFocused();
  await dialog
    .getByLabel('What are you building?', { exact: true })
    .fill('A small garden journal.');
  await dialog.getByRole('button', { name: 'Continue', exact: true }).click();
  await dialog.getByLabel('Project type', { exact: true }).selectOption('Web app');
  expect(await fits()).toBe(true);
  await page.screenshot({ path: 'test-results/projects-popup-create-mobile.png', fullPage: true });
  await dialog.getByRole('button', { name: 'Create project', exact: true }).click();
  await expect(dialog).toHaveCount(0);
  expect(fixture.calls.filter((call) => call.path === '/api/projects/create')).toEqual([
    {
      path: '/api/projects/create',
      body: {
        name: 'Quiet garden',
        parent: '/Users/fixture/Projects',
        goal: 'A small garden journal.',
        audience: '',
        kind: 'Web app',
        stack: '',
      },
    },
  ]);
  await expect(page.getByRole('button', { name: 'Open projects', exact: true })).toBeFocused();
});
