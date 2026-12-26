import { Square } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { api, type Data } from '@/lib/api';
import { errorText, Issue } from './SettingsField';
import { Button } from './ui/button';

export const activeRun = (run?: Data) =>
  !!run && ['starting', 'running', 'awaiting_approval'].includes(run.status);

/** Keeps the newest state of a run; a late answer never brings back an older one. */
function mergeRun(rows: Data[], value: Data) {
  const previous = rows.find((row) => row.id === value.id);
  if (
    previous &&
    (previous.cursor > value.cursor ||
      (previous.cursor === value.cursor && !activeRun(previous) && activeRun(value)))
  )
    return rows;
  return previous
    ? rows.map((row) => (row.id === value.id ? value : row))
    : [...rows, value].slice(-20);
}

/** A task inside the official Codex or Claude Code app, apart from Smok's chats. */
export function AgentRuns({
  initial,
  accounts,
  signingIn,
  onRunning,
}: {
  initial: Data[];
  accounts: Data[];
  signingIn: boolean;
  onRunning: (running: boolean) => void;
}) {
  const alive = useRef(true);
  const panel = useRef<HTMLElement>(null);
  const [runs, setRuns] = useState<Data[]>(initial);
  const [runId, setRunId] = useState(() => (initial.find(activeRun) || initial.at(-1))?.id || '');
  const [open, setOpen] = useState(() => initial.some(activeRun));
  const [provider, setProvider] = useState('codex');
  const [model, setModel] = useState('');
  const [models, setModels] = useState<Data[]>([]);
  const [prompt, setPrompt] = useState('');
  const [permission, setPermission] = useState('read-only');
  const [seconds, setSeconds] = useState(300);
  const [allowApi, setAllowApi] = useState(false);
  const [pending, setPending] = useState('');
  const [issue, setIssue] = useState('');
  const [notice, setNotice] = useState('');
  const run = runs.find((row) => row.id === runId);
  const approvals = run?.approvals?.length || 0;
  const activeIds = runs
    .filter(activeRun)
    .map((row) => row.id)
    .sort()
    .join(',');
  const running = !!activeIds;
  const saveRun = (value: Data) => setRuns((rows) => mergeRun(rows, value));
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  useEffect(() => onRunning(running), [running, onRunning]);
  useEffect(() => {
    if (runId && approvals) panel.current?.scrollIntoView({ block: 'nearest' });
  }, [runId, approvals]);
  useEffect(() => {
    if (!activeIds) return;
    let valid = true;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      const results = await Promise.allSettled(
        activeIds.split(',').map((id) => api(`/connections/runs/${id}`)),
      );
      if (!valid) return;
      for (const result of results) {
        if (result.status === 'fulfilled') saveRun(result.value);
        else setIssue('Could not refresh the active agent run. Retrying…');
      }
      timer = setTimeout(poll, 1200);
    };
    timer = setTimeout(poll, 300);
    return () => {
      valid = false;
      clearTimeout(timer);
    };
  }, [activeIds]);
  const perform = async (name: string, task: () => Promise<void>) => {
    setPending(name);
    setIssue('');
    setNotice('');
    try {
      await task();
    } catch (error) {
      if (alive.current) setIssue(errorText(error));
    } finally {
      if (alive.current) setPending('');
    }
  };
  const decide = (approval: string, decision: string) =>
    perform('Sending your answer', async () => {
      saveRun(
        await api(`/connections/runs/${run!.id}/approvals`, 'POST', {
          approval_id: approval,
          decision,
        }),
      );
    });
  const account = accounts.find((row) => row.id === provider);
  return (
    <details
      className="settings-advanced"
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>Run a task inside Codex or Claude Code</summary>
      <div className="settings-advanced-body">
        <p>
          The official app does the work with its own tools, apart from Smok’s chats. It uses your
          account’s limits. Smok’s budgets don’t apply, and the cost isn’t known here.
        </p>
        <Issue>{issue}</Issue>
        <p role="status">{pending ? pending + '…' : notice}</p>
        <fieldset disabled={!!pending || running} className="settings-fieldset">
          <div className="settings-grid">
            <label>
              Coding agent
              <select
                aria-label="Coding agent"
                value={provider}
                onChange={(event) => {
                  setProvider(event.target.value);
                  setModel('');
                  setModels([]);
                  setPermission('read-only');
                  setAllowApi(false);
                }}
              >
                <option value="codex">Codex</option>
                <option value="claude-code">Claude Code</option>
              </select>
            </label>
            <label>
              Agent model
              <input
                value={model}
                onChange={(event) => setModel(event.target.value)}
                list="agent-models"
                placeholder={
                  provider === 'codex' ? 'Choose one from the list' : 'The one the app uses'
                }
                maxLength={200}
              />
            </label>
            <datalist id="agent-models">
              {models.map((row) => (
                <option key={row.id} value={row.id}>
                  {row.label}
                </option>
              ))}
            </datalist>
          </div>
          <div className="settings-buttons">
            <Button
              type="button"
              variant="outline"
              onClick={() =>
                perform('Listing its models', async () => {
                  const result = await api(`/connections/native/${provider}/models`, 'POST');
                  setModels(result.models);
                  setNotice(result.note || 'Its models are in the list.');
                })
              }
            >
              List its models
            </Button>
          </div>
          <label>
            Agent task
            <textarea
              aria-label="Agent task"
              value={prompt}
              onChange={(event) => setPrompt(event.target.value)}
              rows={4}
              maxLength={16000}
              placeholder="What should it do?"
            />
          </label>
          <div className="settings-grid">
            <label>
              Agent file access
              <select
                aria-label="Agent file access"
                value={permission}
                onChange={(event) => setPermission(event.target.value)}
              >
                <option value="read-only">Read only</option>
                <option value="workspace-write">Can edit this project</option>
              </select>
            </label>
            <label>
              Time limit, in seconds
              <input
                type="number"
                min={10}
                max={900}
                value={seconds}
                onChange={(event) => setSeconds(Number(event.target.value))}
              />
            </label>
          </div>
          <label className="setting-tick">
            <input
              type="checkbox"
              checked={allowApi}
              onChange={(event) => setAllowApi(event.target.checked)}
            />
            Allow API billing, if the app is signed in with an API account
          </label>
          <div className="settings-buttons">
            <Button
              type="button"
              disabled={
                !prompt.trim() ||
                (provider === 'codex' && !model.trim()) ||
                signingIn ||
                running ||
                !Number.isInteger(seconds) ||
                seconds < 10 ||
                seconds > 900
              }
              onClick={() =>
                perform('Starting the agent', async () => {
                  const result = await api('/connections/runs', 'POST', {
                    provider,
                    prompt,
                    model: model || null,
                    permission,
                    seconds,
                    allow_api_billing: allowApi,
                  });
                  saveRun(result);
                  setRunId(result.id);
                })
              }
            >
              Start agent run
            </Button>
          </div>
          {account && !account.authenticated && (
            <p>
              {account.installed
                ? `${account.title} isn’t signed in yet. You can do that above.`
                : `${account.title} isn’t installed yet.`}
            </p>
          )}
        </fieldset>
        {runs.length > 0 && (
          <label>
            Recent agent runs
            <select
              aria-label="Recent agent runs"
              value={runId}
              onChange={(event) => setRunId(event.target.value)}
            >
              {runs.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.provider} · {item.status.replaceAll('_', ' ')} · {item.created_at}
                </option>
              ))}
            </select>
          </label>
        )}
        {running && !activeRun(run) && (
          <div className="settings-buttons">
            <Button variant="outline" onClick={() => setRunId(runs.find(activeRun)!.id)}>
              Show active agent run
            </Button>
          </div>
        )}
        {run && (
          <section ref={panel} className="settings-card" aria-label="Connected agent run">
            <div className="setting-line">
              <strong className="setting-text">
                {run.provider} · {run.status.replaceAll('_', ' ')}
              </strong>
              {activeRun(run) && (
                <Button
                  variant="outline"
                  disabled={!!pending}
                  onClick={() =>
                    perform('Stopping the agent', async () => {
                      saveRun(await api(`/connections/runs/${run.id}/cancel`, 'POST'));
                    })
                  }
                >
                  <Square size={13} aria-hidden="true" />
                  Stop agent run
                </Button>
              )}
            </div>
            {run.error && <Issue>{run.error}</Issue>}
            {(run.approvals || []).map((approval: Data) => (
              <section className="settings-card" key={approval.id}>
                <strong>The agent asks</strong>
                <p>{approval.reason || approval.method}</p>
                {approval.command && <pre>{approval.command}</pre>}
                {approval.cwd && <p>In {approval.cwd}</p>}
                <pre>{JSON.stringify(approval.details, null, 2)}</pre>
                <div className="settings-buttons">
                  <Button disabled={!!pending} onClick={() => decide(approval.id, 'accept')}>
                    Approve agent action
                  </Button>
                  <Button
                    disabled={!!pending}
                    variant="outline"
                    onClick={() => decide(approval.id, 'decline')}
                  >
                    Deny agent action
                  </Button>
                </div>
              </section>
            ))}
            <pre aria-label="Agent output">{run.output || 'Waiting for the agent…'}</pre>
            {run.truncated && <p>Some output was left out because it reached the display limit.</p>}
            <p>
              It keeps working when you leave this page. Recent runs are listed until Smok closes.
            </p>
          </section>
        )}
      </div>
    </details>
  );
}
