import { describe, expect, it } from 'vitest';
import { nextUndo } from './ReviewPanel';

describe('nextUndo', () => {
  const list = (...ids: number[]) => ids.map((id) => ({ id, changes: ['a.py'] }));
  const place = (ids: number[], checkpoint: number | null, checkpoints: number[] = []) =>
    nextUndo(list(...ids), { checkpoint, checkpoints })?.place;

  it('says whose change it is', () => {
    expect(place([1, 2, 3], 3, [3])).toBe('latest');
    expect(place([1, 2, 3], 3, [2, 3])).toBe('latest');
    // The last message changed nothing, so an older change is the next one.
    expect(nextUndo([...list(3), { id: 4 }], { checkpoint: 4, checkpoints: [4] })?.place).toBe(
      'earlier',
    );
    expect(place([3, 4, 5], 4, [4])).toBe('newer');
    // Without a checkpoint of its own there is nothing to compare with.
    expect(place([1, 2], null)).toBe('earlier');
  });

  it('waits for the list that holds the last change', () => {
    expect(nextUndo(list(1), { checkpoint: 2, checkpoints: [2] })).toBeUndefined();
    expect(nextUndo(list(1))).toBeUndefined();
    expect(nextUndo([], { checkpoint: null })).toBeUndefined();
  });
});
