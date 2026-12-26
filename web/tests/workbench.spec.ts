import { expect, test, type Page } from '@playwright/test';

async function freshSession(page: Page) {
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toBeVisible();
  const previous = await page.locator('.session-row.selected').getAttribute('data-session-id');
  await page.getByRole('button', { name: 'New session', exact: true }).click();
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

test('planning is durable, dependency readiness is visible, and polling preserves unsaved drafts', async ({
  page,
}) => {
  await freshSession(page);
  const suffix = Date.now();
  const parent = `Inspect persistence ${suffix}`;
  const child = `Repair persistence ${suffix}`;
  await page.getByRole('button', { name: 'Open workbench', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Task map', exact: true })).toBeVisible();
  await page.getByRole('radio', { name: 'Repair + cleanup' }).check();
  await page
    .getByLabel('Scope constraints, one per line', { exact: true })
    .fill('Preserve the public API');
  await page.getByRole('button', { name: 'Save scope', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('Saved in this project.');
  const addTask = page
    .locator('details.wb-add')
    .filter({ has: page.locator('summary', { hasText: /^Add a task$/ }) });
  if (!(await addTask.evaluate((element) => (element as HTMLDetailsElement).open)))
    await addTask.locator('summary').click();
  await page.getByLabel('Task title', { exact: true }).fill(parent);
  await page
    .getByLabel('Steps, one per line', { exact: true })
    .fill('Read the save path\nInspect restore behavior');
  await page.getByRole('button', { name: 'Add task', exact: true }).click();
  await expect(page.getByLabel(`Status for ${parent}`, { exact: true })).toBeVisible();
  await page.getByLabel('Task title', { exact: true }).fill(child);
  await addTask.getByRole('checkbox', { name: parent, exact: true }).check();
  await page.getByRole('button', { name: 'Add task', exact: true }).click();
  const childCard = page
    .locator('.wb-task')
    .filter({ has: page.locator('.wb-task-heading strong', { hasText: child }) });
  await expect(childCard.getByRole('button', { name: 'Continue', exact: true })).toBeDisabled();
  await expect(childCard.getByRole('link', { name: parent, exact: true })).toBeVisible();
  await page.getByLabel(`Status for ${parent}`, { exact: true }).selectOption('completed');
  await expect(childCard.getByRole('button', { name: 'Continue', exact: true })).toBeEnabled();
  await page
    .getByLabel('Scope constraints, one per line', { exact: true })
    .fill('Keep this unsaved draft');
  await page.getByRole('button', { name: 'Refresh workbench', exact: true }).click();
  await expect(page.getByLabel('Scope constraints, one per line', { exact: true })).toHaveValue(
    'Keep this unsaved draft',
  );
  await page.getByRole('tab', { name: 'Lab', exact: true }).click();
  await page.getByRole('tab', { name: 'Plan', exact: true }).click();
  await expect(page.getByLabel('Scope constraints, one per line', { exact: true })).toHaveValue(
    'Keep this unsaved draft',
  );
  await page.screenshot({ path: '/tmp/smok-workbench-plan.png' });
  await page.getByRole('button', { name: 'Close dialog', exact: true }).click();
  await page.getByRole('button', { name: 'Open workbench', exact: true }).click();
  await expect(page.getByLabel('Scope constraints, one per line', { exact: true })).toHaveValue(
    'Preserve the public API',
  );
  await expect(page.getByLabel(`Status for ${parent}`, { exact: true })).toHaveValue('completed');
});

test('revision failures keep edited scope visible and allow an explicit retry', async ({
  page,
}) => {
  await freshSession(page);
  await page.getByRole('button', { name: 'Open workbench', exact: true }).click();
  await page
    .getByLabel('Scope constraints, one per line', { exact: true })
    .fill('A draft that must survive a conflict');
  let conflict = true;
  await page.route('**/api/workbench', async (route) => {
    if (route.request().method() === 'POST' && conflict) {
      conflict = false;
      return route.fulfill({
        status: 409,
        json: { detail: 'Workbench changed in another window. Reload before saving.' },
      });
    }
    await route.continue();
  });
  await page.getByRole('button', { name: 'Save scope', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('Workbench changed in another window');
  await expect(page.getByLabel('Scope constraints, one per line', { exact: true })).toHaveValue(
    'A draft that must survive a conflict',
  );
  await page.getByRole('button', { name: 'Save scope', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('Saved in this project.');
  const snapshot = await page.request.get('/api/workbench').then((response) => response.json());
  expect(snapshot.scope.constraints).toEqual(['A draft that must survive a conflict']);
});

test('a real hypothesis experiment exposes its approval and records observed evidence', async ({
  page,
}) => {
  const id = await freshSession(page);
  await page.request.patch(`/api/sessions/${id}`, {
    headers: { origin: new URL(page.url()).origin },
    data: { permissions: 'ask', mode: 'build' },
  });
  await page.getByRole('button', { name: 'Open workbench', exact: true }).click();
  await page.getByRole('tab', { name: 'Lab', exact: true }).click();
  await page.getByLabel('Check command', { exact: true }).fill('printf smok-observed-evidence');
  await page
    .getByLabel('Hypothesis A', { exact: true })
    .fill('The command prints the expected marker');
  await page
    .getByLabel('Expected output A (optional)', { exact: true })
    .fill('smok-observed-evidence');
  await page.getByLabel('Hypothesis B', { exact: true }).fill('The command fails');
  await page.getByRole('button', { name: 'Run experiment', exact: true }).click();
  await expect(
    page.getByRole('region', { name: 'Pending permissions', exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole('button', { name: 'Smok status: Needs your decision', exact: true }),
  ).toBeVisible();
  await expect(page.getByLabel('Hypothesis A', { exact: true })).toBeDisabled();
  await page.getByRole('button', { name: 'Allow once', exact: true }).click();
  await expect(page.locator('.wb-run').first()).toContainText('measured');
  await expect(page.locator('.wb-run').first()).toContainText(
    'Review them before marking the task complete.',
  );
  const measured = await page.request.get('/api/workbench').then((response) => response.json());
  const measuredRun = measured.runs.find((run: { session_id: string }) => run.session_id === id);
  expect(measuredRun.status).toBe('measured');
  expect(
    measured.tasks.find((task: { id: string }) => task.id === measuredRun.task_id).status,
  ).toBe('measured');
  await expect(page.getByLabel('Hypothesis A', { exact: true })).toBeEnabled();
  await page.locator('.wb-run').first().getByText('Inspect full evidence', { exact: true }).click();
  await expect(page.locator('.wb-run').first()).toContainText('smok-observed-evidence');
  const snapshot = await page.request.get('/api/workbench').then((response) => response.json());
  const run = snapshot.runs.find((item: any) => item.session_id === id);
  expect(run.result.supported_prediction).toBe(0);
  expect(run.result.result.exit_code).toBe(0);
  await mutate(page, 'add_outcome', {
    title: 'The marker is observable',
    paths: [],
    checks: ['printf smok-observed-evidence'],
  });
  await page.getByRole('button', { name: 'Refresh workbench', exact: true }).click();
  await page.getByRole('tab', { name: 'Review', exact: true }).click();
  const behavior = page
    .locator('.wb-card')
    .filter({ has: page.getByText('The marker is observable', { exact: true }) })
    .last();
  await behavior.locator('summary').click();
  await expect(
    behavior.getByRole('link', { name: 'Open lab receipt', exact: true }),
  ).toHaveAttribute('href', `#wb-run-${run.id}`);
  await expect(behavior).toContainText('smok-observed-evidence');
  await page.screenshot({ path: '/tmp/smok-workbench-lab.png' });
});

test('denied experiments stay denied and do not unlock dependent tasks', async ({ page }) => {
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
  await page.getByRole('button', { name: 'Open workbench', exact: true }).click();
  await page.getByRole('tab', { name: 'Lab', exact: true }).click();
  await expect(
    page.getByRole('region', { name: 'Pending permissions', exact: true }),
  ).toBeVisible();
  await page.getByRole('button', { name: 'Deny', exact: true }).click();
  const runCard = page.locator(`#wb-run-${run.id}`);
  await expect(runCard.locator('.wb-status-denied')).toHaveText('denied');
  await expect(runCard).toContainText('The requested check was not completed.');
  const title = `After denied check ${Date.now()}`;
  const state = await mutate(page, 'create_task', { title, dependencies: [run.task_id] });
  expect(state.tasks.find((task: { id: string }) => task.id === run.task_id).status).toBe('denied');
  await page.getByRole('button', { name: 'Refresh workbench', exact: true }).click();
  await page.getByRole('tab', { name: 'Plan', exact: true }).click();
  const child = page
    .locator('.wb-task')
    .filter({ has: page.locator('.wb-task-heading strong', { hasText: title }) });
  await expect(child.getByRole('button', { name: 'Continue', exact: true })).toBeDisabled();
  await expect(child).toContainText('waiting');
});

test('consultation previews exact files and only executes reviewed text to the selected profile', async ({
  page,
}) => {
  const id = await freshSession(page);
  const requests: any[] = [];
  const taskTitle = `Consultation task ${Date.now()}`;
  const state = await mutate(page, 'create_task', { title: taskTitle });
  const taskId = state.tasks.find((task: any) => task.title === taskTitle).id;
  let previewRequest: any;
  await page.route('**/api/workbench/handoff', async (route) => {
    previewRequest = route.request().postDataJSON();
    await route.continue();
  });
  await page.route('**/api/workbench/continue', async (route) => {
    requests.push(route.request().postDataJSON());
    await route.fulfill({ status: 202, json: { session_id: id, status: 'running' } });
  });
  await page.getByRole('button', { name: 'Open workbench', exact: true }).click();
  await page.getByRole('tab', { name: 'Handoff', exact: true }).click();
  await page.getByLabel('Continue task (optional)', { exact: true }).selectOption(taskId);
  await page.getByLabel('Packet purpose', { exact: true }).selectOption('consultation');
  await page
    .getByLabel('Selected file paths, one per line', { exact: true })
    .fill('hello.py\nmissing.py');
  await page
    .getByLabel('Synthetic example and focused question', { exact: true })
    .fill('For input 2, the function returns 3. Explain the smallest correction.');
  await page.getByRole('button', { name: 'Preview exact payload', exact: true }).click();
  await expect(page.getByLabel('Exact outgoing text', { exact: true })).toContainText('hello.py');
  expect(previewRequest.task_id).toBe(taskId);
  await expect(page.getByText('Excluded from this packet', { exact: true })).toBeVisible();
  await expect(page.getByLabel('Execution destination', { exact: true })).toHaveValue(
    'consultation',
  );
  expect(
    await page
      .getByLabel('Execution destination', { exact: true })
      .locator('option')
      .allTextContents(),
  ).toEqual(['Text-only model consultation']);
  const models = await page
    .getByLabel('Destination model', { exact: true })
    .locator('option')
    .evaluateAll((items) => items.map((item) => (item as HTMLOptionElement).value).filter(Boolean));
  expect(models.length).toBeGreaterThan(0);
  await page.getByLabel('Destination model', { exact: true }).selectOption(models[0]);
  await expect(
    page.getByRole('button', { name: 'Execute reviewed handoff', exact: true }),
  ).toBeDisabled();
  expect(requests).toHaveLength(0);
  await page.getByLabel('Exact outgoing text', { exact: true }).fill('x'.repeat(100001));
  await page
    .getByRole('checkbox', { name: 'I reviewed this payload and its destination.', exact: true })
    .check();
  await expect(
    page.getByRole('button', { name: 'Execute reviewed handoff', exact: true }),
  ).toBeDisabled();
  await expect(page.getByText('100,001 / 100,000 characters', { exact: true })).toBeVisible();
  await page
    .getByRole('checkbox', { name: 'I reviewed this payload and its destination.', exact: true })
    .check();
  await page
    .getByLabel('Exact outgoing text', { exact: true })
    .fill('Only this edited, synthetic example.');
  await expect(
    page.getByRole('checkbox', {
      name: 'I reviewed this payload and its destination.',
      exact: true,
    }),
  ).not.toBeChecked();
  await page
    .getByRole('checkbox', { name: 'I reviewed this payload and its destination.', exact: true })
    .check();
  await page.getByRole('button', { name: 'Execute reviewed handoff', exact: true }).click();
  await expect.poll(() => requests.length).toBe(1);
  expect(requests[0]).toMatchObject({
    session_id: id,
    task_id: taskId,
    engine: 'consultation',
    model: models[0],
    prompt: 'Only this edited, synthetic example.',
    allow_api_billing: false,
  });
  expect(requests[0]).not.toHaveProperty('packet_digest');
  await page.getByLabel('Selected file paths, one per line', { exact: true }).fill('hello.py');
  await expect(page.getByLabel('Exact outgoing text', { exact: true })).toHaveCount(0);
  await page.getByLabel('Packet purpose', { exact: true }).selectOption('handoff');
  await page.getByRole('button', { name: 'Preview exact payload', exact: true }).click();
  await page.getByLabel('Execution destination', { exact: true }).selectOption('codex');
  await page
    .getByRole('checkbox', { name: 'I reviewed this payload and its destination.', exact: true })
    .check();
  await expect(
    page.getByRole('button', { name: 'Execute reviewed handoff', exact: true }),
  ).toBeDisabled();
  await page.getByLabel('Destination model', { exact: true }).fill('codex-fixture');
  await page
    .getByRole('checkbox', { name: 'I reviewed this payload and its destination.', exact: true })
    .check();
  await expect(
    page.getByRole('button', { name: 'Execute reviewed handoff', exact: true }),
  ).toBeEnabled();
});

test('native approval and cancellation are routed to their owning runs and screenshots stay readable', async ({
  page,
}) => {
  // Before the page starts its timers, so that moving the clock also runs them.
  await page.clock.install();
  const id = await freshSession(page);
  const base = await page.request.get('/api/workbench').then((response) => response.json());
  let run: any = {
    id: 'run-fixture',
    kind: 'handoff',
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
  await page.getByRole('button', { name: 'Open workbench', exact: true }).click();
  await page.getByRole('button', { name: 'Allow once', exact: true }).click();
  expect(approval).toEqual({ approval_id: 'approval-fixture', decision: 'accept' });
  await expect(
    page.getByRole('button', { name: 'Smok status: Working', exact: true }),
  ).toBeVisible();
  await page.clock.fastForward(95000);
  await expect(
    page.getByRole('button', { name: 'Smok status: No recent activity', exact: true }),
  ).toBeVisible();
  await page.getByRole('button', { name: 'Refresh workbench', exact: true }).click();
  await expect(
    page.getByRole('button', { name: 'Smok status: No recent activity', exact: true }),
  ).toBeVisible();
  await page.clock.resume();
  await page.getByRole('tab', { name: 'Lab', exact: true }).click();
  await page.getByRole('button', { name: 'Stop run', exact: true }).click();
  await expect(page.locator('.wb-run')).toContainText('cancelled');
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
  await page.getByRole('button', { name: 'Refresh workbench', exact: true }).click();
  await expect(
    page.getByRole('img', { name: 'Captured page http://127.0.0.1:3000', exact: true }),
  ).toBeVisible();
  await page
    .getByRole('button', { name: 'Inspect captured page http://127.0.0.1:3000', exact: true })
    .click();
  await expect(
    page.getByText('Page-provided source hint, unverified:', { exact: false }),
  ).toBeVisible();
  await page
    .getByLabel('Capture note', { exact: true })
    .fill('Keep this button visible after saving.');
  await page.getByRole('button', { name: 'Attach capture note', exact: true }).click();
  expect(annotation.operation).toBe('add_annotation');
  expect(annotation.data.text).toContain('Selector: #save');
  expect(annotation.data.text).toContain('Keep this button visible after saving.');
  expect(annotation.data).not.toHaveProperty('path');
  await page.getByText('Inspect full evidence', { exact: true }).click();
  await expect(page.locator('.wb-run pre').last()).not.toContainText('iVBORw0KGgo');
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Download recorded browser test', exact: true }).click();
  expect((await download).suggestedFilename()).toBe('smok-recorded-ui-test.py');
});

test('behavior cards open their recorded diff and mobile controls stay within the dialog', async ({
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
  await page.getByRole('button', { name: 'Close context panel', exact: true }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: 'Open workbench', exact: true }).click();
  await page.getByRole('tab', { name: 'Review', exact: true }).click();
  const card = page
    .locator('.wb-card')
    .filter({ has: page.getByText('A clear persistence failure', { exact: true }) })
    .last();
  await card.getByRole('button', { name: 'hello.py', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'hello.py', exact: true })).toBeVisible();
  await card.locator('summary').click();
  await expect(card).toContainText('Recorded check output');
  await expect(page.getByLabel('Proposed changes', { exact: true })).toContainText('+after');
  await expect(page.getByLabel('Proposed changes', { exact: true })).not.toContainText(
    'unrelated change',
  );
  const linkedCard = page
    .locator('.wb-card')
    .filter({ has: page.getByText('Requires its own task evidence', { exact: true }) })
    .last();
  await expect(linkedCard).toContainText('no attributed receipt');
  await linkedCard.locator('summary').click();
  await expect(linkedCard).not.toContainText('Recorded check output');
  const fits = await page
    .getByRole('dialog')
    .evaluate((element) => element.scrollWidth <= element.clientWidth);
  expect(fits).toBe(true);
  await page.screenshot({ path: '/tmp/smok-workbench-mobile.png' });
});
