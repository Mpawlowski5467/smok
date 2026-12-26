import { expect, test, type Page } from '@playwright/test';
import { liveSession } from './support/live-session';
import { openReview } from './support/review';
import { backToChat, openTasks, startFrom, workPage } from './support/work';

async function freshSession(page: Page) {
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

async function mutate(page: Page, operation: string, data: Record<string, unknown>) {
  const snapshot = await page.request.get('/api/workbench').then((response) => response.json());
  const response = await page.request.post('/api/workbench', {
    headers: { origin: new URL(page.url()).origin },
    data: { operation, data, revision: snapshot.revision },
  });
  expect(response.ok(), await response.text()).toBe(true);
  return response.json();
}

test.afterEach(async ({ page }) => {
  const id = await page
    .locator('.session-row.selected')
    .getAttribute('data-session-id')
    .catch(() => null);
  if (id) {
    const headers = { origin: 'http://127.0.0.1:38765' };
    await page.request.post(`/api/sessions/${id}/stop`, { headers, data: {} }).catch(() => {});
    // Keep the newest fixture chat idle and owned for suites that open it directly,
    // while releasing older writers before the twelve-session ownership limit.
    const sessions = await page.request.get('/api/sessions').then((response) => response.json());
    for (const session of sessions) {
      if (session.id !== id && session.owned)
        await page.request.delete(`/api/sessions/${session.id}`, { headers }).catch(() => {});
    }
  }
});

const taskRow = (page: Page, title: string) =>
  workPage(page)
    .locator('.setting-row')
    .filter({ has: page.getByLabel(`State of ${title}`, { exact: true }) });
const saved = (page: Page) => page.request.get('/api/workbench').then((reply) => reply.json());

test('tasks and rules are kept, a task waits for another, and drafts survive leaving the page', async ({
  page,
}) => {
  await freshSession(page);
  const suffix = Date.now();
  const first = `Inspect persistence ${suffix}`;
  const second = `Repair persistence ${suffix}`;
  const tasks = await openTasks(page);
  await expect(tasks.getByRole('heading', { level: 1 })).toBeFocused();
  await page.getByRole('radio', { name: /^Tidy up around it/ }).check();
  const rules = page.getByLabel('Rules to keep, one per line', { exact: true });
  await rules.fill('Preserve the public API');
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(tasks.getByText('Saved.', { exact: true })).toBeVisible();
  expect((await saved(page)).scope).toMatchObject({
    level: 'cleanup',
    constraints: ['Preserve the public API'],
  });

  const title = page.getByLabel('What needs doing?', { exact: true });
  await title.fill(first);
  await page
    .getByLabel('Its steps, one per line (optional)', { exact: true })
    .fill('Read the save path\nInspect restore behavior');
  await page.getByRole('button', { name: 'Add task', exact: true }).click();
  await expect(page.getByLabel(`State of ${first}`, { exact: true })).toHaveValue('planned');
  await expect(taskRow(page, first)).toContainText('Inspect restore behavior');
  await expect(title).toHaveValue('');

  await title.fill(second);
  await page.getByText('It has to wait for another task', { exact: true }).click();
  await page.getByRole('checkbox', { name: first, exact: true }).check();
  await page.getByRole('button', { name: 'Add task', exact: true }).click();
  const go = page.getByRole('button', { name: `Continue ${second} in the open task`, exact: true });
  await expect(go).toBeDisabled();
  await expect(taskRow(page, second)).toContainText(`Waits for ${first}`);
  await page.getByLabel(`State of ${first}`, { exact: true }).selectOption('completed');
  await expect(go).toBeEnabled();
  await expect(taskRow(page, second)).not.toContainText('Waits for');

  // What was typed is still there after a look at the chat; only saving changes the project.
  await rules.fill('Keep this unsaved draft');
  await backToChat(page);
  await expect(page.getByRole('button', { name: 'Plans and notes', exact: true })).toBeFocused();
  await openTasks(page);
  await expect(rules).toHaveValue('Keep this unsaved draft');
  expect((await saved(page)).scope.constraints).toEqual(['Preserve the public API']);
  await page.reload();
  await openTasks(page);
  await expect(rules).toHaveValue('Preserve the public API');
});

test('a change made in another window keeps what was typed and can be saved again', async ({
  page,
}) => {
  await freshSession(page);
  const tasks = await openTasks(page);
  const rules = page.getByLabel('Rules to keep, one per line', { exact: true });
  await rules.fill('A draft that must survive a conflict');
  // Another window saves first, so this page's copy of the project is out of date.
  await mutate(page, 'add_annotation', { kind: 'note', text: `From elsewhere ${Date.now()}` });
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(tasks.getByRole('alert')).toContainText('This changed in another window');
  await expect(rules).toHaveValue('A draft that must survive a conflict');
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(tasks.getByText('Saved.', { exact: true })).toBeVisible();
  expect((await saved(page)).scope.constraints).toEqual(['A draft that must survive a conflict']);
});

test('an experiment asks before it runs, says which explanation fits, and backs up a goal', async ({
  page,
}) => {
  const id = await freshSession(page);
  await page.request.patch(`/api/sessions/${id}`, {
    headers: { origin: new URL(page.url()).origin },
    data: { permissions: 'ask', mode: 'build' },
  });
  const work = await startFrom(page, 'Run an experiment');
  await work.getByRole('button', { name: /^Test two explanations/ }).click();
  const start = work.locator('form').getByRole('button', { name: 'Run it', exact: true });
  await expect(start).toBeDisabled();
  await page
    .getByLabel('Which command tells them apart?', { exact: true })
    .fill('printf smok-observed-evidence');
  await page
    .getByLabel('What could be going on, A', { exact: true })
    .fill('The command prints the expected marker');
  await page.getByLabel('Printed text for A', { exact: true }).fill('smok-observed-evidence');
  await page.getByLabel('What could be going on, B', { exact: true }).fill('The command fails');
  await start.click();

  // The question is answered on the page itself.
  const ask = work.getByRole('region', { name: 'Permission requested' });
  await expect(ask).toContainText('printf smok-observed-evidence');
  await expect(start).toBeDisabled();
  await ask.getByRole('button', { name: 'Run it', exact: true }).click();
  const results = work.getByRole('region', { name: 'Results in this task' });
  await expect(results).toContainText('Result recorded');
  await expect(results).toContainText(
    'The result fits explanation A: The command prints the expected marker',
  );
  await expect(results).toContainText('smok-observed-evidence');
  await expect(start).toBeEnabled();
  const snapshot = await saved(page);
  const run = snapshot.runs.find((item: any) => item.session_id === id);
  expect(run).toMatchObject({
    status: 'measured',
    result: { supported_prediction: 0, result: { exit_code: 0 } },
  });
  expect(snapshot.tasks.find((task: any) => task.id === run.task_id).status).toBe('measured');

  await mutate(page, 'add_outcome', {
    title: 'The marker is observable',
    paths: [],
    checks: ['printf smok-observed-evidence'],
  });
  await backToChat(page);
  const review = await openReview(page, 'Checks');
  const goal = review
    .getByRole('region', { name: 'What this work should do' })
    .getByRole('listitem')
    .filter({ hasText: 'The marker is observable' });
  await goal.getByText('printf smok-observed-evidence', { exact: true }).click();
  await expect(goal.locator('pre')).toContainText('smok-observed-evidence');
  await goal.getByRole('button', { name: 'Open the experiment', exact: true }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Run an experiment' })).toBeVisible();
  await expect(page.locator(`#run-${run.id}`)).toBeInViewport();
});

test('an experiment that was not allowed says so and keeps the tasks behind it waiting', async ({
  page,
}) => {
  const session = await freshSession(page);
  const headers = { origin: new URL(page.url()).origin };
  await page.request.patch(`/api/sessions/${session}`, {
    headers,
    data: { permissions: 'ask', mode: 'build' },
  });
  const response = await page.request.post('/api/workbench/run', {
    headers,
    data: { session_id: session, kind: 'promise', data: { command: 'printf declined-check' } },
  });
  expect(response.ok()).toBe(true);
  const run = await response.json();
  const ask = page.getByRole('region', { name: 'Permission requested' });
  await ask.getByRole('button', { name: 'Don’t run it', exact: true }).click();
  await startFrom(page, 'Run an experiment');
  const results = workPage(page).getByRole('region', { name: 'Results in this task' });
  await expect(results).toContainText('Not allowed');
  await expect(page.locator(`#run-${run.id}`)).toContainText(
    'It was not allowed, so the command did not run.',
  );
  const title = `After denied check ${Date.now()}`;
  const state = await mutate(page, 'create_task', { title, dependencies: [run.task_id] });
  expect(state.tasks.find((task: { id: string }) => task.id === run.task_id).status).toBe('denied');
  await backToChat(page);
  await openTasks(page);
  await expect(
    page.getByRole('button', { name: `Continue ${title} in the open task`, exact: true }),
  ).toBeDisabled();
  await expect(taskRow(page, title)).toContainText('Waits for');
});

test('a question goes to another model only as the text that was read', async ({ page }) => {
  const id = await freshSession(page);
  const requests: any[] = [];
  const taskTitle = `Consultation task ${Date.now()}`;
  const state = await mutate(page, 'create_task', { title: taskTitle });
  const taskId = state.tasks.find((task: any) => task.title === taskTitle).id;
  let prepared: any;
  await page.route('**/api/workbench/handoff', async (route) => {
    prepared = route.request().postDataJSON();
    await route.continue();
  });
  await page.route('**/api/workbench/continue', async (route) => {
    requests.push(route.request().postDataJSON());
    await route.fulfill({ status: 202, json: { session_id: id, status: 'running' } });
  });
  const work = await startFrom(page, 'Get a second opinion');
  await page
    .getByLabel('What do you want to know?', { exact: true })
    .fill('For input 2, the function returns 3. Explain the smallest correction.');
  await page.getByRole('radio', { name: /^Only what I send/ }).check();
  const files = page.getByLabel('Files to include, one per line (optional)', { exact: true });
  await files.fill('hello.py\nmissing.py');
  await page.getByLabel('The task it belongs to (optional)', { exact: true }).selectOption(taskId);
  await page.getByRole('button', { name: 'Show me the message', exact: true }).click();
  const message = page.getByLabel('The exact message', { exact: true });
  await expect(message).toHaveValue(/hello\.py/);
  expect(prepared).toMatchObject({ task_id: taskId, purpose: 'consultation' });
  await expect(work.getByText('Left out', { exact: true })).toBeVisible();
  const model = work.getByLabel('Model', { exact: true });
  const models = await model
    .locator('option')
    .evaluateAll((items) => items.map((item) => (item as HTMLOptionElement).value).filter(Boolean));
  expect(models.length).toBeGreaterThan(0);
  const read = work.getByRole('checkbox', { name: /^I have read this message/ });
  const send = work.getByRole('button', { name: 'Ask', exact: true });
  await read.check();
  await expect(send).toBeDisabled();
  await expect(work.getByText('Choose a model.', { exact: true })).toBeVisible();
  await model.selectOption(models[0]);
  // Choosing where it goes is a change that has to be looked at again.
  await expect(read).not.toBeChecked();
  await expect(send).toBeDisabled();
  await message.fill('x'.repeat(100001));
  await read.check();
  await expect(send).toBeDisabled();
  await expect(work.getByText(/^100,001 of 100,000 characters/)).toBeVisible();
  await message.fill('Only this edited, synthetic example.');
  await expect(read).not.toBeChecked();
  expect(requests).toHaveLength(0);
  await read.check();
  await send.click();
  await expect.poll(() => requests.length).toBe(1);
  expect(requests[0]).toMatchObject({
    session_id: id,
    task_id: taskId,
    engine: 'consultation',
    model: models[0],
    prompt: 'Only this edited, synthetic example.',
    allow_api_billing: false,
  });
  // It is no longer the message the server prepared, so it must not claim to be.
  expect(requests[0]).not.toHaveProperty('packet_digest');
});

test('a hand-off names where it goes, and changing the form means reading it again', async ({
  page,
}) => {
  const id = await freshSession(page);
  const requests: any[] = [];
  await page.route('**/api/workbench/continue', async (route) => {
    requests.push(route.request().postDataJSON());
    await route.fulfill({ status: 202, json: { session_id: id, status: 'running' } });
  });
  const work = await startFrom(page, 'Hand off');
  await page.getByLabel('What should happen next?', { exact: true }).fill('Finish the repair.');
  const show = page.getByRole('button', { name: 'Show me the message', exact: true });
  await show.click();
  const message = page.getByLabel('The exact message', { exact: true });
  await expect(message).toHaveValue(/Finish the repair\./);
  await page
    .getByLabel('Files to send along, one per line (optional)', { exact: true })
    .fill('hello.py');
  await expect(message).toHaveCount(0);
  await show.click();
  await expect(work.getByText('It includes 1 file: hello.py.', { exact: true })).toBeVisible();
  const read = work.getByRole('checkbox', {
    name: 'I have read this message, and it may go to Codex.',
    exact: true,
  });
  const send = work.getByRole('button', { name: 'Send to Codex', exact: true });
  await read.check();
  await expect(send).toBeDisabled();
  await work.getByLabel('Model', { exact: true }).fill('codex-fixture');
  await expect(read).not.toBeChecked();
  await expect(work.getByLabel('What it may do', { exact: true })).toHaveValue('read-only');
  await read.check();
  await send.click();
  await expect.poll(() => requests.length).toBe(1);
  expect(requests[0]).toMatchObject({
    engine: 'codex',
    model: 'codex-fixture',
    permission: 'read-only',
    seconds: 300,
    allow_api_billing: false,
  });
  expect(requests[0].packet_digest).toBeTruthy();
});

test('another app asks in the task, can be stopped, and its pictures stay readable', async ({
  page,
}) => {
  const id = await freshSession(page);
  const base = await saved(page);
  let run: any = {
    id: 'run-fixture',
    kind: 'handoff',
    engine: 'codex',
    session_id: id,
    status: 'running',
    owned: true,
    native_id: 'native-fixture',
    pending: [
      { id: 'approval-fixture', reason: 'Read the selected file', command: 'cat hello.py' },
    ],
  };
  let annotation: any;
  await page.route('**/api/workbench', (route) => {
    if (route.request().method() === 'POST') annotation = route.request().postDataJSON();
    return route.fulfill({ json: { ...base, runs: [run] } });
  });
  let approval: any;
  await page.route('**/api/connections/runs/native-fixture/approvals', async (route) => {
    approval = route.request().postDataJSON();
    run = { ...run, pending: [] };
    await route.fulfill({ json: { status: 'running' } });
  });
  await page.route('**/api/workbench/runs/run-fixture/cancel', async (route) => {
    expect(route.request().method()).toBe('POST');
    run = { ...run, status: 'cancelled', owned: false };
    await route.fulfill({ json: run });
  });
  await page.reload();
  const ask = page.getByRole('region', { name: 'Codex asks for permission', exact: true });
  await expect(ask).toContainText('cat hello.py');
  await ask.getByRole('button', { name: 'Run it', exact: true }).click();
  await expect(ask).toHaveCount(0);
  expect(approval).toEqual({ approval_id: 'approval-fixture', decision: 'accept' });

  // The chat says that it is still going, and leads to it.
  await page.getByRole('button', { name: 'Watch it', exact: true }).click();
  const work = workPage(page);
  await expect(page.getByRole('heading', { level: 1, name: 'Hand off' })).toBeVisible();
  await work.getByRole('button', { name: 'Stop it', exact: true }).click();
  await expect(work.getByRole('region', { name: 'Handed off from this task' })).toContainText(
    'Stopped',
  );
  await backToChat(page);
  const png =
    'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2ioAAAAASUVORK5CYII=';
  run = {
    ...run,
    kind: 'browser',
    status: 'completed',
    result: {
      status: 'passed',
      runs: [
        {
          url: 'http://127.0.0.1:3000',
          status: 'passed',
          visible_text: 'Save complete',
          screenshot: png,
          viewport: { width: 100, height: 100 },
          elements: [
            {
              selector: '#save',
              tag: 'button',
              text: 'Save',
              rect: { x: 0, y: 0, width: 100, height: 100 },
              source_hint: { value: 'src/Save.tsx', verified: false },
            },
          ],
        },
      ],
      test_source: 'def test_recording(page):\n    page.goto("http://127.0.0.1:3000")\n',
    },
  };
  await startFrom(page, 'Run an experiment');
  await expect(
    page.getByRole('img', { name: 'Picture of http://127.0.0.1:3000', exact: true }),
  ).toBeVisible();
  await page
    .getByRole('button', { name: 'Look closer at http://127.0.0.1:3000', exact: true })
    .click();
  await expect(work.getByText(/That is not\s+confirmed/)).toBeVisible();
  await page
    .getByLabel('What should change here?', { exact: true })
    .fill('Keep this button visible after saving.');
  await page.getByRole('button', { name: 'Save note', exact: true }).click();
  await expect(work.getByText('Saved under Plans and notes.', { exact: true })).toBeVisible();
  expect(annotation.operation).toBe('add_annotation');
  expect(annotation.data.text).toContain('Selector: #save');
  expect(annotation.data.text).toContain('Keep this button visible after saving.');
  expect(annotation.data).not.toHaveProperty('path');
  await work.getByText('Everything that was recorded', { exact: true }).click();
  await expect(work.locator('#run-run-fixture pre').last()).not.toContainText('iVBORw0KGgo');
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Download it as a test', exact: true }).click();
  expect((await download).suggestedFilename()).toBe('smok-recorded-ui-test.py');
});

test('a long silence is mentioned while Smok works, and never before', async ({ page }) => {
  // Before the page starts its timers, so that moving the clock also runs them.
  await page.clock.install();
  const session = await liveSession(page);
  session.start('Inspect the fixture.');
  const activity = page.locator('.run-activity');
  await expect(activity).toBeVisible();
  await page.clock.fastForward(60_000);
  await expect(page.getByText(/^Nothing new for/)).toHaveCount(0);
  await page.clock.fastForward(35_000);
  await expect(page.locator('.activity-silent')).toContainText(
    'Nothing new for over a minute. It may still be working',
  );
  session.emit('text_delta', { text: 'Here it is.' });
  await page.clock.fastForward(2_000);
  await expect(page.getByText(/^Nothing new for/)).toHaveCount(0);
  session.finish();
});

test('a goal shows only its own files and its own task’s results, also on a phone', async ({
  page,
}) => {
  await freshSession(page);
  await mutate(page, 'add_outcome', {
    title: 'A clear persistence failure',
    paths: ['hello.py'],
    checks: ['printf inspect-state'],
  });
  const taskTitle = `Different task ${Date.now()}`;
  const state = await mutate(page, 'create_task', { title: taskTitle });
  const taskId = state.tasks.find((task: any) => task.title === taskTitle).id;
  await mutate(page, 'add_outcome', {
    title: 'Requires its own task evidence',
    task_id: taskId,
    paths: [],
    checks: ['printf inspect-state'],
  });
  await page.route('**/api/sessions/*/verification', (route) =>
    route.fulfill({
      json: {
        checkpoint: 1,
        task_id: 'another-task-receipt',
        changed_files: ['hello.py'],
        diff: '--- a/hello.py\n+++ b/hello.py\n@@ -1 +1 @@\n-before\n+after\n--- a/other.py\n+++ b/other.py\n@@ -1 +1 @@\n-before\n+unrelated change\n',
        completion: 'completed',
        checks: [{ command: 'printf inspect-state', ok: true, output: 'Recorded check output' }],
        final_bytes_verified: false,
        detail: 'The final bytes have not been checked.',
        busy: false,
      },
    }),
  );
  await page.setViewportSize({ width: 390, height: 844 });
  const review = await openReview(page, 'Checks');
  const goals = review.getByRole('region', { name: 'What this work should do' });
  const goal = (title: string) => goals.getByRole('listitem').filter({ hasText: title }).last();
  const own = goal('A clear persistence failure');
  await own.getByText('Changes in its file', { exact: true }).click();
  await expect(own).toContainText('after');
  await expect(own).not.toContainText('unrelated change');
  await own.getByText('printf inspect-state', { exact: true }).click();
  await expect(own).toContainText('Recorded check output');
  const other = goal('Requires its own task evidence');
  await expect(other).toContainText(`For “${taskTitle}”`);
  await expect(other).toContainText('Not run');
  await other.getByText('printf inspect-state', { exact: true }).click();
  await expect(other).toContainText('It has not been run for this yet.');
  await expect(other).not.toContainText('Recorded check output');
  expect(await review.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);
});

test('a check the project keeps can be added, run again and removed', async ({ page }) => {
  const id = await freshSession(page);
  await page.request.patch(`/api/sessions/${id}`, {
    headers: { origin: new URL(page.url()).origin },
    data: { permissions: 'ask', mode: 'build' },
  });
  const title = `The greeting stays ${Date.now()}`;
  const review = await openReview(page, 'Checks');
  const kept = review.getByRole('region', { name: 'Checks this project keeps' });
  await kept.getByText('Add a check', { exact: true }).click();
  await kept.getByLabel('What has to stay true?', { exact: true }).fill(title);
  await kept.getByLabel('Which command shows it?', { exact: true }).fill('printf still-here');
  await kept.getByRole('button', { name: 'Keep this check', exact: true }).click();
  const row = kept.getByRole('listitem').filter({ hasText: title });
  await expect(row).toContainText('Not run yet');
  await row.getByRole('button', { name: `Run ${title} now`, exact: true }).click();
  const ask = page.getByRole('region', { name: 'Permission requested' });
  await ask.getByRole('button', { name: 'Run it', exact: true }).click();
  await expect(row).toContainText('Passed');
  await row.getByText('What it printed', { exact: true }).click();
  await expect(row.locator('pre')).toHaveText(/still-here/);
  await expect(row.getByRole('button', { name: `Run ${title} again`, exact: true })).toBeEnabled();
  await row.getByRole('button', { name: `Remove ${title}`, exact: true }).click();
  await row.getByRole('button', { name: 'Remove it', exact: true }).click();
  await expect(row).toHaveCount(0);
});

test('a question from Smok waits above the message box and can be put off', async ({ page }) => {
  const id = await freshSession(page);
  const base = await saved(page);
  const task = { id: 'asked-task', title: 'Save sessions', status: 'planned', dependencies: [] };
  let resolution: string | null = null;
  let answered: any;
  await page.route('**/api/workbench', (route) => {
    if (route.request().method() === 'POST') {
      answered = route.request().postDataJSON();
      resolution = answered.data.resolution;
    }
    return route.fulfill({
      json: {
        ...base,
        tasks: [{ ...task, steps: [], session_id: id }],
        decisions: [
          {
            id: 'where',
            title: 'Where should saved sessions live?',
            options: ['In the project', 'At home'],
            resolution,
            source: 'model',
            task_id: task.id,
          },
        ],
      },
    });
  });
  await page.reload();
  const card = page.getByRole('region', { name: 'Smok has a question', exact: true });
  await expect(card).toContainText('Where should saved sessions live?');
  await card.getByRole('button', { name: 'Not now', exact: true }).click();
  await expect(card).toHaveCount(0);
  // It is put off, not lost.
  const tasks = await openTasks(page);
  await tasks.getByRole('button', { name: 'At home', exact: true }).click();
  await expect(tasks.getByText('Nothing is waiting for an answer.', { exact: true })).toBeVisible();
  expect(answered).toMatchObject({
    operation: 'resolve_decision',
    data: { id: 'where', resolution: 'At home' },
  });
});

test('the + menu works by keyboard, mentions a file and leaves a running turn alone', async ({
  page,
}) => {
  const session = await liveSession(page);
  const stops: string[] = [];
  await page.route(`**/api/sessions/${session.id}/stop`, async (route) => {
    stops.push(route.request().method());
    await route.fulfill({ json: { stopped: true } });
  });
  const plus = page.getByRole('button', { name: 'More ways to start', exact: true });
  const composer = page.getByRole('textbox', { name: 'Message Smok' });
  const item = (name: string) => page.getByRole('menuitem', { name, exact: true });
  await plus.focus();
  await page.keyboard.press('Enter');
  await expect(item('Add an image')).toBeFocused();
  await expect(plus).toHaveAttribute('aria-expanded', 'true');
  await page.keyboard.press('ArrowUp');
  await expect(item('Hand off')).toBeFocused();
  await page.keyboard.press('Home');
  await page.keyboard.press('ArrowDown');
  await expect(item('Mention a file')).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(composer).toBeFocused();
  await expect(composer).toHaveValue('@');
  await composer.fill('');

  session.start('Count the files.');
  await expect(page.getByRole('button', { name: 'Stop', exact: true })).toBeVisible();
  await plus.click();
  await expect(page.getByRole('menu')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('menu')).toHaveCount(0);
  await expect(plus).toBeFocused();
  // A page can be looked at while Smok works, and has its own way to stop it.
  const work = await startFrom(page, 'Compare two models');
  await expect(work.getByRole('button', { name: 'Compare them', exact: true })).toBeDisabled();
  await expect(work.getByRole('button', { name: 'Stop', exact: true })).toBeVisible();
  expect(stops).toEqual([]);
  await work.getByRole('button', { name: 'Stop', exact: true }).click();
  await expect.poll(() => stops).toEqual(['POST']);
  session.finish('cancelled');
  await backToChat(page);
  await expect(plus).toBeFocused();
});
