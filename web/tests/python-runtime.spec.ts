import { expect, test } from '@playwright/test';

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
  await page.getByRole('button', { name: 'Setup checks', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Project Python', exact: true })).toContainText(
    systemPython.detail,
  );
  expect(changes).toEqual([]);
  await page.getByRole('button', { name: 'Use isolated project Python', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Project Python', exact: true })).toContainText(
    projectPython.detail,
  );
  await expect(
    page.getByRole('button', { name: 'Use isolated project Python', exact: true }),
  ).toBeDisabled();
  expect(checks.at(-1)).toMatchObject({ runtime: true });
  expect(checks.every((check) => !check.generate && !check.probe)).toBe(true);
  await page.getByRole('button', { name: 'Close dialog', exact: true }).click();
  await page.getByRole('button', { name: 'Setup checks', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Use system Python', exact: true })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Project Python', exact: true })).toContainText(
    'Switching back keeps your .venv',
  );
  await page.getByRole('button', { name: 'Use system Python', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Use system Python', exact: true })).toHaveCount(0);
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
  await page.getByRole('button', { name: 'Setup checks', exact: true }).click();
  await page.getByRole('button', { name: 'Use isolated project Python', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('Stop background processes');
  await expect(page.getByRole('button', { name: 'Use system Python', exact: true })).toHaveCount(0);
  expect(attempts).toBe(1);
  await page.getByRole('button', { name: 'Use isolated project Python', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Use system Python', exact: true })).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(0);
  expect(attempts).toBe(2);
});
