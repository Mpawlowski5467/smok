import { useCallback, useEffect, useRef, useState } from 'react';
import { api, type AcceptanceNotes, type VerificationReport } from '../lib/api';
import { Diff } from './Transcript';
import { RequiredChecks } from './RequiredChecks';
import { Dialog } from './ui/dialog';
import { Button } from './ui/button';

type Notes = Pick<AcceptanceNotes, 'items' | 'remaining'>;

export function Verification({
  id,
  editable,
  checkpoints,
  onClose,
  undo,
  restore,
}: {
  id: string;
  editable: boolean;
  checkpoints: { id: number; undone?: boolean; abandoned?: boolean }[];
  onClose: () => void;
  undo: () => Promise<void>;
  restore: (checkpoint: number) => Promise<void>;
}) {
  const [report, setReport] = useState<VerificationReport>();
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [confirmUndo, setConfirmUndo] = useState(false);
  const [confirmRestore, setConfirmRestore] = useState(false);
  const available = checkpoints.filter((checkpoint) => !checkpoint.undone && !checkpoint.abandoned);
  const [restoreTo, setRestoreTo] = useState(available.at(-1)?.id || 0);
  const [itemText, setItemText] = useState('');
  const [notes, setNotes] = useState<Notes>({ items: [], remaining: '' });
  const [notesLoaded, setNotesLoaded] = useState(false);
  const [notesStatus, setNotesStatus] = useState('Loading saved notes…');
  const [notesError, setNotesError] = useState('');
  const noteState = useRef({ notes, revision: 0, version: 0, saved: 0, loaded: false });
  const noteSave = useRef<Promise<boolean> | null>(null);
  const noteLoad = useRef(0);
  const mounted = useRef(true);
  const flushNotes = useCallback((): Promise<boolean> => {
    if (noteSave.current) return noteSave.current;
    const save = async () => {
      try {
        while (noteState.current.loaded && noteState.current.saved !== noteState.current.version) {
          const { notes: draft, revision, version } = noteState.current;
          if (mounted.current) {
            setNotesStatus('Saving notes…');
            setNotesError('');
          }
          const saved = await api<AcceptanceNotes>(`/sessions/${id}/acceptance`, 'PUT', {
            ...draft,
            revision,
          });
          noteState.current.revision = saved.revision;
          noteState.current.saved = version;
        }
        if (mounted.current && noteState.current.loaded)
          setNotesStatus('Notes saved in this project.');
        return true;
      } catch (error) {
        if (mounted.current) {
          setNotesStatus('Notes have unsaved changes.');
          setNotesError(String(error).replace(/^Error: /, ''));
        }
        return false;
      }
    };
    const pending = save();
    noteSave.current = pending;
    void pending.finally(() => {
      if (noteSave.current === pending) noteSave.current = null;
    });
    return pending;
  }, [id]);
  const updateNotes = (change: (previous: Notes) => Notes) => {
    const next = change(noteState.current.notes);
    noteState.current.notes = next;
    noteState.current.version += 1;
    setNotes(next);
    setNotesStatus('Notes have unsaved changes.');
  };
  const loadNotes = useCallback(async () => {
    const sequence = ++noteLoad.current;
    setNotesLoaded(false);
    if (noteSave.current) await noteSave.current;
    setNotesError('');
    setNotesStatus('Loading saved notes…');
    try {
      const value = await api<AcceptanceNotes>(`/sessions/${id}/acceptance`);
      if (!mounted.current || sequence !== noteLoad.current) return;
      const draft = { items: value.items, remaining: value.remaining };
      noteState.current = {
        notes: draft,
        revision: value.revision,
        version: 0,
        saved: 0,
        loaded: true,
      };
      setNotes(draft);
      setNotesLoaded(true);
      setNotesStatus('Notes saved in this project.');
      // A prior browser copy is imported only into a never-saved backend record.
      // A revision check protects against another tab saving during this request.
      let legacy: string | null = null;
      try {
        legacy = localStorage.getItem('smok:acceptance:' + id);
      } catch {
        /* Browser storage may be disabled. */
      }
      if (!value.stored && legacy) {
        const old = JSON.parse(legacy) as Notes;
        if (
          !Array.isArray(old.items) ||
          old.items.length > 100 ||
          typeof old.remaining !== 'string' ||
          old.remaining.length > 20000 ||
          old.items.some(
            (item) =>
              typeof item?.text !== 'string' ||
              !item.text.trim() ||
              item.text.length > 1000 ||
              typeof item.done !== 'boolean',
          )
        ) {
          throw new Error(
            'Old browser notes could not be imported. Their browser copy was retained.',
          );
        }
        const imported = { items: old.items, remaining: old.remaining };
        noteState.current.notes = imported;
        noteState.current.version = 1;
        setNotes(imported);
        if (await flushNotes()) {
          try {
            localStorage.removeItem('smok:acceptance:' + id);
          } catch {
            /* Durable copy is saved. */
          }
        }
      }
    } catch (error) {
      if (mounted.current && sequence === noteLoad.current)
        setNotesError(String(error).replace(/^Error: /, ''));
    }
  }, [id, flushNotes]);
  useEffect(() => {
    mounted.current = true;
    void loadNotes();
    return () => {
      mounted.current = false;
      noteLoad.current += 1;
      void flushNotes();
    };
  }, [loadNotes, flushNotes]);
  useEffect(() => {
    if (!notesLoaded || noteState.current.saved === noteState.current.version) return;
    const timer = setTimeout(() => {
      void flushNotes();
    }, 300);
    return () => clearTimeout(timer);
  }, [notes, notesLoaded, flushNotes]);
  const close = async () => {
    if (await flushNotes()) onClose();
  };
  const request = useRef(0);
  const refresh = useCallback(async () => {
    const sequence = ++request.current;
    setLoading(true);
    setError('');
    try {
      const value = await api<VerificationReport>(`/sessions/${id}/verification`);
      if (request.current === sequence) setReport(value);
    } catch (error) {
      if (request.current === sequence) setError(String(error).replace(/^Error: /, ''));
    } finally {
      if (request.current === sequence) setLoading(false);
    }
  }, [id]);
  useEffect(() => {
    refresh();
    return () => {
      request.current += 1;
    };
  }, [refresh]);
  return (
    <Dialog
      open
      onOpenChange={() => {
        void close();
      }}
      title="Changes and verification"
      description="Review changed files, recorded commands, and the latest turn outcome."
      wide
    >
      <div className="settings-body verification-panel" aria-busy={loading}>
        {error && (
          <p role="alert" className="text-danger">
            {error}
          </p>
        )}
        {report && (
          <>
            <div className="verification-summary">
              <div>
                <span className="muted small">TURN OUTCOME</span>
                <strong>
                  {report.busy
                    ? 'In progress'
                    : report.completion?.replaceAll('_', ' ') || 'No completed turn recorded'}
                </strong>
              </div>
              <div>
                <span className="muted small">CHECKPOINT</span>
                <strong>{report.checkpoint ?? 'None'}</strong>
              </div>
            </div>
            {!!report.required_checks?.length && <RequiredChecks checks={report.required_checks} />}
            <p className="event-banner" role="status">
              {report.current_file_checks
                ? `${report.current_file_checks} successful command(s) still match the observed files. Review their assertions and coverage.`
                : 'No recorded commands are attributed to the current file contents.'}
            </p>
            <p className="muted small">{report.detail}</p>
            <h3>Changed files ({report.changed_files.length})</h3>
            {report.changed_files.length ? (
              <ul>
                {report.changed_files.map((path) => (
                  <li key={path}>
                    <code>{path}</code>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted">No changed files recorded.</p>
            )}
            {report.diff && (
              <details open>
                <summary>Changes</summary>
                <Diff diff={report.diff} />
              </details>
            )}
            <h3>Recorded commands ({report.checks.length})</h3>
            <p className="muted small">
              An exit status records a command result. It does not establish test coverage or prove
              that later edits were checked.
            </p>
            {report.checks.length ? (
              report.checks.map((check, index) => (
                <details className="verification-check" key={index}>
                  <summary>
                    <span className={check.ok ? '' : 'text-danger'}>
                      {check.ok ? 'Succeeded' : 'Failed'}
                    </span>{' '}
                    <code>{check.command}</code>
                  </summary>
                  {check.workspace && (
                    <p className="muted small">
                      {check.source || 'Command'} · <code>{check.workspace}</code>
                    </p>
                  )}
                  {check.attribution && <p className="muted small">{check.attribution}</p>}
                  <pre>{check.output || 'No output recorded.'}</pre>
                </details>
              ))
            ) : (
              <p className="muted">No command checks were recorded for this turn.</p>
            )}
            {!!report.workers?.length && (
              <section>
                <h3>Worker workspaces</h3>
                <p className="muted small">
                  Isolated changes are not applied to this workspace until explicitly accepted.
                  Worker checks refer to the paths shown here.
                </p>
                {report.workers.map((worker) => (
                  <details key={worker.id}>
                    <summary>
                      <code>{worker.workspace}</code> · {worker.changed_files?.length || 0} files
                    </summary>
                    <p className="muted small">
                      {worker.complete
                        ? 'Files captured in the isolated patch, including command changes.'
                        : 'File-tool observations only; command changes may be missing.'}
                      {worker.diff_truncated ? ' Diff preview is truncated.' : ''}
                    </p>
                    <ul>
                      {worker.changed_files?.map((path) => (
                        <li key={path}>
                          <code>{path}</code>
                        </li>
                      ))}
                    </ul>
                    {worker.diff && <Diff diff={worker.diff} />}
                  </details>
                ))}
              </section>
            )}
          </>
        )}
        <section className="acceptance-notes">
          <h3>Your acceptance checklist</h3>
          <p className="muted small">
            These are your assessments, separate from recorded command evidence. Notes are saved in
            this project for this session, across app restarts and browser connections.
          </p>
          <p role="status" className="muted small">
            {notesStatus}
          </p>
          {notesError && (
            <div role="alert" className="text-danger">
              <p>{notesError}</p>
              <Button
                variant="outline"
                onClick={() => {
                  void flushNotes();
                }}
                disabled={!notesLoaded}
              >
                Retry saving notes
              </Button>
              <Button
                variant="ghost"
                onClick={() => {
                  void loadNotes();
                }}
              >
                Discard unsaved notes and reload
              </Button>
            </div>
          )}
          <fieldset disabled={!notesLoaded}>
            {notes.items.map((item, index) => (
              <div className="row-between" key={index}>
                <label className="check">
                  <input
                    type="checkbox"
                    checked={item.done}
                    onChange={(event) =>
                      updateNotes((previous) => ({
                        ...previous,
                        items: previous.items.map((value, i) =>
                          i === index ? { ...value, done: event.target.checked } : value,
                        ),
                      }))
                    }
                  />
                  {item.text}
                </label>
                <Button
                  variant="ghost"
                  aria-label={'Remove acceptance item ' + item.text}
                  onClick={() =>
                    updateNotes((previous) => ({
                      ...previous,
                      items: previous.items.filter((_, i) => i !== index),
                    }))
                  }
                >
                  Remove
                </Button>
              </div>
            ))}
            <form
              className="pin-form"
              onSubmit={(event) => {
                event.preventDefault();
                if (!itemText.trim() || notes.items.length >= 100) return;
                updateNotes((previous) => ({
                  ...previous,
                  items: [...previous.items, { text: itemText.trim(), done: false }],
                }));
                setItemText('');
              }}
            >
              <input
                aria-label="Acceptance criterion"
                placeholder="What needs to be true?"
                maxLength={1000}
                value={itemText}
                onChange={(event) => setItemText(event.target.value)}
              />
              <Button variant="outline" disabled={!itemText.trim() || notes.items.length >= 100}>
                Add item
              </Button>
            </form>
            <label>
              Remaining work
              <textarea
                aria-label="Remaining work"
                value={notes.remaining}
                maxLength={20000}
                onChange={(event) =>
                  updateNotes((previous) => ({ ...previous, remaining: event.target.value }))
                }
              />
            </label>
          </fieldset>
        </section>
        {available.length > 0 && (
          <section>
            <h3>Restore a checkpoint</h3>
            <label>
              Saved file state
              <select
                aria-label="Checkpoint to restore"
                value={restoreTo}
                onChange={(event) => {
                  setRestoreTo(+event.target.value);
                  setConfirmRestore(false);
                }}
              >
                {available.map((checkpoint) => (
                  <option key={checkpoint.id} value={checkpoint.id}>
                    Checkpoint {checkpoint.id}
                  </option>
                ))}
              </select>
            </label>
            <p className="muted small">
              Restoration changes workspace files and creates a new undoable checkpoint. Later
              outside edits may prevent restoration.
            </p>
            {confirmRestore ? (
              <div className="button-row">
                <Button variant="ghost" onClick={() => setConfirmRestore(false)}>
                  Cancel restore
                </Button>
                <Button
                  disabled={!editable || report?.busy}
                  onClick={async () => {
                    if (!(await flushNotes())) return;
                    await restore(restoreTo);
                    onClose();
                  }}
                >
                  Confirm restore checkpoint {restoreTo}
                </Button>
              </div>
            ) : (
              <Button
                variant="outline"
                disabled={!editable || report?.busy}
                onClick={() => setConfirmRestore(true)}
              >
                Restore selected checkpoint…
              </Button>
            )}
          </section>
        )}
        {loading && <p role="status">Loading verification evidence…</p>}
      </div>
      <div className="dialog-footer">
        <Button variant="outline" disabled={loading} onClick={refresh}>
          Refresh evidence
        </Button>
        {confirmUndo ? (
          <>
            <span className="small">Undo the latest checkpoint’s file changes?</span>
            <Button variant="ghost" onClick={() => setConfirmUndo(false)}>
              Cancel
            </Button>
            <Button
              disabled={!editable || loading || report?.busy}
              onClick={async () => {
                if (!(await flushNotes())) return;
                await undo();
                onClose();
              }}
            >
              Undo latest changes
            </Button>
          </>
        ) : (
          <Button
            variant="ghost"
            disabled={!editable || loading || report?.busy || !report?.checkpoint}
            onClick={() => setConfirmUndo(true)}
          >
            Undo latest changes…
          </Button>
        )}
      </div>
    </Dialog>
  );
}
