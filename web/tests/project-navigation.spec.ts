import { expect, test, type Page } from '@playwright/test';

async function browserProject(page: Page) {
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toBeVisible();
  const previous = await page.locator('.session-row.selected').getAttribute('data-session-id');
  await page.getByRole('button', { name: 'New session', exact: true }).click();
  await expect(page.locator('.session-row.selected')).not.toHaveAttribute(
    'data-session-id',
    previous!,
  );
  const id = (await page.locator('.session-row.selected').getAttribute('data-session-id'))!;
  const bootstrap = await page.request.get('/api/bootstrap').then((result) => result.json());
  const destination = { path: '/tmp/another-project', name: 'Another project', exists: true };
  await page.route('**/api/projects', (route) =>
    route.fulfill({
      json: {
        mode: 'workspace',
        host: 'browser',
        current: { path: bootstrap.workspace, name: 'Current project' },
        recent: [destination],
        default_parent: '/tmp',
        can_choose_directory: false,
      },
    }),
  );
  await page.route('**/api/projects/open', (route) =>
    route.fulfill({
      json: {
        project: destination,
        opened: 'current',
        url: new URL('/__browser-project__', page.url()).href,
      },
    }),
  );
  await page.route('**/__browser-project__', (route) =>
    route.fulfill({ contentType: 'text/html', body: '<h1>Another project</h1>' }),
  );
  return id;
}

test('browser project switching uses one tab and restores the selected chat and draft on return', async ({
  page,
}) => {
  const id = await browserProject(page);
  await page
    .getByRole('textbox', { name: 'Message Smok' })
    .fill('Continue this idea when I return.');
  // Select an older chat so restoring cannot pass by choosing bootstrap's first row.
  await page.getByRole('button', { name: 'New session', exact: true }).click();
  await expect(page.locator('.session-row.selected')).not.toHaveAttribute('data-session-id', id);
  const newer = (await page.locator('.session-row.selected').getAttribute('data-session-id'))!;
  await page.locator(`.session-row[data-session-id="${id}"]`).click();
  await expect(page.getByRole('textbox', { name: 'Message Smok' })).toHaveValue(
    'Continue this idea when I return.',
  );
  await page.getByRole('button', { name: 'Open projects', exact: true }).click();
  await expect(page.getByRole('dialog', { name: 'Projects', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Open Another project', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Another project' })).toBeVisible();
  expect(page.context().pages()).toHaveLength(1);
  await page.goBack();
  await expect(page.locator('.session-row.selected')).toHaveAttribute('data-session-id', id);
  await expect(page.getByRole('textbox', { name: 'Message Smok' })).toHaveValue(
    'Continue this idea when I return.',
  );
  await expect(page.getByRole('dialog', { name: 'Projects', exact: true })).not.toBeVisible();
  await page.getByRole('textbox', { name: 'Message Smok' }).fill('');
  await page.request.delete(`/api/sessions/${id}`, {
    headers: { origin: new URL(page.url()).origin },
  });
  await page.request.delete(`/api/sessions/${newer}`, {
    headers: { origin: new URL(page.url()).origin },
  });
});

test('a browser draft storage failure keeps the project and draft visible for recovery', async ({
  page,
}) => {
  const id = await browserProject(page);
  await page.getByRole('textbox', { name: 'Message Smok' }).fill('Keep this unsent draft.');
  await page.evaluate(() => {
    const original = Storage.prototype.setItem;
    Storage.prototype.setItem = function (key, value) {
      if (key === 'smok.workspace-navigation.v1')
        throw new DOMException('Storage full', 'QuotaExceededError');
      return original.call(this, key, value);
    };
  });
  const before = page.url();
  await page.getByRole('button', { name: 'Open projects', exact: true }).click();
  await page.getByRole('button', { name: 'Open Another project', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('Your draft could not be saved');
  expect(page.url()).toBe(before);
  expect(page.context().pages()).toHaveLength(1);
  await page.getByRole('button', { name: 'Close projects', exact: true }).click();
  await expect(page.getByRole('textbox', { name: 'Message Smok' })).toHaveValue(
    'Keep this unsent draft.',
  );
  await page.getByRole('textbox', { name: 'Message Smok' }).fill('');
  await page.request.delete(`/api/sessions/${id}`, {
    headers: { origin: new URL(page.url()).origin },
  });
});
