import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import {
  api,
  defaultEventCap,
  mergeEvent,
  prependEarlierEvents,
  reconcileEventSnapshot,
  type Data,
  type SessionView,
  type SmokEvent,
} from '../lib/api';
import {
  persistWorkspaceNavigation,
  registerWorkspaceNavigation,
  restoreWorkspaceNavigation,
  type ProjectDraft as Draft,
  type QueuedMessage,
} from '../lib/project-navigation';
import { openTaskState } from '../lib/task-state';
import type { WaitingRequest } from '../lib/attention';

export type SessionScope = { id: string; revision: number };
export type Attachment = { name: string; media_type: string; data: string };
/** The longer window loaded for a session: how many events were asked for, and whether older ones remain. */
export type LoadedHistory = { limit: number; more: boolean };
const historySteps = [1200, 3600, 6000];
const emptyDraft: Draft = { prompt: '', attachments: [], revision: 0 };

/** Nobody has asked anything in this task yet. */
const unstarted = (view: SessionView) =>
  !view.truncated_events &&
  !view.state?.messages?.length &&
  openTaskState({ events: view.events || [], busy: view.busy, waiting: false, question: false })
    .state === 'new';

/** All async work is bound to a selection, including reselecting the same session. */
export function useSessionWorkspace(
  onError: (error: unknown) => void,
  /** `finishedNormally` is true only when this page saw the turn complete. */
  onIdle: (scope: SessionScope, finishedNormally: boolean) => void,
  onComplete: (scope: SessionScope) => void,
  /** The open task is connected, for the first time or again. */
  onConnected: () => void,
) {
  const [selected, setSelected] = useState('');
  const [view, setView] = useState<SessionView>();
  const [events, setEvents] = useState<SmokEvent[]>([]);
  const eventSequence = useRef(0);
  // Sessions whose earlier history was loaded keep that window, plus room for the
  // events that arrive afterwards, instead of the default number of rows.
  const windows = useRef<Record<string, number>>({});
  const eventCap = (id: string) =>
    windows.current[id] ? windows.current[id] + defaultEventCap : defaultEventCap;
  const [histories, setHistories] = useState<Record<string, LoadedHistory>>({});
  const [historyRevision, setHistoryRevision] = useState(0);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [connection, setConnection] = useState('Connecting');
  /** What waits for an answer in any task of the project. */
  const [requests, setRequests] = useState<WaitingRequest[]>([]);
  /** Smok has stopped asking, because nobody answered. */
  const [unattended, setUnattended] = useState(false);
  const [selecting, setSelecting] = useState(false);
  const [revision, setRevision] = useState(0);
  const [drafts, setDrafts] = useState<Record<string, Draft>>(
    () => restoreWorkspaceNavigation().drafts,
  );
  // Follow-ups queued while a turn runs travel with the drafts.
  const [queue, setQueue] = useState<Record<string, QueuedMessage>>(
    () => restoreWorkspaceNavigation().queued,
  );
  const navigation = useRef({ selected, drafts, queued: queue });
  useEffect(() => {
    const save = () => persistWorkspaceNavigation(navigation.current);
    const unregister = registerWorkspaceNavigation(save);
    const onPageHide = () => {
      try {
        save();
      } catch {
        // Explicit project switching reports storage failures before navigating.
        // A tab being closed cannot keep the user on the page.
      }
    };
    window.addEventListener('pagehide', onPageHide);
    return () => {
      unregister();
      window.removeEventListener('pagehide', onPageHide);
    };
  }, []);
  const active = useRef<SessionScope>({ id: '', revision: 0 });
  const alive = useRef(true);
  const callbacks = useRef({ onError, onIdle, onComplete, onConnected });
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  const capture = useCallback(() => ({ ...active.current }), []);
  const current = useCallback(
    (scope: SessionScope) =>
      alive.current && active.current.id === scope.id && active.current.revision === scope.revision,
    [],
  );
  const applyView = useCallback(
    (
      scope: SessionScope,
      value: SessionView | ((view: SessionView | undefined) => SessionView | undefined),
    ) => {
      if (!current(scope)) return;
      setView((previous) => {
        if (!current(scope)) return previous;
        const next = typeof value === 'function' ? value(previous) : value;
        if (
          previous?.id === next?.id &&
          typeof previous?.revision === 'number' &&
          typeof next?.revision === 'number' &&
          next.revision < previous.revision
        )
          return previous;
        return next;
      });
    },
    [current],
  );
  const navigate = useCallback(
    async (request: () => Promise<SessionView>) => {
      const scope = { id: '', revision: active.current.revision + 1 };
      active.current = scope;
      setSelecting(true);
      try {
        const result = await request();
        if (!current(scope)) return;
        active.current = { ...scope, id: result.id };
        setSelected(result.id);
        setView(result);
        setEvents(reconcileEventSnapshot([], result.events || [], () => ++eventSequence.current));
        // Opening a session starts again from the server's default window.
        delete windows.current[result.id];
        setHistories(({ [result.id]: _dropped, ...rest }) => rest);
        setRevision(scope.revision);
        return result;
      } catch (error) {
        if (current(scope)) {
          active.current = { ...scope, id: selected };
          setRevision(scope.revision);
          callbacks.current.onError(error);
        }
      } finally {
        if (alive.current && active.current.revision === scope.revision) setSelecting(false);
      }
    },
    [current, selected],
  );
  // Keep navigation stable so bootstrap does not run again when selection changes.
  const navigateRef = useRef(navigate);
  // Latest values for long-lived handlers, published before any handler can run.
  useLayoutEffect(() => {
    navigation.current = { selected, drafts, queued: queue };
    callbacks.current = { onError, onIdle, onComplete, onConnected };
    navigateRef.current = navigate;
  });
  const select = useCallback(
    (id: string) =>
      navigateRef.current(async () => {
        const saved = await api<SessionView>('/sessions/' + id);
        if (saved.owned || !unstarted(saved)) return saved;
        // Nothing in it can be looked at, so it opens ready to write in, as it was before
        // Smok was restarted. Where that can't be done, the page still offers it.
        return api<SessionView>('/sessions', 'POST', { resume: id }).catch(() => saved);
      }),
    [],
  );
  const open = useCallback(
    (body: Data = {}) => navigateRef.current(() => api<SessionView>('/sessions', 'POST', body)),
    [],
  );
  const branch = useCallback(
    (checkpoint: number) => {
      const scope = capture();
      return navigateRef.current(() =>
        api<SessionView>(`/sessions/${scope.id}/branch`, 'POST', { checkpoint }),
      );
    },
    [capture],
  );

  const loadHistory = useCallback(
    async (limit: number) => {
      const scope = capture();
      if (!scope.id) return;
      setLoadingHistory(true);
      try {
        const result = await api<{ events: SmokEvent[]; limit: number; more: boolean }>(
          `/sessions/${scope.id}/history?limit=${limit}`,
        );
        if (!current(scope)) return;
        windows.current[scope.id] = Math.max(defaultEventCap, result.limit);
        const nextKey = () => ++eventSequence.current;
        setEvents((items) =>
          current(scope)
            ? prependEarlierEvents(items, result.events || [], nextKey) ||
              reconcileEventSnapshot(items, result.events || [], nextKey)
            : items,
        );
        setHistories((all) => ({
          ...all,
          [scope.id]: { limit: result.limit, more: !!result.more },
        }));
        setHistoryRevision((value) => value + 1);
      } catch (error) {
        if (current(scope)) callbacks.current.onError(error);
      } finally {
        if (alive.current) setLoadingHistory(false);
      }
    },
    [capture, current],
  );
  const loaded = histories[selected] as LoadedHistory | undefined;
  /** Fetch the next larger window: 1,200 events, then 3,600, then the 6,000 maximum. */
  const loadEarlier = useCallback(
    () =>
      loadHistory(historySteps.find((step) => step > (loaded?.limit || 0)) || historySteps.at(-1)!),
    [loadHistory, loaded?.limit],
  );

  useEffect(() => {
    if (!selected) return;
    const scope = capture();
    let socket: WebSocket | undefined,
      closed = false;
    let timer: ReturnType<typeof setTimeout> | undefined,
      retry = 500;
    // How the main agent's latest turn ended, as observed live on this connection.
    let ending: string | undefined;
    // The latest snapshot has the events up to this number.
    let covered = 0;
    const valid = () => !closed && current(scope);
    const connect = () => {
      if (!valid()) return;
      setConnection('Connecting');
      socket = new WebSocket(
        `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/api/sessions/${selected}/events`,
      );
      const connectedSocket = socket;
      socket.onopen = () => {
        if (!valid()) return;
        retry = 500;
        setConnection('Connected');
        callbacks.current.onConnected();
      };
      socket.onmessage = ({ data }) => {
        if (!valid()) return;
        let event: SmokEvent;
        try {
          event = JSON.parse(data);
        } catch {
          return;
        }
        if (event.type === 'snapshot') {
          if (event.data.id !== selected) return;
          covered = event.data.last_event || 0;
          applyView(scope, event.data as SessionView);
          if (event.data.requests) setRequests(event.data.requests);
          setUnattended(!!event.data.unattended);
          setEvents((items) =>
            current(scope)
              ? reconcileEventSnapshot(
                  items,
                  event.data.events || [],
                  () => ++eventSequence.current,
                )
              : items,
          );
          // A snapshot carries only the default window; restore the longer one.
          const extended = windows.current[selected];
          if (extended) void loadHistory(extended);
        } else if (event.type === 'waiting') {
          setRequests(event.data.requests);
          setUnattended(!!event.data.unattended);
        } else if (event.type === 'metadata') {
          if (event.data.id !== selected) return;
          applyView(scope, (v) =>
            v ? { ...v, ...event.data, state: { ...v.state, ...event.data.state } } : v,
          );
        } else if (event.type !== 'heartbeat') {
          // After a snapshot, events can follow that it already has. They still count for
          // how the turn ends, but the log and the requests are up to date without them.
          const known = !!event.number && event.number <= covered;
          if (!known) {
            const incoming = { ...event, live: true, uiKey: ++eventSequence.current };
            setEvents((items) =>
              current(scope) ? mergeEvent(items, incoming, eventCap(selected)) : items,
            );
          }
          if (!event.data.worker) {
            if (event.type === 'turn_started') ending = undefined;
            else if (event.type === 'turn_finished') ending = String(event.data.reason);
            else if (['error', 'budget_exhausted', 'turn_time_limit'].includes(event.type))
              ending = 'error';
          }
          // Only a live successful turn gets a completion moment. Saved history,
          // reconnect snapshots, worker completions and stopped turns do not.
          if (
            event.type === 'turn_finished' &&
            event.data.reason === 'complete' &&
            !event.data.worker
          )
            callbacks.current.onComplete(scope);
          if (!known && event.type === 'approval_pending')
            applyView(scope, (v) =>
              v
                ? {
                    ...v,
                    pending: [
                      ...(v.pending || []).filter(
                        (p: Data) => p.request_id !== event.data.request_id,
                      ),
                      event.data,
                    ],
                  }
                : v,
            );
          if (!known && event.type === 'approval_closed')
            applyView(scope, (v) =>
              v
                ? {
                    ...v,
                    pending: (v.pending || []).filter(
                      (p: Data) => p.request_id !== event.data.request_id,
                    ),
                  }
                : v,
            );
          if (event.type === 'idle') {
            applyView(scope, (v) => (v ? { ...v, busy: false } : v));
            callbacks.current.onIdle(scope, ending === 'complete');
            ending = undefined;
          }
        }
      };
      socket.onclose = () => {
        if (!valid()) return;
        // Whatever ends the turn while disconnected was not observed.
        ending = undefined;
        setConnection('Reconnecting');
        timer = setTimeout(connect, retry);
        retry = Math.min(retry * 2, 10000);
      };
      socket.onerror = () => connectedSocket.close();
    };
    connect();
    return () => {
      closed = true;
      clearTimeout(timer);
      socket?.close();
    };
  }, [selected, revision, capture, current, applyView, loadHistory]);

  const setDraft = (patch: Partial<Draft> | ((draft: Draft) => Partial<Draft>), id = selected) => {
    setDrafts((all) => {
      const previous = all[id] || emptyDraft;
      return {
        ...all,
        [id]: {
          ...previous,
          ...(typeof patch === 'function' ? patch(previous) : patch),
          revision: previous.revision + 1,
        },
      };
    });
  };
  const draft = drafts[selected] || emptyDraft;
  const setQueued = useCallback(
    (id: string, message?: QueuedMessage) =>
      setQueue((all) => {
        const { [id]: _removed, ...rest } = all;
        return message ? { ...rest, [id]: message } : rest;
      }),
    [],
  );
  const clearSubmittedDraft = (id: string, submittedRevision: number) =>
    setDrafts((all) => {
      const saved = all[id];
      return saved?.revision === submittedRevision
        ? { ...all, [id]: { ...emptyDraft, revision: submittedRevision + 1 } }
        : all;
    });
  return {
    selected,
    view,
    events,
    connection,
    requests,
    unattended,
    selecting,
    select,
    open,
    branch,
    capture,
    current,
    applyView,
    draft,
    setDraft,
    clearSubmittedDraft,
    queued: queue[selected] as QueuedMessage | undefined,
    setQueued,
    history: loaded,
    historyRevision,
    loadingHistory,
    loadEarlier,
  };
}
