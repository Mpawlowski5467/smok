import { expect, test, type Page } from '@playwright/test';
import { liveSession, releaseIdleSessions } from './support/live-session';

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

test('a file change with several edits can be accepted in part', async ({ page }, testInfo) => {
  const session = await liveSession(page);
  const decisions = await captureDecisions(page, session.id);
  session.start('Tidy app.py.');
  session.emit('tool_call', { id: 'edit-1', name: 'edit_file', arguments: '{"path":"app.py"}' });
  session.emit('approval_pending', proposal('approval-1'));

  const card = page.getByRole('region', { name: 'Permission requested' });
  const changes = card.getByRole('group', { name: 'Changes in this file' });
  const boxes = changes.getByRole('checkbox');
  await expect(boxes).toHaveCount(3);
  for (const box of await boxes.all()) await expect(box).toBeChecked();
  // Each change is shown on its own, in the order of the diff.
  await expect(changes.getByLabel('Proposed changes')).toHaveCount(3);
  await expect(changes.getByLabel('Proposed changes').nth(0)).toContainText('+DEBUG = False');
  await expect(changes.getByLabel('Proposed changes').nth(1)).toContainText('+    setup()');
  await expect(changes.getByLabel('Proposed changes').nth(2)).toContainText('+print("goodbye")');
  // The ordinary decisions are still there.
  for (const name of ['Accept change', 'Always allow', 'Reject change'])
    await expect(card.getByRole('button', { name, exact: true })).toBeEnabled();
  const selected = card.getByRole('button', { name: /^Accept selected/ });
  await expect(selected).toHaveText('Accept selected (3 of 3)');

  await changes.getByRole('checkbox', { name: 'Change 2 of 3' }).uncheck();
  await expect(selected).toHaveText('Accept selected (2 of 3)');
  await page.screenshot({
    path: testInfo.outputPath('hunk-review-desktop.png'),
    fullPage: true,
    animations: 'disabled',
  });
  await selected.click();
  await expect
    .poll(() => decisions)
    .toEqual([{ request_id: 'approval-1', decision: 'partial', hunks: [0, 2] }]);
  await expect(card).toHaveCount(0);

  // The transcript records how the request was resolved.
  session.emit('approval_closed', { request_id: 'approval-1' });
  session.emit('permission_resolved', {
    id: 'edit-1',
    approved: true,
    source: 'user, 2 of 3 changes',
  });
  const tool = page.locator('.tool-call').first();
  await expect(tool.locator('.tool-partial')).toHaveText('2 of 3 changes');
  await tool.locator('summary').click();
  await expect(tool.locator('.tool-permission')).toHaveText('Approved · user, 2 of 3 changes');
});

test('accepting every selected change is an ordinary acceptance, and none cannot be sent', async ({
  page,
}) => {
  const session = await liveSession(page);
  const decisions = await captureDecisions(page, session.id);
  session.start('Tidy app.py.');
  session.emit('approval_pending', proposal('approval-2'));
  const card = page.getByRole('region', { name: 'Permission requested' });
  const selected = card.getByRole('button', { name: /^Accept selected/ });
  for (const box of await card.getByRole('checkbox').all()) await box.uncheck();
  await expect(selected).toHaveText('Accept selected (0 of 3)');
  await expect(selected).toBeDisabled();
  for (const box of await card.getByRole('checkbox').all()) await box.check();
  await selected.click();
  await expect.poll(() => decisions).toEqual([{ request_id: 'approval-2', decision: 'allow' }]);

  // Reject and Always allow never send a selection.
  session.emit('approval_closed', { request_id: 'approval-2' });
  session.emit('approval_pending', proposal('approval-3'));
  await card.getByRole('checkbox', { name: 'Change 1 of 3' }).uncheck();
  await card.getByRole('button', { name: 'Reject change', exact: true }).click();
  await expect.poll(() => decisions.at(-1)).toEqual({ request_id: 'approval-3', decision: 'deny' });
});

test('single, miscounted and truncated diffs keep the one-piece review', async ({ page }) => {
  const session = await liveSession(page);
  session.start('Tidy app.py.');
  const card = page.getByRole('region', { name: 'Permission requested' });
  const cases: [string, Record<string, any>][] = [
    ['one change', { diff: diff.split('@@ -20')[0], hunks: 1 }],
    ['no count from an older server', { hunks: undefined }],
    ['a count that does not match the diff', { hunks: 5 }],
    // The server cuts approval diffs at 100,000 characters; a cut diff is not split.
    ['a truncated diff', { diff: (diff + ' filler line\n'.repeat(9000)).slice(0, 100_000) }],
  ];
  for (const [label, extra] of cases) {
    session.emit('approval_pending', proposal('approval-' + label, extra));
    await expect(card.getByLabel('Proposed changes'), label).toHaveCount(1);
    await expect(card.getByRole('checkbox'), label).toHaveCount(0);
    await expect(card.getByRole('button', { name: /^Accept selected/ }), label).toHaveCount(0);
    await expect(card.getByRole('button', { name: 'Accept change', exact: true })).toBeEnabled();
    session.emit('approval_closed', { request_id: 'approval-' + label });
    await expect(card).toHaveCount(0);
  }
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
  session.emit('checkpoint_restored', { id: 4, paths: ['app.py'], unrestorable: ['data/big.bin'] });
  session.emit('checkpoint_restored', { id: 3, paths: ['app.py'] });
  session.finish();

  const notices = page.locator('.event-notice');
  await expect(notices).toHaveCount(4);
  await expect(notices.nth(0)).toContainText('Undo is unavailable for this turn.');
  await expect(notices.nth(0)).toContainText('The workspace is too large to snapshot.');
  await expect(notices.nth(1)).toHaveText(
    'Cleared 7 older tool outputs from context · 61.2K → 20.5K tokens',
  );
  await expect(notices.nth(2)).toHaveText(
    'Cleared 1 older tool output from context · 900 → 400 tokens',
  );
  await expect(notices.nth(3)).toContainText('Checkpoint 4 cannot restore every file.');
  await expect(notices.nth(3).locator('code')).toHaveText(['data/big.bin', 'dev/socket']);
  const restored = page.locator('.event-banner').filter({ hasText: 'Restored files' });
  await expect(restored).toHaveCount(2);
  await expect(restored.nth(0)).toContainText('Checkpoint 4');
  await expect(restored.nth(0)).toContainText('Not restored');
  await expect(restored.nth(0).locator('code')).toHaveText(['data/big.bin']);
  await expect(restored.nth(1)).not.toContainText('Not restored');
  await page.screenshot({
    path: testInfo.outputPath('event-notices-desktop.png'),
    fullPage: true,
    animations: 'disabled',
  });
});
