import { describe, expect, it, vi } from 'vitest';
import { createNotices, pageTitle, type WaitingRequest } from './attention';

const request = (id: string, soon = false): WaitingRequest => ({
  id,
  session_id: 'task',
  title: 'Smok needs your answer',
  body: 'Run a command?',
  soon,
});
const elsewhere = { away: true, allowed: true };

describe('createNotices', () => {
  const setup = () => {
    const close = vi.fn();
    const show = vi.fn(() => ({ close }));
    return { close, show, notices: createNotices(show) };
  };

  it('shows a request once while the person is away', () => {
    const { show, notices } = setup();
    expect(notices.update([request('a')], elsewhere)).toBe(false);
    notices.update([request('a')], elsewhere);
    notices.update([request('a'), request('b')], elsewhere);
    expect(show.mock.calls).toEqual([[request('a')], [request('b')]]);
  });

  it('says nothing about a request that was on screen, until little time is left', () => {
    const { show, notices } = setup();
    expect(notices.update([request('a')], { away: false, allowed: true })).toBe(false);
    notices.update([request('a')], elsewhere);
    expect(show).not.toHaveBeenCalled();
    notices.update([request('a', true)], elsewhere);
    expect(show).toHaveBeenCalledExactlyOnceWith(request('a', true));
  });

  it('takes back a notification once its request is answered', () => {
    const { close, notices } = setup();
    notices.update([request('a')], elsewhere);
    expect(close).not.toHaveBeenCalled();
    notices.update([], elsewhere);
    expect(close).toHaveBeenCalledOnce();
  });

  it('reports a request that the person missed', () => {
    const { show, notices } = setup();
    expect(notices.update([request('a')], { away: true, allowed: false })).toBe(true);
    expect(show).not.toHaveBeenCalled();
    // Turning notifications on later does not bring up what is already known.
    expect(notices.update([request('a')], elsewhere)).toBe(false);
    expect(show).not.toHaveBeenCalled();
  });

  it('counts a notification that the browser refused as missed', () => {
    const notices = createNotices(() => undefined);
    expect(notices.update([request('a')], elsewhere)).toBe(true);
  });
});

it('names the tab after what waits', () => {
  expect(pageTitle(0)).toBe('Smok');
  expect(pageTitle(2)).toBe('(2) Smok needs your answer');
});
