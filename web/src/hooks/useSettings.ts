import { createContext, useContext, useState, useSyncExternalStore } from 'react';
import { api, type Data } from '@/lib/api';
import { createSettingsQueue, type SettingsQueue } from '@/lib/settings-queue';

/** The project's settings and the queue that saves them. It outlives the Settings page. */
export function useSettingsQueue() {
  const [queue] = useState(() =>
    createSettingsQueue({
      read: () => api('/settings'),
      write: (body) => api('/settings', 'PUT', body),
    }),
  );
  return { queue, ...useSyncExternalStore(queue.subscribe, queue.snapshot) };
}

export type SettingsPageValue = {
  settings: Data;
  save: SettingsQueue['save'];
  run: SettingsQueue['run'];
  refresh: SettingsQueue['refresh'];
  /** For a problem with a change whose field is no longer on screen. */
  report: (error: unknown) => void;
};
export const SettingsContext = createContext<SettingsPageValue | null>(null);
export function useSettings() {
  const value = useContext(SettingsContext);
  if (!value) throw Error('Settings controls belong on the Settings page.');
  return value;
}
