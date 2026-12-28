import { describe, expect, it } from 'vitest';
import { overallCheck, recordedChecks, requiredChecks } from './required-checks';

describe('required checks', () => {
  it('keeps shell syntax intact and ignores blank lines', () => {
    expect(requiredChecks(" npm test   \n\n  printf 'a  b'  \n", true)).toEqual({
      commands: ['npm test', "printf 'a  b'"],
    });
    expect(requiredChecks('', false)).toEqual({ commands: [] });
    expect(requiredChecks('pytest', false).error).toMatch(/Build/);
  });

  it('counts Unicode characters at both limits', () => {
    const checks = ['a', 'b', 'c', 'd'].map((x) => x + '🐉'.repeat(499)).join('\n');
    expect(requiredChecks(checks, true).error).toBeUndefined();
    expect(requiredChecks(checks + 'x', true).error).toMatch(/500/);
    expect(requiredChecks(checks + '\ne', true).error).toMatch(/2,000/);
  });

  it('rejects repeated, excessive and non-printing command text', () => {
    expect(requiredChecks('a\n a ', true).error).toMatch(/duplicate/);
    expect(requiredChecks('1\n2\n3\n4\n5\n6\n7\n8\n9', true).error).toMatch(/8/);
    for (const char of ['\0', '\t', '\r', '\u007f', '\u2028', '\u2029', '\u200b', '\u00a0']) {
      expect(requiredChecks('x' + char + 'y', true).error).toMatch(/control/);
    }
  });

  it('restores a request without splitting malformed recorded commands', () => {
    expect(recordedChecks(undefined)).toBeUndefined();
    expect(recordedChecks(['npm test', 'npm run build'])).toBe('npm test\nnpm run build');
    expect(() => recordedChecks(['first\nsecond'])).toThrow(/unreadable/);
    expect(() => recordedChecks([null])).toThrow(/unreadable/);
  });
});

describe('overallCheck', () => {
  const of = (...states: string[]) =>
    overallCheck(states.map((status) => ({ command: 'npm test', status }) as never));
  it('passes only when every check passes, and names the most pressing reason otherwise', () => {
    expect(overallCheck(undefined)).toBe('none');
    expect(of()).toBe('none');
    expect(of('passed', 'passed')).toBe('passed');
    expect(of('passed', 'stale')).toBe('stale');
    expect(of('passed', 'missing')).toBe('missing');
    // Out of date says that every check passed once, which is not so here.
    expect(of('stale', 'missing')).toBe('missing');
    expect(of('stale', 'unanswered')).toBe('missing');
    expect(of('stale', 'missing', 'failed')).toBe('failed');
    expect(of('denied')).toBe('failed');
    // Nobody said no and nothing failed: it only never ran.
    expect(of('unanswered')).toBe('missing');
    expect(of('passed', 'unavailable')).toBe('unknown');
    expect(of('background_running')).toBe('unknown');
  });
});
