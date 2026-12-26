import { expect, test } from '@playwright/test';
import { closeSettings, openSettings } from './support/settings';

const systemPython = {
  selected: false,
  available: false,
  can_create: true,
  detail: 'Host commands use system Python.',
};
const projectPython = {
  selected: true,
  available: true,
  can_create: false,
  detail: 'Host commands use this project’s isolated .venv.',
};

test('project Python is explicit, persists across setup reopen, and resets without deleting files', async ({
  page,
}) => {
  let current = systemPython;
  const changes: boolean[] = [];
  const checks: Record<string, unknown>[] = [];
  await page.route('**/api/project/python', async (route) => {
    if (route.request().method() === 'POST') {
      const { enabled } = route.request().postDataJSON();
      changes.push(enabled);
      current = enabled ? projectPython : systemPython;
    }
    await route.fulfill({ json: current });
  });
  await page.route('**/api/diagnostics', async (route) => {
    checks.push(route.request().postDataJSON());
    await route.fulfill({ json: { checks: [] } });
  });
  await page.goto('/#token=browser-test');
  await openSettings(page, 'Setup');
  const python = page.getByRole('listitem').filter({ hasText: 'Project Python' });
  await expect(python).toContainText('Using the system Python');
  expect(changes).toEqual([]);
  const create = page.getByRole('button', { name: 'Create one: project Python', exact: true });
  await create.click();
  await expect(python).toContainText('This project has its own, in .venv');
  await expect(create).toHaveCount(0);
  await expect.poll(() => checks.length).toBe(2);
  expect(checks.at(-1)).toMatchObject({ runtime: true });
  expect(checks.every((check) => !check.generate && !check.probe)).toBe(true);
  await closeSettings(page);
  await openSettings(page, 'Setup');
  await expect(python).toContainText('Switching back keeps it and its packages');
  await page.getByRole('button', { name: 'Use the system Python', exact: true }).click();
  await expect(
    page.getByRole('button', { name: 'Use the system Python', exact: true }),
  ).toHaveCount(0);
  expect(changes).toEqual([true, false]);
});

test('failed Python setup keeps the current selection and permits an explicit retry', async ({
  page,
}) => {
  let attempts = 0;
  await page.route('**/api/project/python', async (route) => {
    if (route.request().method() === 'POST') {
      attempts += 1;
      if (attempts === 1)
        return route.fulfill({
          status: 409,
          json: { detail: 'Stop background processes before changing project Python.' },
        });
      return route.fulfill({ json: projectPython });
    }
    await route.fulfill({ json: systemPython });
  });
  await page.route('**/api/diagnostics', (route) => route.fulfill({ json: { checks: [] } }));
  await page.goto('/#token=browser-test');
  await openSettings(page, 'Setup');
  const create = page.getByRole('button', { name: 'Create one: project Python', exact: true });
  await create.click();
  await expect(page.getByRole('alert')).toContainText('Stop background processes');
  await expect(
    page.getByRole('button', { name: 'Use the system Python', exact: true }),
  ).toHaveCount(0);
  expect(attempts).toBe(1);
  await create.click();
  await expect(
    page.getByRole('button', { name: 'Use the system Python', exact: true }),
  ).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(0);
  expect(attempts).toBe(2);
});
