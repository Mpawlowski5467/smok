import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Info, RotateCcw, Trash2 } from 'lucide-react';
import { api, type Data } from '@/lib/api';
import { groupTasks, taskNote, type TaskState } from '@/lib/task-state';
import { TaskStateIcon } from './TaskStateIcon';
import { Button } from './ui/button';
import { Dialog } from './ui/dialog';
import { stepOutcome } from '@/lib/steps';
import { plural } from '@/lib/work';
import './SessionList.css';

export type SessionChange = { id: string; trashed: boolean };

/** One row: what the server lists, with a state that the page may know better. */
export type TaskRow = Data & { id: string; title: string; state: TaskState };
/** What search calls everything in this list. */
export const taskGroup = 'Tasks';
/** Named only by its first message; until then the server calls it a session. */
export const taskTitle = (title?: string) =>
  !title || title === 'New session' ? 'New task' : title;

function Summary({ session, brief = false }: { session: Data; brief?: boolean }) {
  const summary = session.summary || {};
  const short = (text: string, limit: number) =>
    brief && text.length > limit ? text.slice(0, limit) + '…' : text;
  return (
    <>
      <strong>{taskTitle(session.title)}</strong>
      {summary.request && (
        <p>
          <span>You asked</span>
          {short(summary.request, 120)}
        </p>
      )}
      {summary.reply && (
        <p>
          <span>Latest reply</span>
          {short(summary.reply, 160)}
        </p>
      )}
      {!!summary.outcomes?.length && (
        <p>
          <span>Last steps</span>
          {summary.outcomes.map(stepOutcome).join(' · ')}
        </p>
      )}
      {!summary.request && !summary.reply && !summary.outcomes?.length && <p>No messages yet.</p>}
      <small>
        {session.state ? taskNote(session.state, session.versions) + ' · ' : ''}
        {plural(session.turns || 0, 'message')}
        {session.modelLabel ? ` · ${session.modelLabel}` : ''}
      </small>
    </>
  );
}

/** Beside its row, and as tall as its text: it moves up where the window would cut it off. */
function Preview({ row, top, left }: { row: Data; top: number; left: number }) {
  const box = useRef<HTMLDivElement>(null);
  const [fits, setFits] = useState(top);
  useLayoutEffect(() => {
    const height = box.current!.getBoundingClientRect().height;
    setFits(Math.max(12, Math.min(top, window.innerHeight - height - 12)));
  }, [row, top]);
  return (
    <div
      ref={box}
      id="chat-summary-preview"
      role="tooltip"
      className="chat-summary-preview"
      style={{ top: fits, left }}
    >
      <Summary session={row} brief />
    </div>
  );
}

/** Moving tasks to the Trash and back, from the list or from the task's own menu. */
export function useTrash({
  onChanged,
  onError,
  disabled,
}: {
  onChanged: (change: SessionChange) => void | Promise<void>;
  onError: (error: string) => void;
  disabled: boolean;
}) {
  const [pending, setPending] = useState('');
  const [undo, setUndo] = useState<Data>();
  const [issue, setIssue] = useState('');
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  /** Resolves to whether it worked. */
  const change = async (row: Data, trashed: boolean) => {
    if (pending || disabled) return false;
    setPending(row.id);
    setIssue('');
    try {
      await api(`/sessions/${row.id}/${trashed ? 'trash' : 'restore'}`, 'POST', {});
      if (!mounted.current) return true;
      if (trashed) setUndo(row);
      else setUndo((item) => (item?.id === row.id ? undefined : item));
      await onChanged({ id: row.id, trashed });
      return true;
    } catch (error) {
      if (!mounted.current) return false;
      const message = String(error).replace(/^Error: /, '');
      setIssue(message);
      onError(message);
      return false;
    } finally {
      if (mounted.current) setPending('');
    }
  };
  return { pending, undo, issue, change, disabled: disabled || !!pending };
}
export type Trash = ReturnType<typeof useTrash>;

/** One row per task, sorted by what needs the person, with how each one ended. */
export function SessionList({
  tasks,
  selected,
  trash,
  onSelect,
}: {
  tasks: TaskRow[];
  selected: string;
  trash: Trash;
  onSelect: (id: string) => void | Promise<void>;
}) {
  const [preview, setPreview] = useState<{
    row: Data;
    top: number;
    left: number;
    persistent: boolean;
  }>();
  const closeTransientPreview = () =>
    setPreview((value) => (value?.persistent ? value : undefined));
  useEffect(() => {
    const close = () => setPreview(undefined);
    const outside = (event: PointerEvent) => {
      if (!(event.target instanceof Element) || !event.target.closest('[data-preview-chat]'))
        close();
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') close();
    };
    window.addEventListener('resize', close);
    window.addEventListener('keydown', escape);
    window.addEventListener('pointerdown', outside);
    return () => {
      window.removeEventListener('resize', close);
      window.removeEventListener('keydown', escape);
      window.removeEventListener('pointerdown', outside);
    };
  }, []);
  const showPreview = (row: Data, element: HTMLElement, persistent = false) => {
    const rect = element.getBoundingClientRect();
    const width = Math.min(340, window.innerWidth - 24);
    setPreview({
      row,
      persistent,
      top: rect.top,
      left: Math.max(12, Math.min(rect.right + 10, window.innerWidth - width - 12)),
    });
  };
  const row = (task: TaskRow) => (
    <li
      className="session-item"
      key={task.id}
      onMouseLeave={closeTransientPreview}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) closeTransientPreview();
      }}
    >
      <button
        type="button"
        data-session-id={task.id}
        data-state={task.state}
        className={'session-row ' + (selected === task.id ? 'selected' : '')}
        aria-current={selected === task.id ? 'page' : undefined}
        aria-describedby={preview?.row.id === task.id ? 'chat-summary-preview' : undefined}
        onMouseEnter={(event) => showPreview(task, event.currentTarget)}
        onFocus={(event) => showPreview(task, event.currentTarget)}
        onKeyDown={(event) => {
          if (event.key === 'Escape') {
            event.preventDefault();
            setPreview(undefined);
          }
        }}
        onClick={() => {
          setPreview(undefined);
          void onSelect(task.id);
        }}
      >
        <TaskStateIcon state={task.state} />
        <span>
          <strong>{taskTitle(task.title)}</strong>
          <small>
            {taskNote(task.state, task.versions)}
            {task.branch ? ' · in a copy' : ''}
          </small>
        </span>
      </button>
      <div className="session-row-actions">
        <button
          type="button"
          aria-label={`Preview task: ${taskTitle(task.title)}`}
          data-preview-chat={task.id}
          onClick={(event) => showPreview(task, event.currentTarget, true)}
          onFocus={(event) => showPreview(task, event.currentTarget)}
        >
          <Info size={16} />
        </button>
        <button
          type="button"
          data-trash-session-id={task.id}
          aria-label={`Move task to Trash: ${taskTitle(task.title)}`}
          title={task.busy ? 'Stop this task before moving it to the Trash' : 'Move to Trash'}
          disabled={trash.disabled || task.busy}
          onClick={() => {
            setPreview(undefined);
            void trash.change(task, true);
          }}
        >
          <Trash2 size={16} />
        </button>
      </div>
    </li>
  );
  const titles = useId();
  return (
    <>
      <nav className="session-list" aria-label="Tasks" onScroll={closeTransientPreview}>
        {groupTasks(tasks).map(({ name, tasks }, index) => (
          <section key={name} aria-labelledby={`${titles}-${index}`}>
            <h2 id={`${titles}-${index}`}>{name}</h2>
            <ul>{tasks.map(row)}</ul>
          </section>
        ))}
        {!tasks.length && <p className="chat-list-empty">Your tasks will appear here.</p>}
      </nav>
      {trash.undo && (
        <div className="chat-trash-undo" role="status">
          <span>Moved to the Trash.</span>
          <button
            type="button"
            disabled={trash.disabled}
            onClick={() => void trash.change(trash.undo!, false)}
          >
            Undo
          </button>
        </div>
      )}
      {preview &&
        createPortal(
          <Preview row={preview.row} top={preview.top} left={preview.left} />,
          document.body,
        )}
    </>
  );
}

/** What was moved to the Trash. It stays on this computer until it is taken back. */
export function TrashDialog({ trash, onClose }: { trash: Trash; onClose: () => void }) {
  const [rows, setRows] = useState<Data[]>([]);
  const [loading, setLoading] = useState(true);
  const [issue, setIssue] = useState('');
  const request = useRef(0);
  const load = useCallback(async () => {
    const sequence = ++request.current;
    setLoading(true);
    setIssue('');
    try {
      const found = await api<Data[]>('/sessions/trash');
      if (sequence === request.current) setRows(found);
    } catch (error) {
      if (sequence === request.current) setIssue(String(error).replace(/^Error: /, ''));
    } finally {
      if (sequence === request.current) setLoading(false);
    }
  }, []);
  useEffect(() => {
    void load();
    return () => {
      request.current += 1;
    };
  }, [load]);
  return (
    <Dialog
      open
      onOpenChange={onClose}
      title="Trash"
      description="Deleted tasks stay on this computer. Take one back whenever you need it."
    >
      <div className="chat-trash-body">
        {(issue || trash.issue) && <p role="alert">{issue || trash.issue}</p>}
        <Button variant="outline" disabled={loading || trash.disabled} onClick={load}>
          Look again
        </Button>
        {loading ? (
          <p role="status">Reading the Trash…</p>
        ) : !rows.length ? (
          <p>The Trash is empty.</p>
        ) : (
          rows.map((row) => (
            <article className="chat-trash-row" key={row.id}>
              <div>
                <Summary session={row} />
              </div>
              <Button
                variant="outline"
                disabled={trash.disabled}
                aria-label={`Restore task: ${taskTitle(row.title)}`}
                onClick={async () => {
                  if (await trash.change(row, false))
                    setRows((rows) => rows.filter((item) => item.id !== row.id));
                }}
              >
                <RotateCcw size={16} />
                Restore
              </Button>
            </article>
          ))
        )}
      </div>
    </Dialog>
  );
}
