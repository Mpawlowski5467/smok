import { describe, expect, it } from 'vitest';
import { toolActivity, toolArguments, toolDetail } from './activity';

describe('toolArguments', () => {
  it('parses JSON text and accepts an object as it is', () => {
    expect(toolArguments('{"path":"a.py"}')).toEqual({ path: 'a.py' });
    expect(toolArguments({ path: 'a.py' })).toEqual({ path: 'a.py' });
  });

  it.each([
    ['partial JSON', '{"path":"a.p'],
    ['empty text', ''],
    ['a JSON list', '["a.py"]'],
    ['a JSON scalar', '42'],
    ['JSON null', 'null'],
    ['nothing', undefined],
    ['a number', 7],
    ['a list', ['a.py']],
  ])('treats %s as no arguments', (_, value) => {
    expect(toolArguments(value)).toEqual({});
  });
});

describe('toolDetail', () => {
  const detail = (args: unknown) => toolDetail({ name: 'tool', arguments: args });

  it('shows the file a tool works on', () => {
    expect(detail('{"path":"src/app.py","offset":1}')).toBe('src/app.py');
    expect(detail({ file_path: 'src/app.py' })).toBe('src/app.py');
  });

  it('shows the first line of a command', () => {
    expect(detail('{"command":"pytest -q","timeout_seconds":30}')).toBe('pytest -q');
    expect(detail({ command: 'set -e\nnpm test\n' })).toBe('set -e …');
  });

  it('shows what a search looks for and where', () => {
    expect(detail('{"pattern":"TODO","path":"src"}')).toBe('TODO in src');
    expect(detail('{"pattern":"*.ts"}')).toBe('*.ts');
    expect(detail('{"query":"retry policy"}')).toBe('retry policy');
  });

  it('prefers the command when a tool names both a command and a path', () => {
    expect(detail({ command: 'ls', path: 'src' })).toBe('ls');
  });

  it('is empty when no argument describes the call', () => {
    expect(detail('{"items":[{"id":"1"}]}')).toBe('');
    expect(detail('{"path":7,"command":null}')).toBe('');
    expect(detail('{"path":"   "}')).toBe('');
    expect(detail('not json')).toBe('');
    expect(toolDetail({})).toBe('');
  });

  it('shortens a very long value', () => {
    const value = detail({ command: 'x'.repeat(500) });
    expect(value).toHaveLength(180);
    expect(value.endsWith('…')).toBe(true);
  });
});

describe('toolActivity', () => {
  it('describes known tools in plain words with their detail', () => {
    expect(toolActivity({ name: 'read_file', arguments: '{"path":"hello.py"}' })).toEqual({
      label: 'Reading a file',
      detail: 'hello.py',
    });
  });

  it('falls back to the tool name', () => {
    expect(toolActivity({ name: 'lsp_definition', arguments: '{' })).toEqual({
      label: 'lsp definition',
      detail: '',
    });
    expect(toolActivity({})).toEqual({ label: 'Tool', detail: '' });
  });
});
