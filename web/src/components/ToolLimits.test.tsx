// @vitest-environment happy-dom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ToolLimits } from './ToolLimits';

let host: HTMLElement;
let root: Root;
const onRestore = vi.fn(async () => {});
const show = (toolSet?: string, model = 'ollama/gemma4:26b', disabled = false) =>
  act(() => root.render(<ToolLimits {...{ model, toolSet, disabled, onRestore }} />));
const button = (name: string) =>
  [...host.querySelectorAll('button')].find((b) =>
    [b.textContent, b.getAttribute('aria-label')].includes(name),
  )!;

beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  host = document.body.appendChild(document.createElement('div'));
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  onRestore.mockReset();
  vi.unstubAllGlobals();
});

it('says nothing when every tool is available or the settings are unknown', () => {
  show('full');
  expect(host.innerHTML).toBe('');
  show(undefined);
  expect(host.innerHTML).toBe('');
});

it('names what each reduced tool set leaves out', () => {
  show('minimal');
  expect(host.textContent).toContain(
    'Search, extension, MCP and team tools are off in the settings for gemma4:26b.',
  );
  show('coding');
  expect(host.textContent).toContain('Extension, MCP and team tools are off');
  expect(host.textContent).not.toContain('Search');
});

it('stays dismissed for that model only', () => {
  show('minimal');
  act(() => button('Dismiss tools notice').click());
  expect(host.innerHTML).toBe('');
  show(undefined);
  show('minimal', 'ollama/other');
  expect(host.textContent).toContain('other');
  show('minimal');
  expect(host.innerHTML).toBe('');
});

it('saves once, and waits while a turn is running', async () => {
  show('minimal', undefined, true);
  expect(button('Use all tools').disabled).toBe(true);
  let finish = () => {};
  onRestore.mockImplementation(() => new Promise<void>((resolve) => (finish = resolve)));
  show('minimal');
  act(() => button('Use all tools').click());
  expect(button('Saving…').disabled).toBe(true);
  await act(async () => finish());
  expect(button('Use all tools').disabled).toBe(false);
  expect(onRestore).toHaveBeenCalledTimes(1);
});
