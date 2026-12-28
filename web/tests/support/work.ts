import { expect, type Page } from '@playwright/test';
import { showPart } from './frame';

type StartItem =
  | 'Add an image'
  | 'Mention a file'
  | 'Dictate'
  | 'Compare two models'
  | 'Get a second opinion'
  | 'Run an experiment'
  | 'Hand off';

/** The page over the conversation: a comparison, an experiment, the plans and so on. */
export const workPage = (page: Page) => page.locator('.work-page');

/** Picks one entry of the + beside the message, and returns the page it opens, if any. */
export async function startFrom(page: Page, item: StartItem) {
  await page.getByRole('button', { name: 'More ways to start', exact: true }).click();
  await page.getByRole('menuitem', { name: item, exact: true }).click();
  await expect(page.getByRole('menu')).toHaveCount(0);
  if (!['Add an image', 'Mention a file', 'Dictate'].includes(item))
    await expect(page.getByRole('heading', { level: 1, name: item, exact: true })).toBeVisible();
  return workPage(page);
}

export async function openTasks(page: Page) {
  await showPart(page, 'Tasks');
  await page.getByRole('button', { name: 'Plans and notes', exact: true }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Plans and notes' })).toBeVisible();
  // The page is there at once; what it shows is read from the project.
  await expect(
    page.getByRole('heading', { level: 2, name: 'Planned tasks', exact: true }),
  ).toBeVisible();
  return workPage(page);
}

export async function backToChat(page: Page) {
  await page.getByRole('button', { name: 'Back to the task', exact: true }).click();
  await expect(workPage(page)).toHaveCount(0);
}
