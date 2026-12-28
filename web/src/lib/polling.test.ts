import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mergeEvent, type SmokEvent } from './api';
import { activityKey, pollWhileVisible } from './polling';

describe('pollWhileVisible', () => {
  let hidden: boolean;
  let listeners: Set<() => void>;
  const show = (visible: boolean) => {
    hidden = !visible;
    listeners.forEach((listener) => listener());
  };
  beforeEach(() => {
    vi.useFakeTimers();
    hidden = false;
    listeners = new Set();
    vi.stubGlobal('document', {
      get hidden() {
        return hidden;
      },
      addEventListener: (type: string, listener: () => void) => {
        if (type === 'visibilitychange') listeners.add(listener);
      },
      removeEventListener: (_type: string, listener: () => void) => listeners.delete(listener),
    });
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('polls on the interval while the page is visible', () => {
    const poll = vi.fn();
    const stop = pollWhileVisible(poll, 7000);
    expect(poll).not.toHaveBeenCalled();
    vi.advanceTimersByTime(21_000);
    expect(poll).toHaveBeenCalledTimes(3);
    stop();
  });

  it('does not poll while hidden and catches up once when shown again', () => {
    const poll = vi.fn();
    const stop = pollWhileVisible(poll, 7000);
    show(false);
    vi.advanceTimersByTime(70_000);
    expect(poll).not.toHaveBeenCalled();
    show(true);
    expect(poll).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(7000);
    expect(poll).toHaveBeenCalledTimes(2);
    stop();
  });

  it('does not add a poll when the page was hidden for less than an interval', () => {
    const poll = vi.fn();
    const stop = pollWhileVisible(poll, 7000);
    vi.advanceTimersByTime(1000);
    show(false);
    vi.advanceTimersByTime(1000);
    show(true);
    expect(poll).not.toHaveBeenCalled();
    vi.advanceTimersByTime(5000);
    expect(poll).toHaveBeenCalledTimes(1);
    stop();
  });

  it('stops polling and listening when cleaned up', () => {
    const poll = vi.fn();
    const stop = pollWhileVisible(poll, 2500);
    show(false);
    vi.advanceTimersByTime(2500);
    stop();
    expect(listeners.size).toBe(0);
    show(true);
    vi.advanceTimersByTime(10_000);
    expect(poll).not.toHaveBeenCalled();
  });
});

describe('activityKey', () => {
  const event = (type: string, data: Record<string, unknown>, uiKey: number): SmokEvent => ({
    type,
    data,
    uiKey,
  });

  it('is empty for an empty log', () => {
    expect(activityKey([])).toBe('');
  });

  it('changes when a new event arrives', () => {
    const first = [event('turn_started', { prompt: 'Hi' }, 1)];
    const second = [...first, event('tool_call', { id: 'a' }, 2)];
    expect(activityKey(first)).not.toBe(activityKey(second));
  });

  it('stays the same for most streamed tokens and still moves during a long answer', () => {
    let log = [event('text_delta', { text: '' }, 1)];
    const seen = new Set<string>();
    for (let i = 0; i < 1000; i++) {
      log = mergeEvent(log, { type: 'text_delta', data: { text: 'word ' } });
      seen.add(activityKey(log));
    }
    // 5,000 characters in 1,000 tokens produce a handful of changes, not a thousand.
    expect(seen.size).toBe(Math.floor(5000 / 256) + 1);
  });

  it('tells a failed ending from the event before it', () => {
    const log = [event('text_delta', { text: 'x' }, 1)];
    expect(activityKey([...log, event('error', { message: 'Stopped' }, 2)])).toBe('2:error:');
  });
});
