import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { api, type Data, type WorkbenchRun, type WorkbenchSnapshot } from '@/lib/api';
import { pollWhileVisible } from '@/lib/polling';
import { running, runPlace } from '@/lib/work';

/** The project's tasks, questions, notes, kept checks and runs, shared by every place that shows them. */
export type ProjectWork = {
  snapshot?: WorkbenchSnapshot;
  /** Why the record could not be read, if it could not. */
  issue: string;
  refresh: () => Promise<void>;
  /** Saves one change. Fails if another window changed the record first. */
  change: (operation: string, data: Data) => Promise<void>;
};

export const WorkContext = createContext<ProjectWork | undefined>(undefined);
export function useWork() {
  const work = useContext(WorkContext);
  if (!work) throw Error('The project record is not available here.');
  return work;
}

/**
 * Reads the record at the start, whenever `moment` changes, and every few seconds while
 * someone is looking at it or something in it is running.
 */
export function useProjectWork(ready: boolean, watching: boolean, moment: string): ProjectWork {
  const [snapshot, setSnapshot] = useState<WorkbenchSnapshot>();
  const [issue, setIssue] = useState('');
  const latest = useRef({ revision: -1, text: '' });
  const request = useRef(0);
  const open = useRef(0);
  const accept = useCallback((value: WorkbenchSnapshot) => {
    if (value.revision < latest.current.revision) return;
    const text = JSON.stringify(value);
    // Most answers are the same as the last one. Those must not draw the page again.
    if (text !== latest.current.text) {
      latest.current = { revision: value.revision, text };
      setSnapshot(value);
    }
  }, []);
  const refresh = useCallback(async () => {
    const sequence = ++request.current;
    open.current++;
    try {
      const value = await api<WorkbenchSnapshot>('/workbench');
      if (sequence !== request.current) return;
      accept(value);
      setIssue('');
    } catch (error) {
      if (sequence === request.current) setIssue(String(error).replace(/^Error: /, ''));
    } finally {
      open.current--;
    }
  }, [accept]);
  const change = useCallback(
    async (operation: string, data: Data) => {
      try {
        accept(
          await api<WorkbenchSnapshot>('/workbench', 'POST', {
            operation,
            data,
            revision: latest.current.revision,
          }),
        );
      } catch (error) {
        await refresh();
        throw error;
      }
    },
    [accept, refresh],
  );
  useEffect(() => {
    if (ready) void refresh();
  }, [ready, moment, refresh]);
  const active = watching || !!snapshot?.runs.some(running);
  useEffect(() => {
    if (!ready || !active) return;
    // A hidden tab stops asking; it asks once when it is shown again. A slow answer is
    // waited for, because asking again would make it count for nothing.
    return pollWhileVisible(() => void (open.current || refresh()), 2500);
  }, [ready, active, refresh]);
  return useMemo(() => ({ snapshot, issue, refresh, change }), [snapshot, issue, refresh, change]);
}

/** One thing at a time, with its outcome kept next to the button that started it. */
export function useStep() {
  const [pending, setPending] = useState('');
  const [issue, setIssue] = useState('');
  const [notice, setNotice] = useState('');
  const alive = useRef(true);
  const busy = useRef(false);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  const perform = async (name: string, task: () => Promise<unknown>, done = '') => {
    if (busy.current) return false;
    busy.current = true;
    setPending(name);
    setIssue('');
    setNotice('');
    try {
      await task();
      if (alive.current) setNotice(done);
      return true;
    } catch (error) {
      if (alive.current) setIssue(String(error).replace(/^Error: /, ''));
      return false;
    } finally {
      busy.current = false;
      if (alive.current) setPending('');
    }
  };
  return { pending, issue, notice, perform };
}
export type Step = ReturnType<typeof useStep>;

// What was typed on a page stays until it is used, also after a look at the chat.
const drafts = new Map<string, object>();
export function useDraft<T extends object>(key: string, initial: T) {
  const [draft, store] = useState<T>(() => ({ ...initial, ...(drafts.get(key) as T) }));
  const latest = useRef(draft);
  const update = useCallback(
    (patch: Partial<T>) => {
      latest.current = { ...latest.current, ...patch };
      drafts.set(key, latest.current);
      store(latest.current);
    },
    [key],
  );
  const clear = useCallback(
    (next: T) => {
      drafts.delete(key);
      latest.current = next;
      store(next);
    },
    [key],
  );
  return [draft, update, clear] as const;
}

/**
 * Something this chat started that is running, or finished, where nobody is looking at it.
 * Ones that were already finished when the app was opened are not news.
 */
export function useRunNotice(
  snapshot: WorkbenchSnapshot | undefined,
  chat: string,
  /** The page that is open, if any. */
  page?: string,
  /** The tab of Review that is open, if any. */
  tab?: string,
) {
  const [followed, setFollowed] = useState<ReadonlySet<string>>(new Set());
  const change = useCallback((id: string, follow: boolean) => {
    setFollowed((ids) => {
      if (ids.has(id) === follow) return ids;
      const next = new Set(ids);
      if (follow) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);
  const seen = useCallback((run: WorkbenchRun) => [page, tab].includes(runPlace(run)), [page, tab]);
  useEffect(() => {
    for (const run of snapshot?.runs || []) {
      if (running(run)) change(run.id, true);
      else if (run.session_id === chat && seen(run)) change(run.id, false);
    }
  }, [snapshot, chat, seen, followed, change]);
  const mine = snapshot?.runs.filter((run) => run.session_id === chat && !seen(run)) || [];
  return {
    run: mine.find(running) || mine.find((run) => followed.has(run.id)),
    follow: useCallback((id: string) => change(id, true), [change]),
    dismiss: useCallback((id: string) => change(id, false), [change]),
  };
}
