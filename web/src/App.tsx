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
} from 'react';
import { version } from '../package.json';
import {
  ArrowDown,
  ArrowUp,
  CircleAlert,
  Check,
  ChevronDown,
  Coins,
  Folder,
  GitBranch,
  History,
  ListTodo,
  Menu,
  Mic,
  PanelRightClose,
  PanelRightOpen,
  Plus,
  Search,
  Settings2,
  Share2,
  ShieldCheck,
  Square,
  Terminal,
  Unplug,
  Wrench,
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
const ProjectHome = lazy(() =>
  import('./components/ProjectHome').then((m) => ({ default: m.ProjectHome })),
);
const ProjectDialog = lazy(() =>
  import('./components/ProjectHome').then((m) => ({ default: m.ProjectDialog })),
);
const CommandPalette = lazy(() =>
  import('./components/CommandPalette').then((m) => ({ default: m.CommandPalette })),
);
import { Transcript } from './components/Transcript';
import { Composer } from './components/Composer';
import { ActivityPanel } from './components/ActivityPanel';
import { ApprovalCard, useApprovalReview } from './components/Approval';
import { ReviewContext } from './components/ReviewContext';
import { ReviewPanel, type Checkpoint, type ReviewTab } from './components/ReviewPanel';
import { SessionList, type SessionChange } from './components/SessionList';
import { ToolLimits } from './components/ToolLimits';
import { openQuestion, OtherAppAsks, QuestionCard, RunNotice } from './components/work/Asks';
import type { WorkPageName, WorkTarget } from './components/work/WorkPage';
import { useProjectWork, useRunNotice, WorkContext } from './hooks/useProjectWork';
import { running } from './lib/work';
import type { ModelChoice } from './components/ModelPicker';
import type { PaletteCommand } from './components/CommandPalette';
import type { SettingsSection } from './components/SettingsPage';
import { api, money, number, type Data, type SessionView } from './lib/api';
import { restoredWorkspaceSelection } from './lib/project-navigation';
import { recordedChecks, requiredChecks } from './lib/required-checks';
import { lastUserPrompt } from './lib/turns';
import { pollWhileVisible } from './lib/polling';
import { changeModel } from './lib/model-settings';
import { useSettingsQueue } from './hooks/useSettings';
import {
  useSessionWorkspace,
  type Attachment,
  type SessionScope,
} from './hooks/useSessionWorkspace';

const noPending: Data[] = [];
/** Wide enough for the chat and the Review panel side by side; index.css has the same limit. */
const wideWindow = window.matchMedia('(min-width: 1001px)');
/** What the pages call these, for the list of background work. */
const jobs: Record<string, string> = { council: 'Comparison', oracle: 'Second opinion' };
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
    [search, setSearch] = useState(''),
    [reviewChoice, setReviewChoice] = useState<boolean>(),
    [reviewTab, setReviewTab] = useState<ReviewTab>('changes'),
    [shownRequest, setShownRequest] = useState(''),
    [showSessions, setShowSessions] = useState(false),
    [showProjects, setShowProjects] = useState(false),
    [freshSession, setFreshSession] = useState(''),
    [completion, setCompletion] = useState<{ id: string; revision: number; at: number }>(),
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
    (scope) => {
      setCompletion({ ...scope, at: Date.now() });
      void refreshModels(false);
    },
  );
  const {
    selected,
    view,
    events,
    connection,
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
    setCompletion(undefined);
    setFreshSession('');
    nearBottom.current = true;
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
      const created = await openSession();
      if (created) setFreshSession(created.id);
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
  const workspaceReady = !!bootstrap && bootstrap.mode !== 'projects';
  useEffect(() => {
    if (!workspaceReady) return;
    // The session list is not refreshed while the tab is in the background.
    return pollWhileVisible(() => void refreshSessions(), 7000);
  }, [refreshSessions, workspaceReady]);
  useEffect(() => {
    if (!completion) return;
    const timer = setTimeout(() => setCompletion(undefined), 5000);
    return () => clearTimeout(timer);
  }, [completion]);
  useEffect(() => {
    if (!freshSession) return;
    const timer = setTimeout(() => setFreshSession(''), 750);
    return () => clearTimeout(timer);
  }, [freshSession]);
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
        // An open dialog, preview or toolbar popup owns Esc.
        !document.querySelector('[role="dialog"], [role="tooltip"], .session-toolbar details[open]')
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
      if (!scope.id || selecting) throw Error('This chat is still opening. Try again in a moment.');
      setError('');
      setCompletion(undefined);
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
  ) => {
    const { commands, error } = requiredChecks(checkText, build);
    if (error) return reportFor(scope, error);
    setCompletion(undefined);
    setSendingSessions((ids) => new Set(ids).add(scope.id));
    try {
      await api(`/sessions/${scope.id}/actions`, 'POST', {
        action: 'prompt',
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
  const postQueued = (scope: SessionScope) => {
    if (queued)
      void postPrompt(scope, queued.prompt, queued.attachments, queued.checks, () =>
        setQueued(scope.id),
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
        postQueued(scope);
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
  const branchable = useMemo(
    () =>
      new Set<number>((checkpoints || []).filter((item) => !item.abandoned).map((item) => item.id)),
    [checkpoints],
  );
  const modelSelect = useRef<HTMLSelectElement>(null);
  const chooseAnotherModel = useCallback(() => {
    modelSelect.current?.scrollIntoView({ block: 'nearest' });
    modelSelect.current?.focus();
  }, []);
  // Stable, so typing in the composer does not re-render the transcript.
  const decide = useCallback(
    async (id: string, decision: string, hunks?: number[]) => {
      const scope = capture();
      if (!scope.id || selecting) return;
      try {
        await api(`/sessions/${scope.id}/approvals`, 'POST', {
          request_id: id,
          decision,
          ...(hunks ? { hunks } : {}),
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
  const approval = useApprovalReview(view?.pending || noPending);
  const runChecksAgain = (commands: string[]) => {
    const scope = capture();
    if (canPrompt(scope))
      void postPrompt(
        scope,
        'Run the required checks again on the files as they are now, and tell me the results. Do not change any files.',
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
  const usage = view?.state?.usage || {},
    editable = !!view?.owned && !view?.busy && !selecting && !changingModel,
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
    'New conversation';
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
  const paletteCommands = (): PaletteCommand[] => {
    const mode = view?.state?.mode;
    const busyList = selecting || changingModel || sending;
    return [
      {
        id: 'new-chat',
        group: 'Actions',
        label: 'New chat',
        hint: '⌘ ↵',
        keywords: 'session create start',
        disabled: selecting,
        run: () => void newSession(),
      },
      {
        id: 'stop',
        group: 'Actions',
        label: 'Stop the running turn',
        hint: 'Esc',
        keywords: 'cancel interrupt halt',
        disabled: !view?.busy || selecting,
        run: stopTurn,
      },
      {
        id: 'mode-plan',
        group: 'Actions',
        label: 'Switch to Plan mode',
        hint: mode === 'plan' ? 'Current' : undefined,
        keywords: 'agent mode read only',
        disabled: !editable || mode === 'plan',
        run: () => void update({ mode: 'plan' }),
      },
      {
        id: 'mode-build',
        group: 'Actions',
        label: 'Switch to Build mode',
        hint: mode === 'build' ? 'Current' : undefined,
        keywords: 'agent mode edit write',
        disabled: !editable || mode === 'build',
        run: () => void update({ mode: 'build' }),
      },
      {
        id: 'settings',
        group: 'Actions',
        label: 'Open settings',
        hint: '⌘ ,',
        keywords: 'preferences models default temperature',
        opensPanel: true,
        run: () => openSettings('models'),
      },
      settingsCommand('accounts', 'Accounts and keys', 'open sign in connect provider api codex'),
      settingsCommand('permissions', 'Permissions', 'open ask allow rules docker sandbox'),
      settingsCommand('tools', 'Tools and MCP servers', 'open web search extensions'),
      settingsCommand('setup', 'Setup checks', 'open test model connection python diagnostics'),
      workCommand('compare', 'Compare two models', 'council candidates versions'),
      workCommand('opinion', 'Get a second opinion', 'oracle consult ask another model'),
      workCommand('experiment', 'Run an experiment', 'lab hypothesis undo browser test'),
      workCommand('handoff', 'Hand off to another app', 'codex claude code continue'),
      workCommand('tasks', 'Tasks and notes', 'open plan decisions memory scope'),
      {
        id: 'review',
        group: 'Actions',
        label: reviewOpen ? 'Close review' : 'Open review',
        keywords: 'changes diff checks verification context panel',
        disabled: !selected,
        run: () => setReviewChoice(!reviewOpen),
      },
      {
        id: 'compact',
        group: 'Actions',
        label: 'Compact context',
        keywords: 'summarize history tokens',
        disabled: !editable || !events.length,
        run: () => void run('compact'),
      },
      {
        id: 'focus-composer',
        group: 'Actions',
        label: 'Focus the message box',
        keywords: 'composer prompt write type',
        disabled: !view?.owned,
        run: () => {},
      },
      ...sessions
        .filter((row) => row.id !== selected)
        .slice(0, 6)
        .map((row) => ({
          id: 'session-' + row.id,
          group: 'Recent sessions',
          label: row.title || 'New session',
          hint: modelLabel(row.model),
          keywords: 'switch go open chat',
          disabled: busyList,
          run: () => void select(row.id),
        })),
    ];
  };
  if (!bootstrap)
    return (
      <div className="connection-screen">
        <img src="/brand/dragon_cli.png" alt="Smok" />
        <h1>{error ? 'Connect to Smok' : 'Waking the dragon…'}</h1>
        <p>{error || 'Opening your workspace.'}</p>
        {error && (
          <p className="muted">
            Use the launch link printed by <code>smok --gui</code>.
          </p>
        )}
      </div>
    );
  if (bootstrap.mode === 'projects') return <ProjectHome />;
  const errorNotice = error && (
    <div className="toast-error" role="alert">
      <CircleAlert size={16} />
      <span>{error}</span>
      <Button size="icon" variant="ghost" aria-label="Dismiss error" onClick={() => setError('')}>
        <X size={15} />
      </Button>
    </div>
  );
  const question =
    idle && !approval.item && !otherApp && !workTarget
      ? openQuestion(snapshot, selected, putOff)
      : undefined;
  const asking = !!approval.item || !!otherApp;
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
      >
        <aside className={'sidebar ' + (showSessions ? 'mobile-open' : '')}>
          <div className="brand">
            <img src="/brand/dragon_cli.png" alt="" />
            <span>
              smok<span className="brand-dot">.</span>
            </span>
            <span className="version">{version}</span>
            <Button
              className="mobile-only"
              variant="ghost"
              size="icon"
              aria-label="Close sessions"
              onClick={() => setShowSessions(false)}
            >
              <X size={16} />
            </Button>
          </div>
          <button
            className="workspace-label project-switch"
            aria-label="Open projects"
            onClick={openProjects}
          >
            <Folder size={14} />
            <span title={bootstrap.workspace}>
              <small>PROJECT</small>
              {bootstrap.workspace.split('/').at(-1)}
            </span>
            <ChevronDown size={14} />
          </button>
          <Button
            className="new-session"
            variant="outline"
            onClick={newSession}
            disabled={selecting}
          >
            <Plus size={17} />
            New session
          </Button>
          <label className="search">
            <Search size={14} />
            <input
              aria-label="Search sessions"
              placeholder="Find a session…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </label>
          <SessionList
            sessions={sessions.map((row) =>
              row.id === selected && view
                ? { ...row, busy: view.busy, title: view.title, owned: view.owned }
                : row,
            )}
            selected={selected}
            search={search}
            onSelect={async (id) => {
              await select(id);
            }}
            onChanged={sessionChanged}
            onError={report}
            modelLabel={modelLabel}
            disabled={selecting || changingModel || sending}
          />
          <div className="section-label activity-label">BACKGROUND ACTIVITY</div>
          <div className="background-list">
            {(view?.workers || []).slice(-5).map((w: Data) => (
              <div className="worker-row" key={w.id}>
                <span className={w.status === 'running' ? 'activity-dot' : 'local-dot'} />
                <span>
                  {jobs[w.role] || w.role || 'Worker'}
                  <small>{w.model}</small>
                </span>
                <em>{w.status}</em>
              </div>
            ))}
            {(view?.team?.runs || []).slice(0, 5).map((r: Data) => (
              <details key={r.id}>
                <summary>
                  <GitBranch size={13} />
                  {jobs[r.kind] || r.kind || 'Team run'}
                  <span>{(r.kind !== 'council' && r.status) || 'Saved'}</span>
                </summary>
                <pre>{JSON.stringify(r, null, 2)}</pre>
              </details>
            ))}
            {(view?.jobs?.jobs || []).map((j: Data) => (
              <div className="job-row" key={j.id}>
                <Terminal size={13} />
                <span title={j.command}>
                  {j.command}
                  <small>
                    {j.status} · <button onClick={() => showJob(j.id)}>Output</button>
                  </small>
                </span>
                {j.status === 'running' && (
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label="Stop background process"
                    disabled={!editable}
                    onClick={() => run('stop_process', { id: j.id })}
                  >
                    <Square size={12} />
                  </Button>
                )}
              </div>
            ))}
            {!(view?.team?.runs?.length || view?.jobs?.jobs?.length || view?.workers?.length) && (
              <p className="empty-activity">
                Comparisons, helpers and background commands appear here.
              </p>
            )}
          </div>
          <div className="sidebar-bottom">
            <div className="connection-status">
              <span className={connection === 'Connected' ? 'local-dot' : 'offline-dot'} />
              {connection}
              <span>LOCAL APP</span>
            </div>
            <Button
              aria-label="Tasks and notes"
              aria-current={workTarget?.page === 'tasks' ? 'page' : undefined}
              variant="ghost"
              disabled={!selected || selecting || !view}
              onClick={() => openWork({ page: 'tasks' })}
            >
              <ListTodo size={16} />
              Tasks and notes
            </Button>
            <Button
              aria-label="Settings"
              aria-current={settingsSection ? 'page' : undefined}
              variant="ghost"
              onClick={() => openSettings()}
            >
              <Settings2 size={16} />
              Settings<span className="shortcut">⌘ ,</span>
            </Button>
          </div>
        </aside>
        <main
          ref={mainPanel}
          tabIndex={-1}
          className={'main-panel ' + (freshSession === selected ? 'fresh-chat' : '')}
        >
          <header className="topbar">
            <Button
              className="mobile-only"
              variant="ghost"
              size="icon"
              aria-label="Open sessions"
              onClick={() => setShowSessions(true)}
            >
              <Menu size={18} />
            </Button>
            <div className="session-heading">
              <span className="workspace-breadcrumb">
                {project} <span>/</span>
              </span>
              <h1>{view?.title || 'New session'}</h1>
            </div>
            <div className="top-actions">
              <Button
                variant="ghost"
                size="icon"
                aria-label="Release session"
                title="Release this session and stop its background processes; keep the history"
                disabled={!editable}
                onClick={releaseSession}
              >
                <Unplug size={16} />
              </Button>
              <Button
                variant="ghost"
                size="icon"
                aria-label="Share session"
                disabled={!selected || view?.busy || selecting}
                onClick={() => setModal('share')}
              >
                <Share2 size={17} />
              </Button>
              <Button
                variant="ghost"
                size="sm"
                ref={reviewButton}
                disabled={!selected}
                aria-expanded={reviewOpen}
                title="Changes, checks and context"
                onClick={() => setReviewChoice(!reviewOpen)}
              >
                {reviewOpen ? <PanelRightClose size={17} /> : <PanelRightOpen size={17} />}
                Review
              </Button>
            </div>
          </header>
          <div className="session-toolbar">
            <div className="mode-switch" role="group" aria-label="Agent mode">
              <button
                disabled={!editable}
                aria-pressed={view?.state?.mode === 'build'}
                className={view?.state?.mode === 'build' ? 'active' : ''}
                onClick={() => update({ mode: 'build' })}
              >
                <Wrench size={13} />
                Build
              </button>
              <button
                disabled={!editable}
                aria-pressed={view?.state?.mode === 'plan'}
                className={view?.state?.mode === 'plan' ? 'active' : ''}
                onClick={() => update({ mode: 'plan' })}
              >
                Plan
              </button>
            </div>
            <Suspense fallback={<span className="muted small">Loading models…</span>}>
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
              />
            </Suspense>
            <Button
              variant="ghost"
              size="icon"
              aria-label="Connect a model"
              title="Connect a model"
              onClick={() => openSettings('accounts')}
            >
              <Plus size={14} />
            </Button>
            <span className="toolbar-cost">
              <Coins size={14} />
              {money(usage.known_cost_usd)}
              {usage.unpriced_requests ? ' + unpriced' : ''}
            </span>
          </div>
          {errorNotice}
          {!view?.owned && selected && (
            <div className="watch-banner">
              <div>
                <History size={15} />
                <span>Watching a saved or CLI session. Updates arrive live.</span>
              </div>
              <Button variant="outline" size="sm" disabled={selecting} onClick={resumeHere}>
                Resume here
              </Button>
            </div>
          )}
          <div
            ref={scroll}
            className="chat-scroll"
            onScroll={() => {
              const e = scroll.current!;
              nearBottom.current = e.scrollHeight - e.scrollTop - e.clientHeight < 100;
              if (nearBottom.current) setNewMessages(false);
            }}
          >
            <div className="chat-content" key={selected}>
              {(view?.truncated_events || loadedHistory) && (
                <div className="history-window" role="status">
                  <span className="muted small">
                    {!loadedHistory
                      ? 'Showing the latest transcript events. Earlier events remain in the saved journal.'
                      : !loadedHistory.more
                        ? 'Showing this conversation from its beginning.'
                        : loadedHistory.limit >= 6000
                          ? 'Showing the latest 6,000 events. The beginning remains in the saved journal.'
                          : `Showing the latest ${number(loadedHistory.limit)} events.`}
                  </span>
                  {(loadedHistory ? loadedHistory.more && loadedHistory.limit < 6000 : true) && (
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={loadingHistory || selecting}
                      onClick={() => void loadEarlier()}
                    >
                      {loadingHistory ? 'Loading…' : 'Load earlier messages'}
                    </Button>
                  )}
                </div>
              )}
              {!activeEvents && !comparisonShown ? (
                <div className="welcome">
                  <div className="mascot-halo">
                    <span className="hearth-orbit" aria-hidden="true" />
                    <img
                      src="/brand/dragon_mascot_512.png"
                      alt="Smok, your pixel dragon coding companion"
                    />
                  </div>
                  <div className="eyebrow">A LITTLE FIRE. A LOT OF FOCUS.</div>
                  <h2>Give your next idea a spark.</h2>
                  <p>
                    Your workspace, your models, your next idea.
                    <br />
                    Let’s turn it into something that works.
                  </p>
                  <Button
                    className="welcome-setup"
                    variant="outline"
                    onClick={() => openSettings('setup')}
                  >
                    <ShieldCheck size={15} />
                    Check setup
                  </Button>
                  <div className="starter-grid">
                    {[
                      [
                        'Explore this project',
                        'Find the important pieces.',
                        'Inspect this repository and explain its architecture and main entry points.',
                      ],
                      [
                        'Plan a change',
                        'Think it through together.',
                        'Help me plan the next useful improvement to this project. Inspect it first.',
                      ],
                      [
                        'Review my changes',
                        'A fresh pair of dragon eyes.',
                        'Review the current changes for bugs and missing tests.',
                      ],
                    ].map(([title, subtitle, text], i) => (
                      <button
                        key={title}
                        onClick={() => {
                          setPrompt(text);
                          if (i !== 2) update({ mode: 'plan' });
                          textarea.current?.focus();
                        }}
                      >
                        <span className="starter-icon">
                          {i === 0 ? (
                            <Search size={17} />
                          ) : i === 1 ? (
                            <GitBranch size={17} />
                          ) : (
                            <ShieldCheck size={17} />
                          )}
                        </span>
                        <strong>{title}</strong>
                        <span>{subtitle}</span>
                        <ArrowUp size={15} />
                      </button>
                    ))}
                  </div>
                  <div className="welcome-footnote">
                    <ShieldCheck size={13} />
                    Changes and commands follow your permission rules.
                  </div>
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
                    onChooseModel={chooseAnotherModel}
                    onEditBranch={view?.owned ? editAndBranch : undefined}
                    branchable={branchable}
                    actionsDisabled={!editable || sending}
                    onOpenComparison={openComparison}
                  />
                </div>
              )}{' '}
              <ActivityPanel
                events={events}
                busy={!!view?.busy}
                pending={view?.pending || noPending}
                connection={connection}
              />
            </div>
          </div>
          {newMessages && (
            <Button
              className="jump-latest"
              variant="outline"
              size="sm"
              onClick={() => {
                nearBottom.current = true;
                scroll.current?.scrollTo({
                  top: scroll.current.scrollHeight,
                  behavior: 'smooth',
                });
                setNewMessages(false);
              }}
            >
              <ArrowDown size={14} />
              Jump to latest
            </Button>
          )}
          <div className="composer-area">
            {completion?.id === selected && !view?.busy && (
              <div className="chat-complete" role="status" key={completion.at}>
                <span className="completion-mark" aria-hidden="true">
                  <Check size={14} />
                  <i />
                  <i />
                  <i />
                </span>
                <span>
                  Response complete
                  <span className="completion-subtitle"> · Ready for your next thought.</span>
                </span>
                <button aria-label="Dismiss completion" onClick={() => setCompletion(undefined)}>
                  <X size={13} />
                </button>
              </div>
            )}
            {!workTarget && asks}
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
            {/* Always mounted, so a dismissal survives moving between chats. */}
            <ToolLimits
              model={view?.state?.model || ''}
              toolSet={view?.owned ? view.state?.context_settings?.tool_set : undefined}
              disabled={!editable}
              onRestore={allowAllTools}
            />
            <Composer
              textareaRef={textarea}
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
              onTools={() => setModal('tools')}
              onOpen={(page) => openWork({ page })}
              onSendQueued={sendQueued}
              onCancelQueued={cancelQueued}
            />
            <div className="composer-footer">
              <ShieldCheck size={12} />
              <select
                aria-label="Session permission mode"
                disabled={!editable}
                value={view?.permissions || 'ask'}
                onChange={(e) => update({ permissions: e.target.value })}
              >
                <option value="ask">Ask before changes</option>
                <option value="auto-edit">Auto-edit · ask for commands</option>
                <option value="full-auto">Full auto</option>
              </select>
              <span>Smok can make mistakes. Review the diff.</span>
            </div>
          </div>
        </main>
        <Suspense
          fallback={
            <div role="status" className="panel-loading">
              Opening panel…
            </div>
          }
        >
          {settingsSection && shown && (
            <SettingsPage
              section={settingsSection}
              onSection={setSettingsSection}
              onBack={closePage}
              onSessions={() => setShowSessions(true)}
              settings={shown}
              status={savingSettings}
              queue={queue}
              report={report}
              notice={errorNotice}
              waiting={!!view?.owned && asking}
              servers={view?.extensions?.mcp_servers || []}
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
              onReview={() => setReviewChoice(!reviewOpen)}
              onSessions={() => setShowSessions(true)}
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
            busy={!!view?.busy}
            editable={editable && !sending}
            workspace={view?.workspace}
            connected={connection === 'Connected' && !selecting}
            events={events}
            checkpoints={(checkpoints || noPending) as Checkpoint[]}
            approval={approval}
            decide={decide}
            tab={reviewTab}
            onTab={setReviewTab}
            onClose={() => {
              setReviewChoice(false);
              (workTarget ? pageReviewButton : reviewButton).current?.focus();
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
                ? 'Open this chat to run a check.'
                : !idle
                  ? 'Checks can run when nothing else is running in this chat.'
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
                onBudget={() => setModal('budget')}
              />
            }
          />
        )}
        <Suspense
          fallback={
            <div role="status" className="panel-loading">
              Opening panel…
            </div>
          }
        >
          {showProjects && (
            <ProjectDialog
              currentPath={bootstrap.workspace}
              onClose={() => setShowProjects(false)}
            />
          )}
          {modal === 'job' && (
            <Dialog
              open
              onOpenChange={() => setModal('')}
              title="Background output"
              description={job.command}
            >
              <div className="settings-body">
                <pre>{job.output || '[No output yet]'}</pre>
                <p className="muted small">
                  {job.status} · {job.lost_bytes || 0} older bytes unavailable
                </p>
                <Button
                  variant="outline"
                  onClick={() => showJob(job.id, Math.max(0, (job.total || 0) - 12000))}
                >
                  Refresh latest output
                </Button>
              </div>
            </Dialog>
          )}
          {modal === 'share' && (
            <ShareDialog id={selected} onClose={() => setModal('')} onError={report} />
          )}
          {modal === 'tools' && view && (
            <Workflows view={view} onClose={() => setModal('')} run={run} />
          )}
          {modal === 'voice' && (
            <Dialog
              open
              onOpenChange={() => setModal('')}
              title="Voice input"
              description="Speak, then review your words in the composer."
            >
              <p className="dialog-copy">
                Your browser may use an online speech service to transcribe audio. Smok sends only
                the text you choose to submit to your selected model. Browser and microphone support
                vary.
              </p>
              <div className="dialog-footer">
                <Button variant="ghost" onClick={() => setModal('')}>
                  Cancel
                </Button>
                <Button onClick={startVoice}>
                  <Mic size={16} />
                  Start dictation
                </Button>
              </div>
            </Dialog>
          )}
          {modal === 'budget' && (
            <Budget limits={view?.limits} onClose={() => setModal('')} save={update} />
          )}
          {modal === 'palette' && (
            <CommandPalette
              commands={paletteCommands()}
              onClose={() => setModal('')}
              onFinished={() => {
                // The command acted on the chat, so show it.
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
  onClose,
  save,
}: {
  limits?: Data;
  onClose: () => void;
  save: (d: Data) => Promise<SessionView | undefined>;
}) {
  const [tokens, setTokens] = useState(String(limits?.budget_tokens ?? '')),
    [dollars, setDollars] = useState(String(limits?.budget_usd ?? '')),
    [iterations, setIterations] = useState(String(limits?.max_iterations ?? 12)),
    [turnTimeout, setTurnTimeout] = useState(String(limits?.turn_timeout ?? '')),
    [saving, setSaving] = useState(false);
  return (
    <Dialog
      open
      onOpenChange={() => {
        if (!saving) onClose();
      }}
      title="Run budget"
      description="Limits cover this open session and its workers. Recorded usage is not reset."
    >
      <div className="settings-body">
        <label>
          Token cap (blank for no cap)
          <input
            disabled={saving}
            type="number"
            min="1"
            value={tokens}
            onChange={(e) => setTokens(e.target.value)}
          />
        </label>
        <label>
          Dollar cap (requires configured prices)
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
          Model calls per turn
          <input
            type="number"
            min="1"
            max="40"
            disabled={saving}
            value={iterations}
            onChange={(e) => setIterations(e.target.value)}
          />
        </label>
        <label>
          Turn time limit in seconds (blank for no limit)
          <input
            aria-label="Turn time limit in seconds"
            disabled={saving}
            type="number"
            min="1"
            max="86400"
            value={turnTimeout}
            onChange={(e) => setTurnTimeout(e.target.value)}
          />
          <span className="small muted">
            Includes approval waits and model routing. Partial work is retained when time runs out.
          </span>
        </label>
      </div>
      <div className="dialog-footer">
        <Button
          disabled={saving}
          onClick={async () => {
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
          }}
        >
          Set limits
        </Button>
      </div>
    </Dialog>
  );
}
