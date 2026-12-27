import { expect, it } from 'vitest';
import { clock } from './work';

it('names the day only for a time that is not today', () => {
  const now = new Date(2026, 4, 9, 18, 0);
  const at = (day: number) => new Date(2026, 4, day, 9, 5).getTime() / 1000;
  const time = new Date(2026, 4, 9, 9, 5).toLocaleTimeString(undefined, {
    hour: '2-digit',
    minute: '2-digit',
  });
  expect(clock(at(9), now)).toBe(time);
  expect(clock(at(8), now)).toContain(time);
  expect(clock(at(8), now)).toContain('8');
  expect(clock(at(8), now).length).toBeGreaterThan(time.length);
});
