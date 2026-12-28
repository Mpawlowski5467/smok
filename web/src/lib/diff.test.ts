import { describe, expect, it } from 'vitest';
import {
  approvalDiffLimit,
  parseDiff,
  partialAcceptance,
  reviewableHunks,
  sameChange,
  splitHunks,
  unseenChange,
} from './diff';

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

describe('splitHunks', () => {
  it('separates the file header from each change group, in order', () => {
    const { header, hunks } = splitHunks(diff);
    expect(header).toBe('--- a/app.py\n+++ b/app.py');
    expect(hunks).toHaveLength(3);
    expect(hunks[0]).toBe('@@ -1,3 +1,3 @@\n import os\n-DEBUG = True\n+DEBUG = False\n ');
    expect(hunks[1].split('\n')[0]).toBe('@@ -20,2 +20,3 @@');
    expect(hunks[2]).toBe('@@ -40 +41 @@\n-print("bye")\n+print("goodbye")');
  });

  it('keeps every line of the diff', () => {
    const { header, hunks } = splitHunks(diff);
    expect([header, ...hunks].join('\n') + '\n').toBe(diff);
  });

  it('does not mistake changed content for a section header', () => {
    const tricky = '--- a/x\n+++ b/x\n@@ -1,2 +1,2 @@\n-@@ old marker\n+@@ new marker\n context';
    expect(splitHunks(tricky).hunks).toHaveLength(1);
  });

  it('returns no sections for an empty diff or one without sections', () => {
    expect(splitHunks('')).toEqual({ header: '', hunks: [] });
    expect(splitHunks('--- a/x\n+++ b/x').hunks).toEqual([]);
  });
});

describe('reviewableHunks', () => {
  it('offers the sections when the server counted the same number', () => {
    expect(reviewableHunks(diff, 3)).toHaveLength(3);
  });

  it('offers nothing for a single change', () => {
    expect(reviewableHunks(diff.split('@@ -20')[0], 1)).toBeUndefined();
  });

  it('offers nothing when the count does not match what the diff shows', () => {
    expect(reviewableHunks(diff, 2)).toBeUndefined();
    expect(reviewableHunks(diff, 4)).toBeUndefined();
  });

  it('offers nothing for a diff that was cut at the size limit', () => {
    const long = diff + ' filler\n'.repeat(approvalDiffLimit / 8);
    expect(long.length).toBeGreaterThanOrEqual(approvalDiffLimit);
    expect(reviewableHunks(long.slice(0, approvalDiffLimit), 3)).toBeUndefined();
  });

  it('offers nothing without a diff or a count', () => {
    expect(reviewableHunks(undefined, 3)).toBeUndefined();
    expect(reviewableHunks(diff, undefined)).toBeUndefined();
    expect(reviewableHunks(diff, '3')).toBeUndefined();
    expect(reviewableHunks(diff, 0)).toBeUndefined();
  });
});

describe('partialAcceptance', () => {
  it('reads how many changes were accepted', () => {
    expect(partialAcceptance('user, 2 of 3 changes')).toBe('2 of 3');
    expect(partialAcceptance('user, 1 of 12 changes')).toBe('1 of 12');
  });

  it('is empty for an ordinary decision', () => {
    expect(partialAcceptance('user')).toBeUndefined();
    expect(partialAcceptance('policy')).toBeUndefined();
    expect(partialAcceptance(undefined)).toBeUndefined();
  });
});

describe('parseDiff', () => {
  it('reads a receipt: checkpoint headings are not files, and unended lines are marked', () => {
    const change = (path: string) =>
      `--- a/${path}\n+++ b/${path}\n@@ -1 +1 @@\n-old\n\\ No newline at end of file\n+new\n`;
    const one = parseDiff('Checkpoint 2 (changes)\n' + change('a.txt') + change('b.txt'));
    expect(one.map((file) => [file.path, file.added, file.removed])).toEqual([
      ['a.txt', 1, 1],
      ['b.txt', 1, 1],
    ]);
    expect(one[0].sections[0].lines.map((line) => !!line.unended)).toEqual([true, false]);
    // Several checkpoints can hold the same file, so there the headings stay.
    const two = parseDiff(
      'Checkpoint 2 (changes)\n' + change('a.txt') + 'Checkpoint 3 (undo)\n' + change('a.txt'),
    );
    expect(two.map((file) => file.path || file.notes[0])).toEqual([
      'Checkpoint 2 (changes)',
      'a.txt',
      'Checkpoint 3 (undo)',
      'a.txt',
    ]);
  });
  it('numbers lines and separates files, whatever prefix the server used', () => {
    const files = parseDiff(
      [
        '--- before/app.py',
        '+++ after/app.py',
        '@@ -3,3 +3,3 @@',
        ' import os',
        '-DEBUG = True',
        '+DEBUG = False',
        ' ',
        '--- /dev/null',
        '+++ b/new.py',
        '@@ -0,0 +1 @@',
        '+print("hi")',
        'Binary file changed: logo.png',
        '--- a/old.py',
        '+++ /dev/null',
        '@@ -1 +0,0 @@',
        '-gone',
        '',
      ].join('\n'),
    );
    expect(files.map((file) => [file.path, file.state, file.added, file.removed])).toEqual([
      ['app.py', 'changed', 1, 1],
      ['new.py', 'created', 1, 0],
      ['logo.png', 'changed', 0, 0],
      ['old.py', 'deleted', 0, 1],
    ]);
    expect(files[0].sections[0].lines.map((line) => [line.number, line.sign, line.text])).toEqual([
      [3, ' ', 'import os'],
      [undefined, '-', 'DEBUG = True'],
      [4, '+', 'DEBUG = False'],
      [5, ' ', ''],
    ]);
    expect(files[2].notes).toEqual(['Binary file changed: logo.png']);
  });

  it('keeps a remark about a file with that file, and a truncation remark apart', () => {
    const files = parseDiff(
      [
        'Type or mode changed: run.sh',
        '--- a/run.sh',
        '+++ b/run.sh',
        '@@ -1 +1 @@',
        '-echo a',
        '+echo b',
        'File metadata changed: run.sh',
        '[Diff preview truncated; changed-file list is complete.]',
      ].join('\n'),
    );
    expect(files.map((file) => [file.path, file.notes.length, file.added])).toEqual([
      ['run.sh', 2, 1],
      ['', 1, 0],
    ]);
  });

  it('does not take changed comment lines for a new file', () => {
    const [file, ...others] = parseDiff(
      '--- a/q.sql\n+++ b/q.sql\n@@ -1,2 +1,2 @@\n--- old note\n+++ new note\n select 1;',
    );
    expect(others).toEqual([]);
    expect(file.sections[0].lines.map((line) => line.sign + line.text)).toEqual([
      '--- old note',
      '+++ new note',
      ' select 1;',
    ]);
  });
});

describe('changes that are only spaces', () => {
  const section = (...rows: string[]) =>
    parseDiff(['--- a/n.md', '+++ b/n.md', '@@ -1,9 +1,9 @@', ...rows, ''].join('\n'))[0]
      .sections[0];
  const marked = (...rows: string[]) => section(...rows).lines.map((line) => line.only);

  it('marks a line on both sides when nothing else about it is different', () => {
    expect(marked(' # Pantry', '-', '+ ', ' Text')).toEqual([
      undefined,
      'spaces',
      'spaces',
      undefined,
    ]);
    expect(marked('-\tif low:', '+    if low:')).toEqual(['spaces', 'spaces']);
    expect(marked('-one\r', '+one')).toEqual(['line ending', 'line ending']);
    // Several lines at once, one of which really changes.
    expect(marked('-a', '-b', '-c', '+a ', '+B', '+c ')).toEqual([
      'spaces',
      undefined,
      'spaces',
      'spaces',
      undefined,
      'spaces',
    ]);
  });

  it('leaves alone what can be seen', () => {
    expect(marked('-low = 1', '+low = 2')).toEqual([undefined, undefined]);
    // A new empty line, a line that moved, and a file that only lost its last line break.
    expect(marked(' a', '+', ' b')).toEqual([undefined, undefined, undefined]);
    expect(marked('-a ', ' b', '+a')).toEqual([undefined, undefined, undefined]);
    expect(marked('-end', '+end', '\\ No newline at end of file')).toEqual([undefined, undefined]);
  });

  it('says so of a section only if it changes nothing else', () => {
    expect(unseenChange(section(' a', '-', '+ '))).toBe('spaces');
    expect(unseenChange(section('-a\r', '+a', '-b\r', '+b'))).toBe('line ending');
    expect(unseenChange(section('-', '+ ', ' a', '+new'))).toBeUndefined();
    expect(unseenChange(section(' a'))).toBeUndefined();
  });

  it('recognises the same change with other spaces', () => {
    const adds = (...rows: string[]) =>
      ['--- a/t.py', '+++ b/t.py', '@@ -22,3 +22,9 @@', ' last', ...rows, ''].join('\n');
    const first = adds('+', '+def test_zero(self):', '+    use(0)', '+    ', '+    use(-10)');
    expect(sameChange(first, first)).toBe('same');
    expect(sameChange(first, first.replace('-22,3', '-30,3'))).toBe('same');
    const spaces = adds('+', '+def test_zero(self):', '+    use(0)', '+', '+    use(-10)');
    expect(sameChange(first, spaces)).toBe('spaces');
    // It now also touches the empty lines around it.
    expect(sameChange(first, first + '@@ -40,2 +46,2 @@\n-\n+ \n end\n')).toBe('spaces');
    expect(sameChange(first, first.replace('use(0)', 'use(1)'))).toBeUndefined();
    expect(sameChange(first, adds('+def test_zero(self):'))).toBeUndefined();
    // Two changes of nothing but spaces are not called the same for that.
    expect(sameChange(adds('-', '+ '), adds('-a', '+a '))).toBeUndefined();
    expect(sameChange('', '')).toBeUndefined();
  });

  it('does not call a change the same when a line ending is different', () => {
    const adds = (...rows: string[]) =>
      ['--- a/README.md', '+++ b/README.md', '@@ -12 +12,3 @@', ' last', ...rows, ''].join('\n');
    const unended = '\\ No newline at end of file';
    const cut = adds('+', '+Not more than there is.', unended);
    const whole = adds('+', '+Not more than there is.');
    expect(sameChange(cut, whole)).toBe('line ending');
    expect(sameChange(whole, cut)).toBe('line ending');
    expect(sameChange(cut, cut)).toBe('same');
    expect(sameChange(whole, adds('+\r', '+Not more than there is.\r'))).toBe('line ending');
    // Lines that got nothing but another ending on the way do not make it another change.
    expect(sameChange(whole, adds('+', '+Not more than there is.', '-end\r', '+end'))).toBe(
      'line ending',
    );
    expect(sameChange(cut, adds('+  ', '+Not more than there is.'))).toBe('spaces');
    // With the line break came one more empty line.
    expect(sameChange(cut, adds('+', '+Not more than there is.', '+'))).toBe('spaces');
    expect(sameChange(cut, adds('+', '+Not less than zero.'))).toBeUndefined();
    expect(sameChange(adds('-a\r', '+a'), adds('-b\r', '+b'))).toBeUndefined();
  });
});
