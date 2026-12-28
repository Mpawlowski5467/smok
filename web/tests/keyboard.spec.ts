import { expect, test, type Page } from '@playwright/test';
import { liveSession, releaseIdleSessions } from './support/live-session';

test.afterEach(async ({ page }) => releaseIdleSessions(page));

const modifier = process.platform === 'darwin' ? 'Meta' : 'Control';

/** Count stop requests for one session without touching the real turn. */
async function captureStops(page: Page, id: string) {
  const stops: string[] = [];
  await page.route(`**/api/sessions/${id}/stop`, async (route) => {
    stops.push(route.request().method());
    await route.fulfill({ json: { ok: true } });
  });
  return stops;
}

test('Esc stops the running turn from the composer or the transcript, and nowhere else', async ({
  page,
}) => {
  const session = await liveSession(page);
  const stops = await captureStops(page, session.id);
  const composer = page.getByRole('textbox', { name: 'Message Smok' });

  // Nothing is running: Esc in the composer is inert.
  await composer.focus();
  await page.keyboard.press('Escape');
  session.start('Count the files.');
  await expect(page.getByRole('button', { name: 'Stop', exact: true })).toBeVisible();
  expect(stops).toEqual([]);

  // Focus elsewhere in the page: a button in the list on the left does not stop anything.
  await page.getByRole('button', { name: 'New task', exact: true }).focus();
  await page.keyboard.press('Escape');
  // A page over the chat closes on Esc and the turn keeps running.
  await page.getByRole('button', { name: 'Plans and notes', exact: true }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Plans and notes' })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('heading', { level: 1, name: 'Plans and notes' })).toHaveCount(0);
  // So does search.
  await composer.focus();
  await page.keyboard.press(`${modifier}+k`);
  await expect(page.getByRole('dialog', { name: 'Search or jump to…' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(composer).toBeFocused();
  await page.evaluate(() => new Promise((resolve) => setTimeout(resolve, 100)));
  expect(stops).toEqual([]);

  // From the composer, one press stops the turn.
  await page.keyboard.press('Escape');
  await expect.poll(() => stops).toEqual(['POST']);
  // The transcript is focusable for keyboard scrolling and accepts Esc as well.
  await page.getByRole('log', { name: 'Conversation' }).focus();
  await page.keyboard.press('Escape');
  await expect.poll(() => stops).toEqual(['POST', 'POST']);

  session.finish('cancelled');
  await expect(page.getByRole('button', { name: 'Stop', exact: true })).toHaveCount(0);
  await composer.focus();
  await page.keyboard.press('Escape');
  await page.evaluate(() => new Promise((resolve) => setTimeout(resolve, 100)));
  expect(stops).toHaveLength(2);
});

test('search lists tasks and actions, narrows them, and works from the keyboard alone', async ({
  page,
}, testInfo) => {
  const session = await liveSession(page);
  const stops = await captureStops(page, session.id);
  const composer = page.getByRole('textbox', { name: 'Message Smok' });
  await composer.fill('Half-written thought');
  await page.keyboard.press(`${modifier}+k`);

  const palette = page.getByRole('dialog', { name: 'Search or jump to…' });
  const search = palette.getByRole('combobox', { name: 'Search' });
  const options = palette.getByRole('option');
  await expect(search).toBeFocused();
  await expect(palette.getByRole('listbox', { name: 'Results' })).toBeVisible();
  for (const label of [
    'New task',
    'Stop Smok',
    'Switch to Plan',
    'Switch to Build',
    'Models',
    'Compare two models',
    'Plans and notes',
    'Shorten the conversation',
    'Go to the message box',
    'Start a background command',
    'Continue in the terminal',
  ])
    await expect(palette.getByRole('option', { name: label }).last()).toBeVisible();
  // The other tasks come first; the open one is not offered.
  const others = palette.getByRole('group', { name: 'Tasks', exact: true }).getByRole('option');
  await expect(others.first()).toBeVisible();
  expect(await others.count()).toBeLessThanOrEqual(6);
  // Unavailable actions are announced as disabled and skipped by the arrow keys.
  await expect(palette.getByRole('option', { name: 'Stop Smok' })).toHaveAttribute(
    'aria-disabled',
    'true',
  );
  await expect(palette.getByRole('option', { name: 'Switch to Build' })).toHaveAttribute(
    'aria-disabled',
    'true',
  );
  const selected = palette.locator('[role="option"][aria-selected="true"]');
  await expect(selected).toHaveId((await others.first().getAttribute('id'))!);
  await expect(search).toHaveAttribute(
    'aria-activedescendant',
    (await selected.getAttribute('id'))!,
  );
  // From the last task on to the actions, past the ones that cannot run now.
  for (let i = await others.count(); i > 0; i--) await page.keyboard.press('ArrowDown');
  await expect(selected).toHaveText(/New task/);
  await page.keyboard.press('ArrowDown');
  await expect(selected).toHaveText(/Switch to Plan/);
  await expect(search).toHaveAttribute(
    'aria-activedescendant',
    (await selected.getAttribute('id'))!,
  );
  for (let i = (await others.count()) + 2; i > 0; i--) await page.keyboard.press('ArrowUp');
  // Wraps to the last entry.
  await expect(selected).toHaveAttribute('id', (await options.last().getAttribute('id'))!);
  await page.screenshot({
    path: testInfo.outputPath('command-palette-desktop.png'),
    fullPage: true,
    animations: 'disabled',
  });

  // Focus stays inside the palette.
  for (let i = 0; i < 4; i++) {
    await page.keyboard.press('Tab');
    expect(await page.evaluate(() => !!document.activeElement?.closest('[role="dialog"]'))).toBe(
      true,
    );
  }
  await search.focus();
  await search.fill('zzz no such command');
  await expect(options).toHaveCount(0);
  await expect(palette.getByRole('status')).toHaveText('Nothing matches.');
  await page.keyboard.press('Enter');
  await expect(palette).toBeVisible();

  await search.fill('switch to plan');
  await expect(options).toHaveCount(1);
  await page.keyboard.press('Enter');
  await expect(palette).toHaveCount(0);
  await expect(page.locator('.mode-switch [aria-pressed="true"]')).toHaveText('Plan');
  // The draft is intact and the composer has focus again.
  await expect(composer).toBeFocused();
  await expect(composer).toHaveValue('Half-written thought');

  // The shortcut toggles; closing without a command returns focus where it was.
  const trash = page.getByRole('button', { name: 'Trash', exact: true });
  await trash.focus();
  await page.keyboard.press(`${modifier}+k`);
  await expect(palette).toBeVisible();
  await page.keyboard.press(`${modifier}+k`);
  await expect(palette).toHaveCount(0);
  await expect(trash).toBeFocused();

  // While Smok works, search can stop it.
  session.start('Keep working.');
  await page.keyboard.press(`${modifier}+k`);
  await search.fill('stop smok');
  await expect(options).toHaveCount(1);
  await expect(options.first()).not.toHaveAttribute('aria-disabled', 'true');
  await page.keyboard.press('Enter');
  await expect.poll(() => stops).toEqual(['POST']);
  session.finish('cancelled');
});

test('search opens pages and dialogs, starts tasks and switches to another one', async ({
  page,
}) => {
  const session = await liveSession(page);
  const palette = page.getByRole('dialog', { name: 'Search or jump to…' });
  const search = palette.getByRole('combobox', { name: 'Search' });
  const run = async (query: string) => {
    await page.keyboard.press(`${modifier}+k`);
    await search.fill(query);
    await expect(palette.getByRole('option')).not.toHaveCount(0);
    await page.keyboard.press('Enter');
    await expect(palette).toHaveCount(0);
  };

  // Settings is a page, so the palette also works there and moves between its sections.
  const title = page.getByRole('heading', { level: 1 });
  await run('open settings');
  await expect(title).toHaveText('Models');
  await run('permissions allow');
  await expect(title).toHaveText('Permissions');

  // The old name still finds what used to be under it, and one page replaces the other.
  await page.keyboard.press(`${modifier}+k`);
  await search.fill('workbench');
  for (const label of [
    'Compare two models',
    'Get a second opinion',
    'Run an experiment',
    'Hand off to another app',
    'Plans and notes',
  ])
    await expect(palette.getByRole('option', { name: label })).toBeVisible();
  await search.fill('experiment');
  await page.keyboard.press('Enter');
  await expect(title).toHaveText('Run an experiment');
  await expect(page.getByRole('main')).toHaveCount(1);
  await run('second opinion');
  await expect(title).toHaveText('Get a second opinion');
  await page.getByRole('button', { name: 'Back to the task', exact: true }).click();

  // The shortcut does not stack a palette on top of a dialog.
  await page.getByRole('button', { name: 'Trash', exact: true }).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.keyboard.press(`${modifier}+k`);
  await expect(palette).toHaveCount(0);
  await page.getByRole('button', { name: 'Close dialog', exact: true }).click();

  await run('go to the message');
  await expect(page.getByRole('textbox', { name: 'Message Smok' })).toBeFocused();

  // Clicking an entry works too.
  await page.keyboard.press(`${modifier}+k`);
  await palette.getByRole('option', { name: 'New task' }).last().click();
  await expect(palette).toHaveCount(0);
  await expect(page.locator('.session-row.selected')).not.toHaveAttribute(
    'data-session-id',
    session.id,
  );
  const created = await page.locator('.session-row.selected').getAttribute('data-session-id');

  // The task we just left is offered again.
  await page.keyboard.press(`${modifier}+k`);
  const recent = palette.getByRole('group', { name: 'Tasks', exact: true }).getByRole('option');
  await expect(recent.first()).toBeVisible();
  await recent.first().click();
  await expect(page.locator('.session-row.selected')).not.toHaveAttribute(
    'data-session-id',
    created!,
  );
});

test('search fits a phone screen', async ({ page }, testInfo) => {
  await liveSession(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.keyboard.press(`${modifier}+k`);
  const palette = page.getByRole('dialog', { name: 'Search or jump to…' });
  await expect(palette).toBeInViewport({ ratio: 1 });
  await expect(palette.getByRole('option').first()).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true,
  );
  await page.screenshot({
    path: testInfo.outputPath('command-palette-mobile.png'),
    fullPage: true,
    animations: 'disabled',
  });
});
