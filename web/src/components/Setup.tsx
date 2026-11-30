import { useEffect, useState } from 'react';
import { CheckCircle2, CircleAlert, CircleMinus, LoaderCircle } from 'lucide-react';
import { api, type Data } from '../lib/api';
import { Button } from './ui/button';
import { Dialog } from './ui/dialog';

export function SetupDialog({
  model,
  onClose,
  onSettings,
  onChecked,
}: {
  model: string;
  onClose: () => void;
  onSettings: () => void;
  onChecked?: () => void;
}) {
  const [report, setReport] = useState<Data>(),
    [python, setPython] = useState<Data>(),
    [pythonError, setPythonError] = useState(''),
    [busy, setBusy] = useState(true),
    [error, setError] = useState('');
  const accountModel = model.startsWith('native:');
  useEffect(() => {
    let alive = true;
    api('/project/python')
      .then((value) => {
        if (alive) setPython(value);
      })
      .catch((e) => {
        if (alive) setPythonError(String(e).replace(/^Error: /, ''));
      });
    api('/diagnostics', 'POST', { model })
      .then((value) => {
        if (alive) setReport(value);
      })
      .catch((e) => {
        if (alive) setError(String(e).replace(/^Error: /, ''));
      })
      .finally(() => {
        if (alive) setBusy(false);
      });
    return () => {
      alive = false;
    };
  }, [model]);
  const check = async (probe: boolean, generate = false, runtime = false) => {
    setBusy(true);
    setError('');
    try {
      setReport(await api('/diagnostics', 'POST', { model, probe, generate, runtime }));
      if (generate) onChecked?.();
    } catch (e) {
      setError(String(e).replace(/^Error: /, ''));
    } finally {
      setBusy(false);
    }
  };
  const selectPython = async (enabled: boolean) => {
    setBusy(true);
    setPythonError('');
    try {
      setPython(await api('/project/python', 'POST', { enabled }));
      setReport(await api('/diagnostics', 'POST', { model, runtime: true }));
    } catch (e) {
      setPythonError(String(e).replace(/^Error: /, ''));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      onOpenChange={onClose}
      title="Check your setup"
      description="Check this workspace and selected model before your next task."
    >
      <div className="setup-content" role="region" aria-label="Setup details" tabIndex={0}>
        <ol className="setup-steps">
          <li>Choose a local, connected account, or API model in the model picker.</li>
          <li>Check the setup and model connection below.</li>
          <li>Start in Plan to explore, then use Build and review each proposed change.</li>
        </ol>
        <p className="setup-model">
          <strong>Selected model</strong>
          <code>{model}</code>
        </p>
        {error && (
          <p role="alert" className="setup-error">
            {error}
          </p>
        )}
        <p className="muted small">
          {accountModel
            ? 'Connection checks inspect your official coding CLI, account sign-in, and available model choices. A listed model still needs a generation check.'
            : 'Connection checks request a model list using your configured credentials. Use the generation and tool check below to test those capabilities.'}
        </p>
        <p className="muted small">
          {accountModel
            ? 'The generation and tool check uses your subscription allowance in a temporary workspace: up to three Smok model calls and a 45-second deadline. Its 16,000-token budget and output allowance are estimates; the official CLI may make its own retries.'
            : 'The generation and tool check sends a small task to your selected model in a temporary workspace. It may incur API charges: up to three requests, a 16,000-token budget, and a 45-second deadline.'}
        </p>
        <div className="setup-actions">
          <Button variant="outline" disabled={busy} onClick={() => check(false)}>
            Refresh local checks
          </Button>
          <Button disabled={busy} onClick={() => check(true)}>
            Check model connection
          </Button>
          <Button variant="outline" disabled={busy} onClick={() => check(false, true)}>
            Run generation + tool check
          </Button>
          <Button variant="ghost" onClick={onSettings}>
            Open model settings
          </Button>
          <Button variant="outline" disabled={busy} onClick={() => check(false, false, true)}>
            Check command startup
          </Button>
        </div>
        <section aria-label="Project Python" className="setup-model">
          <strong>Project Python</strong>
          {pythonError && <p role="alert">{pythonError}</p>}
          {python && (
            <>
              <p>{python.detail}</p>
              <p className="muted small">
                An isolated environment keeps other projects’ Python packages and startup paths out
                of this project’s host commands. Smok creates or reuses .venv without downloading
                packages. Install any project dependencies there. Docker commands keep their own
                environment.
              </p>
              <div className="setup-actions">
                <Button
                  variant="outline"
                  disabled={busy || python.selected || (!python.available && !python.can_create)}
                  onClick={() => selectPython(true)}
                >
                  Use isolated project Python
                </Button>
                {python.selected && (
                  <Button variant="ghost" disabled={busy} onClick={() => selectPython(false)}>
                    Use system Python
                  </Button>
                )}
              </div>
              {python.selected && (
                <p className="muted small">
                  Switching back keeps your .venv and installed packages.
                </p>
              )}
            </>
          )}
        </section>
        <div aria-live="polite" aria-busy={busy}>
          {busy && (
            <p className="setup-progress">
              <LoaderCircle size={16} />
              Checking setup…
            </p>
          )}
          {report && (
            <ul className="setup-checks" aria-label="Setup results">
              {report.checks.map((c: Data) => {
                const Icon =
                  c.status === 'ok'
                    ? CheckCircle2
                    : c.status === 'skipped'
                      ? CircleMinus
                      : CircleAlert;
                return (
                  <li key={c.id} className={'setup-check setup-' + c.status}>
                    <Icon size={17} aria-hidden="true" />
                    <div>
                      <strong>{c.label}</strong>
                      <span className="setup-status">{c.status}</span>
                      <p>{c.detail}</p>
                      {c.remedy && <p className="setup-remedy">{c.remedy}</p>}
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </div>
    </Dialog>
  );
}
