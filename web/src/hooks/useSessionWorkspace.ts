import { useCallback, useEffect, useRef, useState } from 'react';
import {
  api,
  mergeEvent,
  reconcileEventSnapshot,
  type Data,
  type SessionView,
  type SmokEvent,
} from '../lib/api';
import {
  persistWorkspaceNavigation,
  registerWorkspaceNavigation,
  restoreWorkspaceNavigation,
} from '../lib/project-navigation';

export type SessionScope = { id: string; revision: number };
export type Attachment = { name: string; media_type: string; data: string };
type Draft = { prompt: string; attachments: Attachment[]; revision: number };
const emptyDraft: Draft = { prompt: '', attachments: [], revision: 0 };

/** All async work is bound to a selection, including reselecting the same session. */
export function useSessionWorkspace(
  onError: (error: unknown) => void,
  onIdle: () => void,
  onComplete?: (scope: SessionScope) => void,
) {
  const [selected, setSelected] = useState('');
  const [view, setView] = useState<SessionView>();
  const [events, setEvents] = useState<SmokEvent[]>([]);
  const eventSequence = useRef(0);
  const [connection, setConnection] = useState('Connecting');
  const [selecting, setSelecting] = useState(false);
  const [revision, setRevision] = useState(0);
  const [drafts, setDrafts] = useState<Record<string, Draft>>(
    () => restoreWorkspaceNavigation().drafts,
  );
  const navigation = useRef({ selected, drafts });
  navigation.current = { selected, drafts };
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
  const callbacks = useRef({ onError, onIdle, onComplete });
  callbacks.current = { onError, onIdle, onComplete };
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
  navigateRef.current = navigate;
  const select = useCallback(
    (id: string) => navigateRef.current(() => api<SessionView>('/sessions/' + id)),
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

  useEffect(() => {
    if (!selected) return;
    const scope = capture();
    let socket: WebSocket | undefined,
      closed = false;
    let timer: ReturnType<typeof setTimeout> | undefined,
      retry = 500;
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
          applyView(scope, event.data as SessionView);
          setEvents((items) =>
            current(scope)
              ? reconcileEventSnapshot(
                  items,
                  event.data.events || [],
                  () => ++eventSequence.current,
                )
              : items,
          );
        } else if (event.type === 'metadata') {
          if (event.data.id !== selected) return;
          applyView(scope, (v) =>
            v ? { ...v, ...event.data, state: { ...v.state, ...event.data.state } } : v,
          );
        } else if (event.type !== 'heartbeat') {
          const incoming = { ...event, live: true, uiKey: ++eventSequence.current };
          setEvents((items) => (current(scope) ? mergeEvent(items, incoming) : items));
          // Only a live successful turn gets a completion moment. Saved history,
          // reconnect snapshots, worker completions and stopped turns do not.
          if (
            event.type === 'turn_finished' &&
            event.data.reason === 'complete' &&
            !event.data.worker
          )
            callbacks.current.onComplete?.(scope);
          if (event.type === 'approval_pending')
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
          if (event.type === 'approval_closed')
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
            callbacks.current.onIdle();
          }
        }
      };
      socket.onclose = () => {
        if (!valid()) return;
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
  }, [selected, revision, capture, current, applyView]);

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
  };
}
