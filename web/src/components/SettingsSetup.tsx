import { RefreshCw } from 'lucide-react';
import { useEffect, useState, type ReactNode } from 'react';
import { api, type Data } from '@/lib/api';
import type { ModelChoice } from './ModelPicker';
import { modelState } from '@/lib/model-settings';
import { errorText, Issue, SettingRow } from './SettingsField';
import { Button } from './ui/button';

type State = 'ok' | 'none' | 'warn' | 'bad' | 'busy';
const states: Record<string, State> = { ok: 'ok', warning: 'warn', error: 'bad', skipped: 'none' };
const relative = new Intl.RelativeTimeFormat('en', { numeric: 'auto' });
export function timeAgo(value: string, now = Date.now()) {
  const minutes = Math.round((now - Date.parse(value)) / 60_000);
  if (!Number.isFinite(minutes)) return '';
  if (minutes < 1) return 'just now';
  if (minutes < 60) return relative.format(-minutes, 'minute');
  if (minutes < 60 * 24) return relative.format(-Math.round(minutes / 60), 'hour');
  return relative.format(-Math.round(minutes / 60 / 24), 'day');
}

export function SettingsSetup({
  model,
  choice,
  onChecked,
  onModels,
}: {
  model: string;
  /** What the model list knows about it. */
  choice?: ModelChoice;
  onChecked: () => void;
  onModels: () => void;
}) {
  // The newest result of each check, whichever button asked for it.
  const [checks, setChecks] = useState<Record<string, Data>>({});
  const [python, setPython] = useState<Data>();
  const [pythonIssue, setPythonIssue] = useState('');
  const [busy, setBusy] = useState('local');
  const [issue, setIssue] = useState('');
  const keep = (report: Data) =>
    setChecks((old) => ({
      ...old,
      ...Object.fromEntries((report.checks || []).map((check: Data) => [check.id, check])),
    }));
  useEffect(() => {
    let alive = true;
    setChecks({});
    setBusy('local');
    api('/project/python')
      .then((value) => alive && setPython(value))
      .catch((error) => alive && setPythonIssue(errorText(error)));
    api('/diagnostics', 'POST', { model })
      .then((report) => alive && keep(report))
      .catch((error) => alive && setIssue(errorText(error)))
      .finally(() => alive && setBusy(''));
    return () => {
      alive = false;
    };
  }, [model]);
  const check = async (name: string, options: Data = {}) => {
    setBusy(name);
    setIssue('');
    try {
      keep(
        await api('/diagnostics', 'POST', {
          model,
          probe: false,
          generate: false,
          runtime: false,
          ...options,
        }),
      );
      if (options.generate) onChecked();
    } catch (error) {
      setIssue(errorText(error));
    } finally {
      setBusy('');
    }
  };
  const selectPython = async (enabled: boolean) => {
    setBusy('project-python');
    setPythonIssue('');
    try {
      setPython(await api('/project/python', 'POST', { enabled }));
      keep(await api('/diagnostics', 'POST', { model, runtime: true }));
    } catch (error) {
      setPythonIssue(errorText(error));
    } finally {
      setBusy('');
    }
  };
  const label = choice?.label || model.replace(/^native:[^:]+:/, '').replace(/^[^/]+\//, '');
  const account = model.startsWith('native:');
  const tested = [checks.generation, checks.tool_use].filter(Boolean);
  const failed = tested.find((item) => item.status !== 'ok');
  const known = choice && modelState(choice);
  const cost = account
    ? 'It uses a little of your subscription: 3 requests at most'
    : choice?.local
      ? 'It takes up to 45 seconds'
      : 'It may cost a little: 3 requests at most';
  const modelRow: { state: State; note: ReactNode; again: boolean } =
    busy === 'model'
      ? { state: 'busy', note: `Giving ${label} a small task in an empty folder…`, again: true }
      : failed
        ? { state: 'bad', note: `${label}. ${failed.detail} ${failed.remedy || ''}`, again: true }
        : tested.length
          ? { state: 'ok', note: `${label}, tested just now`, again: true }
          : known?.tone === 'good'
            ? {
                state: 'ok',
                note: `${label}, ${
                  choice?.runtime?.tools_tested_at
                    ? 'last worked ' + timeAgo(choice.runtime.tools_tested_at)
                    : 'already used in this project'
                }`,
                again: true,
              }
            : known?.tone === 'warn'
              ? {
                  state: 'warn',
                  note: `${label}: ${known.label.toLowerCase()}. ${cost}`,
                  again: true,
                }
              : { state: 'none', note: `${label} isn’t tested yet. ${cost}`, again: false };
  const { git, rg, connection, command_runtime: startup } = checks;
  const found = [git, rg].filter(Boolean);
  const lacking = found.filter((item) => item.status !== 'ok');
  // The rest is one line while all is well, and a line each when something isn't.
  const others = Object.values(checks).filter(
    (item) =>
      !['git', 'rg', 'connection', 'command_runtime', 'generation', 'tool_use'].includes(item.id) &&
      !(item.id === 'python_environment' && item.status === 'ok'),
  );
  const problems = others.filter((item) => !['ok', 'skipped'].includes(item.status));
  const detail = (item: Data) => `${item.detail} ${item.status === 'ok' ? '' : item.remedy || ''}`;
  const idle = !busy;
  return (
    <>
      <Issue>{issue}</Issue>
      <ul className="settings-list" aria-label="Setup results" aria-busy={!idle}>
        <SettingRow
          state={modelRow.state}
          title="Model answers and can use tools"
          note={modelRow.note}
        >
          <Button
            variant="outline"
            disabled={!idle}
            aria-label={(modelRow.again ? 'Test again: ' : 'Test it: ') + label}
            onClick={() => void check('model', { generate: true })}
          >
            {modelRow.again ? 'Test again' : 'Test it'}
          </Button>
        </SettingRow>
        <SettingRow
          state={
            busy === 'connection'
              ? 'busy'
              : connection
                ? states[connection.status] || 'none'
                : 'none'
          }
          title="Connection to the model"
          note={
            busy === 'connection'
              ? 'Asking for its list of models…'
              : !connection || connection.status === 'skipped'
                ? 'Not checked now. The check only asks for a list of models'
                : detail(connection)
          }
        >
          <Button
            variant="outline"
            disabled={!idle}
            aria-label="Check the connection"
            onClick={() => void check('connection', { probe: true })}
          >
            Check
          </Button>
        </SettingRow>
        {found.length > 0 && (
          <SettingRow
            state={lacking.length ? 'bad' : 'ok'}
            title="Git and ripgrep"
            note={lacking.length ? lacking.map(detail).join(' ') : 'Both found'}
          />
        )}
        <SettingRow
          state={
            pythonIssue
              ? 'bad'
              : busy === 'project-python' || !python
                ? 'busy'
                : python.selected
                  ? python.available
                    ? 'ok'
                    : 'bad'
                  : 'warn'
          }
          title="Project Python"
          note={
            !python
              ? pythonIssue
                ? 'Smok couldn’t look at it'
                : 'Looking…'
              : python.selected
                ? python.available
                  ? 'This project has its own, in .venv. Switching back keeps it and its packages'
                  : python.detail
                : python.available || python.can_create
                  ? 'Using the system Python. A separate one keeps packages apart'
                  : python.detail
          }
          below={<Issue>{pythonIssue}</Issue>}
        >
          {python?.selected ? (
            <Button variant="outline" disabled={!idle} onClick={() => void selectPython(false)}>
              Use the system Python
            </Button>
          ) : (
            python &&
            (python.available || python.can_create) && (
              <Button
                variant="outline"
                disabled={!idle}
                aria-label={
                  python.available ? 'Use the project’s Python' : 'Create one: project Python'
                }
                onClick={() => void selectPython(true)}
              >
                {python.available ? 'Use the project’s' : 'Create one'}
              </Button>
            )
          )}
        </SettingRow>
        <SettingRow
          state={busy === 'startup' ? 'busy' : startup ? states[startup.status] || 'none' : 'none'}
          title="Commands start properly"
          note={
            busy === 'startup'
              ? 'Starting a Python command…'
              : startup
                ? detail(startup)
                : 'Not checked now. The check starts one empty Python command'
          }
        >
          <Button
            variant="outline"
            disabled={!idle}
            aria-label="Check how commands start"
            onClick={() => void check('startup', { runtime: true })}
          >
            Check
          </Button>
        </SettingRow>
        {problems.map((item) => (
          <SettingRow
            key={item.id}
            state={states[item.status] || 'warn'}
            title={item.label}
            note={detail(item)}
          />
        ))}
        {others.length > problems.length && (
          <SettingRow
            state="ok"
            title={problems.length ? 'The rest' : 'Everything else'}
            note={
              others
                .filter((item) => !problems.includes(item))
                .map((item) => item.label)
                .join(', ') + ': fine'
            }
          />
        )}
      </ul>
      <div className="settings-buttons">
        <Button variant="outline" disabled={!idle} onClick={() => void check('local')}>
          <RefreshCw size={15} aria-hidden="true" />
          Look again
        </Button>
        <Button variant="outline" onClick={onModels}>
          Choose another model
        </Button>
        <span role="status" className="settings-progress">
          {idle ? '' : 'Checking…'}
        </span>
      </div>
    </>
  );
}
