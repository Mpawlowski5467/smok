import { expect, type Page } from '@playwright/test';

/** Shows one of the three parts of the app on a phone. On a wide screen all are there already. */
export async function showPart(page: Page, part: 'Tasks' | 'Conversation' | 'Review') {
  await expect(page.locator('.app-shell')).toBeVisible();
  const tab = page
    .getByRole('navigation', { name: 'Parts of the app' })
    .getByRole('button', { name: new RegExp('^' + part) });
  if (await tab.isVisible()) await tab.click();
}

/** Starts a new task from the list on the left. */
export async function newTask(page: Page) {
  await showPart(page, 'Tasks');
  await page.getByRole('button', { name: 'New task', exact: true }).click();
}

/** Opens search, which also starts everything the app can do. */
export async function openSearch(page: Page, text = '') {
  await showPart(page, 'Tasks');
  await page.getByRole('button', { name: 'Search or jump to…', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Search or jump to…' });
  await expect(dialog).toBeVisible();
  if (text) await dialog.getByRole('combobox', { name: 'Search' }).fill(text);
  return dialog;
}

/** Finds something by its name in search, and does it. */
export async function runFromSearch(page: Page, name: string) {
  const dialog = await openSearch(page, name);
  await dialog.getByRole('option', { name }).first().click();
  await expect(dialog).toHaveCount(0);
}

/** Picks one entry of the … beside the title of the task. */
export async function fromTaskMenu(page: Page, item: string) {
  await page.getByRole('button', { name: 'More about this task', exact: true }).click();
  await page.getByRole('menuitem', { name: item, exact: true }).click();
  await expect(page.getByRole('menu')).toHaveCount(0);
}

/** The end of the list of models also looks for new ones, and adds one. */
export const lookForModels = (page: Page) =>
  page.getByLabel('Active model', { exact: true }).selectOption('Look for models again');
export const addModel = (page: Page) =>
  page.getByLabel('Active model', { exact: true }).selectOption('Add a model…');
