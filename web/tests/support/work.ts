import { expect, type Page } from '@playwright/test';

type StartItem =
  | 'Add an image'
  | 'Mention a file'
  | 'Compare two models'
  | 'Get a second opinion'
  | 'Run an experiment'
  | 'Hand off';

/** The page over the chat: a comparison, an experiment, the tasks and so on. */
export const workPage = (page: Page) => page.locator('.work-page');

/** Picks one entry of the + beside the message, and returns the page it opens, if any. */
export async function startFrom(page: Page, item: StartItem) {
  await page.getByRole('button', { name: 'More ways to start', exact: true }).click();
  await page.getByRole('menuitem', { name: item, exact: true }).click();
  await expect(page.getByRole('menu')).toHaveCount(0);
  if (item !== 'Add an image' && item !== 'Mention a file')
    await expect(page.getByRole('heading', { level: 1, name: item, exact: true })).toBeVisible();
  return workPage(page);
}

export async function openTasks(page: Page) {
  const phone = page.getByRole('button', { name: 'Open sessions', exact: true });
  if (await phone.isVisible()) await phone.click();
  await page.getByRole('button', { name: 'Tasks and notes', exact: true }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Tasks and notes' })).toBeVisible();
  // The page is there at once; what it shows is read from the project.
  await expect(page.getByRole('heading', { level: 2, name: 'Tasks', exact: true })).toBeVisible();
  return workPage(page);
}

export async function backToChat(page: Page) {
  await page.getByRole('button', { name: 'Back to chat', exact: true }).click();
  await expect(workPage(page)).toHaveCount(0);
}
