import { expect, test, type Page } from '@playwright/test';

async function projectFixture(page: Page, host: 'desktop' | 'browser' = 'desktop') {
  const index = {
    mode: 'projects',
    host,
    current: null,
    recent: [
      {
        path: '/Users/fixture/Projects/Ember notes',
        name: 'Ember notes',
        last_opened: '2026-11-29T10:00:00Z',
        exists: true,
        kind: 'Web app',
      },
      {
        path: '/Users/fixture/Projects/Archived project',
        name: 'Archived project',
        last_opened: '2026-11-27T10:00:00Z',
        exists: false,
        kind: '',
      },
    ],
    default_parent: '/Users/fixture/Projects',
    can_choose_directory: host === 'desktop',
    warning: undefined as string | undefined,
  };
  const state = {
    index,
    calls: [] as { path: string; method: string; body: any }[],
    listFailure: '',
    openFailure: '',
    createFailure: '',
    createdOpenFailure: '',
    operationWarning: '',
    folder: null as string | null,
    gate: undefined as Promise<void> | undefined,
  };
  await page
    .context()
    .route('**/__project-fixture__*', (route) =>
      route.fulfill({ contentType: 'text/html', body: '<h1>Fixture project workspace</h1>' }),
    );
  await page.route('**/api/**', async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const method = request.method();
    const body = request.postData() ? request.postDataJSON() : undefined;
    state.calls.push({ path, method, body });
    if (path === '/api/login') return route.fulfill({ json: { ok: true } });
    if (path === '/api/bootstrap')
      return route.fulfill({ json: { mode: 'projects', workspace: null, projects: index } });
    if (path === '/api/projects') {
      if (state.listFailure)
        return route.fulfill({ status: 503, json: { detail: state.listFailure } });
      return route.fulfill({ json: index });
    }
    if (path === '/api/projects/choose-folder')
      return route.fulfill({ json: { path: state.folder } });
    if (path === '/api/projects/forget') {
      index.recent = index.recent.filter((project) => project.path !== body.path);
      return route.fulfill({ json: index });
    }
    if (path === '/api/projects/open' || path === '/api/projects/create') {
      await state.gate;
      const create = path.endsWith('/create');
      const error = create ? state.createFailure : state.openFailure;
      if (error) return route.fulfill({ status: 409, json: { detail: error } });
      const project = create
        ? {
            path: `${body.parent}/${body.name}`,
            name: body.name,
            exists: true,
            last_opened: '2026-11-29T12:00:00Z',
            kind: body.kind,
          }
        : index.recent.find((row) => row.path === body.path) || {
            path: body.path,
            name: body.path.split('/').at(-1),
            exists: true,
            last_opened: '2026-11-29T12:00:00Z',
            kind: '',
          };
      if (!index.recent.some((row) => row.path === project.path)) index.recent.unshift(project);
      return route.fulfill({
        json: {
          project: { ...project, warning: state.operationWarning || undefined },
          opened: create && state.createdOpenFailure ? 'none' : 'current',
          error: create ? state.createdOpenFailure || undefined : undefined,
          url:
            host === 'browser'
              ? 'http://127.0.0.1:38765/__project-fixture__#token=fixture'
              : undefined,
        },
      });
    }
    // Hub scenarios never fall through to real project, session, or model operations.
    return route.fulfill({ status: 409, json: { detail: `Unexpected hub request: ${path}` } });
  });
  return state;
}

async function arrive(page: Page) {
  await page.goto('/#token=browser-test');
  await expect(page.getByRole('main', { name: 'Smok projects' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Create a project' })).toBeEnabled();
}

async function startBrief(page: Page) {
  await page.getByRole('button', { name: 'Create a project' }).click();
  await page.getByLabel('Project name', { exact: true }).fill('Quiet garden');
  await page.getByRole('button', { name: 'Continue', exact: true }).click();
  await page.getByLabel('What are you building?', { exact: true }).fill('A small garden journal.');
  await page
    .getByLabel('Who is it for?', { exact: true })
    .fill('People growing their first garden');
  await page.getByRole('button', { name: 'Continue', exact: true }).click();
}

test('welcome opens recent projects without creating a chat or sending a prompt', async ({
  page,
}) => {
  const fixture = await projectFixture(page);
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await arrive(page);
  await expect(page.getByRole('heading', { level: 1 })).toContainText('little spark');
  await expect(
    page.getByRole('button', { name: 'Open Archived project', exact: true }),
  ).toBeDisabled();
  await page.keyboard.press('Control+Enter');
  await page.keyboard.press('Meta+Enter');
  await page.screenshot({ path: 'test-results/projects-desktop.png', fullPage: true });
  await page.getByRole('button', { name: 'Open Ember notes', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Ember notes is open.' })).toBeVisible();
  expect(fixture.calls.filter((call) => call.path === '/api/projects/open')).toEqual([
    {
      path: '/api/projects/open',
      method: 'POST',
      body: { path: '/Users/fixture/Projects/Ember notes' },
    },
  ]);
  expect(
    fixture.calls.filter(
      (call) => call.path.includes('/sessions') || call.path.includes('/actions'),
    ),
  ).toEqual([]);
  expect(errors).toEqual([]);
});

test('guided creation validates names, retains the brief on failure, and never starts inference', async ({
  page,
}) => {
  const fixture = await projectFixture(page);
  await arrive(page);
  await page.getByRole('button', { name: 'Create a project' }).click();
  await page.getByLabel('Project name', { exact: true }).fill('../not-a-project');
  await page.getByRole('button', { name: 'Continue', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('without slashes');
  await page.getByLabel('Project name', { exact: true }).fill('Quiet garden');
  await page.getByRole('button', { name: 'Continue', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Tell us about the idea.' })).toBeFocused();
  await page.getByRole('button', { name: 'Continue', exact: true }).click();
  await expect(page.getByLabel('What are you building?', { exact: true })).toBeFocused();
  await page.getByLabel('What are you building?', { exact: true }).fill('A small garden journal.');
  await page
    .getByLabel('Who is it for?', { exact: true })
    .fill('People growing their first garden');
  await page.getByRole('button', { name: 'Continue', exact: true }).click();
  await page.getByLabel('Project type', { exact: true }).selectOption('Web app');
  await page.getByLabel('Preferred stack', { exact: true }).fill('TypeScript');
  await page.getByRole('button', { name: 'Back', exact: true }).click();
  await expect(page.getByLabel('What are you building?', { exact: true })).toHaveValue(
    'A small garden journal.',
  );
  await page.getByRole('button', { name: 'Continue', exact: true }).click();
  await expect(page.getByLabel('Preferred stack', { exact: true })).toHaveValue('TypeScript');
  expect(fixture.calls.filter((call) => call.path === '/api/projects/create')).toHaveLength(0);
  fixture.createFailure = 'The parent folder is not writable.';
  await page.getByRole('button', { name: 'Create project', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText(fixture.createFailure);
  await expect(page.locator('.ph-brief-preview')).toContainText('Quiet garden');
  fixture.createFailure = '';
  await page.getByRole('button', { name: 'Create project', exact: true }).click();
  await expect(
    page.getByRole('status').filter({ hasText: 'Your project brief is saved in PROJECT.md.' }),
  ).toBeVisible();
  expect(fixture.calls.filter((call) => call.path === '/api/projects/create').at(-1)?.body).toEqual(
    {
      name: 'Quiet garden',
      parent: '/Users/fixture/Projects',
      goal: 'A small garden journal.',
      audience: 'People growing their first garden',
      kind: 'Web app',
      stack: 'TypeScript',
    },
  );
  expect(fixture.calls.some((call) => /sessions|actions|model|connections/.test(call.path))).toBe(
    false,
  );
});

test('created project can retry opening without recreating or losing its brief', async ({
  page,
}) => {
  const fixture = await projectFixture(page);
  fixture.createdOpenFailure = 'Project created, but it could not open. Use Open project to retry.';
  await arrive(page);
  await startBrief(page);
  await page.getByRole('button', { name: 'Create project', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('Project created, but it could not open.');
  await page.getByRole('button', { name: 'Retry open', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Quiet garden is open.' })).toBeVisible();
  expect(fixture.calls.filter((call) => call.path === '/api/projects/create')).toHaveLength(1);
  expect(fixture.calls.filter((call) => call.path === '/api/projects/open').at(-1)?.body).toEqual({
    path: '/Users/fixture/Projects/Quiet garden',
  });
});

test('registry and saved-project warnings stay visible without preventing project access', async ({
  page,
}) => {
  const fixture = await projectFixture(page);
  fixture.index.warning =
    'The recent project registry could not be read. Your files are unchanged.';
  await arrive(page);
  await expect(page.getByRole('alert')).toContainText(fixture.index.warning);
  fixture.index.warning = undefined;
  fixture.operationWarning = 'Project opened, but its recent entry could not be saved.';
  await page.getByRole('button', { name: 'Open Ember notes', exact: true }).click();
  // The saved-project warning is shown before the project list refresh clears the
  // registry warning, so both alerts can be on screen for a moment.
  await expect(page.getByRole('alert').filter({ hasText: fixture.operationWarning })).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(1);
  await expect(page.getByRole('status').filter({ hasText: 'Ember notes is open.' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Create a project', exact: true })).toBeEnabled();
});

test('project loading retries and native folder cancellation preserves the entered path', async ({
  page,
}) => {
  const fixture = await projectFixture(page);
  fixture.listFailure = 'Recent projects are temporarily unavailable.';
  await page.goto('/#token=browser-test');
  await expect(page.getByRole('alert')).toContainText(fixture.listFailure);
  fixture.listFailure = '';
  await page.getByRole('button', { name: 'Retry', exact: true }).click();
  await page.getByRole('button', { name: 'Open folder', exact: true }).click();
  await page.getByLabel('Project folder', { exact: true }).fill('/Users/fixture/Work');
  await page.getByRole('button', { name: 'Browse…', exact: true }).click();
  await expect(page.getByLabel('Project folder', { exact: true })).toHaveValue(
    '/Users/fixture/Work',
  );
  fixture.folder = '/Users/fixture/Chosen';
  await page.getByRole('button', { name: 'Browse…', exact: true }).click();
  await expect(page.getByLabel('Project folder', { exact: true })).toHaveValue(fixture.folder);
  fixture.openFailure = 'That folder is no longer available.';
  await page.getByRole('button', { name: 'Open project', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText(fixture.openFailure);
  await expect(page.getByLabel('Project folder', { exact: true })).toHaveValue(fixture.folder);
  await page.getByRole('button', { name: 'All projects', exact: true }).click();
  await page
    .getByRole('button', { name: 'Remove Archived project from recents', exact: true })
    .click();
  await expect(
    page.getByRole('button', { name: 'Open Archived project', exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole('status').filter({ hasText: 'Its files are unchanged.' }),
  ).toBeVisible();
});

test('browser opening switches the current tab without creating another page', async ({ page }) => {
  await projectFixture(page, 'browser');
  await arrive(page);
  const pagesBefore = page.context().pages().length;
  const popups: Page[] = [];
  page.on('popup', (popup) => popups.push(popup));
  await page.getByRole('button', { name: 'Open Ember notes', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Fixture project workspace' })).toBeVisible();
  await expect(page).toHaveURL(/__project-fixture__/);
  expect(page.context().pages()).toHaveLength(pagesBefore);
  expect(popups).toEqual([]);
});

test('same-tab opening works without popup access and blocks duplicate submits', async ({
  page,
}) => {
  const fixture = await projectFixture(page, 'browser');
  await page.addInitScript(() => {
    window.open = () => {
      throw new Error('Projects must not create browser popups.');
    };
  });
  await arrive(page);
  let release!: () => void;
  fixture.gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.getByRole('button', { name: 'Open Ember notes', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Open Ember notes', exact: true })).toBeDisabled();
  await expect(page.getByRole('status').filter({ hasText: 'Opening your project' })).toBeVisible();
  expect(fixture.calls.filter((call) => call.path === '/api/projects/open')).toHaveLength(1);
  release();
  await expect(page.getByRole('heading', { name: 'Fixture project workspace' })).toBeVisible();
  expect(fixture.calls.filter((call) => call.path === '/api/projects/open')).toHaveLength(1);
});

test('mobile hub and guided fields fit the viewport and support keyboard navigation', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const fixture = await projectFixture(page, 'browser');
  fixture.index.recent[0].path =
    '/Users/fixture/Projects/a-very-long-parent-folder/another-long-folder/Ember notes';
  await arrive(page);
  const fits = () =>
    page.evaluate(
      () =>
        document.documentElement.scrollWidth <= window.innerWidth &&
        document.querySelector('.project-home')!.scrollWidth <= window.innerWidth,
    );
  expect(await fits()).toBe(true);
  await page.screenshot({ path: 'test-results/projects-mobile.png', fullPage: true });
  await page.getByRole('button', { name: 'Create a project' }).focus();
  await page.keyboard.press('Enter');
  await page.getByLabel('Project name', { exact: true }).fill('Mobile idea');
  await page.getByLabel('Parent folder', { exact: true }).fill('/Users/fixture/Projects');
  await page.getByRole('button', { name: 'Continue', exact: true }).focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { name: 'Tell us about the idea.' })).toBeFocused();
  await page.getByLabel('What are you building?', { exact: true }).fill('A small and useful tool.');
  await page.getByRole('button', { name: 'Continue', exact: true }).click();
  await expect(page.getByLabel('Project type', { exact: true })).toBeVisible();
  expect(await fits()).toBe(true);
  await page.screenshot({ path: 'test-results/project-create-mobile.png', fullPage: true });
  await page.getByRole('button', { name: 'Back', exact: true }).click();
  await expect(page.getByLabel('What are you building?', { exact: true })).toHaveValue(
    'A small and useful tool.',
  );
});
