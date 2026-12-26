import { expect, type Page } from '@playwright/test';

type Section = 'Models' | 'Accounts and keys' | 'Permissions' | 'Tools' | 'Setup';

export const settingsPage = (page: Page) => page.locator('.settings-page');

/** Opens Settings if it is closed, and shows one of its sections. */
export async function openSettings(page: Page, section: Section = 'Models') {
  if (!(await settingsPage(page).isVisible())) {
    const phone = page.getByRole('button', { name: 'Open sessions', exact: true });
    if (await phone.isVisible()) await phone.click();
    await page.getByRole('button', { name: 'Settings', exact: true }).click();
  }
  await page
    .getByRole('navigation', { name: 'Settings' })
    .getByRole('button', { name: section, exact: true })
    .click();
  await expect(page.getByRole('heading', { level: 1, name: section, exact: true })).toBeVisible();
  return settingsPage(page);
}

/** Waits until every change made so far is on the server. */
export const settingsSaved = (page: Page) =>
  expect(settingsPage(page).getByRole('status', { name: 'Saving', exact: true })).toHaveText(
    /^(Saved)?$/,
  );

export async function closeSettings(page: Page) {
  await page.getByRole('button', { name: 'Back to chat', exact: true }).click();
  await expect(settingsPage(page)).toHaveCount(0);
}

/** Opens Settings at one model, with its advanced settings in view. */
export async function openModelSettings(page: Page, selector: string) {
  const settings = await openSettings(page);
  const row = settings.locator(`[data-model="${selector}"]`);
  const all = settings.getByRole('button', { name: /^Show all \d+ models$/ });
  if (!(await row.isVisible()) && (await all.isVisible())) await all.click();
  await row.locator('.model-name').click();
  const detail = settings.locator('.model-detail');
  await detail.locator('summary').first().click();
  await expect(detail.locator('code').first()).toHaveText(selector);
  return detail;
}
