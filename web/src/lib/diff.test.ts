import { describe, expect, it } from 'vitest';
import { approvalDiffLimit, partialAcceptance, reviewableHunks, splitHunks } from './diff';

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
