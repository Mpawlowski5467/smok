import type { SmokEvent } from './api';

/**
 * Run `callback` on an interval, but not while the page is hidden. A poll skipped in
 * the background is made up as soon as the page is shown again.
 */
export function pollWhileVisible(callback: () => void, interval: number) {
  let skipped = false;
  const timer = setInterval(() => {
    if (document.hidden) skipped = true;
    else callback();
  }, interval);
  const shown = () => {
    if (document.hidden || !skipped) return;
    skipped = false;
    callback();
  };
  document.addEventListener('visibilitychange', shown);
  return () => {
    clearInterval(timer);
    document.removeEventListener('visibilitychange', shown);
  };
}

/**
 * A cheap marker of session activity for panels that only need to know that something
 * happened. It changes with each new event and about every 256 streamed characters,
 * not with every token.
 */
export function activityKey(events: SmokEvent[]): string {
  const last = events.at(-1);
  if (!last) return '';
  const text = last.data.text;
  return `${last.uiKey ?? events.length}:${last.type}:${typeof text === 'string' ? text.length >> 8 : ''}`;
}
