import { expect, test, type Page } from '@playwright/test';
import { liveSession, releaseIdleSessions } from './support/live-session';
import { openSettings } from './support/settings';

const origin = { origin: 'http://127.0.0.1:38765' };
/** Forgets the choice, so that each scenario starts as a new person would. */
const forget = (page: Page) =>
  page.request.put('/api/notifications', { data: { on: null }, headers: origin });

type Shown = { title: string; body: string; tag: string; closed: boolean };
/** Stands in for the system's notifications, and for whether anybody looks at the page. */
async function standIn(page: Page, permission: string, answer = permission) {
  await page.addInitScript(
    ([permission, answer]) => {
      const shown: any[] = [];
      class Notice {
        static permission = permission;
        static requestPermission = async () => (Notice.permission = answer);
        closed = false;
        onclick?: () => void;
        constructor(
          public title: string,
          public options: Record<string, any>,
        ) {
          shown.push(this);
        }
        close() {
          this.closed = true;
        }
      }
      let away = false;
      Object.assign(window, {
        Notification: Notice,
        shown,
        look: (looking: boolean) => {
          away = !looking;
          if (looking) window.dispatchEvent(new Event('focus'));
        },
      });
      document.hasFocus = () => !away;
    },
    [permission, answer],
  );
}
const look = (page: Page, looking: boolean) =>
  page.evaluate((looking) => (window as any).look(looking), looking);
const shown = (page: Page): Promise<Shown[]> =>
  page.evaluate(() =>
    (window as any).shown.map((notice: any) => ({
      title: notice.title,
      body: notice.options.body,
      tag: notice.options.tag,
      closed: notice.closed,
    })),
  );
const request = (session: string, extra: Record<string, any> = {}) => ({
  id: 'approval-1',
  session_id: session,
  title: 'Smok needs your answer',
  body: 'Change app.py?\nTidy app.py · fixture',
  soon: false,
  ...extra,
});
const settle = (page: Page) =>
  page.evaluate(() => new Promise((resolve) => setTimeout(resolve, 250)));
const offer = (page: Page) => page.getByText('Smok needed your answer while you were away.');

test.afterEach(async ({ page }) => {
  await forget(page);
  await releaseIdleSessions(page);
});

test('a request in another task is shown once and leads to that task', async ({ page }) => {
  await standIn(page, 'granted');
  const session = await liveSession(page);
  const other = (await page
    .locator('.session-row:not(.selected)')
    .first()
    .getAttribute('data-session-id'))!;
  await expect(page).toHaveTitle('Smok');

  // On screen, the tab is enough.
  session.emit('waiting', { requests: [request(session.id, { id: 'seen' })] });
  await expect(page).toHaveTitle('(1) Smok needs your answer');
  expect(await shown(page)).toEqual([]);

  await look(page, false);
  const requests = [request(session.id, { id: 'seen' }), request(other)];
  session.emit('waiting', { requests });
  session.emit('waiting', { requests });
  await expect(page).toHaveTitle('(2) Smok needs your answer');
  expect(await shown(page)).toEqual([
    {
      title: 'Smok needs your answer',
      body: 'Change app.py?\nTidy app.py · fixture',
      tag: 'smok-approval-1',
      closed: false,
    },
  ]);
  await page.evaluate(() => (window as any).shown[0].onclick());
  await expect(page.locator('.session-row.selected')).toHaveAttribute('data-session-id', other);
});

test('an answered request takes its notification back', async ({ page }) => {
  await standIn(page, 'granted');
  const session = await liveSession(page);
  await look(page, false);
  session.emit('waiting', { requests: [request(session.id)] });
  await expect.poll(async () => (await shown(page)).length).toBe(1);
  session.emit('waiting', { requests: [] });
  await expect(page).toHaveTitle('Smok');
  expect((await shown(page))[0].closed).toBe(true);
  await expect(offer(page)).toHaveCount(0);
});

test('after a missed request Smok offers a notification, once it is answered', async ({ page }) => {
  await standIn(page, 'default', 'granted');
  const session = await liveSession(page);
  session.start('Tidy app.py.');
  await look(page, false);
  session.emit('approval_pending', {
    request_id: 'approval-1',
    name: 'run_shell',
    arguments: { command: 'pytest' },
    backend: 'host',
  });
  session.emit('waiting', { requests: [request(session.id)] });
  await expect(page).toHaveTitle('(1) Smok needs your answer');
  await look(page, true);
  await expect(page.getByRole('region', { name: 'Permission requested' })).toBeVisible();
  await expect(offer(page)).toHaveCount(0);

  session.emit('approval_closed', { request_id: 'approval-1' });
  session.emit('waiting', { requests: [] });
  await expect(offer(page)).toBeVisible();
  await page.getByRole('button', { name: 'Notify me', exact: true }).click();
  await expect(offer(page)).toHaveCount(0);
  await expect.poll(async () => (await shown(page))[0]?.title).toBe('Notifications are on');
  const { notifications } = await (await page.request.get('/api/bootstrap')).json();
  expect(notifications).toBe(true);
});

test('no thanks is remembered, and Settings can change it', async ({ page }) => {
  await standIn(page, 'default', 'granted');
  const session = await liveSession(page);
  await look(page, false);
  session.emit('waiting', { requests: [request(session.id)] });
  await expect(page).toHaveTitle('(1) Smok needs your answer');
  session.emit('waiting', { requests: [] });
  await look(page, true);
  await page.getByRole('button', { name: 'No, thanks', exact: true }).click();
  await expect(offer(page)).toHaveCount(0);
  await look(page, false);
  session.emit('waiting', { requests: [request(session.id, { id: 'next' })] });
  await expect(page).toHaveTitle('(1) Smok needs your answer');
  await expect(offer(page)).toHaveCount(0);
  await look(page, true);

  const settings = await openSettings(page, 'Permissions');
  const box = settings.getByRole('checkbox', { name: /^Tell me when Smok needs an answer/ });
  await expect(box).not.toBeChecked();
  await box.click();
  await expect(box).toBeChecked();
  await expect.poll(async () => (await shown(page)).map((row) => row.title)).toHaveLength(1);
  await box.click();
  await expect(box).not.toBeChecked();
  await look(page, false);
  session.emit('waiting', { requests: [request(session.id, { id: 'last' })] });
  await page.waitForTimeout(200);
  expect(await shown(page)).toHaveLength(1);
});

test('a browser that blocks notifications is explained', async ({ page }) => {
  await standIn(page, 'denied');
  await liveSession(page);
  const settings = await openSettings(page, 'Permissions');
  await expect(
    settings.getByRole('checkbox', { name: /^Tell me when Smok needs an answer/ }),
  ).toBeDisabled();
  await expect(settings).toContainText('This browser blocks notifications from Smok.');
});

test('the request says when little time is left', async ({ page }) => {
  await standIn(page, 'granted');
  const session = await liveSession(page);
  session.start('Tidy app.py.');
  session.emit('approval_pending', {
    request_id: 'approval-1',
    name: 'run_shell',
    arguments: { command: 'pytest' },
    backend: 'host',
  });
  const card = page.getByRole('region', { name: 'Permission requested' });
  session.emit('waiting', { requests: [request(session.id)] });
  await expect(card).toBeVisible();
  await expect(card).not.toContainText('two more minutes');
  await look(page, false);
  session.emit('waiting', { requests: [request(session.id, { soon: true })] });
  await expect(card).toContainText(
    'Smok waits at most two more minutes. Without an answer it goes on without this, and ' +
      'asks nothing more until you are back.',
  );
  expect(await shown(page)).toHaveLength(1);
});

test('a request that ran out of time is not called a refusal', async ({ page }, testInfo) => {
  const session = await liveSession(page);
  session.start('Tidy app.py and run the tests.');
  const step = (id: string, name: string, args: object) =>
    session.emit('tool_call', { id, name, arguments: JSON.stringify(args) });
  const missed = (id: string, extra: object = {}) => {
    session.emit('permission_resolved', {
      id,
      approved: false,
      source: 'no answer in time',
      unanswered: true,
      ...extra,
    });
    session.emit('approval_closed', { request_id: 'ask-' + id });
    session.emit('tool_result', { id, content: 'Permission denied.', is_error: true });
  };
  const change = {
    name: 'edit_file',
    path: 'app.py',
    workspace: '/p',
    diff: '--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-one\n+two\n',
    hunks: 1,
  };
  const card = page.getByRole('region', { name: 'Permission requested' });
  step('read', 'read_file', { path: 'app.py' });
  session.emit('tool_result', { id: 'read', content: 'one' });
  step('edit', 'edit_file', { path: 'app.py' });
  session.emit('approval_pending', { ...change, id: 'edit', request_id: 'ask-edit' });
  await expect(card).toBeVisible();
  missed('edit');
  await expect(card).toHaveCount(0);

  // The same change again is new to someone who never saw the first request.
  step('edit-2', 'edit_file', { path: 'app.py' });
  session.emit('approval_pending', { ...change, id: 'edit-2', request_id: 'ask-edit-2' });
  await expect(card).toBeVisible();
  await expect(card).not.toContainText('You turned down');
  missed('edit-2');
  // Nobody was there, so the next one is not put to them.
  step('test', 'run_shell', { command: 'pytest' });
  missed('test', { asked: false });
  session.finish();
  const summary = page.getByRole('button', { name: /2 not answered in time · 1 not asked/ });
  await expect(summary).toBeVisible();
  await expect(summary).not.toContainText('not allowed');
  await summary.click();
  const row = page.locator('.tool-call').nth(1);
  await expect(row.locator('.tool-status')).toHaveText('No answer in time');
  await row.locator('summary').click();
  await expect(row).toContainText(
    'Nobody answered in time, so this was not done. Tell Smok if you still want it.',
  );
  const unasked = page.locator('.tool-call').nth(3);
  await expect(unasked.locator('.tool-status')).toHaveText('Not asked');
  await unasked.locator('summary').click();
  await expect(unasked).toContainText(
    'An earlier request got no answer, so Smok did not ask for this and did not do it. ' +
      'Tell Smok if you still want it.',
  );
  await page.screenshot({ path: testInfo.outputPath('missed.png'), animations: 'disabled' });
});

test('only what a person does tells Smok that they are back', async ({ page }) => {
  let told = 0;
  let fail = true;
  await page.route('**/api/here', async (route) => {
    told++;
    if (fail) return route.fulfill({ status: 500, json: { detail: 'Not now.' } });
    await route.fulfill({ json: { here: true } });
  });
  const session = await liveSession(page);
  session.start('Tidy app.py.');
  await page.mouse.move(200, 200);
  await page.mouse.move(240, 240);
  // The window stays open and in front the whole time, as when someone leaves the room.
  session.emit('waiting', { requests: [], unattended: true });
  session.emit('text_delta', { text: 'Working on it.' });
  await expect(page.getByText('Working on it.')).toBeVisible();
  await page.evaluate(() => {
    window.dispatchEvent(new Event('focus'));
    window.dispatchEvent(new PointerEvent('pointermove'));
  });
  await settle(page);
  expect(told).toBe(0);

  // One sign is enough, and it is sent again if it did not arrive.
  await page.mouse.move(300, 300);
  await expect.poll(() => told).toBe(1);
  await settle(page);
  fail = false;
  await page.keyboard.press('Shift');
  await expect.poll(() => told).toBe(2);
  await page.mouse.move(340, 340);
  await page.keyboard.press('Shift');
  await settle(page);
  expect(told).toBe(2);

  // Nothing is sent while Smok is not away from anyone.
  session.emit('waiting', { requests: [], unattended: false });
  session.emit('text_delta', { text: ' Still working.' });
  await expect(page.getByText('Working on it. Still working.')).toBeVisible();
  await page.mouse.move(200, 200);
  await settle(page);
  expect(told).toBe(2);
});

test('the desktop app shows the notification, and its click opens the task', async ({ page }) => {
  await standIn(page, 'granted');
  await page.route('**/api/bootstrap', async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...(await response.json()), desktop: true } });
  });
  const session = await liveSession(page);
  const other = (await page
    .locator('.session-row:not(.selected)')
    .first()
    .getAttribute('data-session-id'))!;
  await look(page, false);
  session.emit('waiting', { requests: [request(other)] });
  await expect(page).toHaveTitle('(1) Smok needs your answer');
  expect(await shown(page)).toEqual([]);
  await page.evaluate(
    (detail) => window.dispatchEvent(new CustomEvent('smok:open-task', { detail })),
    other,
  );
  await expect(page.locator('.session-row.selected')).toHaveAttribute('data-session-id', other);
  const settings = await openSettings(page, 'Permissions');
  await expect(
    settings.getByRole('checkbox', { name: /^Tell me when Smok needs an answer/ }),
  ).toBeChecked();
});
