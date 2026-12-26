import type { Data } from './api';

/** One change, as the settings fields it replaces. It may run twice on newer settings. */
export type SettingsEdit = (settings: Data) => Data;
export type SettingsStatus = 'idle' | 'saving' | 'waiting' | 'saved';
export type SettingsSnapshot = {
  /** What the server last confirmed. */
  settings?: Data;
  /** The same with the changes that are still being saved, for the controls. */
  shown?: Data;
  status: SettingsStatus;
};
type Job = {
  work: (settings: Data) => Promise<Data>;
  preview?: SettingsEdit;
  quiet?: boolean;
  resolve: (settings: Data) => void;
  reject: (error: unknown) => void;
};

/** The server changes settings only while nothing runs, and says so this way. */
const isBusy = (error: unknown) => /\bWait for the \w+/.test(String(error));
const isStale = (error: unknown) => /Settings changed in another client/.test(String(error));

/**
 * Saves changes one at a time and in order, each on top of the settings the one before
 * it left. A change waits while a task runs, and is made again if the settings were
 * changed elsewhere in the meantime.
 */
export function createSettingsQueue({
  read,
  write,
  retry = 1500,
  shownFor = 2500,
}: {
  read: () => Promise<Data>;
  write: (body: Data) => Promise<Data>;
  retry?: number;
  shownFor?: number;
}) {
  const listeners = new Set<() => void>();
  let settings: Data | undefined;
  let jobs: Job[] = [];
  let status: SettingsStatus = 'idle';
  let running = false;
  let fade: ReturnType<typeof setTimeout> | undefined;
  let current: SettingsSnapshot = { status };
  const preview = (value: Data, job: Job) => {
    if (!job.preview) return value;
    try {
      // Keys are sent, never shown.
      return { ...value, ...job.preview(value), secrets: value.secrets };
    } catch {
      return value; // Saving it reports the reason.
    }
  };
  const publish = () => {
    const shown = settings && jobs.reduce(preview, settings);
    current = { settings, shown, status };
    for (const listener of listeners) listener();
  };
  const setStatus = (value: SettingsStatus) => {
    clearTimeout(fade);
    status = value;
    if (value === 'saved') fade = setTimeout(() => setStatus('idle'), shownFor);
    publish();
  };
  const drain = async () => {
    if (running) return;
    running = true;
    let stale = 0;
    let saved = false;
    while (jobs.length) {
      const job = jobs[0];
      try {
        if (!job.quiet && status !== 'waiting') setStatus('saving');
        const result = await job.work(settings || {});
        settings = result;
        jobs = jobs.slice(1);
        stale = 0;
        saved ||= !job.quiet;
        publish();
        job.resolve(result);
      } catch (error) {
        if (!job.quiet && isBusy(error)) {
          setStatus('waiting');
          await new Promise((resolve) => setTimeout(resolve, retry));
          continue;
        }
        if (isStale(error) && stale < 3) {
          stale += 1;
          try {
            settings = await read();
            continue;
          } catch {
            // Report the first problem below.
          }
        }
        jobs = jobs.slice(1);
        stale = 0;
        publish();
        job.reject(error);
      }
    }
    running = false;
    if (saved) setStatus('saved');
    else if (status !== 'saved') setStatus('idle');
  };
  /** Work that ends in new settings, such as moving keys or connecting a provider. */
  const run = (
    work: Job['work'],
    options: { preview?: SettingsEdit; quiet?: boolean } = {},
  ): Promise<Data> =>
    new Promise((resolve, reject) => {
      jobs = [...jobs, { work, ...options, resolve, reject }];
      publish();
      void drain();
    });
  return {
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => void listeners.delete(listener);
    },
    snapshot: () => current,
    load(value: Data) {
      settings = value;
      publish();
    },
    run,
    save: (edit: SettingsEdit) =>
      run((value) => write({ revision: value.revision, ...edit(value) }), { preview: edit }),
    refresh: () => run(read, { quiet: true }),
  };
}
export type SettingsQueue = ReturnType<typeof createSettingsQueue>;
