import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowRight,
  Check,
  FlaskConical,
  GitBranch,
  ListTodo,
  RefreshCw,
  Send,
  ShieldCheck,
  Square,
} from 'lucide-react';
import {
  api,
  type Data,
  type HandoffPacket,
  type SessionView,
  type VerificationReport,
  type WorkbenchRun,
  type WorkbenchSnapshot,
  type WorkbenchTask,
} from '../lib/api';
import { pollWhileVisible } from '../lib/polling';
import { Dialog } from './ui/dialog';
import { Button } from './ui/button';
import { Diff } from './Transcript';
import { RequiredChecks, RequiredCommands } from './RequiredChecks';

type Tab = 'plan' | 'lab' | 'review' | 'handoff';
type Mutate = (operation: string, data: Data) => Promise<boolean>;
type Launch = (kind: string, data: Data) => Promise<boolean>;
const lines = (value: string) =>
  value
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);
const label = (value: string) => value.replaceAll('_', ' ');
const successful = (status?: string) => status === 'completed' || status === 'verified';
const active = (run: WorkbenchRun) =>
  ['running', 'starting', 'awaiting_approval'].includes(run.status);
const message = (error: unknown) => String(error).replace(/^Error: /, '');
const evidenceText = (value: unknown) =>
  JSON.stringify(
    value,
    (key, item) =>
      key === 'screenshot' && typeof item === 'string' ? '[Screenshot shown above]' : item,
    2,
  );
const downloadText = (name: string, content: string) => {
  const url = URL.createObjectURL(new Blob([content], { type: 'text/plain;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};
const taskStatuses = [
  'planned',
  'running',
  'blocked',
  'needs_review',
  'completed',
  'verified',
  'failed',
  'denied',
  'timed_out',
  'inconclusive',
  'measured',
  'preview',
  'cancelled',
];
type CheckEvidence = {
  command: string;
  ok: boolean;
  output?: string;
  runId?: string;
  stale?: boolean;
  taskId?: string | null;
};
function labChecks(run: WorkbenchRun): CheckEvidence[] {
  const found: CheckEvidence[] = [];
  const visit = (value: Data | Data[] | undefined, depth = 0) => {
    if (!value || typeof value !== 'object' || depth > 4) return;
    if (Array.isArray(value)) {
      value.forEach((item) => visit(item, depth + 1));
      return;
    }
    if (typeof value.command === 'string' && typeof value.ok === 'boolean') {
      found.push({
        command: value.command,
        ok: value.ok,
        output: value.output,
        runId: run.id,
        taskId: run.task_id,
        stale: run.freshness ? !run.freshness.current : false,
      });
      return;
    }
    for (const key of ['result', 'runs', 'baseline', 'broken_result']) visit(value[key], depth + 1);
  };
  visit(run.result);
  return found;
}

// Memoized: with stable props from the workspace, a streamed token does not re-render
// the panel. `activityKey` moves only when the session meaningfully advances.
export const Workbench = memo(function Workbench({
  session,
  activityKey,
  failed,
  sessions,
  models,
  onClose,
  onRefresh,
  onNavigate,
  onStop,
  onVerification,
}: {
  session: SessionView;
  /** Changes when the chat's event log advances; see `activityKey` in lib/polling. */
  activityKey: string;
  /** The chat's latest event is an error. */
  failed: boolean;
  sessions: Data[];
  models: Data[];
  onClose: () => void;
  onRefresh: () => Promise<void>;
  onNavigate: (id: string) => void;
  onStop: () => Promise<void>;
  onVerification: () => void;
}) {
  const [tab, setTab] = useState<Tab>('plan');
  const [tabsElement, setTabsElement] = useState<HTMLDivElement | null>(null);
  const [tabMarker, setTabMarker] = useState({ left: 0, width: 0 });
  useLayoutEffect(() => {
    const tabs = tabsElement;
    if (!tabs) return;
    const measure = () => {
      const selected = tabs.querySelector<HTMLElement>('[aria-selected="true"]');
      if (!selected) return;
      const next = { left: selected.offsetLeft, width: selected.offsetWidth };
      setTabMarker((previous) =>
        previous.left === next.left && previous.width === next.width ? previous : next,
      );
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(tabs);
    tabs.querySelectorAll('button').forEach((button) => observer.observe(button));
    return () => observer.disconnect();
  }, [tab, tabsElement]);
  const [snapshot, setSnapshot] = useState<WorkbenchSnapshot>();
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [pending, setPending] = useState('');
  const [now, setNow] = useState(() => Date.now());
  const [activityAt, setActivityAt] = useState(() => Date.now());
  const revision = useRef(-1);
  const mounted = useRef(true);
  const request = useRef(0);
  const runs = snapshot?.runs || [];
  const sessionRuns = runs.filter((run) => run.session_id === session.id);
  const running = sessionRuns.filter(active);
  const busy = session.busy || running.length > 0;
  const locked = !!pending;
  const canRun = session.owned && !busy && !locked;
  const sessionPending = session.pending || [];
  const runPending = sessionRuns.flatMap((run) =>
    (run.pending || []).map((approval) => ({ run, approval })),
  );
  const permissionCount =
    sessionPending.length +
    runPending.filter(
      ({ approval }) => !sessionPending.some((item) => item.request_id === approval.request_id),
    ).length;
  const runActivity = useMemo(
    () =>
      JSON.stringify(
        (snapshot?.runs || [])
          .filter((run) => run.session_id === session.id && active(run))
          .map((run) => [run.id, run.status, run.pending, run.activity_cursor]),
      ),
    [snapshot, session.id],
  );
  useEffect(() => {
    setActivityAt(Date.now());
  }, [activityKey, runActivity]);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 5000);
    return () => clearInterval(timer);
  }, []);
  const staleActivity = busy && now - activityAt > 90000;
  const latestFailed =
    ['failed', 'denied', 'timed_out', 'inconclusive', 'needs_review'].includes(
      sessionRuns[0]?.status,
    ) ||
    ['failed', 'conflict', 'unverified', 'denied'].includes(sessionRuns[0]?.result?.status) ||
    failed;
  const dragon = permissionCount
    ? 'Needs your decision'
    : staleActivity
      ? 'No recent activity'
      : busy
        ? 'Working'
        : latestFailed
          ? 'Review a failure'
          : 'Ready';
  const dragonDetail = permissionCount
    ? `${permissionCount} permission request${permissionCount === 1 ? '' : 's'} waiting below.`
    : staleActivity
      ? 'No new activity observed for 90 seconds. Inspect the run or stop it.'
      : busy
        ? `${running.length || 1} active run${running.length > 1 ? 's' : ''}.`
        : latestFailed
          ? 'Open Review to inspect the recorded error.'
          : 'Choose a task or start a focused experiment.';

  const accept = useCallback((value: WorkbenchSnapshot) => {
    if (mounted.current && value.revision >= revision.current) {
      revision.current = value.revision;
      setSnapshot(value);
    }
  }, []);
  const refresh = useCallback(
    async (quiet = false) => {
      const sequence = ++request.current;
      try {
        const value = await api<WorkbenchSnapshot>('/workbench');
        if (mounted.current && sequence === request.current) {
          accept(value);
          if (!quiet) setError('');
        }
      } catch (error) {
        if (mounted.current && sequence === request.current) setError(message(error));
      }
    },
    [accept],
  );
  useEffect(() => {
    mounted.current = true;
    void refresh();
    // A hidden tab stops asking; it refreshes once when it is shown again.
    const stop = pollWhileVisible(() => {
      void refresh(true);
    }, 2500);
    return () => {
      mounted.current = false;
      request.current += 1;
      stop();
    };
  }, [refresh]);
  const perform = async (name: string, action: () => Promise<void>) => {
    if (pending) return false;
    setPending(name);
    setError('');
    setNotice('');
    try {
      await action();
      return true;
    } catch (error) {
      if (mounted.current) setError(message(error));
      return false;
    } finally {
      if (mounted.current) setPending('');
    }
  };
  const mutate: Mutate = (operation, data) =>
    perform('Saving', async () => {
      try {
        accept(
          await api<WorkbenchSnapshot>('/workbench', 'POST', {
            operation,
            data,
            revision: revision.current,
          }),
        );
      } catch (error) {
        await refresh(true);
        throw error;
      }
      setNotice('Saved in this project.');
    });
  const launch: Launch = (kind, data) =>
    perform('Starting run', async () => {
      await api('/workbench/run', 'POST', { kind, data, session_id: session.id });
      await refresh(true);
      await onRefresh();
      setNotice('Run started. Its status and evidence appear below.');
    });
  const continueTask = (task: WorkbenchTask) =>
    perform('Continuing task', async () => {
      await api('/workbench/continue', 'POST', {
        session_id: session.id,
        task_id: task.id,
        prompt: task.title,
        engine: 'smok',
      });
      await refresh(true);
      await onRefresh();
      setNotice('Task started in this chat.');
    });
  const approve = (approval: Data, decision: string, run?: WorkbenchRun) =>
    perform('Recording decision', async () => {
      if (run?.native_id) {
        await api(`/connections/runs/${run.native_id}/approvals`, 'POST', {
          approval_id: approval.id,
          decision: decision === 'allow' ? 'accept' : 'decline',
        });
      } else {
        await api(`/sessions/${run?.session_id || session.id}/approvals`, 'POST', {
          request_id: approval.request_id,
          decision,
        });
      }
      await onRefresh();
      await refresh(true);
    });
  const cancelRun = (run: WorkbenchRun) =>
    perform('Stopping run', async () => {
      await api(`/workbench/runs/${run.id}/cancel`, 'POST', {});
      await refresh(true);
      await onRefresh();
    });
  const allApprovals = [
    ...sessionPending.map((approval) => ({ approval, run: undefined as WorkbenchRun | undefined })),
    ...runPending.filter(
      ({ approval }) =>
        !sessionPending.some((item) => item.request_id && item.request_id === approval.request_id),
    ),
  ];
  return (
    <Dialog
      open
      onOpenChange={onClose}
      title="Workbench"
      description="Plan the work, test an idea, and keep the evidence close."
      wide
    >
      <div className="workbench" aria-busy={locked}>
        <div className="wb-heading">
          <button
            className={'wb-dragon ' + (busy ? 'is-working' : '')}
            onClick={() =>
              permissionCount
                ? document.getElementById('workbench-approvals')?.focus()
                : setTab(latestFailed ? 'review' : busy ? 'lab' : 'plan')
            }
            aria-label={`Smok status: ${dragon}`}
          >
            <img src="/brand/dragon_cli.png" alt="" />
            <span>
              <strong>{dragon}</strong>
              <small>{dragonDetail}</small>
            </span>
          </button>
          <Button
            variant="ghost"
            size="icon"
            aria-label="Refresh workbench"
            disabled={locked}
            onClick={() => {
              void refresh();
            }}
          >
            <RefreshCw size={15} />
          </Button>
          {session.busy && (
            <Button
              variant="outline"
              size="sm"
              disabled={locked || !session.owned}
              onClick={() => {
                void perform('Stopping chat', onStop);
              }}
            >
              <Square size={12} />
              Stop chat
            </Button>
          )}
        </div>
        <div
          ref={setTabsElement}
          className="wb-tabs"
          role="tablist"
          aria-label="Workbench sections"
        >
          <span
            className="wb-tab-marker"
            aria-hidden="true"
            style={{
              width: tabMarker.width,
              transform: `translateX(${tabMarker.left}px)`,
              visibility: tabMarker.width ? 'visible' : 'hidden',
            }}
          />
          {(
            [
              ['plan', 'Plan', ListTodo],
              ['lab', 'Lab', FlaskConical],
              ['review', 'Review', ShieldCheck],
              ['handoff', 'Handoff', Send],
            ] as const
          ).map(([key, title, Icon]) => (
            <button
              key={key}
              role="tab"
              id={`wb-tab-${key}`}
              aria-controls={`wb-panel-${key}`}
              aria-selected={tab === key}
              onClick={() => setTab(key)}
              onKeyDown={(event) => {
                const tabs: Tab[] = ['plan', 'lab', 'review', 'handoff'];
                const next =
                  event.key === 'ArrowRight'
                    ? tabs[(tabs.indexOf(key) + 1) % tabs.length]
                    : event.key === 'ArrowLeft'
                      ? tabs[(tabs.indexOf(key) + tabs.length - 1) % tabs.length]
                      : event.key === 'Home'
                        ? tabs[0]
                        : event.key === 'End'
                          ? tabs.at(-1)
                          : undefined;
                if (next) {
                  event.preventDefault();
                  setTab(next);
                  document.getElementById(`wb-tab-${next}`)?.focus();
                }
              }}
              tabIndex={tab === key ? 0 : -1}
            >
              <Icon size={15} />
              {title}
              {key === 'plan' &&
                !!snapshot?.decisions.filter((item) => !item.resolution).length && (
                  <span className="wb-count">
                    {snapshot.decisions.filter((item) => !item.resolution).length}
                  </span>
                )}
            </button>
          ))}
        </div>
        <div className="wb-body">
          {error && (
            <div className="wb-feedback text-danger" role="alert">
              {error}
            </div>
          )}
          {(notice || pending) && (
            <div className="wb-feedback" role="status">
              {pending ? `${pending}…` : notice}
            </div>
          )}
          {!session.owned && (
            <p className="wb-hint">
              This is a saved chat. Resume it from the conversation to execute work. Project
              planning remains available.
            </p>
          )}
          {!!allApprovals.length && (
            <section
              id="workbench-approvals"
              tabIndex={-1}
              className="wb-approvals"
              aria-label="Pending permissions"
            >
              <h3>Permission requested</h3>
              {allApprovals.map(({ approval, run }, index) => (
                <div key={approval.request_id || approval.id || index} className="wb-card">
                  <strong>
                    {approval.reason ||
                      approval.description ||
                      approval.tool ||
                      approval.method ||
                      'Review this action'}
                  </strong>
                  {approval.diff && <Diff diff={approval.diff} />}
                  <pre>
                    {approval.command ||
                      JSON.stringify(
                        approval.arguments || approval.args || approval.details || approval,
                        null,
                        2,
                      )}
                  </pre>
                  <div className="button-row">
                    <Button
                      disabled={locked}
                      size="sm"
                      onClick={() => {
                        void approve(approval, 'allow', run);
                      }}
                    >
                      Allow once
                    </Button>
                    <Button
                      disabled={locked}
                      size="sm"
                      variant="outline"
                      onClick={() => {
                        void approve(approval, 'deny', run);
                      }}
                    >
                      Deny
                    </Button>
                  </div>
                </div>
              ))}
            </section>
          )}
          {!snapshot ? (
            <p className="muted">
              {error
                ? 'The Workbench could not be loaded. Refresh to try again.'
                : 'Loading project work…'}
            </p>
          ) : (
            <>
              <div
                role="tabpanel"
                id="wb-panel-plan"
                aria-labelledby="wb-tab-plan"
                hidden={tab !== 'plan'}
              >
                <Plan
                  snapshot={snapshot}
                  mutate={mutate}
                  locked={locked}
                  canRun={canRun}
                  continueTask={continueTask}
                  sessions={sessions}
                  onNavigate={onNavigate}
                />
              </div>
              <div
                role="tabpanel"
                id="wb-panel-lab"
                aria-labelledby="wb-tab-lab"
                hidden={tab !== 'lab'}
              >
                <Lab
                  snapshot={snapshot}
                  launch={launch}
                  mutate={mutate}
                  locked={!canRun}
                  session={session}
                />
              </div>
              <div
                role="tabpanel"
                id="wb-panel-review"
                aria-labelledby="wb-tab-review"
                hidden={tab !== 'review'}
              >
                <Review
                  snapshot={snapshot}
                  mutate={mutate}
                  locked={locked}
                  session={session}
                  onVerification={onVerification}
                />
              </div>
              <div
                role="tabpanel"
                id="wb-panel-handoff"
                aria-labelledby="wb-tab-handoff"
                hidden={tab !== 'handoff'}
              >
                <Handoff
                  session={session}
                  tasks={snapshot.tasks}
                  models={models}
                  locked={!canRun}
                  perform={perform}
                  onRefresh={async () => {
                    await refresh(true);
                    await onRefresh();
                  }}
                />
              </div>
              {(tab === 'lab' || tab === 'review') && (
                <section className="wb-section" aria-label="Run history">
                  <div className="row-between">
                    <h3>{tab === 'review' ? 'Evidence and failed attempts' : 'Lab activity'}</h3>
                    <span className="muted small">{sessionRuns.length} runs in this chat</span>
                  </div>
                  {!sessionRuns.length && (
                    <p className="wb-empty">
                      Experiments will keep their commands, results, and failures here.
                    </p>
                  )}
                  {sessionRuns.map((run) => (
                    <RunCard
                      key={run.id}
                      run={run}
                      locked={locked}
                      mutate={mutate}
                      cancel={() => cancelRun(run)}
                    />
                  ))}
                </section>
              )}
            </>
          )}
        </div>
      </div>
    </Dialog>
  );
});

function Plan({
  snapshot,
  mutate,
  locked,
  canRun,
  continueTask,
  sessions,
  onNavigate,
}: {
  snapshot: WorkbenchSnapshot;
  mutate: Mutate;
  locked: boolean;
  canRun: boolean;
  continueTask: (task: WorkbenchTask) => Promise<boolean>;
  sessions: Data[];
  onNavigate: (id: string) => void;
}) {
  const [level, setLevel] = useState(snapshot.scope.level);
  const [constraints, setConstraints] = useState(snapshot.scope.constraints.join('\n'));
  const [scopeDirty, setScopeDirty] = useState(false);
  const [title, setTitle] = useState('');
  const [dependencies, setDependencies] = useState<string[]>([]);
  const [steps, setSteps] = useState('');
  const [addTaskOpen, setAddTaskOpen] = useState(!snapshot.tasks.length);
  const [decisionTitle, setDecisionTitle] = useState('');
  const [options, setOptions] = useState('');
  const [note, setNote] = useState('');
  const [noteKind, setNoteKind] = useState('memory');
  const [noteTask, setNoteTask] = useState('');
  const [notePath, setNotePath] = useState('');
  const savedLevel = snapshot.scope.level;
  const savedConstraints = snapshot.scope.constraints.join('\n');
  useEffect(() => {
    if (!scopeDirty) {
      setLevel(savedLevel);
      setConstraints(savedConstraints);
    }
  }, [savedLevel, savedConstraints, scopeDirty]);
  const resolved = (task: WorkbenchTask) =>
    task.dependencies.every((id) =>
      successful(snapshot.tasks.find((item) => item.id === id)?.status),
    );
  const waiting = snapshot.decisions.filter((item) => !item.resolution);
  return (
    <div className="wb-stack">
      <section className="wb-section">
        <div className="row-between">
          <h3>Scope preview</h3>
          <span className="wb-tag">Prompt guidance</span>
        </div>
        <p className="muted small">
          Choose the intended ambition. Constraints guide continuation; permissions still control
          actual tools.
        </p>
        <fieldset disabled={locked} className="wb-fieldset">
          <div className="wb-scope-options" role="radiogroup" aria-label="Work scope">
            {(
              [
                ['small_repair', 'Small repair', 'Fix the immediate problem.'],
                ['cleanup', 'Repair + cleanup', 'Improve the surrounding code.'],
                ['redesign', 'Redesign', 'Reconsider the wider approach.'],
              ] as const
            ).map(([value, title, detail]) => (
              <label key={value} className={'wb-scope ' + (level === value ? 'selected' : '')}>
                <input
                  type="radio"
                  name="work-scope"
                  value={value}
                  checked={level === value}
                  onChange={() => {
                    setLevel(value);
                    setScopeDirty(true);
                  }}
                />
                <span>
                  <strong>{title}</strong>
                  <small>{detail}</small>
                </span>
              </label>
            ))}
          </div>
          <label>
            Scope constraints, one per line
            <textarea
              aria-label="Scope constraints, one per line"
              value={constraints}
              onChange={(event) => {
                setConstraints(event.target.value);
                setScopeDirty(true);
              }}
              rows={2}
              placeholder="Keep the public API\nUse the existing dependencies"
            />
          </label>
          <div className="button-row">
            <Button
              size="sm"
              disabled={!scopeDirty}
              onClick={async () => {
                if (await mutate('set_scope', { level, constraints: lines(constraints) }))
                  setScopeDirty(false);
              }}
            >
              Save scope
            </Button>
            {scopeDirty && <span className="muted small">Unsaved scope</span>}
          </div>
        </fieldset>
      </section>
      <section className="wb-section">
        <div className="row-between">
          <h3>Task map</h3>
          <span className="muted small">
            {snapshot.tasks.filter((task) => successful(task.status)).length}/
            {snapshot.tasks.length} completed
          </span>
        </div>
        {!snapshot.tasks.length && (
          <p className="wb-empty">
            Break work into tasks and connect dependencies. Continue a ready task in this chat.
          </p>
        )}
        <div className="wb-task-list">
          {snapshot.tasks.map((task) => (
            <article
              className={'wb-task wb-task-' + task.status}
              key={task.id}
              id={`wb-task-${task.id}`}
            >
              <div className="wb-task-heading">
                <span className="wb-task-dot" />
                <strong>{task.title}</strong>
                <span className="wb-tag">{label(task.status)}</span>
              </div>
              {!!task.dependencies.length && (
                <p className="wb-dependencies">
                  <GitBranch size={12} />
                  Depends on{' '}
                  {task.dependencies.map((id, index) => (
                    <span key={id}>
                      {index > 0 && ', '}
                      <a href={`#wb-task-${id}`}>
                        {snapshot.tasks.find((item) => item.id === id)?.title || id}
                      </a>
                    </span>
                  ))}
                  {!resolved(task) && <span className="muted"> · waiting</span>}
                </p>
              )}
              {!!task.steps?.length && (
                <ol className="wb-steps">
                  {task.steps.map((step) => (
                    <li key={step.id}>
                      <span className="wb-tag">{label(step.status)}</span>
                      {step.title}
                    </li>
                  ))}
                </ol>
              )}
              {!!task.required_checks?.length && (
                <div className="wb-hint">
                  {task.receipt?.required_checks?.length ? (
                    <>
                      <span>Last attempt{task.verification_stale && ' · Evidence is stale'}</span>
                      <RequiredChecks checks={task.receipt.required_checks} />
                    </>
                  ) : (
                    <RequiredCommands commands={task.required_checks} />
                  )}
                  {!successful(task.status) && !['running', 'cancelled'].includes(task.status) && (
                    <span>
                      Continue in Build to require these checks again. Normal permissions apply.
                    </span>
                  )}
                </div>
              )}
              {!!task.activity?.length && (
                <details>
                  <summary className="small">{task.activity.length} tool or worker actions</summary>
                  <div className="wb-steps">
                    {task.activity.map((item, index) => (
                      <p key={item.id || index}>
                        <strong>{item.name || item.command}</strong> · {label(item.status || '')}
                        {item.summary && <span className="muted"> — {item.summary}</span>}
                      </p>
                    ))}
                  </div>
                </details>
              )}
              {task.suggestions?.map((suggestion, index) => (
                <p key={index} className="wb-hint">
                  {suggestion.message}
                </p>
              ))}
              <div className="button-row">
                <label className="wb-inline-label">
                  Status
                  <select
                    aria-label={`Status for ${task.title}`}
                    disabled={locked}
                    value={task.status}
                    onChange={(event) => {
                      void mutate('update_task', { id: task.id, status: event.target.value });
                    }}
                  >
                    {taskStatuses.map((status) => (
                      <option value={status} key={status} disabled={status === 'verified'}>
                        {label(status)}
                      </option>
                    ))}
                  </select>
                </label>
                <Button
                  size="sm"
                  disabled={
                    !canRun ||
                    !resolved(task) ||
                    successful(task.status) ||
                    task.status === 'cancelled'
                  }
                  onClick={() => {
                    void continueTask(task);
                  }}
                >
                  Continue
                  <ArrowRight size={12} />
                </Button>
                {task.session_id && sessions.some((item) => item.id === task.session_id) && (
                  <Button variant="ghost" size="sm" onClick={() => onNavigate(task.session_id!)}>
                    Open chat
                  </Button>
                )}
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={locked}
                  aria-label={`Delete task ${task.title}`}
                  onClick={() => {
                    void mutate('delete_item', { collection: 'tasks', id: task.id });
                  }}
                >
                  Remove
                </Button>
              </div>
            </article>
          ))}
        </div>
        <details
          className="wb-add"
          open={addTaskOpen}
          onToggle={(event) => setAddTaskOpen(event.currentTarget.open)}
        >
          <summary>Add a task</summary>
          <form
            onSubmit={async (event) => {
              event.preventDefault();
              if (
                await mutate('create_task', {
                  title,
                  dependencies,
                  steps: lines(steps).map((title) => ({ title, status: 'planned' })),
                })
              ) {
                setTitle('');
                setDependencies([]);
                setSteps('');
              }
            }}
          >
            <fieldset disabled={locked} className="wb-fieldset">
              <label>
                Task title
                <input
                  required
                  value={title}
                  onChange={(event) => setTitle(event.target.value)}
                  placeholder="Make sessions survive restart"
                />
              </label>
              <label>
                Steps, one per line
                <textarea
                  aria-label="Steps, one per line"
                  rows={2}
                  value={steps}
                  onChange={(event) => setSteps(event.target.value)}
                />
              </label>
              {!!snapshot.tasks.length && (
                <fieldset className="wb-checkbox-group">
                  <legend>Depends on</legend>
                  {snapshot.tasks.map((task) => (
                    <label className="check" key={task.id}>
                      <input
                        type="checkbox"
                        checked={dependencies.includes(task.id)}
                        onChange={(event) =>
                          setDependencies(
                            event.target.checked
                              ? [...dependencies, task.id]
                              : dependencies.filter((id) => id !== task.id),
                          )
                        }
                      />
                      {task.title}
                    </label>
                  ))}
                </fieldset>
              )}
              <Button size="sm" disabled={!title.trim()}>
                Add task
              </Button>
            </fieldset>
          </form>
        </details>
      </section>
      <section className="wb-section">
        <div className="row-between">
          <h3>Decision tray</h3>
          <span className="muted small">{waiting.length} unresolved</span>
        </div>
        {snapshot.decisions.map((decision) => (
          <div className="wb-card" key={decision.id}>
            <strong>{decision.title}</strong>
            {decision.source === 'model' && <span className="wb-tag">Model-proposed decision</span>}
            {decision.resolution ? (
              <p className="wb-resolved">
                <Check size={13} />
                {decision.resolution}
              </p>
            ) : (
              <div className="button-row">
                {decision.options.map((option) => (
                  <Button
                    key={option}
                    size="sm"
                    variant="outline"
                    disabled={locked}
                    onClick={() => {
                      void mutate('resolve_decision', { id: decision.id, resolution: option });
                    }}
                  >
                    {option}
                  </Button>
                ))}
              </div>
            )}
          </div>
        ))}
        <details className="wb-add">
          <summary>Add a decision</summary>
          <form
            onSubmit={async (event) => {
              event.preventDefault();
              if (await mutate('add_decision', { title: decisionTitle, options: lines(options) })) {
                setDecisionTitle('');
                setOptions('');
              }
            }}
          >
            <fieldset disabled={locked} className="wb-fieldset">
              <label>
                Decision question
                <input
                  required
                  value={decisionTitle}
                  onChange={(event) => setDecisionTitle(event.target.value)}
                />
              </label>
              <label>
                Decision options, one per line
                <textarea
                  aria-label="Decision options, one per line"
                  required
                  rows={3}
                  value={options}
                  onChange={(event) => setOptions(event.target.value)}
                />
              </label>
              <Button size="sm" disabled={!decisionTitle.trim() || lines(options).length < 2}>
                Add decision
              </Button>
            </fieldset>
          </form>
        </details>
      </section>
      <section className="wb-section">
        <h3>Project memory and work notes</h3>
        <p className="muted small">
          Explicit project guidance, task notes, and budget tradeoffs stay local with the work.{' '}
          Budget notes are advisory; turn controls enforce actual limits.
        </p>
        {snapshot.annotations.map((annotation) => (
          <div className="wb-card" key={annotation.id}>
            <div className="row-between">
              <span className="wb-tag">{annotation.kind}</span>
              <Button
                size="sm"
                variant="ghost"
                disabled={locked}
                aria-label={`Remove note ${annotation.text}`}
                onClick={() => {
                  void mutate('delete_item', { collection: 'annotations', id: annotation.id });
                }}
              >
                Remove
              </Button>
            </div>
            <p>{annotation.text}</p>
            {annotation.path && <code>{annotation.path}</code>}
            {annotation.task_id && (
              <small className="muted">
                Task:{' '}
                {snapshot.tasks.find((task) => task.id === annotation.task_id)?.title ||
                  annotation.task_id}
              </small>
            )}
          </div>
        ))}
        <details className="wb-add">
          <summary>Add guidance or note</summary>
          <form
            onSubmit={async (event) => {
              event.preventDefault();
              if (
                await mutate('add_annotation', {
                  text: note,
                  kind: noteKind,
                  ...(noteTask ? { task_id: noteTask } : {}),
                  ...(notePath.trim() ? { path: notePath.trim() } : {}),
                })
              )
                setNote('');
            }}
          >
            <fieldset className="wb-fieldset" disabled={locked}>
              <label>
                Note
                <textarea
                  aria-label="Note"
                  rows={3}
                  required
                  value={note}
                  onChange={(event) => setNote(event.target.value)}
                />
              </label>
              <div className="wb-two">
                <label>
                  Note kind
                  <select
                    aria-label="Note kind"
                    value={noteKind}
                    onChange={(event) => setNoteKind(event.target.value)}
                  >
                    <option value="memory">Project memory</option>
                    <option value="note">Work note</option>
                    <option value="budget">Budget tradeoff</option>
                  </select>
                </label>
                <label>
                  Related task
                  <select
                    aria-label="Related task"
                    value={noteTask}
                    onChange={(event) => setNoteTask(event.target.value)}
                  >
                    <option value="">Whole project</option>
                    {snapshot.tasks.map((task) => (
                      <option key={task.id} value={task.id}>
                        {task.title}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <label>
                Related path (optional)
                <input value={notePath} onChange={(event) => setNotePath(event.target.value)} />
              </label>
              <Button size="sm" disabled={!note.trim()}>
                Save note
              </Button>
            </fieldset>
          </form>
        </details>
      </section>
    </div>
  );
}

function Lab({
  snapshot,
  launch,
  mutate,
  locked,
  session,
}: {
  snapshot: WorkbenchSnapshot;
  launch: Launch;
  mutate: Mutate;
  locked: boolean;
  session: SessionView;
}) {
  const [kind, setKind] = useState('hypotheses');
  const [command, setCommand] = useState('');
  const [hypothesisA, setHypothesisA] = useState('');
  const [hypothesisB, setHypothesisB] = useState('');
  const [expectA, setExpectA] = useState('');
  const [expectB, setExpectB] = useState('');
  const [exitA, setExitA] = useState(0);
  const [exitB, setExitB] = useState(1);
  const [checkpoint, setCheckpoint] = useState('');
  const [compareSource, setCompareSource] = useState('checkpoint');
  const [candidateRun, setCandidateRun] = useState('');
  const [candidate, setCandidate] = useState('candidate-0');
  const [paths, setPaths] = useState('');
  const [patch, setPatch] = useState('');
  const [scenario, setScenario] = useState('failed_command');
  const [url, setUrl] = useState('');
  const [compareUrl, setCompareUrl] = useState('');
  const [actions, setActions] = useState<{ action: string; selector: string; value: string }[]>([]);
  const [promiseTitle, setPromiseTitle] = useState('');
  const [promiseCheck, setPromiseCheck] = useState('');
  const [consumerName, setConsumerName] = useState('');
  const [consumerPath, setConsumerPath] = useState('');
  const [consumerCheck, setConsumerCheck] = useState('');
  const [consumerIds, setConsumerIds] = useState<string[]>([]);
  const [commandTimeout, setCommandTimeout] = useState(30);
  const checkpoints = (session.checkpoints || []).filter((item: Data) => !item.abandoned);
  const names: Record<string, string> = {
    hypotheses: 'Test two hypotheses',
    compare: 'Compare working versions',
    promise: 'Demonstration → project promise',
    undo: 'Propose undo by purpose',
    consumers: 'Check downstream consumers',
    failure: 'Rehearse a failure',
    browser: 'Inspect and record a UI',
  };
  const descriptions: Record<string, string> = {
    hypotheses:
      'Run one discriminating command against the current workspace and compare its evidence with two explicit predictions.',
    compare:
      'Run the same check in isolated copies of the current workspace and a checkpoint or council candidate. Compare the recorded outputs side by side.',
    promise:
      'Save a check that represents a demonstrated behavior. Run it against current files and optionally a deliberately broken patch.',
    undo: 'Propose reversing selected paths from a checkpoint in an isolated copy. Inspect the patch and conflicts before applying changes.',
    consumers:
      'Apply an API patch in isolated copies of registered consumer directories, then run their compatibility checks.',
    failure: 'Run a controlled failure scenario and record the observed recovery evidence.',
    browser:
      'Drive a local app with explicit selectors, capture evidence, and optionally compare a second local URL. Browser dependencies must be installed.',
  };
  const submit = async () => {
    let data: Data = { timeout_seconds: commandTimeout };
    if (kind === 'hypotheses')
      data = {
        ...data,
        command,
        hypotheses: [
          {
            title: hypothesisA,
            expect: { exit_code: exitA, ...(expectA ? { contains: expectA } : {}) },
          },
          {
            title: hypothesisB,
            expect: { exit_code: exitB, ...(expectB ? { contains: expectB } : {}) },
          },
        ],
      };
    if (kind === 'compare')
      data = {
        ...data,
        command,
        variants: [
          { label: 'Current workspace', source: { type: 'current' } },
          {
            label:
              compareSource === 'candidate'
                ? `${candidateRun} / ${candidate}`
                : `Checkpoint ${checkpoint}`,
            source:
              compareSource === 'candidate'
                ? { type: 'candidate', run: candidateRun, candidate }
                : { type: 'checkpoint', id: Number(checkpoint), side: 'after' },
          },
        ],
      };
    if (kind === 'promise')
      data = {
        ...data,
        command,
        ...(lines(paths).length ? { paths: lines(paths) } : {}),
        ...(patch ? { broken_patch: patch } : {}),
      };
    if (kind === 'undo')
      data = {
        checkpoint: Number(checkpoint),
        paths: lines(paths),
        ...(command ? { command } : {}),
      };
    if (kind === 'consumers')
      data = {
        ...data,
        patch,
        consumers: snapshot.consumers.filter((item) => consumerIds.includes(item.id)),
      };
    if (kind === 'failure') data = { scenario };
    if (kind === 'browser')
      data = {
        url,
        ...(compareUrl ? { compare_url: compareUrl } : {}),
        actions: actions.map((action) => ({
          action: action.action,
          selector: action.selector,
          ...(action.action === 'press'
            ? { key: action.value }
            : action.action === 'fill' || action.action === 'expect_text'
              ? { value: action.value }
              : {}),
        })),
        capture: true,
      };
    await launch(kind, data);
  };
  const valid =
    kind === 'hypotheses'
      ? command.trim() && hypothesisA.trim() && hypothesisB.trim()
      : kind === 'compare'
        ? command.trim() && (compareSource === 'candidate' ? candidateRun.trim() : checkpoint)
        : kind === 'promise'
          ? command.trim()
          : kind === 'undo'
            ? checkpoint && lines(paths).length
            : kind === 'consumers'
              ? patch.trim() && consumerIds.length
              : kind === 'browser'
                ? url.trim() &&
                  actions.every(
                    (action) =>
                      action.selector.trim() && (action.action === 'click' || action.value.trim()),
                  )
                : true;
  return (
    <div className="wb-stack">
      <section className="wb-section">
        <label>
          Experiment
          <select
            aria-label="Experiment"
            value={kind}
            onChange={(event) => setKind(event.target.value)}
          >
            {Object.entries(names).map(([value, title]) => (
              <option key={value} value={value}>
                {title}
              </option>
            ))}
          </select>
        </label>
        <p className="wb-hint">{descriptions[kind]}</p>
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void submit();
          }}
        >
          <fieldset className="wb-fieldset" disabled={locked}>
            {['hypotheses', 'compare', 'promise', 'undo'].includes(kind) && (
              <label>
                {kind === 'undo' ? 'Verification command (optional)' : 'Check command'}
                <input
                  required={kind !== 'undo'}
                  value={command}
                  onChange={(event) => setCommand(event.target.value)}
                  placeholder="python -m pytest tests/test_sessions.py"
                />
              </label>
            )}
            {kind === 'hypotheses' && (
              <div className="wb-two">
                <div className="wb-card">
                  <label>
                    Hypothesis A
                    <input
                      required
                      value={hypothesisA}
                      onChange={(event) => setHypothesisA(event.target.value)}
                    />
                  </label>
                  <label>
                    Expected exit code A
                    <input
                      type="number"
                      value={exitA}
                      onChange={(event) => setExitA(Number(event.target.value))}
                    />
                  </label>
                  <label>
                    Expected output A (optional)
                    <input value={expectA} onChange={(event) => setExpectA(event.target.value)} />
                  </label>
                </div>
                <div className="wb-card">
                  <label>
                    Hypothesis B
                    <input
                      required
                      value={hypothesisB}
                      onChange={(event) => setHypothesisB(event.target.value)}
                    />
                  </label>
                  <label>
                    Expected exit code B
                    <input
                      type="number"
                      value={exitB}
                      onChange={(event) => setExitB(Number(event.target.value))}
                    />
                  </label>
                  <label>
                    Expected output B (optional)
                    <input value={expectB} onChange={(event) => setExpectB(event.target.value)} />
                  </label>
                </div>
              </div>
            )}
            {kind === 'compare' && (
              <label>
                Compare current workspace with
                <select
                  aria-label="Compare current workspace with"
                  value={compareSource}
                  onChange={(event) => setCompareSource(event.target.value)}
                >
                  <option value="checkpoint">A checkpoint</option>
                  <option value="candidate">A council candidate</option>
                </select>
              </label>
            )}
            {(kind === 'undo' || (kind === 'compare' && compareSource === 'checkpoint')) && (
              <label>
                Checkpoint
                <select
                  aria-label="Checkpoint"
                  required
                  value={checkpoint}
                  onChange={(event) => setCheckpoint(event.target.value)}
                >
                  <option value="">Choose a checkpoint</option>
                  {checkpoints.map((item: Data) => (
                    <option key={item.id} value={item.id}>
                      Checkpoint {item.id}
                      {item.undone ? ' · undone' : ''}
                    </option>
                  ))}
                </select>
                {!checkpoints.length && (
                  <small>No checkpoints are recorded for this chat yet.</small>
                )}
              </label>
            )}
            {kind === 'compare' && compareSource === 'candidate' && (
              <div className="wb-two">
                <label>
                  Council run ID
                  <input
                    required
                    value={candidateRun}
                    onChange={(event) => setCandidateRun(event.target.value)}
                  />
                </label>
                <label>
                  Council candidate
                  <select
                    aria-label="Council candidate"
                    value={candidate}
                    onChange={(event) => setCandidate(event.target.value)}
                  >
                    <option value="candidate-0">Candidate 1</option>
                    <option value="candidate-1">Candidate 2</option>
                    <option value="candidate-2">Candidate 3</option>
                  </select>
                </label>
              </div>
            )}
            {['promise', 'undo'].includes(kind) && (
              <label>
                Relevant paths, one per line
                <textarea
                  aria-label="Relevant paths, one per line"
                  required={kind === 'undo'}
                  rows={2}
                  value={paths}
                  onChange={(event) => setPaths(event.target.value)}
                  placeholder="src/sessions.py"
                />
              </label>
            )}
            {['promise', 'consumers'].includes(kind) && (
              <label>
                {kind === 'promise' ? 'Deliberately broken patch (optional)' : 'API change patch'}
                <textarea
                  aria-label={
                    kind === 'promise' ? 'Deliberately broken patch (optional)' : 'API change patch'
                  }
                  required={kind === 'consumers'}
                  rows={5}
                  className="wb-code-input"
                  value={patch}
                  onChange={(event) => setPatch(event.target.value)}
                  placeholder="Unified diff"
                />
              </label>
            )}
            {kind === 'consumers' && (
              <fieldset className="wb-checkbox-group">
                <legend>Registered consumers</legend>
                {snapshot.consumers.map((consumer) => (
                  <label key={consumer.id} className="check">
                    <input
                      type="checkbox"
                      checked={consumerIds.includes(consumer.id)}
                      onChange={(event) =>
                        setConsumerIds(
                          event.target.checked
                            ? [...consumerIds, consumer.id]
                            : consumerIds.filter((id) => id !== consumer.id),
                        )
                      }
                    />
                    <span>
                      {consumer.name} <code>{consumer.path}</code>
                      <small>{consumer.check}</small>
                    </span>
                  </label>
                ))}
                {!snapshot.consumers.length && (
                  <p className="muted small">
                    Register a consumer below before running this check.
                  </p>
                )}
              </fieldset>
            )}
            {kind === 'failure' && (
              <label>
                Failure scenario
                <select
                  aria-label="Failure scenario"
                  value={scenario}
                  onChange={(event) => setScenario(event.target.value)}
                >
                  <option value="failed_command">Command returns a failure</option>
                  <option value="interrupted_process">Process is interrupted</option>
                  <option value="server_exit">Server exits unexpectedly</option>
                </select>
              </label>
            )}
            {kind === 'browser' && (
              <>
                <div className="wb-two">
                  <label>
                    Local app URL
                    <input
                      type="url"
                      required
                      value={url}
                      onChange={(event) => setUrl(event.target.value)}
                      placeholder="http://127.0.0.1:3000"
                    />
                  </label>
                  <label>
                    Second local URL (optional)
                    <input
                      type="url"
                      value={compareUrl}
                      onChange={(event) => setCompareUrl(event.target.value)}
                      placeholder="http://127.0.0.1:3001"
                    />
                  </label>
                </div>
                <div className="row-between">
                  <h4>Interaction steps</h4>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() =>
                      setActions([...actions, { action: 'click', selector: '', value: '' }])
                    }
                  >
                    Add interaction
                  </Button>
                </div>
                {actions.map((action, index) => (
                  <div className="wb-browser-action" key={index}>
                    <label>
                      Action {index + 1}
                      <select
                        aria-label={`Action ${index + 1}`}
                        value={action.action}
                        onChange={(event) =>
                          setActions(
                            actions.map((item, i) =>
                              i === index ? { ...item, action: event.target.value } : item,
                            ),
                          )
                        }
                      >
                        <option value="click">Click</option>
                        <option value="fill">Fill</option>
                        <option value="press">Press key</option>
                        <option value="expect_text">Expect text</option>
                      </select>
                    </label>
                    <label>
                      Selector {index + 1}
                      <input
                        required
                        value={action.selector}
                        onChange={(event) =>
                          setActions(
                            actions.map((item, i) =>
                              i === index ? { ...item, selector: event.target.value } : item,
                            ),
                          )
                        }
                        placeholder="[data-testid=save]"
                      />
                    </label>
                    {action.action !== 'click' && (
                      <label>
                        {action.action === 'press' ? 'Key' : 'Value'} {index + 1}
                        <input
                          required
                          value={action.value}
                          onChange={(event) =>
                            setActions(
                              actions.map((item, i) =>
                                i === index ? { ...item, value: event.target.value } : item,
                              ),
                            )
                          }
                        />
                      </label>
                    )}
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      aria-label={`Remove interaction ${index + 1}`}
                      onClick={() => setActions(actions.filter((_, i) => i !== index))}
                    >
                      Remove
                    </Button>
                  </div>
                ))}
                {!actions.length && (
                  <p className="muted small">
                    With no interaction steps, this captures the initial page state.
                  </p>
                )}
              </>
            )}
            {!['failure', 'browser', 'undo'].includes(kind) && (
              <label>
                Command timeout (seconds)
                <input
                  type="number"
                  min="1"
                  max="300"
                  value={commandTimeout}
                  onChange={(event) => setCommandTimeout(Number(event.target.value))}
                />
              </label>
            )}
            <div className="button-row">
              <Button disabled={!valid}>
                <FlaskConical size={14} />
                {kind === 'undo' ? 'Build undo proposal' : 'Run experiment'}
              </Button>
              {locked && (
                <span className="muted small">Execution requires an idle, owned chat.</span>
              )}
            </div>
          </fieldset>
        </form>
      </section>
      <ProjectChecks
        snapshot={snapshot}
        mutate={mutate}
        locked={locked}
        launch={launch}
        promiseTitle={promiseTitle}
        setPromiseTitle={setPromiseTitle}
        promiseCheck={promiseCheck}
        setPromiseCheck={setPromiseCheck}
        consumerName={consumerName}
        setConsumerName={setConsumerName}
        consumerPath={consumerPath}
        setConsumerPath={setConsumerPath}
        consumerCheck={consumerCheck}
        setConsumerCheck={setConsumerCheck}
      />
    </div>
  );
}

function ProjectChecks({
  snapshot,
  mutate,
  locked,
  launch,
  promiseTitle,
  setPromiseTitle,
  promiseCheck,
  setPromiseCheck,
  consumerName,
  setConsumerName,
  consumerPath,
  setConsumerPath,
  consumerCheck,
  setConsumerCheck,
}: {
  snapshot: WorkbenchSnapshot;
  mutate: Mutate;
  locked: boolean;
  launch: Launch;
  promiseTitle: string;
  setPromiseTitle: (value: string) => void;
  promiseCheck: string;
  setPromiseCheck: (value: string) => void;
  consumerName: string;
  setConsumerName: (value: string) => void;
  consumerPath: string;
  setConsumerPath: (value: string) => void;
  consumerCheck: string;
  setConsumerCheck: (value: string) => void;
}) {
  return (
    <>
      <section className="wb-section">
        <h3>Project promises</h3>
        {!snapshot.promises.length && (
          <p className="wb-empty">
            Save a behavior with its repeatable check, then recheck it when the project changes.
          </p>
        )}
        {snapshot.promises.map((promise) => (
          <div className="wb-card" key={promise.id}>
            <div className="row-between">
              <strong>{promise.title}</strong>
              <span className="wb-tag">
                {promise.stale === true
                  ? 'stale evidence'
                  : promise.receipt
                    ? 'recorded evidence'
                    : 'not checked'}
              </span>
            </div>
            <code>{promise.check}</code>
            <div className="button-row">
              <label className="check">
                <input
                  type="checkbox"
                  checked={promise.approved}
                  disabled={locked}
                  onChange={(event) => {
                    void mutate('update_promise', {
                      id: promise.id,
                      approved: event.target.checked,
                    });
                  }}
                />
                Approved check
              </label>
              <Button
                size="sm"
                variant="outline"
                disabled={locked || !promise.approved}
                onClick={() => {
                  void launch('promise', { promise_id: promise.id, command: promise.check });
                }}
              >
                Recheck promise
              </Button>
              <Button
                size="sm"
                variant="ghost"
                disabled={locked}
                aria-label={`Remove promise ${promise.title}`}
                onClick={() => {
                  void mutate('delete_item', { collection: 'promises', id: promise.id });
                }}
              >
                Remove
              </Button>
            </div>
          </div>
        ))}
        <details className="wb-add">
          <summary>Add a project promise</summary>
          <form
            onSubmit={async (event) => {
              event.preventDefault();
              if (
                await mutate('add_promise', {
                  title: promiseTitle,
                  check: promiseCheck,
                  approved: false,
                })
              ) {
                setPromiseTitle('');
                setPromiseCheck('');
              }
            }}
          >
            <fieldset disabled={locked} className="wb-fieldset">
              <label>
                Promise behavior
                <input
                  required
                  value={promiseTitle}
                  onChange={(event) => setPromiseTitle(event.target.value)}
                />
              </label>
              <label>
                Promise check command
                <input
                  required
                  value={promiseCheck}
                  onChange={(event) => setPromiseCheck(event.target.value)}
                />
              </label>
              <Button size="sm" disabled={!promiseTitle.trim() || !promiseCheck.trim()}>
                Save promise
              </Button>
            </fieldset>
          </form>
        </details>
      </section>
      <section className="wb-section">
        <h3>Registered consumers</h3>
        {snapshot.consumers.map((consumer) => (
          <div className="wb-card" key={consumer.id}>
            <div className="row-between">
              <strong>{consumer.name}</strong>
              <Button
                size="sm"
                variant="ghost"
                disabled={locked}
                aria-label={`Remove consumer ${consumer.name}`}
                onClick={() => {
                  void mutate('delete_item', { collection: 'consumers', id: consumer.id });
                }}
              >
                Remove
              </Button>
            </div>
            <code>{consumer.path}</code>
            <p className="small muted">{consumer.check}</p>
          </div>
        ))}
        {!snapshot.consumers.length && (
          <p className="wb-empty">
            Consumer directories are project-relative. Register their check commands before testing
            an API patch.
          </p>
        )}
        <details className="wb-add">
          <summary>Register a consumer</summary>
          <form
            onSubmit={async (event) => {
              event.preventDefault();
              if (
                await mutate('add_consumer', {
                  name: consumerName,
                  path: consumerPath,
                  check: consumerCheck,
                })
              ) {
                setConsumerName('');
                setConsumerPath('');
                setConsumerCheck('');
              }
            }}
          >
            <fieldset disabled={locked} className="wb-fieldset">
              <label>
                Consumer name
                <input
                  required
                  value={consumerName}
                  onChange={(event) => setConsumerName(event.target.value)}
                />
              </label>
              <label>
                Consumer directory
                <input
                  required
                  value={consumerPath}
                  onChange={(event) => setConsumerPath(event.target.value)}
                  placeholder="packages/client"
                />
              </label>
              <label>
                Consumer check command
                <input
                  required
                  value={consumerCheck}
                  onChange={(event) => setConsumerCheck(event.target.value)}
                />
              </label>
              <Button
                size="sm"
                disabled={!consumerName.trim() || !consumerPath.trim() || !consumerCheck.trim()}
              >
                Register consumer
              </Button>
            </fieldset>
          </form>
        </details>
      </section>
    </>
  );
}

function Review({
  snapshot,
  mutate,
  locked,
  session,
  onVerification,
}: {
  snapshot: WorkbenchSnapshot;
  mutate: Mutate;
  locked: boolean;
  session: SessionView;
  onVerification: () => void;
}) {
  const [report, setReport] = useState<VerificationReport>();
  const [error, setError] = useState('');
  const [title, setTitle] = useState('');
  const [paths, setPaths] = useState('');
  const [checks, setChecks] = useState('');
  const [taskId, setTaskId] = useState('');
  const [selectedPath, setSelectedPath] = useState('');
  const recordedChecks: CheckEvidence[] = [
    ...(report?.checks || []).map((check) => ({ ...check, taskId: report?.task_id })),
    ...snapshot.runs.filter((run) => run.session_id === session.id).flatMap(labChecks),
  ];
  useEffect(() => {
    let alive = true;
    api<VerificationReport>(`/sessions/${session.id}/verification`)
      .then((value) => {
        if (alive) setReport(value);
      })
      .catch((error) => {
        if (alive) setError(message(error));
      });
    return () => {
      alive = false;
    };
  }, [session.id, session.busy]);
  const fileDiff = !selectedPath
    ? report?.diff
    : report?.diff
        .split(/(?=^diff --git |^--- (?:a\/|\/dev\/null)[^\n]*\n\+\+\+ (?:b\/|\/dev\/null))/m)
        .filter((chunk) =>
          chunk
            .split('\n')
            .slice(0, 5)
            .some((line) =>
              [`--- a/${selectedPath}`, `+++ b/${selectedPath}`].includes(line.split('\t')[0]),
            ),
        )
        .join('');
  return (
    <div className="wb-stack">
      <section className="wb-section">
        <div className="row-between">
          <h3>Behavior review</h3>
          <Button size="sm" variant="outline" onClick={onVerification}>
            Open full verification
          </Button>
        </div>
        <p className="muted small">
          Group changes by what the user will experience, then inspect the files and recorded check
          evidence.
        </p>
        {error && (
          <p role="alert" className="text-danger">
            {error}
          </p>
        )}
        {snapshot.outcomes?.map((outcome) => (
          <article className="wb-card" key={outcome.id}>
            <strong>{outcome.title}</strong>
            {(outcome.attribution === 'model_proposed' || outcome.source === 'model') && (
              <span className="wb-tag">Model-proposed behavior</span>
            )}
            {outcome.task_id && (
              <p className="small muted">
                Task:{' '}
                {snapshot.tasks.find((task) => task.id === outcome.task_id)?.title ||
                  outcome.task_id}
              </p>
            )}
            {!outcome.task_id && (
              <p className="muted small">Evidence scope: current chat (no task link).</p>
            )}
            <div className="button-row">
              {outcome.paths.map((path) => (
                <Button key={path} variant="ghost" size="sm" onClick={() => setSelectedPath(path)}>
                  <code>{path}</code>
                </Button>
              ))}
            </div>
            {outcome.checks.map((command) => {
              const evidence = recordedChecks.filter(
                (check) =>
                  check.command === command &&
                  (!outcome.task_id || check.taskId === outcome.task_id),
              );
              return (
                <details key={command}>
                  <summary>
                    <code>{command}</code>
                    <span className="wb-tag">
                      {!evidence?.length
                        ? outcome.task_id
                          ? 'no attributed receipt'
                          : 'no receipt in this chat'
                        : evidence.some((check) => check.stale)
                          ? 'stale evidence'
                          : evidence.every((check) => check.ok)
                            ? outcome.task_id
                              ? 'task check passed'
                              : 'chat check passed'
                            : outcome.task_id
                              ? 'task check failed'
                              : 'chat check failed'}
                    </span>
                  </summary>
                  {evidence?.map((check, index) => (
                    <div key={index}>
                      {check.runId && (
                        <a className="small" href={`#wb-run-${check.runId}`}>
                          Open lab receipt
                        </a>
                      )}
                      <pre>{check.output || 'No command output recorded.'}</pre>
                    </div>
                  ))}
                </details>
              );
            })}
          </article>
        ))}
        {!snapshot.outcomes?.length && (
          <p className="wb-empty">
            Create a behavior card to connect an intended outcome with its changed paths and checks.
          </p>
        )}
        <details className="wb-add">
          <summary>Add a behavior card</summary>
          <form
            onSubmit={async (event) => {
              event.preventDefault();
              if (
                await mutate('add_outcome', {
                  title,
                  paths: lines(paths),
                  checks: lines(checks),
                  ...(taskId ? { task_id: taskId } : {}),
                })
              ) {
                setTitle('');
                setPaths('');
                setChecks('');
              }
            }}
          >
            <fieldset className="wb-fieldset" disabled={locked}>
              <label>
                Behavior title
                <input
                  required
                  value={title}
                  onChange={(event) => setTitle(event.target.value)}
                  placeholder="Sessions survive app restart"
                />
              </label>
              <label>
                Behavior task
                <select
                  aria-label="Behavior task"
                  value={taskId}
                  onChange={(event) => setTaskId(event.target.value)}
                >
                  <option value="">No task link</option>
                  {snapshot.tasks.map((task) => (
                    <option key={task.id} value={task.id}>
                      {task.title}
                    </option>
                  ))}
                </select>
              </label>
              <div className="wb-two">
                <label>
                  Changed paths, one per line
                  <textarea
                    aria-label="Changed paths, one per line"
                    rows={3}
                    value={paths}
                    onChange={(event) => setPaths(event.target.value)}
                  />
                </label>
                <label>
                  Check commands, one per line
                  <textarea
                    aria-label="Check commands, one per line"
                    rows={3}
                    value={checks}
                    onChange={(event) => setChecks(event.target.value)}
                  />
                </label>
              </div>
              <Button size="sm" disabled={!title.trim()}>
                Add behavior
              </Button>
            </fieldset>
          </form>
        </details>
      </section>
      {report && (
        <section className="wb-section">
          <div className="row-between">
            <h3>{selectedPath || 'Recorded changes'}</h3>
            {selectedPath && (
              <Button size="sm" variant="ghost" onClick={() => setSelectedPath('')}>
                Show all paths
              </Button>
            )}
          </div>
          <p className="wb-hint">
            {report.detail ||
              (report.final_bytes_verified
                ? 'The recorded checks verify the final file bytes.'
                : 'The final file bytes have not been verified by these checks.')}
          </p>
          {!!report.required_checks?.length && <RequiredChecks checks={report.required_checks} />}
          {fileDiff ? (
            <Diff diff={fileDiff} />
          ) : (
            <p className="wb-empty">
              {selectedPath
                ? 'No recorded diff matches this path in the selected chat.'
                : 'No diff is recorded for this chat.'}
            </p>
          )}
        </section>
      )}
    </div>
  );
}

function Handoff({
  session,
  tasks,
  models,
  locked,
  perform,
  onRefresh,
}: {
  session: SessionView;
  tasks: WorkbenchTask[];
  models: Data[];
  locked: boolean;
  perform: (name: string, action: () => Promise<void>) => Promise<boolean>;
  onRefresh: () => Promise<void>;
}) {
  const [purpose, setPurpose] = useState('handoff');
  const [taskId, setTaskId] = useState('');
  const [paths, setPaths] = useState('');
  const [example, setExample] = useState('');
  const [packet, setPacket] = useState<HandoffPacket>();
  const [text, setText] = useState('');
  const [engine, setEngine] = useState('smok');
  const [model, setModel] = useState('');
  const [permission, setPermission] = useState('read-only');
  const [seconds, setSeconds] = useState(300);
  const [reviewed, setReviewed] = useState(false);
  const [copied, setCopied] = useState(false);
  const native = ['codex', 'claude-code'].includes(engine);
  const payloadLimit = native ? 16000 : 100000;
  const eligible = (task: WorkbenchTask) => task.status !== 'running' && !successful(task.status);
  const selectedTask = tasks.find((task) => task.id === taskId);
  const invalidate = () => {
    setPacket(undefined);
    setReviewed(false);
    setCopied(false);
  };
  const preview = () =>
    perform('Preparing exact payload', async () => {
      const value = await api<HandoffPacket>('/workbench/handoff', 'POST', {
        session_id: session.id,
        ...(taskId ? { task_id: taskId } : {}),
        paths: lines(paths),
        purpose,
        example,
      });
      setPacket(value);
      setText(value.text);
      setReviewed(false);
      setCopied(false);
    });
  const execute = () =>
    perform('Starting continuation', async () => {
      await api('/workbench/continue', 'POST', {
        session_id: session.id,
        ...(taskId ? { task_id: taskId } : {}),
        prompt: text,
        engine,
        ...(model.trim() ? { model: model.trim() } : {}),
        permission,
        seconds,
        allow_api_billing: false,
        ...(packet && packet.text === text ? { packet_digest: packet.digest } : {}),
      });
      setReviewed(false);
      await onRefresh();
    });
  return (
    <div className="wb-stack">
      <section className="wb-section">
        <h3>A deliberate handoff</h3>
        <p className="muted small">
          Prepare the payload locally. Inspect its exact text and included files before choosing
          where it runs.
        </p>
        <fieldset className="wb-fieldset" disabled={locked}>
          <label>
            Continue task (optional)
            <select
              aria-label="Continue task (optional)"
              value={taskId}
              onChange={(event) => {
                setTaskId(event.target.value);
                invalidate();
              }}
            >
              <option value="">Start a new task</option>
              {tasks
                .filter((task) => eligible(task) || task.id === taskId)
                .map((task) => (
                  <option key={task.id} value={task.id} disabled={!eligible(task)}>
                    {task.title} · {label(task.status)}
                  </option>
                ))}
            </select>
          </label>
          <label>
            Packet purpose
            <select
              aria-label="Packet purpose"
              value={purpose}
              onChange={(event) => {
                setPurpose(event.target.value);
                setEngine(event.target.value === 'consultation' ? 'consultation' : 'smok');
                setModel('');
                invalidate();
              }}
            >
              <option value="handoff">Continue the work</option>
              <option value="consultation">Consult with a minimal example</option>
            </select>
          </label>
          <label>
            Selected file paths, one per line
            <textarea
              aria-label="Selected file paths, one per line"
              rows={3}
              value={paths}
              onChange={(event) => {
                setPaths(event.target.value);
                invalidate();
              }}
              placeholder="src/sessions.py\ntests/test_sessions.py"
            />
          </label>
          <label>
            {purpose === 'consultation'
              ? 'Synthetic example and focused question'
              : 'Handoff instructions or minimal example'}
            <textarea
              aria-label={
                purpose === 'consultation'
                  ? 'Synthetic example and focused question'
                  : 'Handoff instructions or minimal example'
              }
              rows={4}
              value={example}
              onChange={(event) => {
                setExample(event.target.value);
                invalidate();
              }}
              placeholder={
                purpose === 'consultation'
                  ? 'Paste the smallest example that demonstrates the problem, then ask a focused question.'
                  : 'What should the next run do?'
              }
            />
          </label>
          <Button
            variant="outline"
            onClick={() => {
              void preview();
            }}
          >
            Preview exact payload
          </Button>
        </fieldset>
      </section>
      {packet && (
        <section className="wb-section">
          <div className="row-between">
            <h3>Review the payload</h3>
            <span className="wb-tag">{packet.files.length} selected files</span>
          </div>
          <ul className="wb-files">
            {packet.files.map((file, index) => (
              <li key={index}>
                <code>{typeof file === 'string' ? file : file.path || JSON.stringify(file)}</code>
              </li>
            ))}
          </ul>
          {!!packet.excluded?.length && (
            <div className="wb-hint">
              <strong>Excluded from this packet</strong>
              <ul>
                {packet.excluded.map((file) => (
                  <li key={file.path}>
                    <code>{file.path}</code>: {file.reason}
                  </li>
                ))}
              </ul>
            </div>
          )}
          <label>
            Exact outgoing text
            <textarea
              aria-label="Exact outgoing text"
              className="wb-code-input"
              rows={12}
              value={text}
              onChange={(event) => {
                setText(event.target.value);
                setReviewed(false);
              }}
              disabled={locked}
            />
          </label>
          <p className={'small ' + (text.length > payloadLimit ? 'text-danger' : 'muted')}>
            {text.length.toLocaleString()} / {payloadLimit.toLocaleString()} characters
          </p>
          <Button
            variant="outline"
            size="sm"
            disabled={locked}
            onClick={() => {
              void perform('Copying payload', async () => {
                await navigator.clipboard.writeText(text);
                setCopied(true);
              });
            }}
          >
            {copied ? 'Copied' : 'Copy payload'}
          </Button>
          <fieldset className="wb-fieldset" disabled={locked}>
            <div className="wb-two">
              <label>
                Execution destination
                <select
                  aria-label="Execution destination"
                  value={engine}
                  onChange={(event) => {
                    setEngine(event.target.value);
                    setModel('');
                    setReviewed(false);
                  }}
                >
                  {purpose === 'consultation' ? (
                    <option value="consultation">Text-only model consultation</option>
                  ) : (
                    <>
                      <option value="smok">Smok · current chat</option>
                      <option value="codex">Native Codex</option>
                      <option value="claude-code">Native Claude Code</option>
                    </>
                  )}
                </select>
              </label>
              <label>
                Destination model
                {['smok', 'consultation'].includes(engine) ? (
                  <select
                    aria-label="Destination model"
                    value={model}
                    onChange={(event) => {
                      setModel(event.target.value);
                      setReviewed(false);
                    }}
                  >
                    <option value="">
                      {engine === 'consultation' ? 'Choose a model profile' : 'Current chat model'}
                    </option>
                    {models.map((item) => (
                      <option key={item.name} value={item.name}>
                        {item.name}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    aria-label="Destination model"
                    required={engine === 'codex'}
                    value={model}
                    onChange={(event) => {
                      setModel(event.target.value);
                      setReviewed(false);
                    }}
                    placeholder={engine === 'codex' ? 'Codex model ID' : 'CLI default'}
                  />
                )}
                {engine === 'codex' && <small>Use a model ID listed in Model connections.</small>}
              </label>
            </div>
            {['codex', 'claude-code'].includes(engine) && (
              <div className="wb-two">
                <label>
                  Native permissions
                  <select
                    aria-label="Native permissions"
                    value={permission}
                    onChange={(event) => {
                      setPermission(event.target.value);
                      setReviewed(false);
                    }}
                  >
                    <option value="read-only">Read only</option>
                    <option value="workspace-write">Workspace writes</option>
                  </select>
                </label>
                <label>
                  Time budget (seconds)
                  <input
                    type="number"
                    min="10"
                    max="900"
                    value={seconds}
                    onChange={(event) => {
                      setSeconds(Number(event.target.value));
                      setReviewed(false);
                    }}
                  />
                </label>
              </div>
            )}
            <p className="wb-hint">
              {engine === 'consultation'
                ? 'Only the exact text above is sent to the chosen model profile. This consultation has no tools, workspace access, or additional chat history.'
                : engine === 'smok'
                  ? 'This continues the current chat, including its existing context and saved scope guidance.'
                  : 'This sends the reviewed prompt to the selected local CLI, which has workspace access under the selected permissions. Its configured model provider may receive the payload. Native setup and login are checked when execution starts.'}
            </p>
            {!!selectedTask?.required_checks?.length && (
              <div className="wb-hint">
                <RequiredCommands commands={selectedTask.required_checks} />
                {engine === 'smok'
                  ? 'Smok includes these commands in the model request alongside your text. Normal permissions apply.'
                  : 'Only a Smok Build turn can satisfy the required checks for this task.'}
              </div>
            )}
            {text.length > payloadLimit && (
              <p className="text-danger small">
                This destination accepts up to {payloadLimit.toLocaleString()} characters. Trim the
                outgoing text before executing.
              </p>
            )}
            <label className="check">
              <input
                type="checkbox"
                checked={reviewed}
                onChange={(event) => setReviewed(event.target.checked)}
              />
              I reviewed this payload and its destination.
            </label>
            <Button
              disabled={
                !reviewed ||
                !text.trim() ||
                text.length > payloadLimit ||
                (selectedTask && !eligible(selectedTask)) ||
                (engine === 'consultation' && !model.trim()) ||
                (engine === 'codex' && !model.trim()) ||
                (['codex', 'claude-code'].includes(engine) &&
                  (text.length > 16000 || seconds < 10 || seconds > 900))
              }
              onClick={() => {
                void execute();
              }}
            >
              <Send size={14} />
              Execute reviewed handoff
            </Button>
          </fieldset>
        </section>
      )}
    </div>
  );
}

function RunCard({
  run,
  locked,
  mutate,
  cancel,
}: {
  run: WorkbenchRun;
  locked: boolean;
  mutate: Mutate;
  cancel: () => Promise<boolean>;
}) {
  const result = run.result;
  const variants = Array.isArray(result?.runs) ? result.runs : [];
  return (
    <article className="wb-run" id={`wb-run-${run.id}`}>
      <div className="row-between">
        <strong>{label(run.kind)}</strong>
        <div className="button-row">
          <span className={'wb-tag wb-status-' + run.status}>{label(run.status)}</span>
          {active(run) && (
            <Button
              size="sm"
              variant="outline"
              disabled={locked || run.owned === false}
              onClick={() => {
                void cancel();
              }}
              title={
                run.owned === false ? 'This run belongs to another Smok instance.' : 'Stop this run'
              }
            >
              <Square size={11} />
              Stop run
            </Button>
          )}
        </div>
      </div>
      {run.started_at && <p className="muted small">{new Date(run.started_at).toLocaleString()}</p>}
      {run.error && <p className="text-danger">{run.error}</p>}
      {run.status === 'measured' && (
        <p className="wb-hint">
          Observations recorded. Review them before marking the task complete.
        </p>
      )}
      {run.status === 'verified' && (
        <p className="wb-hint">
          The check passed against the captured source. Verification covers only that check and its
          recorded inputs.
        </p>
      )}
      {run.status === 'denied' && (
        <p className="wb-hint">Permission was declined. The requested check was not completed.</p>
      )}
      {run.status === 'timed_out' && (
        <p className="wb-hint">The time limit was reached. Inspect the output before retrying.</p>
      )}
      {run.live_output && (
        <details open>
          <summary className="small">Live output</summary>
          <pre>{run.live_output}</pre>
        </details>
      )}
      {run.persistence_error && <p className="text-danger">{run.persistence_error}</p>}
      {run.freshness && (
        <p className="wb-hint">
          <strong>
            {run.freshness.current ? 'Evidence matches current inputs.' : 'Evidence is stale.'}
          </strong>{' '}
          {run.freshness.reason}
        </p>
      )}
      {result?.limitation && <p className="muted small">{result.limitation}</p>}
      {result?.text && <pre>{result.text}</pre>}
      {result?.status && (
        <p className="small">
          Result: <strong>{label(String(result.status))}</strong>
        </p>
      )}
      {variants.length > 0 && (
        <div className="wb-comparison">
          {variants.map((variant: Data, index: number) => (
            <div className="wb-card" key={index}>
              <strong>
                {variant.label || variant.title || variant.url || `Variant ${index + 1}`}
              </strong>
              <p className="muted small">
                {variant.status ||
                  (variant.exit_code !== undefined
                    ? `Exit ${variant.exit_code}`
                    : 'Recorded result')}
              </p>
              {typeof variant.screenshot === 'string' &&
                variant.screenshot.startsWith('data:image/png;base64,') && (
                  <CaptureInspector
                    capture={variant}
                    index={index}
                    locked={locked}
                    mutate={mutate}
                  />
                )}
              {variant.error && <p className="text-danger">{variant.error}</p>}
              <pre>
                {variant.output || variant.stdout || variant.visible_text || evidenceText(variant)}
              </pre>
            </div>
          ))}
        </div>
      )}
      {result?.test_source && (
        <div className="button-row">
          <Button
            size="sm"
            variant="outline"
            onClick={() => downloadText('smok-recorded-ui-test.py', result.test_source)}
          >
            Download recorded browser test
          </Button>
          <details>
            <summary className="small">Recorded test source</summary>
            <pre>{result.test_source}</pre>
          </details>
        </div>
      )}
      {result?.visible_text_diff && (
        <details>
          <summary>Page text differences</summary>
          <Diff diff={result.visible_text_diff} />
        </details>
      )}
      {result?.patch && (
        <details>
          <summary>Proposed patch</summary>
          <Diff diff={result.patch} />
        </details>
      )}
      {result && (
        <details>
          <summary className="small">Inspect full evidence</summary>
          <pre>{evidenceText(result)}</pre>
        </details>
      )}
      {!result && active(run) && <p className="muted small">Waiting for execution evidence…</p>}
    </article>
  );
}

function CaptureInspector({
  capture,
  index,
  locked,
  mutate,
}: {
  capture: Data;
  index: number;
  locked: boolean;
  mutate: Mutate;
}) {
  const elements: Data[] = capture.elements || [];
  const [selected, setSelected] = useState('');
  const [note, setNote] = useState('');
  const [path, setPath] = useState('');
  const [hint, setHint] = useState('');
  const element = elements.find((item) => item.selector === selected);
  const viewport = capture.viewport || { width: 1280, height: 720 };
  const name = capture.url || `page ${index + 1}`;
  const choose = (selector: string) => {
    setSelected(selector);
    setHint('');
  };
  return (
    <div className="wb-capture">
      <button
        type="button"
        className="wb-capture-image"
        aria-label={`Inspect captured page ${name}`}
        onClick={(event) => {
          const image = event.currentTarget.querySelector('img')!;
          const bounds = image.getBoundingClientRect();
          const x = ((event.clientX - bounds.left) / bounds.width) * viewport.width;
          const y = ((event.clientY - bounds.top) / bounds.height) * viewport.height;
          const matches = elements
            .filter(
              (item) =>
                item.rect &&
                x >= item.rect.x &&
                x <= item.rect.x + item.rect.width &&
                y >= item.rect.y &&
                y <= item.rect.y + item.rect.height,
            )
            .sort((a, b) => a.rect.width * a.rect.height - b.rect.width * b.rect.height);
          choose(matches[0]?.selector || '');
          if (!matches.length)
            setHint('No element was captured at that point. Choose one from the selector list.');
        }}
      >
        <img className="wb-screenshot" src={capture.screenshot} alt={`Captured page ${name}`} />
        {element?.rect && (
          <span
            aria-hidden="true"
            className="wb-capture-highlight"
            style={{
              left: `${(element.rect.x / viewport.width) * 100}%`,
              top: `${(element.rect.y / viewport.height) * 100}%`,
              width: `${(element.rect.width / viewport.width) * 100}%`,
              height: `${(element.rect.height / viewport.height) * 100}%`,
            }}
          />
        )}
      </button>
      {!!elements.length && (
        <label>
          Inspect element in {name}
          <select value={selected} onChange={(event) => choose(event.target.value)}>
            <option value="">Click the capture or choose an element</option>
            {elements.map((item) => (
              <option key={item.selector} value={item.selector}>
                {item.tag}: {item.text || item.selector}
              </option>
            ))}
          </select>
        </label>
      )}
      {!elements.length && (
        <p className="muted small">No element map is available for this capture.</p>
      )}
      {hint && (
        <p className="muted small" role="status">
          {hint}
        </p>
      )}
      {element && (
        <form
          className="wb-fieldset"
          onSubmit={async (event) => {
            event.preventDefault();
            const context = [
              `UI capture: ${name}`,
              `Selector: ${element.selector}`,
              `Element: ${element.tag} ${element.text || ''}`,
              ...(element.source_hint
                ? [`Page-provided source hint (unverified): ${element.source_hint.value}`]
                : []),
              `Note: ${note}`,
            ].join('\n');
            if (
              await mutate('add_annotation', {
                kind: 'note',
                text: context,
                ...(path.trim() ? { path: path.trim() } : {}),
              })
            ) {
              setNote('');
              setHint('Capture note saved in project work notes.');
            }
          }}
        >
          <code>{element.selector}</code>
          {element.source_hint && (
            <p className="wb-hint">
              Page-provided source hint, unverified: <code>{element.source_hint.value}</code>
            </p>
          )}
          <fieldset disabled={locked} className="wb-fieldset">
            <label>
              Capture note
              <textarea
                rows={2}
                required
                maxLength={2000}
                value={note}
                onChange={(event) => setNote(event.target.value)}
                placeholder="Describe what should change at this point."
              />
            </label>
            <label>
              Related source path (optional)
              <input value={path} onChange={(event) => setPath(event.target.value)} />
            </label>
            <Button size="sm" disabled={!note.trim()}>
              Attach capture note
            </Button>
          </fieldset>
        </form>
      )}
      {!!(capture.console_errors?.length || capture.page_errors?.length) && (
        <details>
          <summary>Captured browser errors</summary>
          <pre>
            {[...(capture.console_errors || []), ...(capture.page_errors || [])].join('\n')}
          </pre>
        </details>
      )}
    </div>
  );
}
