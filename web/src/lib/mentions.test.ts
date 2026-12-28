import { describe, expect, it } from 'vitest';
import { insertMention, mentionAt } from './mentions';

describe('mentionAt', () => {
  it('finds the fragment being typed at the caret', () => {
    expect(mentionAt('@app', 4)).toEqual({ start: 0, query: 'app' });
    expect(mentionAt('Fix @src/ma', 11)).toEqual({ start: 4, query: 'src/ma' });
    expect(mentionAt('Fix\n@lo', 7)).toEqual({ start: 4, query: 'lo' });
  });

  it('looks only at the text before the caret', () => {
    expect(mentionAt('Fix @src/main.py now', 8)).toEqual({ start: 4, query: 'src' });
    expect(mentionAt('Fix @src/main.py now', 20)).toBeUndefined();
  });

  it('needs at least one character after the sign', () => {
    expect(mentionAt('@', 1)).toBeUndefined();
    expect(mentionAt('Fix @ ', 6)).toBeUndefined();
  });

  it('ignores a sign in the middle of a word', () => {
    expect(mentionAt('mail me@example', 15)).toBeUndefined();
    expect(mentionAt('@a@b', 4)).toBeUndefined();
  });

  it('ignores an overly long fragment', () => {
    expect(mentionAt('@' + 'x'.repeat(201), 202)).toBeUndefined();
  });
});

describe('insertMention', () => {
  it('replaces the fragment with the path and a following space', () => {
    const text = 'Fix @ma';
    expect(insertMention(text, 7, mentionAt(text, 7)!, 'src/main.py')).toEqual({
      text: 'Fix src/main.py ',
      caret: 16,
    });
  });

  it('keeps the text after the caret and does not double a space', () => {
    const text = 'Compare @ma with the tests';
    expect(insertMention(text, 11, mentionAt(text, 11)!, 'src/main.py')).toEqual({
      text: 'Compare src/main.py with the tests',
      caret: 19,
    });
  });

  it('replaces only up to the caret when it sits inside a word', () => {
    const text = 'See @maXY';
    expect(insertMention(text, 7, mentionAt(text, 7)!, 'main.py')).toEqual({
      text: 'See main.py XY',
      caret: 12,
    });
  });
});
