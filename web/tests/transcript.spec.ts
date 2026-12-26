import { expect, test } from '@playwright/test';
import { liveSession, releaseIdleSessions } from './support/live-session';

test.afterEach(async ({ page }) => releaseIdleSessions(page));

const answer = [
  'Here is the helper:',
  '',
  '```python',
  'def greet(name):',
  '    # <img src=x onerror="window.injected = true">',
  '    return f"Hello, {name}"',
  '```',
  '',
  'And a block without a language:',
  '',
  '```',
  'plain <b>text</b>',
  '```',
].join('\n');

test('code blocks are highlighted from a lazy chunk and copy exactly what they show', async ({
  page,
  context,
}, testInfo) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  const scripts: string[] = [];
  page.on('response', (response) => {
    if (response.url().endsWith('.js')) scripts.push(response.url());
  });
  const session = await liveSession(page);
  const beforeCode = scripts.length;
  session.start('Write a greeting helper.');
  session.emit('text_delta', { text: answer });
  session.finish();

  const block = page.locator('.code-block').first();
  await expect(block.locator('.code-block-bar')).toContainText('python');
  await expect(block).toHaveAttribute('data-highlighted', 'true');
  await expect(block.locator('.hljs-keyword').first()).toHaveText('def');
  await expect(block.locator('.hljs-comment')).toContainText('<img src=x onerror=');
  // The grammars arrive only once a block needs them, and markup in code stays text.
  expect(scripts.length).toBeGreaterThan(beforeCode);
  await expect(block.locator('img')).toHaveCount(0);
  expect(await page.evaluate(() => (window as any).injected)).toBeUndefined();

  await block.getByRole('button', { name: 'Copy code', exact: true }).click();
  await expect(block.getByRole('status')).toHaveText('Copied');
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
    'def greet(name):\n    # <img src=x onerror="window.injected = true">\n    return f"Hello, {name}"',
  );

  const plain = page.locator('.code-block').nth(1);
  await expect(plain.locator('.code-block-bar')).toContainText('text');
  await expect(plain.locator('code')).toHaveText('plain <b>text</b>');
  await expect(plain).not.toHaveAttribute('data-highlighted', 'true');
  await expect(plain.locator('b')).toHaveCount(0);

  const message = page.locator('.assistant-message').first();
  await message.hover();
  await message.getByRole('button', { name: 'Copy message', exact: true }).click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(answer);
  await page.screenshot({
    path: testInfo.outputPath('code-block-desktop.png'),
    fullPage: true,
    animations: 'disabled',
  });
});

test('a streaming answer keeps its code block and offers no copy until it is finished', async ({
  page,
}) => {
  const session = await liveSession(page);
  session.start('Stream some code.');
  session.emit('text_delta', { text: 'Working on it:\n\n```ts\nconst answer' });
  const block = page.locator('.code-block');
  await expect(block.locator('code')).toHaveText('const answer');
  const node = await block.locator('pre').elementHandle();
  session.emit('text_delta', { text: ' = 42;\n```\n' });
  await expect(block.locator('code')).toHaveText('const answer = 42;');
  await expect(block.locator('.hljs-number')).toHaveText('42');
  // The same element is updated in place instead of being replaced on each token.
  expect(await node!.evaluate((element) => element.isConnected)).toBe(true);
  await expect(page.getByRole('button', { name: 'Copy message', exact: true })).toHaveCount(0);
  session.finish();
  await expect(page.getByRole('button', { name: 'Copy message', exact: true })).toHaveCount(1);
});

test('tool rows name their file, command or search beside the tool', async ({ page }, testInfo) => {
  const session = await liveSession(page);
  session.start('Look around.');
  session.emit('tool_call', {
    id: 't1',
    name: 'read_file',
    arguments: '{"path":"src/app/main.py"}',
  });
  session.emit('tool_result', { id: 't1', content: 'print("hi")', is_error: false });
  session.emit('tool_call', {
    id: 't2',
    name: 'run_shell',
    arguments: JSON.stringify({ command: 'pytest -q tests/test_main.py\necho done' }),
  });
  session.emit('tool_call', {
    id: 't3',
    name: 'grep',
    arguments: '{"pattern":"TODO","path":"src"}',
  });
  session.emit('tool_call', { id: 't4', name: 'edit_file', arguments: '{"path":"src/app/ma' });
  const rows = page.locator('.tool-call > summary');
  await expect(rows).toHaveCount(4);
  // Several steps are told in one line, which opens into all of them.
  await expect(rows.nth(0)).toBeHidden();
  await page.locator('.step-summary').click();
  await expect(rows.nth(0)).toBeVisible();
  await expect(rows.nth(0).locator('.tool-name')).toHaveText('Read');
  await expect(rows.nth(0).locator('.tool-detail')).toHaveText('src/app/main.py');
  await expect(rows.nth(0).locator('.tool-status')).toContainText('Done');
  await expect(rows.nth(1).locator('.tool-detail')).toHaveText('pytest -q tests/test_main.py …');
  await expect(rows.nth(2).locator('.tool-detail')).toHaveText('TODO in src');
  // Arguments that are not complete JSON say only what kind of step it is.
  await expect(rows.nth(3).locator('.tool-name')).toHaveText('Changing');
  await expect(rows.nth(3).locator('.tool-detail')).toHaveText('a file');
  await page.screenshot({
    path: testInfo.outputPath('tool-summaries-desktop.png'),
    fullPage: true,
    animations: 'disabled',
  });
  // A long path is cut with an ellipsis instead of pushing the rest off a phone screen.
  session.emit('tool_call', {
    id: 't5',
    name: 'read_file',
    arguments: JSON.stringify({ path: 'src/' + 'deeply/nested/'.repeat(12) + 'module.py' }),
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(rows.nth(4).locator('.tool-state-icon')).toBeInViewport();
  await expect(rows.nth(4).locator('.tool-chevron')).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true,
  );
});
