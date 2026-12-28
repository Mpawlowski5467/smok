import { expect, type Page } from '@playwright/test';

/** Opens the Review panel if it is closed, shows one of its tabs and returns the panel. */
export async function openReview(page: Page, tab: 'Changes' | 'Checks' | 'Context' | 'Git') {
  const panel = page.getByRole('complementary', { name: 'Review', exact: true });
  if (!(await panel.isVisible()))
    await page.getByRole('button', { name: 'Review', exact: true }).click();
  // The Checks tab also names its result, such as "Checks Out of date".
  const choice = panel.getByRole('tab', { name: new RegExp('^' + tab) });
  await choice.click();
  await expect(choice).toHaveAttribute('aria-selected', 'true');
  return panel;
}
export async function closeReview(page: Page) {
  await page.getByRole('button', { name: 'Close review', exact: true }).click();
  await expect(page.getByRole('complementary', { name: 'Review', exact: true })).toHaveCount(0);
}
