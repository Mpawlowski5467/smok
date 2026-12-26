import { useCallback, useEffect, useRef, useState } from 'react';
import { api, type AcceptanceNotes as SavedNotes } from '@/lib/api';
import { Button } from './ui/button';

type Notes = Pick<SavedNotes, 'items' | 'remaining'>;

// The panel can be closed, or another chat opened, while a save is running or after one
// failed. The text is kept here until it is saved or discarded, and shown again.
const unsaved = new Map<string, { notes: Notes; revision: number }>();
const saving = new Map<string, Promise<boolean>>();

export function AcceptanceNotes({ id }: { id: string }) {
  const [itemText, setItemText] = useState('');
  const [notes, setNotes] = useState<Notes>({ items: [], remaining: '' });
  const [notesLoaded, setNotesLoaded] = useState(false);
  const [notesStatus, setNotesStatus] = useState('Loading saved notes…');
  const [notesError, setNotesError] = useState('');
  const noteState = useRef({ notes, revision: 0, version: 0, saved: 0, loaded: false });
  const noteLoad = useRef(0);
  const mounted = useRef(true);
  const flushNotes = useCallback((): Promise<boolean> => {
    const running = saving.get(id);
    if (running) return running;
    const save = async () => {
      try {
        while (noteState.current.loaded && noteState.current.saved !== noteState.current.version) {
          const { notes: draft, revision, version } = noteState.current;
          if (mounted.current) {
            setNotesStatus('Saving notes…');
            setNotesError('');
          }
          const saved = await api<SavedNotes>(`/sessions/${id}/acceptance`, 'PUT', {
            ...draft,
            revision,
          });
          noteState.current.revision = saved.revision;
          noteState.current.saved = version;
          if (noteState.current.version === version) unsaved.delete(id);
          else unsaved.set(id, { notes: noteState.current.notes, revision: saved.revision });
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
    saving.set(id, pending);
    void pending.finally(() => {
      if (saving.get(id) === pending) saving.delete(id);
    });
    return pending;
  }, [id]);
  const updateNotes = (change: (previous: Notes) => Notes) => {
    const next = change(noteState.current.notes);
    noteState.current.notes = next;
    noteState.current.version += 1;
    unsaved.set(id, { notes: next, revision: noteState.current.revision });
    setNotes(next);
    setNotesStatus('Notes have unsaved changes.');
  };
  const loadNotes = useCallback(async () => {
    const sequence = ++noteLoad.current;
    setNotesLoaded(false);
    await saving.get(id);
    if (!mounted.current || sequence !== noteLoad.current) return;
    setNotesError('');
    const kept = unsaved.get(id);
    if (kept) {
      noteState.current = { ...kept, version: 1, saved: 0, loaded: true };
      setNotes(kept.notes);
      setNotesLoaded(true);
      void flushNotes();
      return;
    }
    setNotesStatus('Loading saved notes…');
    try {
      const value = await api<SavedNotes>(`/sessions/${id}/acceptance`);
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
  return (
    <section className="acceptance-notes">
      <h3>Your acceptance checklist</h3>
      <p className="muted small">
        These are your assessments, separate from recorded command evidence. Notes are saved in this
        project for this session, across app restarts and browser connections.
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
              unsaved.delete(id);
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
  );
}
