import { expect, test, type Page } from '@playwright/test';
import { openSearch } from './support/frame';
import { liveSession, releaseIdleSessions, type FixtureEvent } from './support/live-session';

test.afterEach(async ({ page }) => releaseIdleSessions(page));

async function newChat(page: Page) {
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toBeVisible();
  const previous = await page.locator('.session-row.selected').getAttribute('data-session-id');
  await page.getByRole('button', { name: 'New task', exact: true }).click();
  await expect(page.locator('.session-row.selected')).not.toHaveAttribute(
    'data-session-id',
    previous!,
  );
  return (await page.locator('.session-row.selected').getAttribute('data-session-id'))!;
}

test('search finds a task by what was said in it', async ({ page }, testInfo) => {
  // A real task whose reply, not its title, contains the phrase searched for.
  const id = await newChat(page);
  const token = 'quokka' + Date.now();
  await page.getByRole('textbox', { name: 'Message Smok' }).fill(`Describe the ${token} module.`);
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(page.getByText('The workspace is ready.', { exact: true }).last()).toBeVisible();
  await expect(page.getByRole('button', { name: 'Stop', exact: true })).toHaveCount(0);
  await page.getByRole('button', { name: 'New task', exact: true }).click();
  await expect(page.locator(`[data-session-id="${id}"]`)).not.toHaveClass(/selected/);

  const dialog = await openSearch(page);
  const search = dialog.getByRole('combobox', { name: 'Search' });
  const matches = dialog.getByRole('group', { name: 'In messages' });
  // One character only looks at names.
  await search.fill('w');
  await expect(matches).toHaveCount(0);

  // The reply text is in no title; the task is found by its message.
  await search.fill('workspace is READY');
  const result = matches.locator(`[data-search-session-id="${id}"]`);
  await expect(result).toBeVisible();
  await expect(dialog.getByRole('group', { name: 'Tasks', exact: true })).toHaveCount(0);
  await expect(result.locator('small').first()).toContainText('Smok');
  await expect(result.locator('mark').first()).toHaveText('workspace is ready');
  await page.screenshot({
    path: testInfo.outputPath('message-search-desktop.png'),
    fullPage: true,
    animations: 'disabled',
  });

  // The prompt is found as the person's own words.
  await search.fill(token);
  await expect(result.locator('small').first()).toContainText('You');
  await expect(result.locator('mark').first()).toHaveText(token);

  // Choosing a result opens that task.
  await result.click();
  await expect(dialog).toHaveCount(0);
  await expect(page.locator(`[data-session-id="${id}"]`)).toHaveClass(/selected/);
  await expect(page.locator('.topbar h1')).toContainText(token);
  await expect(page.locator('.user-text').first()).toContainText(token);

  await openSearch(page, 'zz-no-task-says-this-' + Date.now());
  await expect(dialog.getByText('Nothing matches.', { exact: true })).toBeVisible();
  await search.fill('');
  await expect(dialog.getByRole('option', { name: 'New task' }).first()).toBeVisible();
  await expect(matches).toHaveCount(0);
});

test('search waits for the typing to stop, ignores stale answers, and says when it stopped early', async ({
  page,
}) => {
  const id = await newChat(page);
  const queries: string[] = [];
  await page.route('**/api/sessions/search?*', async (route) => {
    const url = new URL(route.request().url());
    const query = url.searchParams.get('query')!;
    expect(url.searchParams.get('limit')).toBe('30');
    queries.push(query);
    const user = { role: 'user', text: 'slow' };
    if (query === 'slow') {
      await new Promise((resolve) => setTimeout(resolve, 800));
      return route.fulfill({
        json: {
          results: [{ id, title: 'Stale result', updated: '', matches: [user] }],
          complete: true,
        },
      });
    }
    if (query === 'broken')
      return route.fulfill({ status: 400, json: { detail: 'Search for 2–200 characters.' } });
    await route.fulfill({
      json: {
        results: [
          {
            id,
            title: 'Parser refactor',
            updated: '2026-11-29T12:00:00+00:00',
            matches: [
              {
                role: 'user',
                text: '…please make the tokenizer faster and keep the tokenizer API…',
              },
              { role: 'assistant', text: 'The Tokenizer now streams.' },
            ],
          },
          {
            id: 'title-only',
            title: 'tokenizer notes',
            updated: '2026-11-28T12:00:00+00:00',
            matches: [{ role: 'title', text: 'tokenizer notes' }],
          },
        ],
        complete: query !== 'tokenizer',
      },
    });
  });
  const dialog = await openSearch(page);
  const search = dialog.getByRole('combobox', { name: 'Search' });
  const matches = dialog.getByRole('group', { name: 'In messages' });

  await search.pressSequentially('tokenizer', { delay: 15 });
  await expect(matches.locator('.search-result')).toHaveCount(2);
  // One request for the finished word, not one per keystroke.
  expect(queries).toEqual(['tokenizer']);
  const first = matches.locator('.search-result').first();
  await expect(first).toContainText('Parser refactor');
  await expect(first.locator('small')).toHaveCount(2);
  await expect(first.locator('mark')).toHaveText(['tokenizer', 'tokenizer', 'Tokenizer']);
  await expect(dialog.getByRole('status')).toContainText('The search stopped early');

  // A search that looked at everything says nothing about stopping.
  await search.fill('lexer');
  await expect(matches.locator('.search-result')).toHaveCount(2);
  await expect(dialog.getByRole('status')).toHaveCount(0);

  // A late answer to an earlier search never replaces the current one.
  await search.fill('slow');
  await page.waitForRequest((request) => request.url().includes('query=slow'));
  await search.fill('parser');
  await expect(first).toContainText('Parser refactor');
  await page.evaluate(() => new Promise((resolve) => setTimeout(resolve, 1000)));
  await expect(matches.getByText('Stale result')).toHaveCount(0);
  await expect(first).toContainText('Parser refactor');

  await search.fill('broken');
  await expect(dialog.getByRole('alert')).toHaveText('Search for 2–200 characters.');
});

const turn = (index: number): FixtureEvent[] => [
  { type: 'turn_started', data: { prompt: `Question ${index}`, started_at: 1000 + index } },
  {
    type: 'tool_call',
    data: { id: `read-${index}`, name: 'read_file', arguments: '{"path":"a.py"}' },
  },
  {
    type: 'tool_result',
    data: { id: `read-${index}`, content: `contents ${index}`, is_error: false },
  },
  { type: 'text_delta', data: { text: `Answer ${index}` } },
  { type: 'turn_finished', data: { reason: 'complete', finished_at: 1001 + index, seconds: 1 } },
];
const turns = (from: number, to: number) =>
  Array.from({ length: to - from + 1 }, (_, offset) => turn(from + offset)).flat();

test('earlier history loads in steps, keeps open rows mounted and is not trimmed by new events', async ({
  page,
}, testInfo) => {
  const session = await liveSession(page);
  // The page holds the capped window: turns 221–300 (400 events) of a longer chat.
  const limits: number[] = [];
  await page.route(`**/api/sessions/${session.id}/history?*`, async (route) => {
    const limit = Number(new URL(route.request().url()).searchParams.get('limit'));
    limits.push(limit);
    const first = limit === 1200 ? 61 : 1;
    await route.fulfill({
      json: { id: session.id, events: turns(first, 300), limit, more: limit === 1200 },
    });
  });
  session.emit('snapshot', {
    ...(await page.request.get(`/api/sessions/${session.id}`).then((r) => r.json())),
    busy: false,
    pending: [],
    events: turns(221, 300),
    truncated_events: true,
  });
  const messages = page.locator('.user-message .user-text');
  await expect(messages).toHaveCount(80);
  await expect(messages.first()).toHaveText('Question 221');
  const note = page.locator('.history-window');
  await expect(note).toContainText('Only the latest part is shown.');

  // Open one tool row and remember its element and the reader's place.
  const tool = page.locator('.tool-call').first();
  await tool.locator('summary').click();
  await expect(tool).toHaveJSProperty('open', true);
  const element = await tool.elementHandle();
  await page.locator('.chat-scroll').evaluate((node) => (node.scrollTop = 0));

  await note.getByRole('button', { name: 'Load earlier messages', exact: true }).click();
  await expect(messages).toHaveCount(240);
  expect(limits).toEqual([1200]);
  await expect(messages.first()).toHaveText('Question 61');
  await expect(note).toContainText('Earlier parts can still be loaded.');
  // The row that was open is the same element, still open, and still where it was on screen.
  expect(await element!.evaluate((node) => node.isConnected)).toBe(true);
  await expect(tool.locator('pre').last()).not.toBeVisible();
  await expect(page.locator('.tool-call[open]')).toHaveCount(1);
  await expect(page.locator('.tool-call[open] pre').last()).toHaveText('contents 221');
  await expect(page.locator('.user-text', { hasText: /^Question 221$/ })).toBeInViewport();
  await expect(page.getByRole('button', { name: 'Go to the newest' })).toHaveCount(0);
  await page.screenshot({
    path: testInfo.outputPath('history-loaded.png'),
    animations: 'disabled',
  });

  // New live events do not trim the longer window back to 400.
  session.start('Question 301');
  session.emit('text_delta', { text: 'Answer 301' });
  session.finish();
  await expect(messages).toHaveCount(241);
  await expect(messages.first()).toHaveText('Question 61');
  await expect(messages.last()).toHaveText('Question 301');

  // The next step asks for 3,600 events and reaches the beginning.
  await page.locator('.chat-scroll').evaluate((node) => (node.scrollTop = 0));
  await note.getByRole('button', { name: 'Load earlier messages', exact: true }).click();
  await expect(messages).toHaveCount(301);
  expect(limits).toEqual([1200, 3600]);
  await expect(messages.first()).toHaveText('Question 1');
  await expect(messages.last()).toHaveText('Question 301');
  await expect(note).toContainText('This is the beginning of the task.');
  await expect(note.getByRole('button')).toHaveCount(0);
  await expect(page.locator('.tool-call[open] pre').last()).toHaveText('contents 221');

  // A reconnect snapshot carries the short window again; the longer one is restored.
  session.emit('snapshot', {
    ...(await page.request.get(`/api/sessions/${session.id}`).then((r) => r.json())),
    busy: false,
    pending: [],
    events: [...turns(222, 300), ...turn(301)],
    truncated_events: true,
  });
  await expect.poll(() => limits).toEqual([1200, 3600, 3600]);
  await expect(messages.first()).toHaveText('Question 1');
});

test('the history endpoint answers with a window of events for a real chat', async ({ page }) => {
  const id = await newChat(page);
  await page
    .getByRole('textbox', { name: 'Message Smok' })
    .fill('Say hello for the history check.');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(page.locator('.task-state')).toHaveText('Answered');
  // A short chat is not capped, so the page offers nothing to load.
  await expect(page.locator('.history-window')).toHaveCount(0);
  const response = await page.request.get(`/api/sessions/${id}/history?limit=1200`);
  expect(response.ok()).toBe(true);
  const body = await response.json();
  expect(body).toMatchObject({ id, limit: 1200, more: false });
  expect(body.events.some((event: FixtureEvent) => event.type === 'turn_started')).toBe(true);
});
