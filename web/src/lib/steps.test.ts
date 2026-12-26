import { describe, expect, it } from 'vitest';
import { stepsSummary, stepWords, toolArguments, toolDetail } from './steps';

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

describe('stepWords', () => {
  const read = { name: 'read_file', arguments: '{"path":"hello.py"}' };

  it('says the same step before, during and after it', () => {
    expect(stepWords(read, 'plan')).toEqual({ verb: 'Read', detail: 'hello.py' });
    expect(stepWords(read, 'now')).toEqual({ verb: 'Reading', detail: 'hello.py' });
    expect(stepWords({ name: 'run_shell', arguments: { command: 'ls' } }, 'done')).toEqual({
      verb: 'Ran',
      detail: 'ls',
    });
  });

  it('names the whole project instead of a dot', () => {
    expect(stepWords({ name: 'list_dir', arguments: '{"path":"."}' }, 'done')).toEqual({
      verb: 'Looked through',
      detail: 'the project',
    });
  });

  it('still says something when the arguments are missing', () => {
    expect(stepWords({ name: 'edit_file', arguments: '{' }, 'now')).toEqual({
      verb: 'Changing',
      detail: 'a file',
    });
    expect(stepWords({ name: 'lsp_definition' }, 'now')).toEqual({
      verb: 'Using lsp definition',
      detail: '',
    });
    expect(stepWords({}, 'done')).toEqual({ verb: 'Used a tool', detail: '' });
  });
});

describe('stepsSummary', () => {
  const call = (name: string, args = {}) => ({ name, arguments: JSON.stringify(args) });

  it('counts each kind once per file', () => {
    expect(
      stepsSummary([
        call('read_file', { path: 'a.py' }),
        call('read_file', { path: 'a.py', offset: 90 }),
        call('read_file', { path: 'b.py' }),
        call('grep', { pattern: 'total' }),
        call('edit_file', { path: 'a.py' }),
      ]),
    ).toBe('Read 2 files, ran 1 search and changed 1 file');
  });

  it('is one short phrase for one kind', () => {
    expect(stepsSummary([call('run_shell', { command: 'ls' })])).toBe('Ran 1 command');
    expect(stepsSummary([call('mcp__a'), call('mcp__b')])).toBe('Used 2 other tools');
    expect(stepsSummary([])).toBe('');
  });
});
