import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type FormEvent,
} from 'react';
import {
  ArrowDown,
  ChevronDown,
  CircleAlert,
  Ellipsis,
  FileText,
  History,
  ListTodo,
  MessageSquare,
  Mic,
  NotebookText,
  Plus,
  Search,
  Share2,
  ShieldCheck,
  SlidersHorizontal,
  SquareTerminal,
  Trash2,
  X,
} from 'lucide-react';
import { Button } from './components/ui/button';
import { Dialog } from './components/ui/dialog';
const SettingsPage = lazy(() =>
  import('./components/SettingsPage').then((m) => ({ default: m.SettingsPage })),
);
const ShareDialog = lazy(() =>
  import('./components/Share').then((m) => ({ default: m.ShareDialog })),
);
const SharedSession = lazy(() =>
  import('./components/Share').then((m) => ({ default: m.SharedSession })),
);
const Workflows = lazy(() =>
  import('./components/Workflows').then((m) => ({ default: m.Workflows })),
);
const WorkPage = lazy(() =>
  import('./components/work/WorkPage').then((m) => ({ default: m.WorkPage })),
);
const ModelPicker = lazy(() =>
  import('./components/ModelPicker').then((m) => ({ default: m.ModelPicker })),
);
const ModelReady = lazy(() =>
  import('./components/ModelPicker').then((m) => ({ default: m.ModelReady })),
);
const ProjectHome = lazy(() =>
  import('./components/ProjectHome').then((m) => ({ default: m.ProjectHome })),
);
const ProjectDialog = lazy(() =>
  import('./components/ProjectHome').then((m) => ({ default: m.ProjectDialog })),
);
const CommandPalette = lazy(() =>
  import('./components/CommandPalette').then((m) => ({ default: m.CommandPalette })),
);
import { Background } from './components/Background';
import { CopyButton } from './components/CodeBlock';
import { Menu as MoreMenu, type MenuItem } from './components/Menu';
import { ResultCard } from './components/ResultCard';
import { TaskStateIcon } from './components/TaskStateIcon';
import { LaterStep, Transcript } from './components/Transcript';
import { Composer } from './components/Composer';
import { ActivityPanel } from './components/ActivityPanel';
import { ApprovalCard, useApprovalReview } from './components/Approval';
import { ReviewContext } from './components/ReviewContext';
import { ReviewPanel, nextUndo, type Checkpoint, type ReviewTab } from './components/ReviewPanel';
import {
  SessionList,
  taskGroup,
  taskTitle,
  TrashDialog,
  useTrash,
  type SessionChange,
  type TaskRow,
} from './components/SessionList';
import { ToolLimits } from './components/ToolLimits';
import {
  AwayOffer,
  openQuestion,
  OtherAppAsks,
  QuestionCard,
  RunNotice,
} from './components/work/Asks';
import type { WorkPageName, WorkTarget } from './components/work/WorkPage';
import { useVerification } from './hooks/useVerification';
import { useProjectWork, useRunNotice, WorkContext } from './hooks/useProjectWork';
import { openTaskState, taskMark, taskNote, type TaskState } from './lib/task-state';
import { allTools, type ToolChoice } from './lib/tools';
import { running, runState } from './lib/work';
import type { ModelChoice } from './components/ModelPicker';
import type { PaletteCommand } from './components/CommandPalette';
import type { SettingsSection } from './components/SettingsPage';
import { api, unreachable, type Data, type SessionView } from './lib/api';
import { restoredWorkspaceSelection } from './lib/project-navigation';
import { recordedChecks, requiredChecks } from './lib/required-checks';
import { gaveAnswer, lastUserPrompt } from './lib/turns';
import { laterSteps } from './lib/git';
import { pollWhileVisible } from './lib/polling';
import { changeModel } from './lib/model-settings';
import { useSettingsQueue } from './hooks/useSettings';
import { useAttention } from './hooks/useAttention';
import {
  useSessionWorkspace,
  type Attachment,
  type SessionScope,
} from './hooks/useSessionWorkspace';

const noPending: Data[] = [];
/** Wide enough for the chat and the Review panel side by side; index.css has the same limit. */
const wideWindow = window.matchMedia('(min-width: 1001px)');
/** Ways to begin, with the message each one writes and whether it only needs to read. */
const starters: [title: string, text: string, plan: boolean][] = [
  [
    'Explore this project',
    'Inspect this repository and explain its architecture and main entry points.',
    true,
  ],
  [
    'Plan a change',
    'Help me plan the next useful improvement to this project. Inspect it first.',
    true,
  ],
  ['Review my changes', 'Review the current changes for bugs and missing tests.', false],
];
const onResize = (changed: () => void) => {
  wideWindow.addEventListener('change', changed);
  return () => wideWindow.removeEventListener('change', changed);
};

export default function App() {
  const share = location.pathname.match(/^\/share\/([\w-]+)$/);
  return (
    <Suspense
      fallback={
        <div role="status" className="connection-screen">
          Opening Smok…
        </div>
      }
    >
      {share ? <SharedSession id={share[1]} /> : <WorkspaceApp />}
    </Suspense>
  );
}
function WorkspaceApp() {
  const [bootstrap, setBootstrap] = useState<Data>(),
    [sessions, setSessions] = useState<Data[]>([]),
    [error, setError] = useState(''),
    [modal, storeModal] = useState(''),
    [reviewChoice, setReviewChoice] = useState<boolean>(),
    [reviewTab, setReviewTab] = useState<ReviewTab>('changes'),
    [shownRequest, setShownRequest] = useState(''),
    [showSessions, setShowSessions] = useState(false),
    [showProjects, setShowProjects] = useState(false),
    [checkpointsAsked, setCheckpointsAsked] = useState(false),
    [tool, setTool] = useState<ToolChoice>(),
    [sendingSessions, setSendingSessions] = useState<Set<string>>(new Set()),
    [voice, setVoice] = useState(false),
    [newMessages, setNewMessages] = useState(false),
    [catalog, setCatalog] = useState<Data>(),
    [catalogLoading, setCatalogLoading] = useState(false),
    [catalogIssue, setCatalogIssue] = useState(''),
    [changingModel, setChangingModel] = useState(false),
    [job, setJob] = useState<Data>({});
  const { queue, settings, shown, status: savingSettings } = useSettingsQueue();
  const [settingsSection, setSettingsSection] = useState<SettingsSection>();
  const [workTarget, setWorkTarget] = useState<WorkTarget>();
  const [putOff, setPutOff] = useState<ReadonlySet<string>>(new Set());
  const wide = useSyncExternalStore(onResize, () => wideWindow.matches);
  const reviewButton = useRef<HTMLButtonElement>(null);
  const reviewTabButton = useRef<HTMLButtonElement>(null);
  const pageReviewButton = useRef<HTMLButtonElement>(null);
  const changingModelRef = useRef(false);
  const creatingSession = useRef(false);
  const modelChoiceSequence = useRef(0);
  const catalogSequence = useRef(0);
  const refreshModels = useCallback(async (force = false) => {
    const request = ++catalogSequence.current;
    setCatalogLoading(true);
    try {
      const result = await api(
        force ? '/model-catalog/refresh' : '/model-catalog',
        force ? 'POST' : 'GET',
      );
      if (request === catalogSequence.current) {
        setCatalog(result);
        setCatalogIssue('');
      }
      return result;
    } catch (error) {
      if (request === catalogSequence.current)
        setCatalogIssue(String(error).replace(/^Error: /, ''));
    } finally {
      if (request === catalogSequence.current) setCatalogLoading(false);
    }
  }, []);
  const panelRevision = useRef(0);
  const setModal = useCallback((name: string) => {
    panelRevision.current += 1;
    storeModal(name);
  }, []);
  const report = useCallback((e: unknown) => setError(String(e).replace(/^Error: /, '')), []);
  const refreshSequence = useRef(0);
  const refreshSessions = useCallback(async () => {
    const request = ++refreshSequence.current;
    try {
      const rows = await api<Data[]>('/sessions');
      if (request === refreshSequence.current) {
        setSessions(rows);
        return rows;
      }
    } catch (error) {
      if (request === refreshSequence.current) report(error);
    }
  }, [report]);
  // Assigned below, once the functions it needs exist.
  const whenIdle = useRef<(scope: SessionScope, finishedNormally: boolean) => void>(() => {});
  const workspace = useSessionWorkspace(
    report,
    (scope, finishedNormally) => whenIdle.current(scope, finishedNormally),
    () => void refreshModels(false),
    // It answers again, so a notice that it does not would be wrong now.
    () => setError((notice) => (notice === unreachable ? '' : notice)),
  );
  const {
    selected,
    view,
    events,
    connection,
    requests,
    unattended,
    selecting,
    capture,
    current,
    applyView,
    draft,
    setDraft,
    clearSubmittedDraft,
    queued,
    setQueued,
    history: loadedHistory,
    historyRevision,
    loadingHistory,
    loadEarlier,
    select: selectSession,
    open: openSession,
    branch: branchSession,
  } = workspace;
  const { prompt, attachments, checks } = draft;
  const build = view?.state?.mode === 'build';
  const latestAttachments = useRef(attachments);
  useLayoutEffect(() => {
    latestAttachments.current = attachments;
  }, [attachments]);
  const sending = sendingSessions.has(selected);
  const setPrompt = (value: string | ((text: string) => string)) =>
    setDraft((d) => ({ prompt: typeof value === 'function' ? value(d.prompt) : value }));
  const setAttachments = (value: Attachment[] | ((items: Attachment[]) => Attachment[])) =>
    setDraft((d) => ({ attachments: typeof value === 'function' ? value(d.attachments) : value }));
  const mainPanel = useRef<HTMLElement>(null);
  const scroll = useRef<HTMLDivElement>(null),
    textarea = useRef<HTMLTextAreaElement>(null),
    nearBottom = useRef(true),
    scrolledTo = useRef(0),
    recognizer = useRef<any>(null);
  const openProjects = useCallback(() => {
    recognizer.current?.abort();
    setVoice(false);
    setModal('');
    setShowProjects(true);
  }, [setModal]);
  useEffect(() => {
    window.addEventListener('smok:open-projects', openProjects);
    return () => window.removeEventListener('smok:open-projects', openProjects);
  }, [openProjects]);
  const reportFor = useCallback(
    (scope: SessionScope, error: unknown) => {
      if (current(scope)) report(error);
    },
    [current, report],
  );
  const prepareNavigation = useCallback(() => {
    recognizer.current?.abort();
    setVoice(false);
    setShowSessions(false);
    setModal('');
    setSettingsSection(undefined);
    setWorkTarget(undefined);
    // Over a small window the panel would hide the chat that was just chosen.
    if (!wideWindow.matches) setReviewChoice(undefined);
    setError('');
    // A question that was put off comes back with its task.
    setPutOff(new Set());
    setCheckpointsAsked(false);
    nearBottom.current = true;
    scrolledTo.current = 0;
  }, [setModal]);
  const select = useCallback(
    (id: string) => {
      prepareNavigation();
      return selectSession(id);
    },
    [prepareNavigation, selectSession],
  );
  const newSession = useCallback(async () => {
    if (creatingSession.current) return;
    creatingSession.current = true;
    try {
      prepareNavigation();
      await openSession();
      refreshSessions();
    } finally {
      creatingSession.current = false;
    }
  }, [prepareNavigation, openSession, refreshSessions]);
  const sessionChanged = async ({ id, trashed }: SessionChange) => {
    const scope = capture();
    const rows = await refreshSessions();
    if (trashed && scope.id === id && current(scope)) {
      const navigation = rows?.[0] ? select(rows[0].id) : newSession();
      // Keep Trash/Undo reachable when removing the active chat on a phone.
      if (showSessions) setShowSessions(true);
      await navigation;
    }
  };
  // A page covers the chat, which stays as it was; leaving returns to the same place.
  const pageOpen = !!settingsSection || !!workTarget;
  const pageOpener = useRef<Element | null>(null);
  const pageLeft = useRef(false);
  const beforePage = useCallback(() => {
    const active = document.activeElement;
    if (!document.querySelector('.settings-page'))
      pageOpener.current = active?.closest('[role="dialog"]') ? null : active;
    setModal('');
    setShowSessions(false);
  }, [setModal]);
  const openSettings = useCallback(
    (section?: SettingsSection) => {
      beforePage();
      setWorkTarget(undefined);
      setSettingsSection((open) => section || open || 'models');
      // Another window may have changed them.
      queue.refresh().catch(report);
    },
    [beforePage, queue, report],
  );
  const openWork = useCallback(
    (target: WorkTarget) => {
      beforePage();
      setSettingsSection(undefined);
      setWorkTarget(target);
    },
    [beforePage],
  );
  const openComparison = useCallback((id: string) => openWork({ page: 'compare', id }), [openWork]);
  const closePage = useCallback(() => {
    pageLeft.current = true;
    setModal('');
    setSettingsSection(undefined);
    setWorkTarget(undefined);
  }, [setModal]);
  /** From a notification: straight to the task that asks. */
  const openAsking = (id: string) => {
    setShowProjects(false);
    if (id === capture().id) closePage();
    else void select(id);
  };
  const attention = useAttention({
    requests,
    unattended,
    connected: connection === 'Connected',
    desktop: !!bootstrap?.desktop,
    saved: bootstrap?.notifications,
    open: openAsking,
  });
  useEffect(() => {
    if (pageOpen || !pageLeft.current) return;
    pageLeft.current = false;
    const opener = pageOpener.current;
    if (opener instanceof HTMLElement && opener.checkVisibility?.({ visibilityProperty: true }))
      opener.focus({ preventScroll: true });
    else mainPanel.current?.focus({ preventScroll: true });
  }, [pageOpen]);
  useEffect(() => {
    let alive = true;
    (async () => {
      const fragment = new URLSearchParams(location.hash.slice(1));
      const token = fragment.get('token');
      if (token) {
        await api('/login', 'POST', { token });
        history.replaceState(null, '', location.pathname);
      }
      const data = await api('/bootstrap');
      if (!alive) return;
      setBootstrap(data);
      if (data.mode === 'projects') return;
      queue.load(data.settings);
      setSessions(data.sessions || []);
      const restored = restoredWorkspaceSelection();
      const initial =
        data.sessions.find((session: Data) => session.id === restored) || data.sessions[0];
      if (initial) await select(initial.id);
      else await newSession();
    })().catch((error) => {
      if (alive) report(error);
    });
    return () => {
      alive = false;
      recognizer.current?.abort();
    };
  }, [select, newSession, report, queue]);
  // A new launch link opened in this tab changes only what follows the #, which loads nothing.
  useEffect(() => {
    const connect = async () => {
      const token = new URLSearchParams(location.hash.slice(1)).get('token');
      if (!token) return;
      history.replaceState(null, '', location.pathname);
      try {
        await api('/login', 'POST', { token });
        location.reload();
      } catch (error) {
        report(error);
      }
    };
    window.addEventListener('hashchange', connect);
    return () => window.removeEventListener('hashchange', connect);
  }, [report]);
  // Look for models once at the start, and again when something they depend on changes.
  const modelInputs = useMemo(
    () =>
      settings &&
      JSON.stringify([
        settings.profiles,
        settings.hidden_models,
        settings.default_model,
        settings.secrets,
      ]),
    [settings],
  );
  const lookedForModels = useRef(false);
  useEffect(() => {
    if (!modelInputs) return;
    void refreshModels(!lookedForModels.current);
    lookedForModels.current = true;
  }, [modelInputs, refreshModels]);
  // When earlier history is put in front, keep the rows the reader was looking at in
  // place instead of jumping, and do not announce them as new messages.
  const heightBefore = useRef(0);
  const appliedHistory = useRef(historyRevision);
  const historyJustLoaded = useRef(false);
  useLayoutEffect(() => {
    const element = scroll.current;
    if (!element) return;
    if (appliedHistory.current !== historyRevision) {
      appliedHistory.current = historyRevision;
      element.scrollTop += element.scrollHeight - heightBefore.current;
      historyJustLoaded.current = true;
    }
    heightBefore.current = element.scrollHeight;
  }, [events, historyRevision]);
  useEffect(() => {
    if (historyJustLoaded.current) {
      historyJustLoaded.current = false;
      return;
    }
    if (nearBottom.current) {
      scroll.current?.scrollTo({ top: scroll.current.scrollHeight, behavior: 'instant' });
      setNewMessages(false);
    } else setNewMessages(true);
  }, [events, view?.pending]);
  // The result arrives a moment after the last message, and what opens above the message
  // box takes room from the conversation. Neither may hide the end from who reads it.
  const pinToEnd = useCallback(() => {
    const element = scroll.current;
    if (element && nearBottom.current) element.scrollTop = element.scrollHeight;
  }, []);
  // Opening a step makes the conversation longer too, so its length is measured as it changes.
  const contentArea = useCallback((element: HTMLDivElement) => {
    const observer = new ResizeObserver(() => {
      if (scroll.current) heightBefore.current = scroll.current.scrollHeight;
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const scrollArea = useCallback(
    (element: HTMLDivElement) => {
      scroll.current = element;
      const observer = new ResizeObserver(pinToEnd);
      observer.observe(element);
      return () => {
        observer.disconnect();
        scroll.current = null;
      };
    },
    [pinToEnd],
  );
  const workspaceReady = !!bootstrap && bootstrap.mode !== 'projects';
  useEffect(() => {
    if (!workspaceReady) return;
    // The session list is not refreshed while the tab is in the background.
    return pollWhileVisible(() => void refreshSessions(), 7000);
  }, [refreshSessions, workspaceReady]);
  const stopTurn = useCallback(() => {
    const scope = capture();
    if (!scope.id) return;
    api(`/sessions/${scope.id}/stop`, 'POST', {}).catch((error) => reportFor(scope, error));
  }, [capture, reportFor]);
  // Esc is a stop key only for a turn this page drives, and only from the conversation.
  const stoppable = !!view?.busy && !!view?.owned && !selecting;
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (!workspaceReady || showProjects) return;
      const command = e.metaKey || e.ctrlKey;
      if (command && e.key === ',') {
        e.preventDefault();
        openSettings();
      }
      if (
        e.key === 'Escape' &&
        pageOpen &&
        !command &&
        !e.defaultPrevented &&
        !e.isComposing &&
        !modal &&
        !showSessions &&
        !document.querySelector('[role="dialog"]') &&
        // In a form, Escape must not throw away what was typed.
        !document.activeElement?.closest('form, input:not([type="radio"]), select, textarea')
      ) {
        e.preventDefault();
        closePage();
      }
      if (command && e.key === 'Enter') {
        e.preventDefault();
        newSession();
      }
      if (command && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'k') {
        if (modal === 'palette') {
          e.preventDefault();
          setModal('');
        } else if (!modal && !document.querySelector('[role="dialog"]')) {
          e.preventDefault();
          recognizer.current?.abort();
          setShowSessions(false);
          setModal('palette');
        }
      }
      if (
        e.key === 'Escape' &&
        !command &&
        !e.shiftKey &&
        !e.altKey &&
        !e.defaultPrevented &&
        !e.isComposing &&
        stoppable &&
        !pageOpen &&
        !modal &&
        !showSessions &&
        // An open dialog, preview, menu or note about the model owns Esc.
        !document.querySelector(
          '[role="dialog"], [role="tooltip"], [role="menu"], .composer details[open]',
        )
      ) {
        const focused = document.activeElement;
        if (
          !focused ||
          focused === document.body ||
          focused.closest('.composer-area, .chat-scroll')
        ) {
          e.preventDefault();
          stopTurn();
        }
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [
    workspaceReady,
    showProjects,
    showSessions,
    modal,
    stoppable,
    pageOpen,
    newSession,
    openSettings,
    closePage,
    setModal,
    stopTurn,
  ]);
  const sessionRequest = useCallback(
    async (suffix: string, method = 'GET', body?: unknown) => {
      const scope = capture();
      if (!scope.id || selecting) return;
      try {
        const result = await api<SessionView>(`/sessions/${scope.id}${suffix}`, method, body);
        applyView(scope, result);
        return current(scope) ? result : undefined;
      } catch (error) {
        reportFor(scope, error);
      }
    },
    [capture, selecting, applyView, current, reportFor],
  );
  // A saved setting can change the open chat's model, tools or permissions.
  const reloadSession = useRef(sessionRequest);
  useEffect(() => {
    reloadSession.current = sessionRequest;
  });
  const revision = settings?.revision;
  const seenRevision = useRef<string>(undefined);
  useEffect(() => {
    if (seenRevision.current && revision && seenRevision.current !== revision)
      void reloadSession.current('');
    seenRevision.current = revision;
  }, [revision]);
  const allowAllTools = async () => {
    const scope = capture();
    const name = view?.state?.model;
    if (!name) return;
    try {
      await queue.save(changeModel(name, { tool_set: 'full' }));
      if (current(scope)) await sessionRequest('');
    } catch (e) {
      if (current(scope)) report(e);
    }
  };
  const update = (body: Data) => sessionRequest('', 'PATCH', body);
  /** Starts an action of the chat, or fails with the reason. */
  const act = useCallback(
    async (action: string, data: Data = {}) => {
      const scope = capture();
      if (!scope.id || selecting) throw Error('This task is still opening. Try again in a moment.');
      setError('');
      await api(`/sessions/${scope.id}/actions`, 'POST', { action, data });
      if (current(scope)) await sessionRequest('');
    },
    [capture, selecting, current, sessionRequest],
  );
  const run = async (action: string, data: Data = {}) => {
    const scope = capture();
    if (!scope.id || selecting) return;
    try {
      await act(action, data);
    } catch (error) {
      reportFor(scope, error);
    }
  };
  /** Whether a new prompt may start a turn in the selected session right now. */
  const canPrompt = (scope: SessionScope) =>
    !sending &&
    !view?.busy &&
    !!view?.owned &&
    !selecting &&
    !changingModelRef.current &&
    !!scope.id;
  const postPrompt = async (
    scope: SessionScope,
    text: string,
    images: { media_type: string; data: string }[],
    checkText: string | undefined,
    accepted?: () => void,
    automatic = false,
  ) => {
    const { commands, error } = requiredChecks(checkText, build);
    if (error) return reportFor(scope, error);
    setSendingSessions((ids) => new Set(ids).add(scope.id));
    try {
      await api(`/sessions/${scope.id}/actions`, 'POST', {
        action: 'prompt',
        ...(automatic ? { automatic } : {}),
        data: {
          prompt: text,
          images: images.map(({ media_type, data }) => ({ media_type, data })),
          ...(commands.length ? { required_checks: commands } : {}),
        },
      });
      accepted?.();
      if (current(scope)) {
        nearBottom.current = true;
        setError('');
        await sessionRequest('');
      }
    } catch (error) {
      reportFor(scope, error);
    } finally {
      setSendingSessions((ids) => {
        const result = new Set(ids);
        result.delete(scope.id);
        return result;
      });
    }
  };
  // Draft revision of the submission in flight, so a second Enter cannot queue a copy.
  const inFlight = useRef<Record<string, number>>({});
  const send = async () => {
    const scope = capture();
    if (!prompt.trim() || !canPrompt(scope)) return;
    const submittedRevision = draft.revision;
    inFlight.current[scope.id] = submittedRevision;
    try {
      await postPrompt(scope, prompt, attachments, checks, () =>
        clearSubmittedDraft(scope.id, submittedRevision),
      );
    } finally {
      delete inFlight.current[scope.id];
    }
  };
  // One follow-up may wait for the running turn. It is sent when this page sees the
  // turn complete; after an error, a stop or a missed ending it stays queued.
  const queueFollowUp = () => {
    if (!prompt.trim() || queued || !view?.owned || selecting || !selected) return;
    if (inFlight.current[selected] === draft.revision) return;
    setQueued(selected, { prompt, attachments, checks });
    setDraft({ prompt: '', attachments: [], checks: undefined });
  };
  const submit = () => {
    if (requiredChecks(checks, build).error) return;
    if (view?.busy || sending) queueFollowUp();
    else void send();
  };
  const postQueued = (scope: SessionScope, automatic = false) => {
    if (queued)
      void postPrompt(
        scope,
        queued.prompt,
        queued.attachments,
        queued.checks,
        () => setQueued(scope.id),
        automatic,
      );
  };
  const sendQueued = () => {
    const scope = capture();
    if (canPrompt(scope)) postQueued(scope);
  };
  const cancelQueued = () => {
    if (!queued || !selected) return;
    setQueued(selected);
    // Nothing typed is lost: the text returns to an empty composer.
    if (!prompt.trim() && !attachments.length && !checks?.trim()) setDraft(queued);
    textarea.current?.focus();
  };
  useLayoutEffect(() => {
    whenIdle.current = (scope, finishedNormally) => {
      void refreshSessions();
      // `view.busy` is still true in this render; the idle event is what clears it.
      if (
        finishedNormally &&
        current(scope) &&
        queued &&
        view?.owned &&
        !view.pending?.length &&
        !sending &&
        !selecting &&
        !changingModelRef.current
      )
        postQueued(scope, true);
    };
  });
  // Retry resends the latest prompt through the same request as the composer.
  const retryLastPrompt = () => {
    const scope = capture();
    const last = lastUserPrompt(events);
    if (last && canPrompt(scope)) {
      try {
        void postPrompt(scope, last.prompt, last.images, recordedChecks(last.checks));
      } catch (error) {
        reportFor(scope, error);
      }
    }
  };
  const latestRetry = useRef(retryLastPrompt);
  useLayoutEffect(() => {
    latestRetry.current = retryLastPrompt;
  });
  // Stable identities keep the memoized transcript from re-rendering on every keystroke.
  const retry = useCallback(() => latestRetry.current(), []);
  // "Edit and branch": continue from the checkpoint before a message, with that
  // message waiting in the new branch's composer.
  const branchAndEdit = async (checkpoint: number, text: string, commands?: string[]) => {
    if (!view?.owned || view.busy || selecting || sending) return;
    let branchChecks;
    try {
      branchChecks = recordedChecks(commands);
    } catch (error) {
      report(error);
      return;
    }
    prepareNavigation();
    const created = await branchSession(checkpoint);
    if (created) {
      setDraft({ prompt: text, attachments: [], checks: branchChecks }, created.id);
      textarea.current?.focus();
    }
    void refreshSessions();
  };
  const latestBranch = useRef(branchAndEdit);
  useLayoutEffect(() => {
    latestBranch.current = branchAndEdit;
  });
  const editAndBranch = useCallback(
    (checkpoint: number, text: string, commands?: string[]) =>
      void latestBranch.current(checkpoint, text, commands),
    [],
  );
  const checkpoints: Data[] | undefined = view?.checkpoints;
  const checkpointRows = (checkpoints || noPending) as Checkpoint[];
  const branchable = useMemo(
    () =>
      new Set<number>((checkpoints || []).filter((item) => !item.abandoned).map((item) => item.id)),
    [checkpoints],
  );
  const modelSelect = useRef<HTMLSelectElement>(null);
  const setLimits = useCallback(() => setModal('budget'), [setModal]);
  const raiseStepLimit = useCallback(() => setModal('step-limit'), [setModal]);
  const chooseAnotherModel = useCallback(() => {
    modelSelect.current?.scrollIntoView({ block: 'nearest' });
    modelSelect.current?.focus();
  }, []);
  // Stable, so typing in the composer does not re-render the transcript.
  const decide = useCallback(
    async (id: string, decision: string, extra?: { hunks?: number[]; reason?: string }) => {
      const scope = capture();
      if (!scope.id || selecting) return;
      try {
        await api(`/sessions/${scope.id}/approvals`, 'POST', {
          request_id: id,
          decision,
          ...extra,
        });
        applyView(scope, (v) =>
          v ? { ...v, pending: v.pending.filter((p: Data) => p.request_id !== id) } : v,
        );
        // Over a small window the panel covers the chat; show what happens next.
        if (!wideWindow.matches) setReviewChoice(undefined);
      } catch (error) {
        reportFor(scope, error);
      }
    },
    [capture, selecting, applyView, reportFor],
  );
  const approval = useApprovalReview(view?.pending || noPending, events);
  const runChecksAgain = (commands: string[]) => {
    const scope = capture();
    if (canPrompt(scope))
      void postPrompt(
        scope,
        'Run the required checks on the files as they are now, and tell me the results. Do not change any files.',
        [],
        recordedChecks(commands),
      );
  };
  const releaseSession = async () => {
    const scope = capture();
    try {
      await api(`/sessions/${scope.id}`, 'DELETE');
      if (current(scope)) await select(scope.id);
      refreshSessions();
    } catch (error) {
      reportFor(scope, error);
    }
  };
  const showJob = async (id: string, offset = 0) => {
    const scope = capture();
    const revision = ++panelRevision.current;
    try {
      const result = await api(`/sessions/${scope.id}/jobs/${id}?offset=${offset}`);
      if (current(scope) && revision === panelRevision.current) {
        setJob(result);
        setModal('job');
      }
    } catch (error) {
      reportFor(scope, error);
    }
  };
  const addFiles = async (files: FileList | File[]) => {
    const scope = capture();
    if (!view?.owned || selecting) return;
    if (!view?.vision) {
      report(
        'Select a model that supports images, or turn on “Can look at pictures” for it in Settings.',
      );
      return;
    }
    try {
      const added: Attachment[] = [];
      for (const file of Array.from(files)) {
        if (
          !['image/png', 'image/jpeg', 'image/webp'].includes(file.type) ||
          file.size > 2 * 1024 * 1024
        )
          throw Error('Use PNG, JPEG, or WebP images up to 2 MiB each.');
        const data = await new Promise<string>((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(String(reader.result).split(',')[1]);
          reader.onerror = reject;
          reader.readAsDataURL(file);
        });
        added.push({ name: file.name, media_type: file.type, data });
      }
      if (!current(scope)) return;
      // Reading files is asynchronous; check against the draft as it is now.
      if (latestAttachments.current.length + added.length > 4) {
        report('Attach at most four images.');
        return;
      }
      setAttachments((a) => (a.length + added.length > 4 ? a : [...a, ...added]));
    } catch (e) {
      reportFor(scope, e);
    }
  };
  const startVoice = () => {
    const scope = capture();
    const Speech = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!Speech) {
      setModal('');
      report('Voice input is unavailable in this browser. Use your system’s dictation shortcut.');
      return;
    }
    const r = new Speech();
    recognizer.current = r;
    r.lang = navigator.language;
    r.interimResults = false;
    r.continuous = false;
    r.onresult = (e: any) =>
      current(scope) &&
      setPrompt((p) =>
        (
          p +
          ' ' +
          Array.from(e.results)
            .map((x: any) => x[0].transcript)
            .join(' ')
        ).trim(),
      );
    r.onerror = (e: any) => {
      if (!current(scope)) return;
      report('Voice input: ' + e.error);
      setVoice(false);
    };
    r.onend = () => {
      if (current(scope)) setVoice(false);
    };
    try {
      r.start();
      setVoice(true);
      setModal('');
    } catch (e) {
      report(e);
    }
  };
  const editable = !!view?.owned && !view?.busy && !selecting && !changingModel,
    model = view?.state?.model || settings?.default_model || 'Choose model',
    savedModels: Data[] | undefined = settings?.models,
    activeEvents =
      !!view?.pending?.length ||
      events.some((e) =>
        ['turn_started', 'text_delta', 'error', 'action_result', 'history_restored'].includes(
          e.type,
        ),
      ),
    // A comparison shows in the chat, but it leaves the files alone, so there is nothing to review.
    comparisonShown = events.some((e) => e.type === 'council_started'),
    writing = !!view?.busy && !view.pending?.length && events.at(-1)?.type === 'text_delta',
    project = (view?.workspace || bootstrap?.workspace || 'Workspace').split('/').at(-1);
  // Left alone, the panel appears beside a chat once there is something in it, where the
  // window has room for both.
  const reviewOpen = !!selected && (reviewChoice ?? (wide && activeEvents));
  /** Nothing has been asked in this task yet. */
  const fresh = !!view && !activeEvents && !comparisonShown && !view.busy;
  const laterRows = useMemo(() => laterSteps(events), [events]);
  const verification = useVerification(
    view && !selecting && (!fresh || reviewOpen) ? selected : '',
    !!view?.busy,
    checkpointRows.map((item) => `${item.id}${item.undone ? 'u' : ''}`).join(),
  );
  const trash = useTrash({
    onChanged: sessionChanged,
    onError: report,
    disabled: selecting || changingModel || sending,
  });
  const projectWork = useProjectWork(
    workspaceReady,
    !!workTarget || (reviewOpen && reviewTab === 'checks'),
    `${selected}:${!!view?.busy}`,
  );
  const { snapshot, refresh: refreshWork } = projectWork;
  const {
    run: runNews,
    follow: followRun,
    dismiss: dismissRun,
  } = useRunNotice(snapshot, selected, workTarget?.page);
  const launch = useCallback(
    async (path: string, data: Data) => {
      const scope = capture();
      const result = await api(path, 'POST', data);
      if (typeof result?.id === 'string') followRun(result.id);
      await refreshWork();
      if (current(scope)) await sessionRequest('');
      void refreshSessions();
      return result as Data;
    },
    [capture, current, followRun, refreshWork, sessionRequest, refreshSessions],
  );
  // A proposed edit is read in the panel, so bring it up when one starts waiting.
  if (approval.item?.diff && approval.id !== shownRequest) {
    setShownRequest(approval.id);
    setReviewTab('changes');
    if (wide) setReviewChoice(undefined);
  }
  const catalogModels = useMemo<ModelChoice[]>(
    () =>
      catalog?.models ||
      (savedModels || []).map((row: Data) => ({
        selector: row.name,
        name: row.name,
        model: row.name,
        label: row.name,
        provider: row.name.split('/')[0],
        engine: 'smok',
        source: 'saved',
        available: true,
        context_limits: row.context_limits,
      })),
    [catalog?.models, savedModels],
  );
  const workflowModels = useMemo(
    () =>
      catalogModels
        .filter((choice) => choice.selectable !== false)
        .map((choice) => ({ ...choice, name: choice.selector })),
    [catalogModels],
  );
  const ownRuns = snapshot?.runs.filter((run) => run.session_id === selected) || [];
  const idle = editable && !sending && !ownRuns.some(running);
  // Codex or Claude Code asks through its own run, not through the chat.
  const otherApp = ownRuns.find((run) => run.native_id && run.owned && run.pending?.length);
  const modelLabel = (selector?: string) =>
    catalogModels.find((choice) => choice.selector === selector)?.label ||
    selector?.replace(/^native:(codex|claude-code):/, '').replace(/^[^/]+\//, '') ||
    'New task';
  const chooseModel = async (selector: string) => {
    if (changingModelRef.current || selecting || view?.busy) return false;
    modelChoiceSequence.current += 1;
    changingModelRef.current = true;
    setChangingModel(true);
    try {
      const result = view?.owned
        ? await update({ model: selector })
        : await openSession({ ...(selected ? { resume: selected } : {}), model: selector });
      if (result) {
        setError('');
        void refreshSessions();
      }
      return !!result;
    } finally {
      changingModelRef.current = false;
      setChangingModel(false);
    }
  };
  /** Moves this chat to the first usable model of a signed-in account. */
  const chooseAccount = async (provider: 'codex' | 'claude-code') => {
    const scope = capture();
    const revision = panelRevision.current;
    const request = ++modelChoiceSequence.current;
    const result = await refreshModels(true);
    if (
      !current(scope) ||
      revision !== panelRevision.current ||
      request !== modelChoiceSequence.current
    )
      return;
    const rows: ModelChoice[] = result?.models || catalogModels;
    const choice = rows.find((row) => row.engine === provider && row.selectable !== false);
    closePage();
    if (choice) await chooseModel(choice.selector);
    else report('This account returned no usable models. Check it under Settings, then try again.');
  };
  const settingsCommand = (
    section: SettingsSection,
    label: string,
    keywords: string,
  ): PaletteCommand => ({
    id: 'settings-' + section,
    group: 'Settings',
    label,
    keywords,
    opensPanel: true,
    run: () => openSettings(section),
  });
  const workCommand = (page: WorkPageName, label: string, keywords: string): PaletteCommand => ({
    id: page,
    group: 'Actions',
    label,
    // What all of them used to be under.
    keywords: keywords + ' workbench',
    disabled: !selected || selecting || !view,
    opensPanel: true,
    run: () => openWork({ page }),
  });
  const toolChoices = allTools(view?.extensions);
  const openTool = (choice: ToolChoice) => {
    setTool(choice);
    setModal('tools');
  };
  const paletteCommands = (): PaletteCommand[] => {
    const mode = view?.state?.mode;
    const busyList = selecting || changingModel || sending;
    return [
      ...tasks
        .filter((row) => row.id !== selected)
        .map((row) => ({
          id: 'session-' + row.id,
          group: taskGroup,
          label: taskTitle(row.title),
          hint: taskNote(row.state, row.versions),
          keywords: 'open go switch',
          disabled: busyList,
          run: () => void select(row.id),
        })),
      {
        id: 'new-chat',
        group: 'Actions',
        label: 'New task',
        hint: '⌘ ↵',
        keywords: 'session chat create start',
        disabled: selecting,
        run: () => void newSession(),
      },
      {
        id: 'stop',
        group: 'Actions',
        label: 'Stop Smok',
        hint: 'Esc',
        keywords: 'cancel interrupt halt turn',
        disabled: !view?.busy || selecting,
        run: stopTurn,
      },
      {
        id: 'mode-plan',
        group: 'Actions',
        label: 'Switch to Plan',
        hint: mode === 'plan' ? 'Now' : 'Reads and answers only',
        keywords: 'agent mode read only',
        disabled: !editable || mode === 'plan',
        run: () => void update({ mode: 'plan' }),
      },
      {
        id: 'mode-build',
        group: 'Actions',
        label: 'Switch to Build',
        hint: mode === 'build' ? 'Now' : 'Can change files',
        keywords: 'agent mode edit write',
        disabled: !editable || mode === 'build',
        run: () => void update({ mode: 'build' }),
      },
      workCommand('compare', 'Compare two models', 'council candidates versions'),
      workCommand('opinion', 'Get a second opinion', 'oracle consult ask another model'),
      workCommand('experiment', 'Run an experiment', 'lab hypothesis undo browser test'),
      workCommand('handoff', 'Hand off to another app', 'codex claude code continue'),
      workCommand('tasks', 'Plans and notes', 'open tasks decisions memory scope'),
      {
        id: 'review',
        group: 'Actions',
        label: reviewOpen ? 'Close Review' : 'Open Review',
        keywords: 'changes diff checks verification context panel',
        disabled: !selected,
        run: () => setReviewChoice(!reviewOpen),
      },
      {
        id: 'git',
        group: 'Actions',
        label: 'Commit, push or open a pull request',
        keywords: 'git github pr branch publish review',
        disabled: !selected,
        run: () => {
          setReviewTab('git');
          setReviewChoice(true);
        },
      },
      ...taskActions
        .filter((item) => item.id !== 'trash')
        .map(({ id, title, note, disabled, run }) => ({
          id: 'task-' + id,
          group: 'Actions',
          label: title,
          hint: note,
          keywords: 'this task session release export',
          disabled,
          opensPanel: id !== 'terminal',
          run,
        })),
      {
        id: 'focus-composer',
        group: 'Actions',
        label: 'Go to the message box',
        keywords: 'composer prompt write type focus',
        disabled: !view?.owned,
        run: () => {},
      },
      {
        id: 'projects',
        group: 'Actions',
        label: 'Open another project',
        keywords: 'folder workspace switch',
        opensPanel: true,
        run: openProjects,
      },
      {
        id: 'trash',
        group: 'Actions',
        label: 'Open the Trash',
        keywords: 'deleted restore',
        opensPanel: true,
        run: openTrash,
      },
      ...toolChoices.map((tool) => ({
        id: `tool-${tool.action}-${tool.name || ''}`,
        group: 'Tools',
        label: tool.title,
        hint: tool.note,
        keywords: 'workflow ' + tool.action,
        disabled: !editable,
        opensPanel: true,
        run: () => openTool(tool),
      })),
      {
        id: 'settings',
        group: 'Settings',
        label: 'Models',
        hint: '⌘ ,',
        keywords: 'open settings preferences default temperature',
        opensPanel: true,
        run: () => openSettings('models'),
      },
      settingsCommand('accounts', 'Accounts and keys', 'open sign in connect provider api codex'),
      settingsCommand('permissions', 'Permissions', 'open ask allow rules docker sandbox'),
      settingsCommand('tools', 'Tools and MCP servers', 'open web search extensions'),
      settingsCommand('setup', 'Setup checks', 'open test model connection python diagnostics'),
    ];
  };
  if (!bootstrap)
    return (
      <div className="connection-screen">
        <img src="/brand/dragon_mascot_512.png" alt="Smok" />
        <h1>{error ? 'Smok is not connected' : 'Opening Smok…'}</h1>
        {error && (
          <>
            <p>{error}</p>
            <p className="muted">
              Open the link that <code>smok --gui</code> prints in the terminal.
            </p>
          </>
        )}
      </div>
    );
  if (bootstrap.mode === 'projects') return <ProjectHome />;
  const errorNotice = error && (
    <div className="toast-error" role="alert">
      <CircleAlert size={18} aria-hidden="true" />
      <span>{error}</span>
      <Button size="icon" variant="ghost" aria-label="Dismiss error" onClick={() => setError('')}>
        <X size={16} />
      </Button>
    </div>
  );
  const openedQuestion = openQuestion(snapshot, selected, putOff);
  const question = idle && !approval.item && !otherApp && !workTarget ? openedQuestion : undefined;
  const asking = !!approval.item || !!otherApp;
  const listed = sessions.find((row) => row.id === selected);
  // What this page sees is newer than the list, which is read every few seconds.
  const seen: ReturnType<typeof openTaskState> = view
    ? openTaskState({
        events,
        busy: !!view.busy || ownRuns.some(running),
        waiting: asking,
        question: !!openedQuestion,
        report: verification.report,
      })
    : {};
  const openState: TaskState | undefined = seen.state || listed?.state;
  const openVersions = seen.versions ?? listed?.versions;
  const title = taskTitle(view?.title || listed?.title);
  const tasks: TaskRow[] = sessions.map((row) => ({
    ...(row as TaskRow),
    modelLabel: modelLabel(row.model),
    ...(row.id === selected && view
      ? {
          busy: view.busy,
          title: view.title,
          owned: view.owned,
          state: openState || 'answered',
          versions: openVersions,
        }
      : {}),
  }));
  const openTrash = () => {
    setShowSessions(false);
    setModal('trash');
  };
  const askForCheckpoints = () => {
    setReviewTab('changes');
    setReviewChoice(true);
    setCheckpointsAsked(true);
  };
  /** The command the model ran itself is offered as the check, ready to change or remove. */
  const addCheck = (command = '') => {
    setDraft({ checks: command });
    textarea.current?.focus();
  };
  const taskActions: MenuItem[] = [
    {
      id: 'share',
      icon: <Share2 size={18} />,
      title: 'Share a read-only copy',
      note: 'You see the exact text first',
      disabled: fresh || !!view?.busy,
      run: () => setModal('share'),
    },
    {
      id: 'terminal',
      icon: <SquareTerminal size={18} />,
      title: 'Continue in the terminal',
      note: 'Hands this task to the smok command',
      disabled: !editable || fresh,
      run: () => void releaseSession(),
    },
    {
      id: 'checkpoints',
      icon: <History size={18} />,
      title: 'Go back to a checkpoint',
      note: 'After any earlier message',
      disabled: !checkpointRows.length,
      run: askForCheckpoints,
    },
    {
      id: 'trash',
      icon: <Trash2 size={18} />,
      title: 'Move to Trash',
      note: 'You can restore it later',
      disabled: trash.disabled || !!view?.busy,
      run: () => void trash.change({ id: selected, title }, true),
    },
  ];
  // On a phone the three parts of the window take turns.
  const phoneTab = showSessions
    ? 'tasks'
    : reviewOpen && !settingsSection
      ? 'review'
      : pageOpen
        ? undefined
        : 'conversation';
  const showPhoneTab = (tab: 'tasks' | 'conversation' | 'review') => {
    setModal('');
    setShowSessions(tab === 'tasks');
    if (tab === 'tasks') return;
    if (tab === 'conversation' || settingsSection) closePage();
    setReviewChoice(tab === 'review' ? true : undefined);
  };
  const showChanges = () => {
    setReviewTab('changes');
    setReviewChoice(true);
  };
  // Shown where the person is: above the message box, or on the page that is open.
  const asks = (
    <>
      <ApprovalCard
        review={approval}
        decide={decide}
        disabled={connection !== 'Connected' || selecting}
        soon={requests.some((request) => request.soon && request.id === approval.id)}
        changesVisible={reviewOpen && reviewTab === 'changes'}
        onShowChanges={showChanges}
      />
      {otherApp && <OtherAppAsks run={otherApp} approval={otherApp.pending![0]} />}
    </>
  );
  const resumeHere = () => {
    prepareNavigation();
    // Someone who opened the chat from a page wants to go on there.
    setWorkTarget(workTarget);
    void openSession({ resume: selected }).then(refreshSessions);
  };
  return (
    <WorkContext.Provider value={projectWork}>
      <div
        className={
          'app-shell ' +
          (reviewOpen ? '' : 'review-hidden ') +
          (settingsSection && shown ? 'settings-open' : workTarget && view ? 'work-open' : '')
        }
        data-connection={connection}
      >
        <aside
          className={'sidebar ' + (showSessions ? 'mobile-open' : '')}
          aria-label="Project and tasks"
        >
          <button className="project-switch" aria-label="Open projects" onClick={openProjects}>
            <img src="/brand/dragon_mascot_512.png" alt="" />
            <span title={bootstrap.workspace}>{project}</span>
            <ChevronDown size={16} aria-hidden="true" />
          </button>
          <Button
            className="new-session"
            variant="outline"
            onClick={newSession}
            disabled={selecting}
          >
            <Plus size={18} aria-hidden="true" />
            New task
          </Button>
          <Button
            className="rail-search"
            variant="outline"
            onClick={() => {
              setShowSessions(false);
              setModal('palette');
            }}
          >
            <Search size={18} aria-hidden="true" />
            Search or jump to…
          </Button>
          {/* On a phone the list is all there is to see. */}
          {showSessions && errorNotice}
          <SessionList
            tasks={tasks}
            selected={selected}
            trash={trash}
            onSelect={async (id) => {
              await select(id);
            }}
          />
          <div className="sidebar-bottom">
            {connection !== 'Connected' && (
              <p className="connection-status" role="status">
                <CircleAlert size={18} aria-hidden="true" />
                {connection}
              </p>
            )}
            <Button
              aria-current={workTarget?.page === 'tasks' ? 'page' : undefined}
              variant="ghost"
              disabled={!selected || selecting || !view}
              onClick={() => openWork({ page: 'tasks' })}
            >
              <NotebookText size={18} aria-hidden="true" />
              Plans and notes
            </Button>
            <Button variant="ghost" onClick={openTrash}>
              <Trash2 size={18} aria-hidden="true" />
              Trash
            </Button>
            <Button
              aria-current={settingsSection ? 'page' : undefined}
              variant="ghost"
              onClick={() => openSettings()}
            >
              <SlidersHorizontal size={18} aria-hidden="true" />
              Settings
            </Button>
          </div>
        </aside>
        <main ref={mainPanel} tabIndex={-1} className={'main-panel ' + (fresh ? 'new-task' : '')}>
          <header className="topbar">
            <h1>{title}</h1>
            {!fresh && openState && (
              <span className={'task-state mark-' + taskMark(openState)} role="status">
                <TaskStateIcon state={openState} />
                <span>{taskNote(openState, openVersions)}</span>
              </span>
            )}
            {!reviewOpen && (
              <Button
                className="review-button"
                variant="ghost"
                ref={reviewButton}
                disabled={!selected}
                title="Changes, checks and what the model sees"
                onClick={() => setReviewChoice(true)}
              >
                <FileText size={18} aria-hidden="true" />
                Review
              </Button>
            )}
            <MoreMenu
              className="task-menu"
              label="More about this task"
              icon={<Ellipsis size={18} />}
              disabled={!selected || selecting}
              items={taskActions}
            />
          </header>
          {!showSessions && errorNotice}
          {!view?.owned && selected && view && (
            <div className="watch-banner">
              <span>
                You are looking at a saved task. Continue it here, or in a terminal with{' '}
                <code>smok --resume {selected}</code>
                <CopyButton text={`smok --resume ${selected}`} label="Copy the command" />
              </span>
              <Button variant="outline" disabled={selecting} onClick={resumeHere}>
                Continue here
              </Button>
            </div>
          )}
          <div
            ref={scrollArea}
            className="chat-scroll"
            onScroll={() => {
              const e = scroll.current!;
              if (e.scrollHeight - e.scrollTop - e.clientHeight < 100) {
                nearBottom.current = true;
                setNewMessages(false);
              }
              // Only going up leaves the end. The conversation may have grown since it was
              // scrolled there, which this is told about a moment later.
              else if (e.scrollTop < scrolledTo.current) nearBottom.current = false;
              scrolledTo.current = e.scrollTop;
            }}
          >
            <div ref={contentArea} className="chat-content" key={selected}>
              {(view?.truncated_events || loadedHistory) && (
                <div className="history-window" role="status">
                  <span className="muted">
                    {!loadedHistory
                      ? 'Only the latest part is shown.'
                      : !loadedHistory.more
                        ? 'This is the beginning of the task.'
                        : loadedHistory.limit >= 6000
                          ? 'This is as far back as the app shows. The rest is kept in the saved record.'
                          : 'Earlier parts can still be loaded.'}
                  </span>
                  {(loadedHistory ? loadedHistory.more && loadedHistory.limit < 6000 : true) && (
                    <Button
                      variant="outline"
                      disabled={loadingHistory || selecting}
                      onClick={() => void loadEarlier()}
                    >
                      {loadingHistory ? 'Loading…' : 'Load earlier messages'}
                    </Button>
                  )}
                </div>
              )}
              {fresh ? (
                <div className="welcome">
                  <img src="/brand/dragon_mascot_512.png" alt="" />
                  <h2>What should we work on?</h2>
                </div>
              ) : (
                // A polite log: finished rows are announced, a paragraph still being
                // written is held back until it settles.
                <div
                  className="transcript-log"
                  role="log"
                  aria-label="Conversation"
                  aria-busy={writing}
                  tabIndex={0}
                >
                  <Transcript
                    events={events}
                    pending={view?.pending || noPending}
                    busy={!!view?.busy && connection === 'Connected'}
                    onRetry={view?.owned && !view.busy ? retry : undefined}
                    stepLimit={view?.limits?.max_iterations}
                    onRaiseLimit={view?.limits?.max_iterations < 100 ? raiseStepLimit : undefined}
                    onChooseModel={chooseAnotherModel}
                    onEditBranch={view?.owned ? editAndBranch : undefined}
                    branchable={branchable}
                    actionsDisabled={!editable || sending}
                    onOpenComparison={openComparison}
                  />
                </div>
              )}
              <ActivityPanel
                events={events}
                busy={!!view?.busy}
                pending={view?.pending || noPending}
                connection={connection}
              />
              {!fresh && !view?.busy && openState && verification.report && (
                <ResultCard
                  state={seen.last || openState}
                  report={verification.report}
                  answered={gaveAnswer(events)}
                  kept={snapshot?.promises.map((promise) => promise.check)}
                  undoTarget={nextUndo(checkpointRows, verification.report)}
                  editable={editable && !sending}
                  onShown={pinToEnd}
                  onSee={showChanges}
                  onUndo={() => run('undo')}
                  onRunChecks={runChecksAgain}
                  onAddCheck={build && checks === undefined ? addCheck : undefined}
                />
              )}
              {laterRows.length > 0 && (
                <div className="transcript-log" role="log" aria-label="Since the last message">
                  {laterRows.map((event, index) => (
                    <LaterStep key={event.uiKey ?? index} event={event} />
                  ))}
                </div>
              )}
            </div>
          </div>
          <div className="composer-area">
            {newMessages && (
              <Button
                className="jump-latest"
                variant="outline"
                onClick={() => {
                  nearBottom.current = true;
                  scroll.current?.scrollTo({
                    top: scroll.current.scrollHeight,
                    behavior: 'smooth',
                  });
                  setNewMessages(false);
                }}
              >
                <ArrowDown size={16} aria-hidden="true" />
                Go to the newest
              </Button>
            )}
            {!workTarget && asks}
            {attention.offer && !asking && <AwayOffer attention={attention} />}
            {question && (
              <QuestionCard
                key={question.id}
                question={question}
                onLater={() => setPutOff((ids) => new Set(ids).add(question.id))}
              />
            )}
            {runNews && !otherApp && (
              <RunNotice
                run={runNews}
                name={snapshot?.promises.find((item) => item.id === runNews.promise_id)?.title}
                onOpen={openWork}
                onHide={() => dismissRun(runNews.id)}
              />
            )}
            <Background
              key={'background-' + selected}
              jobs={view?.jobs?.jobs || noPending}
              workers={view?.workers || noPending}
              disabled={!editable}
              onOutput={showJob}
              onStop={(id) => void run('stop_process', { id })}
            />
            {/* Always mounted, so a dismissal survives moving between tasks. */}
            <ToolLimits
              model={view?.state?.model || ''}
              toolSet={view?.owned ? view.state?.context_settings?.tool_set : undefined}
              disabled={!editable}
              onRestore={allowAllTools}
            />
            <Composer
              textareaRef={textarea}
              fresh={fresh}
              calm={asking || !!question}
              tools={toolChoices}
              controls={
                <>
                  <div className="mode-switch" role="group" aria-label="How Smok works">
                    <button
                      type="button"
                      disabled={!editable}
                      aria-pressed={view?.state?.mode === 'plan'}
                      title="Smok reads and answers, and changes nothing"
                      onClick={() => update({ mode: 'plan' })}
                    >
                      Plan
                    </button>
                    <button
                      type="button"
                      disabled={!editable}
                      aria-pressed={build}
                      title="Smok can change files and run commands, as your permissions allow"
                      onClick={() => update({ mode: 'build' })}
                    >
                      Build
                    </button>
                  </div>
                  <Suspense fallback={<span className="muted">Loading models…</span>}>
                    <ModelPicker
                      models={catalogModels}
                      value={model}
                      disabled={!!view?.busy || selecting || changingModel}
                      editable={!view?.busy && !selecting}
                      refreshing={catalogLoading}
                      sources={catalog?.sources || []}
                      issue={catalogIssue}
                      selectRef={modelSelect}
                      onSelect={(choice) => void chooseModel(choice.selector)}
                      onRefresh={() => void refreshModels(true)}
                      onAdd={() => openSettings('accounts')}
                    />
                  </Suspense>
                </>
              }
              prompt={prompt}
              build={build}
              checks={checks}
              onChecks={(checks) => setDraft({ checks })}
              attachments={attachments}
              queued={queued}
              owned={!!view?.owned}
              selecting={selecting}
              editable={editable}
              busy={!!view?.busy}
              sending={sending}
              stoppable={stoppable}
              awaitingApproval={!!view?.busy && !!view.pending?.length}
              vision={!!view?.vision}
              voice={voice}
              onPrompt={setPrompt}
              onRemoveAttachment={(index) =>
                setAttachments(attachments.filter((_, j) => j !== index))
              }
              onFiles={addFiles}
              onSubmit={submit}
              onStop={stopTurn}
              onVoice={() => (voice ? recognizer.current?.stop() : setModal('voice'))}
              onTool={openTool}
              onOpen={(page) => openWork({ page })}
              onSendQueued={sendQueued}
              onCancelQueued={cancelQueued}
            />
            <label className="composer-footer">
              <ShieldCheck size={16} aria-hidden="true" />
              <select
                aria-label="Permissions for this task"
                disabled={!editable}
                value={view?.permissions || 'ask'}
                onChange={(e) => update({ permissions: e.target.value })}
              >
                <option value="ask">Asks before it changes files or runs commands</option>
                <option value="auto-edit">Changes files by itself, asks before commands</option>
                <option value="full-auto">Never asks</option>
              </select>
              <ChevronDown size={14} aria-hidden="true" />
            </label>
          </div>
          {fresh && (
            <div className="starters">
              <div className="button-row">
                {starters.map(([title, text, plan]) => (
                  <Button
                    key={title}
                    variant="outline"
                    disabled={!editable}
                    onClick={() => {
                      setPrompt(text);
                      if (plan) void update({ mode: 'plan' });
                      textarea.current?.focus();
                    }}
                  >
                    {title}
                  </Button>
                ))}
              </div>
              <Suspense>
                <ModelReady
                  model={catalogModels.find((choice) => choice.selector === model)}
                  name={modelLabel(model)}
                  onSetup={() => openSettings('setup')}
                />
              </Suspense>
            </div>
          )}
        </main>
        <Suspense
          fallback={
            <div role="status" className="panel-loading">
              Opening…
            </div>
          }
        >
          {settingsSection && shown && (
            <SettingsPage
              section={settingsSection}
              onSection={setSettingsSection}
              onBack={closePage}
              settings={shown}
              status={savingSettings}
              queue={queue}
              report={report}
              notice={errorNotice}
              waiting={!!view?.owned && asking}
              servers={view?.extensions?.mcp_servers || []}
              attention={attention}
              models={{
                catalog: catalogModels,
                active: view?.state?.model,
                loading: catalogLoading,
                issue: catalogIssue,
                onRefresh: () => void refreshModels(true),
                onAccounts: () => setSettingsSection('accounts'),
              }}
              accounts={{
                onUseModel: async (selector) => {
                  closePage();
                  await chooseModel(selector);
                },
                onUseAccount: chooseAccount,
                onModels: () => setSettingsSection('models'),
                onModelsChanged: () => void refreshModels(true),
              }}
              setup={{
                model,
                choice: catalogModels.find((choice) => choice.selector === model),
                onChecked: () => void refreshModels(false),
                onModels: () => setSettingsSection('models'),
              }}
            />
          )}
          {workTarget && view && (
            <WorkPage
              key={selected}
              target={workTarget}
              view={view}
              models={workflowModels}
              sessions={sessions}
              idle={idle}
              act={act}
              launch={launch}
              open={openWork}
              select={select}
              back={closePage}
              events={events}
              notice={errorNotice}
              asks={asking && asks}
              reviewOpen={reviewOpen}
              reviewButton={pageReviewButton}
              onReview={() => setReviewChoice(true)}
              onResume={resumeHere}
              onStop={stopTurn}
              onBuild={() => void update({ mode: 'build' })}
            />
          )}
        </Suspense>
        {reviewOpen && (
          <ReviewPanel
            key={selected}
            id={selected}
            title={view?.title || ''}
            busy={!!view?.busy}
            started={!fresh}
            editable={editable && !sending}
            workspace={view?.workspace}
            connected={connection === 'Connected' && !selecting}
            events={events}
            verification={verification}
            checkpoints={checkpointRows}
            checkpointsAsked={checkpointsAsked}
            approval={approval}
            decide={decide}
            tab={reviewTab}
            onTab={setReviewTab}
            onClose={() => {
              setReviewChoice(false);
              setCheckpointsAsked(false);
              // The button comes back as the panel goes.
              requestAnimationFrame(() => {
                const button = (workTarget ? pageReviewButton : reviewButton).current;
                // A phone has a tab in place of that button.
                (button?.offsetParent ? button : reviewTabButton.current)?.focus();
              });
            }}
            undo={() => run('undo')}
            restore={(checkpoint) => run('restore', { checkpoint })}
            branch={(checkpoint) => {
              prepareNavigation();
              void branchSession(checkpoint).then(refreshSessions);
            }}
            runChecks={runChecksAgain}
            project={{
              sessionId: selected,
              blocked: !view?.owned
                ? 'Continue this task here to run a check.'
                : !idle
                  ? 'Checks can run when nothing else is running in this task.'
                  : !build
                    ? 'Switch to Build to run a check.'
                    : '',
              launch: (kind, data) =>
                launch('/workbench/run', { kind, data, session_id: selected }),
              openExperiment: (id) => openWork({ page: 'experiment', id }),
            }}
            context={
              <ReviewContext
                view={view}
                model={model}
                editable={editable}
                started={events.length > 0}
                request={sessionRequest}
                onCompact={() => run('compact')}
                onBudget={setLimits}
              />
            }
          />
        )}
        <nav className="phone-tabs" aria-label="Parts of the app">
          {(
            [
              ['tasks', 'Tasks', ListTodo],
              ['conversation', 'Conversation', MessageSquare],
              ['review', 'Review', FileText],
            ] as const
          ).map(([name, label, Icon]) => (
            <button
              key={name}
              ref={name === 'review' ? reviewTabButton : undefined}
              type="button"
              aria-current={phoneTab === name ? 'page' : undefined}
              disabled={name === 'review' && !selected}
              onClick={() => showPhoneTab(name)}
            >
              <Icon size={18} aria-hidden="true" />
              {label}
              {name === 'conversation' && asking && phoneTab !== name && (
                <span className="tab-waiting" role="img" aria-label="waiting for you" />
              )}
            </button>
          ))}
        </nav>
        <Suspense
          fallback={
            <div role="status" className="panel-loading">
              Opening…
            </div>
          }
        >
          {showProjects && (
            <ProjectDialog
              currentPath={bootstrap.workspace}
              onClose={() => setShowProjects(false)}
            />
          )}
          {modal === 'trash' && <TrashDialog trash={trash} onClose={() => setModal('')} />}
          {modal === 'job' && (
            <Dialog
              open
              onOpenChange={() => setModal('')}
              title="Output of a background command"
              description={job.command}
            >
              <div className="settings-body">
                <pre>{job.output || 'Nothing yet.'}</pre>
                <p className="muted">
                  {runState(job.status)}
                  {job.lost_bytes ? '. The oldest part is no longer kept.' : ''}
                </p>
                <Button
                  variant="outline"
                  onClick={() => showJob(job.id, Math.max(0, (job.total || 0) - 12000))}
                >
                  Show the newest
                </Button>
              </div>
            </Dialog>
          )}
          {modal === 'share' && (
            <ShareDialog id={selected} onClose={() => setModal('')} onError={report} />
          )}
          {modal === 'tools' && view && (
            <Workflows view={view} start={tool} onClose={() => setModal('')} run={run} />
          )}
          {modal === 'voice' && (
            <Dialog
              open
              onOpenChange={() => setModal('')}
              title="Dictate a message"
              description="Speak, then read your words before you send them."
            >
              <p className="dialog-copy">
                Your browser may use an online service to turn speech into text. Smok sends your
                model only the text you decide to send. Not every browser and microphone works.
              </p>
              <div className="dialog-footer">
                <Button variant="ghost" onClick={() => setModal('')}>
                  Cancel
                </Button>
                <Button onClick={startVoice}>
                  <Mic size={18} aria-hidden="true" />
                  Start dictation
                </Button>
              </div>
            </Dialog>
          )}
          {(modal === 'budget' || modal === 'step-limit') && (
            <Budget
              limits={view?.limits}
              forSteps={modal === 'step-limit'}
              onClose={() => setModal('')}
              save={update}
            />
          )}
          {modal === 'palette' && (
            <CommandPalette
              listCommands={paletteCommands}
              onOpenTask={(id) => void select(id)}
              onClose={() => setModal('')}
              onFinished={() => {
                // The command acted on the task, so show it.
                setSettingsSection(undefined);
                setWorkTarget(undefined);
                requestAnimationFrame(() => textarea.current?.focus());
              }}
            />
          )}
        </Suspense>
      </div>
    </WorkContext.Provider>
  );
}
function Budget({
  limits,
  forSteps,
  onClose,
  save,
}: {
  limits?: Data;
  /** It was opened to raise the number of steps, so typing goes there. */
  forSteps: boolean;
  onClose: () => void;
  save: (d: Data) => Promise<SessionView | undefined>;
}) {
  const [tokens, setTokens] = useState(String(limits?.budget_tokens ?? '')),
    [dollars, setDollars] = useState(String(limits?.budget_usd ?? '')),
    [iterations, setIterations] = useState(String(limits?.max_iterations ?? 30)),
    [turnTimeout, setTurnTimeout] = useState(String(limits?.turn_timeout ?? '')),
    [saving, setSaving] = useState(false);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    try {
      const saved = await save({
        budget_tokens: tokens ? +tokens : null,
        budget_usd: dollars ? +dollars : null,
        max_iterations: +iterations,
        turn_timeout: turnTimeout ? +turnTimeout : null,
      });
      if (saved) onClose();
    } finally {
      setSaving(false);
    }
  };
  return (
    <Dialog
      open
      onOpenChange={() => {
        if (!saving) onClose();
      }}
      title="Limits for this task"
      description="They also count for the helpers this task starts. What it used so far stays counted."
    >
      <form id="limits" className="settings-body" noValidate onSubmit={submit}>
        <label>
          Most tokens (leave empty for no limit)
          <input
            disabled={saving}
            type="number"
            min="1"
            value={tokens}
            onChange={(e) => setTokens(e.target.value)}
          />
        </label>
        <label>
          Most dollars (needs prices for the model)
          <input
            type="number"
            min="0.01"
            step="0.01"
            disabled={saving}
            value={dollars}
            onChange={(e) => setDollars(e.target.value)}
          />
        </label>
        <label>
          Steps for one message
          <input
            type="number"
            min="1"
            max="100"
            autoFocus={forSteps}
            onFocus={(e) => e.target.select()}
            disabled={saving}
            value={iterations}
            onChange={(e) => setIterations(e.target.value)}
          />
        </label>
        <label>
          Seconds for one message (leave empty for no limit)
          <input
            aria-label="Seconds for one message"
            disabled={saving}
            type="number"
            min="1"
            max="86400"
            value={turnTimeout}
            onChange={(e) => setTurnTimeout(e.target.value)}
          />
          <span className="small muted">
            Waiting for your answers counts too. What is done by then is kept.
          </span>
        </label>
      </form>
      <div className="dialog-footer">
        <Button type="submit" form="limits" disabled={saving}>
          Set limits
        </Button>
      </div>
    </Dialog>
  );
}
