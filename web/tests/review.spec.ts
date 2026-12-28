import { expect, test, type Page } from '@playwright/test';
import { fromTaskMenu } from './support/frame';
import { liveSession, releaseIdleSessions } from './support/live-session';
import { closeReview, openReview } from './support/review';

test.afterEach(async ({ page }) => releaseIdleSessions(page));

const diff = [
  '--- a/app.py',
  '+++ b/app.py',
  '@@ -1,3 +1,3 @@',
  ' import os',
  '-DEBUG = True',
  '+DEBUG = False',
  ' ',
  '@@ -20,2 +20,3 @@',
  ' def main():',
  '+    setup()',
  '     run()',
  '@@ -40 +41 @@',
  '-print("bye")',
  '+print("goodbye")',
  '',
].join('\n');

async function captureDecisions(page: Page, id: string) {
  const decisions: Record<string, any>[] = [];
  await page.route(`**/api/sessions/${id}/approvals`, async (route) => {
    decisions.push(route.request().postDataJSON());
    await route.fulfill({ json: { decided: true } });
  });
  return decisions;
}
const proposal = (request: string, extra: Record<string, any> = {}) => ({
  request_id: request,
  id: 'edit-1',
  name: 'edit_file',
  path: 'app.py',
  diff,
  hunks: 3,
  backend: 'host',
  ...extra,
});

const card = (page: Page) => page.getByRole('region', { name: 'Permission requested' });
const panel = (page: Page) => page.getByRole('complementary', { name: 'Review', exact: true });
const button = (page: Page, name: string) => card(page).getByRole('button', { name, exact: true });

test('a file change with several edits can be accepted in part', async ({ page }, testInfo) => {
  const session = await liveSession(page);
  const decisions = await captureDecisions(page, session.id);
  session.start('Tidy app.py.');
  session.emit('tool_call', { id: 'edit-1', name: 'edit_file', arguments: '{"path":"app.py"}' });
  session.emit('approval_pending', proposal('approval-1'));

  // The edits are in the Review panel, the decision above the message box.
  const changes = panel(page).getByRole('group', { name: 'Changes in this file' });
  const boxes = changes.getByRole('checkbox');
  await expect(boxes).toHaveCount(3);
  for (const box of await boxes.all()) await expect(box).toBeChecked();
  // Each change is shown on its own, in the order of the diff.
  await expect(changes.getByLabel('Proposed changes')).toHaveCount(3);
  await expect(changes.getByLabel('Proposed changes').nth(0)).toContainText('+DEBUG = False');
  await expect(changes.getByLabel('Proposed changes').nth(1)).toContainText('+    setup()');
  await expect(changes.getByLabel('Proposed changes').nth(2)).toContainText('+print("goodbye")');
  await expect(panel(page)).toContainText('Not written yet');
  for (const name of ['Accept all 3 edits', 'Always allow this file', 'Turn it down'])
    await expect(button(page, name)).toBeEnabled();

  await changes.getByRole('checkbox', { name: /^Edit 2 of 3/ }).uncheck();
  // "Always allow" means the whole change, so it waits until every edit is ticked again.
  await expect(button(page, 'Always allow this file')).toBeDisabled();
  await page.screenshot({
    path: testInfo.outputPath('hunk-review-desktop.png'),
    fullPage: true,
    animations: 'disabled',
  });
  await button(page, 'Accept 2 of 3 edits').click();
  await expect
    .poll(() => decisions)
    .toEqual([{ request_id: 'approval-1', decision: 'partial', hunks: [0, 2] }]);
  await expect(card(page)).toHaveCount(0);

  // The transcript records how the request was resolved.
  session.emit('approval_closed', { request_id: 'approval-1' });
  session.emit('permission_resolved', {
    id: 'edit-1',
    approved: true,
    source: 'user, 2 of 3 changes',
  });
  const tool = page.locator('.tool-call').first();
  await expect(tool.locator('.tool-partial')).toHaveText('2 of 3 edits');
  await tool.locator('summary').click();
  await expect(tool.locator('.tool-permission')).toHaveText('Allowed · user, 2 of 3 changes');
});

test('accepting every ticked edit is an ordinary acceptance, and none cannot be sent', async ({
  page,
}) => {
  const session = await liveSession(page);
  const decisions = await captureDecisions(page, session.id);
  session.start('Tidy app.py.');
  session.emit('approval_pending', proposal('approval-2'));
  const boxes = panel(page).getByRole('checkbox');
  await expect(boxes).toHaveCount(3);
  for (const box of await boxes.all()) await box.uncheck();
  await expect(button(page, 'Accept 0 of 3 edits')).toBeDisabled();
  for (const box of await boxes.all()) await box.check();
  await button(page, 'Accept all 3 edits').click();
  await expect.poll(() => decisions).toEqual([{ request_id: 'approval-2', decision: 'allow' }]);

  // Turning a change down never sends a selection, and a new request starts fully ticked.
  session.emit('approval_closed', { request_id: 'approval-2' });
  session.emit('approval_pending', proposal('approval-3'));
  await panel(page)
    .getByRole('checkbox', { name: /^Edit 1 of 3/ })
    .uncheck();
  await button(page, 'Turn it down').click();
  await expect.poll(() => decisions.at(-1)).toEqual({ request_id: 'approval-3', decision: 'deny' });
  session.emit('approval_closed', { request_id: 'approval-3' });
  session.emit('approval_pending', proposal('approval-4'));
  await expect(button(page, 'Accept all 3 edits')).toBeEnabled();
});

test('single, miscounted and truncated diffs keep the one-piece review', async ({ page }) => {
  const session = await liveSession(page);
  session.start('Tidy app.py.');
  const cases: [string, Record<string, any>][] = [
    ['one change', { diff: diff.split('@@ -20')[0], hunks: 1 }],
    ['no count from an older server', { hunks: undefined }],
    ['a count that does not match the diff', { hunks: 5 }],
    // The server cuts approval diffs at 100,000 characters; a cut diff is not split.
    ['a truncated diff', { diff: (diff + ' filler line\n'.repeat(9000)).slice(0, 100_000) }],
  ];
  for (const [label, extra] of cases) {
    session.emit('approval_pending', proposal('approval-' + label, extra));
    await expect(panel(page).getByLabel('Proposed changes').first(), label).toBeVisible();
    await expect(panel(page).getByRole('checkbox'), label).toHaveCount(0);
    await expect(button(page, 'Accept change'), label).toBeEnabled();
    session.emit('approval_closed', { request_id: 'approval-' + label });
    await expect(card(page)).toHaveCount(0);
  }
});

test('the card stays above the message box, and a second click never answers the next request', async ({
  page,
}) => {
  const session = await liveSession(page);
  const decisions = await captureDecisions(page, session.id);
  session.start('Tidy app.py, then test it.');
  session.emit('text_delta', { text: 'A long answer.\n\n'.repeat(80) });
  const command = 'pytest ' + 'tests/a_long_folder_name/test_everything.py '.repeat(60) + '--last';
  session.emit('approval_pending', proposal('approval-1', { diff: diff.split('@@ -20')[0] }));
  session.emit('approval_pending', {
    request_id: 'approval-2',
    id: 'run-1',
    name: 'run_shell',
    arguments: { command, timeout_seconds: 60 },
    workspace: '/fixture',
    backend: 'host',
  });
  await expect(card(page)).toContainText('1 of 2 waiting');
  await page.locator('.chat-scroll').evaluate((node) => node.scrollTo(0, 0));
  await expect(card(page)).toBeInViewport({ ratio: 1 });

  // The next request takes the same place at once; the second click does nothing to it.
  await button(page, 'Accept change').dblclick();
  await expect(card(page)).toContainText('Run this command?');
  await expect(button(page, 'Run it')).toBeEnabled();
  expect(decisions).toEqual([{ request_id: 'approval-1', decision: 'allow' }]);
  // However long the command is, all of it can be read and the buttons stay in view.
  await expect(card(page).locator('.approval-command')).toHaveText(command);
  for (const name of ['Run it', 'Always allow this command', 'Don’t run it'])
    await expect(button(page, name)).toBeInViewport({ ratio: 1 });
  await expect(page.getByRole('textbox', { name: 'Message Smok' })).toBeInViewport({ ratio: 1 });
  await button(page, 'Don’t run it').click();
  await expect.poll(() => decisions.at(-1)).toEqual({ request_id: 'approval-2', decision: 'deny' });
});

test('a waiting edit brings its changes up, and on a phone it can be answered there', async ({
  page,
}, testInfo) => {
  const session = await liveSession(page);
  const decisions = await captureDecisions(page, session.id);
  await expect(panel(page)).toHaveCount(0);
  session.start('Tidy app.py.');
  await openReview(page, 'Context');
  await closeReview(page);
  session.emit('approval_pending', proposal('approval-1'));
  await expect(panel(page).getByRole('tab', { name: /^Changes/ })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  session.emit('approval_closed', { request_id: 'approval-1' });

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(panel(page)).toHaveCount(0);
  session.emit('approval_pending', proposal('approval-2'));
  // Nothing covers the chat until the person asks to see the edits.
  await expect(card(page)).toBeInViewport({ ratio: 1 });
  await expect(panel(page)).toHaveCount(0);
  await button(page, 'See the edits').click();
  await expect(panel(page).getByRole('tab', { name: /^Changes/ })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(panel(page)).toHaveCount(0);
  // Back on the tab that opens it again.
  await expect(page.getByRole('button', { name: 'Review', exact: true })).toBeFocused();
  await expect(page.getByRole('button', { name: 'Stop', exact: true })).toBeVisible();
  await button(page, 'See the edits').click();
  await panel(page)
    .getByRole('checkbox', { name: /^Edit 3 of 3/ })
    .uncheck();
  await page.screenshot({ path: testInfo.outputPath('review-phone.png'), animations: 'disabled' });
  await panel(page).getByRole('button', { name: 'Accept 2 of 3 edits', exact: true }).click();
  await expect
    .poll(() => decisions)
    .toEqual([{ request_id: 'approval-2', decision: 'partial', hunks: [0, 1] }]);
  await expect(panel(page)).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
});

test('a passed check goes out of date when files change, and can be asked for again', async ({
  page,
}) => {
  const session = await liveSession(page);
  let status = 'passed';
  let broken = true;
  await page.route(`**/api/sessions/${session.id}/verification`, (route) => {
    if (broken)
      return route.fulfill({ status: 500, json: { detail: 'Fixture receipt unreadable.' } });
    return route.fulfill({
      json: {
        checkpoint: 1,
        checkpoints: [1],
        changed_files: ['app.py'],
        diff: diff.split('@@ -20')[0],
        completion: 'complete',
        final_bytes_verified: false,
        checks: [],
        detail: 'Matching observations do not establish correctness.',
        busy: false,
        required_checks: [{ command: 'pytest -q', status }],
      },
    });
  });
  const sent: unknown[] = [];
  await page.route(`**/api/sessions/${session.id}/actions`, async (route) => {
    sent.push(route.request().postDataJSON());
    await route.fulfill({ json: { ok: true } });
  });
  session.start('Tidy app.py.');
  session.emit('text_delta', { text: 'Done.' });
  session.finish();
  await openReview(page, 'Checks');
  // A result that cannot be read is not the same as having no checks.
  await expect(panel(page).locator('.check-title')).toHaveText('Not confirmed');
  await expect(panel(page).getByRole('alert')).toContainText('Fixture receipt unreadable.');
  broken = false;
  await panel(page).getByRole('button', { name: 'Compare with the files now' }).click();
  await expect(panel(page).getByRole('tab', { name: 'Checks Checked' })).toBeVisible();
  await expect(panel(page).getByRole('button', { name: /^Ask Smok/ })).toHaveCount(0);

  // Coming back to the window after editing elsewhere is enough to notice.
  status = 'stale';
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect(panel(page).locator('.check-title')).toHaveText('Out of date');
  await expect(panel(page).getByRole('tab', { name: 'Checks Out of date' })).toBeVisible();
  // Arrow keys move between the tabs.
  await panel(page)
    .getByRole('tab', { name: /^Checks/ })
    .press('ArrowRight');
  await expect(panel(page).getByRole('tab', { name: 'Context' })).toBeFocused();
  await expect(panel(page).getByRole('heading', { name: 'Working context' })).toBeVisible();
  await page.keyboard.press('ArrowLeft');
  await panel(page).getByRole('button', { name: 'Ask Smok to run it again' }).click();
  await expect.poll(() => sent).toHaveLength(1);
  expect(sent[0]).toMatchObject({ action: 'prompt', data: { required_checks: ['pytest -q'] } });
});

test('checkpoint and context notices appear as compact rows', async ({ page }, testInfo) => {
  const session = await liveSession(page);
  session.start('Work in a very large repository.');
  session.emit('checkpoint_unavailable', {
    message: 'The workspace is too large to snapshot. Undo and automatic change review are off.',
  });
  session.emit('context_pruned', {
    results: 7,
    before_estimated_tokens: 61234,
    after_estimated_tokens: 20480,
  });
  session.emit('context_pruned', {
    results: 1,
    before_estimated_tokens: 900,
    after_estimated_tokens: 400,
  });
  session.emit('checkpoint_finished', {
    id: 4,
    paths: ['app.py', 'data/big.bin'],
    unrestorable: ['data/big.bin', 'dev/socket'],
  });
  // An ordinary checkpoint adds nothing to the transcript.
  session.emit('checkpoint_finished', { id: 5, paths: ['app.py'] });
  session.emit('checkpoint_restored', {
    id: 4,
    undone: true,
    paths: ['app.py'],
    unrestorable: ['data/big.bin'],
  });
  session.emit('checkpoint_restored', { id: 5, restored: 3, paths: ['app.py'] });
  session.finish();

  const notices = page.locator('.event-notice');
  await expect(notices).toHaveCount(4);
  await expect(notices.nth(0)).toContainText('This message can’t be undone.');
  await expect(notices.nth(0)).toContainText('The workspace is too large to snapshot.');
  await expect(notices.nth(1)).toHaveText(
    'Made room: 7 older results left out from now on (61.2K → 20.5K tokens).',
  );
  await expect(notices.nth(2)).toHaveText(
    'Made room: 1 older result left out from now on (900 → 400 tokens).',
  );
  await expect(notices.nth(3)).toContainText('Some files can’t be put back by an undo.');
  await expect(notices.nth(3).locator('code')).toHaveText(['data/big.bin', 'dev/socket']);
  const restored = page.locator('.event-banner');
  await expect(restored).toHaveCount(2);
  await expect(restored.nth(0)).toContainText('Undid checkpoint 4. One file is back');
  await expect(restored.nth(0)).toContainText('Not restored');
  await expect(restored.nth(0).locator('code')).toHaveText(['data/big.bin']);
  await expect(restored.nth(1)).toContainText('Went back to checkpoint 3.');
  await expect(restored.nth(1)).not.toContainText('Not restored');
  await page.screenshot({
    path: testInfo.outputPath('event-notices-desktop.png'),
    fullPage: true,
    animations: 'disabled',
  });
});

test('a change that removes something says what, also for a file that is always allowed', async ({
  page,
}) => {
  const session = await liveSession(page);
  const decisions = await captureDecisions(page, session.id);
  session.start('Add an expiry date.');
  session.emit('approval_pending', proposal('approval-1', { hunks: 1 }));
  await expect(card(page)).toContainText('holds for every task in this project');
  await expect(card(page)).not.toContainText('This removes');
  session.emit('approval_closed', { request_id: 'approval-1' });

  const removes = { names: ['use', 'low', 'count', 'names'], more: 0, lines: -10 };
  session.emit('approval_pending', proposal('approval-2', { hunks: 1, removes }));
  await expect(card(page)).toContainText('This removes use, low, count and 1 more.');
  await expect(button(page, 'Always allow this file')).toBeEnabled();
  session.emit('approval_closed', { request_id: 'approval-2' });

  // The file is always allowed, so offering that again would only add to the confusion.
  session.emit(
    'approval_pending',
    proposal('approval-3', {
      hunks: 1,
      removes: { names: ['use'], more: 0, lines: -10 },
      asks_again: true,
    }),
  );
  await expect(card(page)).toContainText(
    'This removes use. That is why Smok asks, although you always allow this file.',
  );
  await expect(button(page, 'Always allow this file')).toHaveCount(0);
  await expect(card(page)).not.toContainText('holds for every task');
  await button(page, 'Accept change').click();
  await expect.poll(() => decisions).toEqual([{ request_id: 'approval-3', decision: 'allow' }]);
  session.emit('approval_closed', { request_id: 'approval-3' });

  session.emit(
    'approval_pending',
    proposal('approval-4', { hunks: 1, removes: { names: [], more: 0, lines: 40 } }),
  );
  await expect(card(page)).toContainText('This makes the file 40 lines shorter.');
});

test('changes that are only spaces can be seen, and so can one that was turned down before', async ({
  page,
}, testInfo) => {
  const session = await liveSession(page);
  const test = (blank: string) =>
    [
      '--- a/README.md',
      '+++ b/README.md',
      '@@ -1,3 +1,3 @@',
      ' # Pantry',
      '-',
      '+ ',
      ' Keeps track of what is there.',
      '@@ -9,2 +9,5 @@',
      ' Run the tests.',
      '+',
      '+You cannot take out zero.',
      `+${blank}`,
      '+Not even once.',
      '',
    ].join('\n');
  const ask = (request: string, id: string, blank: string) =>
    session.emit(
      'approval_pending',
      proposal(request, { id, path: 'README.md', diff: test(blank), hunks: 2, workspace: '/p' }),
    );
  session.start('Mention it in the README.');
  ask('approval-1', 'edit-1', '  ');
  await expect(card(page)).toContainText('On 1 line only spaces or line endings differ.');
  await expect(card(page)).not.toContainText('You turned down');
  const edits = panel(page).locator('.edit-block');
  await expect(edits.nth(0)).toContainText('only spaces differ · line 1');
  await expect(edits.nth(1).locator('.edit-heading')).not.toContainText('only spaces');
  // One mark for each stretch of spaces that ends a changed line, and none elsewhere.
  await expect(panel(page).locator('.edit-spaces')).toHaveText([' ', '  '], {
    useInnerText: false,
  });
  await page.screenshot({ path: testInfo.outputPath('spaces.png'), animations: 'disabled' });

  session.emit('permission_resolved', { id: 'edit-1', approved: false, source: 'user' });
  session.emit('approval_closed', { request_id: 'approval-1' });
  await expect(card(page)).toHaveCount(0);
  ask('approval-2', 'edit-2', '');
  await expect(card(page)).toContainText(
    'You turned down nearly the same change before. Only spaces or line breaks are different now.',
  );
  await page.screenshot({ path: testInfo.outputPath('again.png'), animations: 'disabled' });
  session.emit('approval_closed', { request_id: 'approval-2' });
  await expect(card(page)).toHaveCount(0);

  // The first one left out the last line break, and the next one puts it back as asked.
  const ends = (rest: string) =>
    `--- a/README.md\n+++ b/README.md\n@@ -9 +9,2 @@\n Run the tests.\n+Not even twice.\n${rest}`;
  const unended = '\\ No newline at end of file\n';
  const sentence = (request: string, id: string, rest: string) =>
    session.emit(
      'approval_pending',
      proposal(request, { id, path: 'README.md', diff: ends(rest), hunks: 1, workspace: '/p' }),
    );
  const refuse = async (request: string, id: string) => {
    session.emit('permission_resolved', { id, approved: false, source: 'user' });
    session.emit('approval_closed', { request_id: request });
    await expect(card(page)).toHaveCount(0);
  };
  sentence('approval-ends-1', 'edit-ends-1', unended);
  await expect(panel(page)).toContainText('no line break at the end');
  await expect(card(page)).not.toContainText('You turned down');
  await refuse('approval-ends-1', 'edit-ends-1');
  sentence('approval-ends-2', 'edit-ends-2', '');
  await expect(card(page)).toContainText(
    'You turned down nearly the same change before. Only line endings are different now.',
  );
  await page.screenshot({ path: testInfo.outputPath('line-break.png'), animations: 'disabled' });
  await refuse('approval-ends-2', 'edit-ends-2');
  sentence('approval-ends-3', 'edit-ends-3', '');
  await expect(card(page)).toContainText('You turned down this same change before.');
  session.emit('approval_closed', { request_id: 'approval-ends-3' });
  await expect(card(page)).toHaveCount(0);

  // Another change to the same file has not been turned down.
  session.emit('approval_pending', proposal('approval-3', { path: 'README.md', workspace: '/p' }));
  await expect(card(page)).toBeVisible();
  await expect(card(page)).not.toContainText('You turned down');
});

test('going to a checkpoint in a long task leaves the top row where it is', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 768 });
  const session = await liveSession(page);
  session.start('Look around.');
  for (let step = 0; step < 40; step++) {
    const id = `read-${step}`;
    session.emit('tool_call', { id, name: 'read_file', arguments: `{"path":"file-${step}.py"}` });
    session.emit('tool_result', { id, name: 'read_file', content: 'text', is_error: false });
    session.emit('text_delta', { text: `Read file ${step}.` });
  }
  session.finish();
  session.keep({
    checkpoints: Array.from({ length: 30 }, (_, id) => ({ id: id + 1, changes: ['app.py'] })),
  });
  for (const fold of await page.locator('.chat-scroll details:not([open]) > summary').all())
    if (await fold.isVisible()) await fold.click();
  await fromTaskMenu(page, 'Go back to a checkpoint');
  await expect(panel(page).getByText('Go back to a checkpoint (30)')).toBeInViewport();
  // Nothing may be able to move the whole app: there is no way for a person to move it back.
  const moved = await page.locator('.app-shell').evaluate((shell) => {
    shell.scrollTop = 500;
    return [shell.scrollTop, shell.scrollHeight - shell.clientHeight, window.scrollY];
  });
  expect(moved).toEqual([0, 0, 0]);
  await expect(page.locator('.topbar')).toBeInViewport({ ratio: 1 });
});

test('a change can be turned down with what to do instead', async ({ page }, testInfo) => {
  const session = await liveSession(page);
  const decisions = await captureDecisions(page, session.id);
  session.start('Tidy app.py.');
  session.emit('approval_pending', proposal('approval-1'));
  const words = card(page).getByRole('textbox', { name: 'What should Smok do instead?' });
  await button(page, 'Say what to do instead…').click();
  await expect(words).toBeFocused();
  await expect(button(page, 'Turn it down and tell Smok')).toBeDisabled();
  // Escape goes back to the choices. It neither answers nor stops the work.
  await words.fill('Not this');
  await words.press('Escape');
  await expect(words).toHaveCount(0);
  await expect(button(page, 'Accept all 3 edits')).toBeEnabled();
  await expect(page.getByRole('button', { name: 'Stop', exact: true })).toBeVisible();
  expect(decisions).toEqual([]);

  await button(page, 'Say what to do instead…').click();
  await words.fill('  Keep DEBUG on, change only the last line. ');
  await page.screenshot({ path: testInfo.outputPath('say-instead.png'), animations: 'disabled' });
  await words.press('Enter');
  await expect
    .poll(() => decisions)
    .toEqual([
      {
        request_id: 'approval-1',
        decision: 'deny',
        reason: 'Keep DEBUG on, change only the last line.',
      },
    ]);
  // The next request starts with its own choices and no words.
  session.emit('approval_closed', { request_id: 'approval-1' });
  session.emit('approval_pending', proposal('approval-2'));
  await expect(button(page, 'Turn it down')).toBeEnabled();
  await expect(words).toHaveCount(0);
});

test('a long line is shown to its end, beside its number', async ({ page }) => {
  const session = await liveSession(page);
  session.start('Tidy app.py.');
  const long = 'x = ' + "say('a rather long argument'), ".repeat(12) + "say('the end')";
  const unbroken = 'token = ' + 'a'.repeat(400) + 'z';
  session.emit(
    'approval_pending',
    proposal('approval-1', {
      hunks: 1,
      diff: [
        '--- a/app.py',
        '+++ b/app.py',
        '@@ -1 +1,2 @@',
        '-x',
        '+' + long,
        '+' + unbroken,
        '',
      ].join('\n'),
    }),
  );
  // Opened by hand it stays open at every width.
  await closeReview(page);
  await button(page, 'See the edit').click();
  const lines = panel(page).locator('.edit-lines');
  await expect(lines.locator('.added').first()).toContainText("say('the end')");
  for (const width of [1440, 900, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(lines).toBeVisible();
    expect(
      await lines.evaluate((node) => {
        const edge = node.getBoundingClientRect().right;
        const texts = [...node.querySelectorAll('.edit-text')];
        return {
          scrolls: node.scrollWidth > node.clientWidth,
          outside: texts.some((text) => text.getBoundingClientRect().right > edge + 1),
        };
      }),
      `at ${width}`,
    ).toEqual({ scrolls: false, outside: false });
  }
});

test('what was undone stands below the end of the message', async ({ page }, testInfo) => {
  const session = await liveSession(page);
  session.start('Tidy the notes.');
  session.emit('text_delta', { text: 'They are tidy.' });
  session.finish();
  session.emit('checkpoint_restored', { id: 4, undone: true, paths: ['notes.txt'] });
  const conversation = page.locator('.chat-content');
  await expect(conversation).toContainText('Undid checkpoint 4. One file is back to how it was.');
  await expect(conversation).toContainText(
    /They are tidy\.[\s\S]*Finished[\s\S]*Undid checkpoint 4/,
  );
  await page.screenshot({ path: testInfo.outputPath('undone-after.png'), animations: 'disabled' });
  // Once there is another message it is a part of what came before.
  session.start('Now the letters.');
  await expect(conversation).toContainText(
    /They are tidy\.[\s\S]*Undid checkpoint 4[\s\S]*Now the/,
  );
  await expect(conversation.locator('.event-banner')).toHaveCount(1);
});

test('an older change is undone only after its files are named', async ({ page }) => {
  const session = await liveSession(page);
  let changed: string[] = [];
  let newest = 3;
  await page.route(`**/api/sessions/${session.id}/verification`, (route) =>
    route.fulfill({
      json: {
        action: 'prompt',
        checkpoint: newest,
        checkpoints: [newest],
        changed_files: changed,
        // The server writes this heading also when nothing changed.
        diff: `Checkpoint ${newest} (changes)\n` + (changed.length ? diff : ''),
        completion: 'complete',
        final_bytes_verified: false,
        checks: [
          {
            command: 'python3 -m unittest -q',
            ok: true,
            source: 'shell',
            matches_current_files: true,
          },
        ],
        detail: '',
        busy: false,
      },
    }),
  );
  const sent: any[] = [];
  await page.route(`**/api/sessions/${session.id}/actions`, async (route) => {
    sent.push(route.request().postDataJSON());
    await route.fulfill({ json: { ok: true } });
  });
  const checkpoints = (last: string[]) =>
    session.keep({
      checkpoints: [
        { id: 1, changes: ['pantry/stock.py', 'tests/test_stock.py'] },
        { id: 2, changes: ['README.md'], undone: true },
        { id: newest, changes: last },
      ],
    });
  session.start('What does it do?');
  session.emit('text_delta', { text: 'It keeps stock.' });
  session.finish();
  checkpoints([]);
  await openReview(page, 'Changes');
  await expect(panel(page)).toContainText('Nothing changed since your last message');
  await expect(panel(page)).not.toContainText('0 files');
  await panel(page).getByRole('button', { name: 'Undo an earlier change…', exact: true }).click();
  const question = panel(page).getByRole('group', { name: 'Undo these changes?' });
  await expect(question).toContainText('maybe from another task');
  await expect(question).toContainText('back to how they were before checkpoint 1');
  await expect(question.locator('code')).toHaveText(['pantry/stock.py', 'tests/test_stock.py']);
  expect(sent).toEqual([]);
  await question.getByRole('button', { name: 'Undo an earlier change', exact: true }).click();
  await expect.poll(() => sent.map((item) => item.action)).toEqual(['undo']);

  // With changes of its own the message offers those, and says which test the model ran.
  changed = ['app.py'];
  newest = 4;
  session.start('Tidy app.py.');
  session.emit('text_delta', { text: 'Done.' });
  session.finish();
  checkpoints(['app.py']);
  await panel(page).getByRole('button', { name: 'Undo latest changes…', exact: true }).click();
  await expect(question.locator('code')).toHaveText(['app.py']);
  // Another task has changed something since. That is no earlier change.
  await question.getByRole('button', { name: 'Cancel', exact: true }).click();
  session.keep({
    checkpoints: [
      { id: newest, changes: ['app.py'] },
      { id: newest + 1, changes: ['README.md'] },
    ],
  });
  await panel(page).getByRole('button', { name: 'Undo a newer change…', exact: true }).click();
  await expect(question).toContainText(
    'This is a newer change in this project, maybe from another task.',
  );
  await expect(question.locator('code')).toHaveText(['README.md']);
  await question.getByRole('button', { name: 'Cancel', exact: true }).click();
  checkpoints(['app.py']);
  const result = page.getByRole('region', { name: 'Result', exact: true });
  await expect(result).toContainText('Done, not checked');
  await expect(result).toContainText('Smok also ran python3 -m unittest -q, and it succeeded');
  await result.getByRole('button', { name: 'Make it a check', exact: true }).click();
  await expect(page.getByLabel('Commands that have to pass, one per line')).toHaveValue(
    'python3 -m unittest -q',
  );
});

/** The saved result of a message that changed one file in the given checkpoint. */
const receipt = (checkpoint: number, path: string) => ({
  action: 'prompt',
  checkpoint,
  checkpoints: [checkpoint],
  changed_files: [path],
  diff: diff.replaceAll('app.py', path),
  completion: 'complete',
  final_bytes_verified: false,
  checks: [],
  detail: '',
  busy: false,
});

test('nothing is offered to undo until the checkpoint of the result is listed', async ({
  page,
}) => {
  const session = await liveSession(page);
  const older = { id: 1, changes: ['README.md'] };
  session.keep({ checkpoints: [older] });
  await openReview(page, 'Changes');
  // Nothing was asked here yet, so there is no last message to speak of.
  await expect(panel(page)).toContainText('No changes yet');
  await expect(panel(page)).not.toContainText('Nothing changed since your last message');

  await page.route(`**/api/sessions/${session.id}/verification`, (route) =>
    route.fulfill({ json: receipt(2, 'app.py') }),
  );
  session.start('Tidy app.py.');
  // Otherwise the page can miss that there was work, and keeps the result from before.
  await expect(page.getByRole('button', { name: 'Stop', exact: true })).toBeVisible();
  session.emit('text_delta', { text: 'Done.' });
  session.finish();
  await expect(panel(page).getByLabel('Proposed changes')).toHaveCount(3);
  // It would have undone the change before this one, under another name.
  const undo = panel(page).getByRole('button', { name: /^Undo/ });
  await expect(undo).toHaveCount(0);
  session.keep({ checkpoints: [older, { id: 2, changes: ['app.py'] }] });
  await expect(undo).toHaveText('Undo latest changes…');
});

test('checkpoints say when they were made and name their files, also before going back', async ({
  page,
}, testInfo) => {
  const session = await liveSession(page);
  const sent: any[] = [];
  await page.route(`**/api/sessions/${session.id}/actions`, async (route) => {
    sent.push(route.request().postDataJSON());
    await route.fulfill({ json: { ok: true } });
  });
  let changes = ['stock.py', 'README.md'];
  await page.route(`**/api/sessions/${session.id}/checkpoints/*`, (route) =>
    route.fulfill({ json: { id: 1, changes, unrestorable: [] } }),
  );
  const at = Math.floor(Date.now() / 1000);
  session.keep({
    checkpoints: [
      { id: 1, changes: ['stock.py'] },
      { id: 2, changes: ['a.py', 'b.py', 'c.py', 'd.py', 'e.py'], at: at - 3 * 86400 },
      { id: 3, changes: [], at },
      { id: 4, changes: ['a.py'], at, undone: true, restored_from: 1 },
    ],
  });
  await openReview(page, 'Changes');
  await panel(page).getByText('Go back to a checkpoint', { exact: false }).click();
  const rows = panel(page).locator('.checkpoint-list > li');
  const time = await page.evaluate(
    (seconds) =>
      new Date(seconds * 1000).toLocaleString(undefined, { hour: '2-digit', minute: '2-digit' }),
    at,
  );
  await expect(rows.nth(0)).toContainText(`${time} · Went back to checkpoint 1 · Undone`);
  await expect(rows.nth(0).locator('code')).toHaveText(['a.py']);
  await expect(rows.nth(1)).toContainText(`${time} · No changes`);
  await expect(rows.nth(2)).toContainText('a.py, b.py, c.py and 2 more');
  // One from before the time was kept only names its files.
  await expect(rows.nth(3).locator('.checkpoint-about')).toHaveText('Checkpoint 1');
  await expect(rows.nth(3).locator('.checkpoint-files')).toHaveText('stock.py');
  // One without changes has the least to say, so it takes the least room.
  const box = async (row: number, part = '') =>
    (await (part ? rows.nth(row).locator(part) : rows.nth(row)).boundingBox())!;
  for (const row of [0, 1, 2, 3]) {
    const [about, buttons] = [await box(row, '.checkpoint-about'), await box(row, '.button-row')];
    expect(buttons.x, `row ${row}`).toBeGreaterThanOrEqual(about.x + about.width);
  }
  for (const row of [0, 2]) expect((await box(1)).height).toBeLessThan((await box(row)).height);

  await rows.nth(3).getByRole('button', { name: 'Restore', exact: true }).click();
  const question = panel(page).getByRole('group', { name: 'Go back to checkpoint 1?' });
  await expect(question).toContainText('These 2 files go back to how they were after checkpoint 1');
  await expect(question.locator('code')).toHaveText(['stock.py', 'README.md']);
  await page.screenshot({ path: testInfo.outputPath('checkpoints.png'), animations: 'disabled' });
  expect(sent).toEqual([]);
  await question.getByRole('button', { name: 'Confirm restore checkpoint 1', exact: true }).click();
  await expect
    .poll(() => sent)
    .toEqual([expect.objectContaining({ action: 'restore', data: { checkpoint: 1 } })]);

  changes = [];
  await rows.nth(1).getByRole('button', { name: 'Restore', exact: true }).click();
  await expect(panel(page)).toContainText('Nothing would change.');
  await expect(panel(page).getByRole('button', { name: /^Confirm restore/ })).toBeDisabled();
});

test('a file written during the work is named once', async ({ page }) => {
  const session = await liveSession(page);
  await openReview(page, 'Changes');
  session.start('Tidy app.py.');
  const call = { id: 'edit-1', name: 'edit_file', arguments: '{"path":"app.py"}' };
  session.emit('tool_call', call);
  session.emit('diff', { id: 'edit-1', path: 'app.py', diff });
  session.emit('permission_resolved', { id: 'edit-1', approved: true, source: 'user' });
  session.emit('tool_result', { id: 'edit-1', name: 'edit_file', content: 'Written.' });
  await expect(panel(page)).toContainText('Written');
  await expect(panel(page).locator('code').filter({ hasText: 'app.py' })).toHaveCount(1);
});

test('a summary that replaces older messages can be read', async ({ page }, testInfo) => {
  const session = await liveSession(page);
  session.start('Go on with the parser.');
  // One that Smok looked into by itself, and left alone, says nothing.
  session.emit('compaction_skipped', { reason: 'Too small.', automatic: true });
  session.emit('compaction_started', { automatic: true, messages: 40 });
  session.emit('model_started', { model: 'local/gui-test', purpose: 'compaction' });
  await expect(page.locator('main')).toContainText('Summing up the older messages');
  session.emit('compaction_finished', {
    before_estimated_tokens: 52000,
    after_estimated_tokens: 2100,
    messages_removed: 40,
    file_edits: { changed: ['parser.py', 'cli.py'], refused: ['README.md'], turned_down: ['b.py'] },
    summary: {
      goal: 'Rewrite the parser.',
      files_touched: ['parser.py'],
      decisions: ['The parser in `parser.py` reads quoted names.'],
      open_todos: ['Bring README.md up to date'],
      notes: ['Program record of file edits: {"changed": []}\nNo other file.', 'All tests passed.'],
    },
  });
  session.emit('text_delta', { text: 'Now the README.' });
  session.finish();
  const row = page.locator('.summary-notice');
  await expect(page.locator('.event-notice')).toHaveCount(1);
  await expect(row.locator('summary')).toContainText(
    'Made room: from here on the model has a summary of the older messages (52K → 2,100 tokens).',
  );
  await expect(row.getByText('Rewrite the parser.')).toBeHidden();
  await row.locator('summary').focus();
  await page.keyboard.press('Enter');
  await expect(row.getByText('Rewrite the parser.')).toBeVisible();
  await expect(row).toContainText('Changed by edits: parser.py and cli.py.');
  await expect(row).toContainText('Edits not made: README.md. Turned down by you: b.py.');
  await expect(row.getByRole('listitem')).toHaveText([
    'The parser in parser.py reads quoted names.',
    'Bring README.md up to date',
    'All tests passed.',
  ]);
  await expect(row).not.toContainText('Program record');
  await page.screenshot({ path: testInfo.outputPath('summary.png'), animations: 'disabled' });

  // A person who asked for one is told that there was nothing to do.
  session.emit('compaction_skipped', { reason: 'Nothing older.', automatic: false });
  await expect(page.locator('main')).toContainText('There is nothing older to sum up yet.');
});
