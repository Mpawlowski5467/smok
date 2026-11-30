import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { GitBranch, Info, RotateCcw, Trash2 } from 'lucide-react';
import { api, type Data } from '@/lib/api';
import { Button } from './ui/button';
import { Dialog } from './ui/dialog';
import './SessionList.css';

export type SessionChange = { id: string; trashed: boolean };

function Summary({ session, brief = false }: { session: Data; brief?: boolean }) {
  const summary = session.summary || {};
  const short = (text: string, limit: number) =>
    brief && text.length > limit ? text.slice(0, limit) + '…' : text;
  return (
    <>
      <strong>{session.title}</strong>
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
          <span>Recent tools</span>
          {summary.outcomes.map((item: Data) => `${item.tool}: ${item.status}`).join(' · ')}
        </p>
      )}
      {!summary.request && !summary.reply && !summary.outcomes?.length && <p>No messages yet.</p>}
      <small>
        {session.busy
          ? 'Working now'
          : summary.completion === 'running'
            ? 'No completion recorded'
            : summary.completion
              ? `Last turn: ${summary.completion.replaceAll('_', ' ')}`
              : 'Saved chat'}{' '}
        · {session.turns || 0} turns
      </small>
    </>
  );
}

export function SessionList({
  sessions,
  selected,
  search = '',
  onSelect,
  onChanged,
  onError,
  modelLabel,
  disabled = false,
}: {
  sessions: Data[];
  selected: string;
  search?: string;
  onSelect: (id: string) => void | Promise<void>;
  onChanged: (change: SessionChange) => void | Promise<void>;
  onError: (error: string) => void;
  modelLabel: (model: string) => string;
  disabled?: boolean;
}) {
  const [preview, setPreview] = useState<{
    row: Data;
    top: number;
    left: number;
    persistent: boolean;
  }>();
  const [trashOpen, setTrashOpen] = useState(false);
  const [trash, setTrash] = useState<Data[]>([]);
  const [loading, setLoading] = useState(false);
  const [pending, setPending] = useState('');
  const [undo, setUndo] = useState<Data>();
  const [issue, setIssue] = useState('');
  const mounted = useRef(true);
  const loadSequence = useRef(0);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      loadSequence.current += 1;
    };
  }, []);
  const closeTransientPreview = () =>
    setPreview((value) => (value?.persistent ? value : undefined));
  useEffect(() => {
    const close = () => setPreview(undefined);
    const scrolled = () => setPreview((value) => (value?.persistent ? value : undefined));
    const outside = (event: PointerEvent) => {
      if (!(event.target instanceof Element) || !event.target.closest('[data-preview-chat]'))
        close();
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') close();
    };
    window.addEventListener('resize', close);
    window.addEventListener('scroll', scrolled, true);
    window.addEventListener('keydown', escape);
    window.addEventListener('pointerdown', outside);
    return () => {
      window.removeEventListener('resize', close);
      window.removeEventListener('scroll', scrolled, true);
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
      top: Math.max(12, Math.min(rect.top, window.innerHeight - 340)),
      left: Math.max(12, Math.min(rect.right + 10, window.innerWidth - width - 12)),
    });
  };
  const loadTrash = async () => {
    const sequence = ++loadSequence.current;
    setLoading(true);
    setIssue('');
    try {
      const rows = await api<Data[]>('/sessions/trash');
      if (mounted.current && sequence === loadSequence.current) setTrash(rows);
    } catch (error) {
      if (mounted.current && sequence === loadSequence.current)
        setIssue(String(error).replace(/^Error: /, ''));
    } finally {
      if (mounted.current && sequence === loadSequence.current) setLoading(false);
    }
  };
  const change = async (row: Data, trashed: boolean) => {
    if (pending || disabled) return;
    setPending(row.id);
    setPreview(undefined);
    setIssue('');
    try {
      await api(`/sessions/${row.id}/${trashed ? 'trash' : 'restore'}`, 'POST', {});
      if (!mounted.current) return;
      if (trashed) setUndo(row);
      else {
        setTrash((rows) => rows.filter((item) => item.id !== row.id));
        setUndo((item) => (item?.id === row.id ? undefined : item));
      }
      await onChanged({ id: row.id, trashed });
    } catch (error) {
      if (!mounted.current) return;
      const message = String(error).replace(/^Error: /, '');
      setIssue(message);
      onError(message);
    } finally {
      if (mounted.current) setPending('');
    }
  };
  const visible = sessions.filter((row) =>
    `${row.title} ${row.id}`.toLowerCase().includes(search.toLowerCase()),
  );
  return (
    <>
      <div className="section-label session-list-heading">
        CHATS <span>{sessions.length}</span>
        <button
          type="button"
          aria-label="Open chat Trash"
          title="Trash"
          onClick={() => {
            setPreview(undefined);
            setTrashOpen(true);
            loadTrash();
          }}
        >
          <Trash2 size={13} />
          <span>Trash</span>
        </button>
      </div>
      <nav className="session-list" aria-label="Sessions" onScroll={closeTransientPreview}>
        {visible.map((row) => (
          <div
            className="session-item"
            key={row.id}
            onMouseLeave={closeTransientPreview}
            onBlur={(event) => {
              if (!event.currentTarget.contains(event.relatedTarget)) closeTransientPreview();
            }}
          >
            <button
              type="button"
              data-session-id={row.id}
              className={'session-row ' + (selected === row.id ? 'selected' : '')}
              aria-current={selected === row.id ? 'page' : undefined}
              aria-describedby={preview?.row.id === row.id ? 'chat-summary-preview' : undefined}
              onMouseEnter={(event) => showPreview(row, event.currentTarget)}
              onFocus={(event) => showPreview(row, event.currentTarget)}
              onKeyDown={(event) => {
                if (event.key === 'Escape') {
                  event.preventDefault();
                  setPreview(undefined);
                }
              }}
              onClick={() => {
                setPreview(undefined);
                onSelect(row.id);
              }}
            >
              {row.branch ? (
                <GitBranch size={15} />
              ) : row.busy ? (
                <span className="activity-dot" />
              ) : (
                <span className="session-icon">›</span>
              )}
              <span>
                <strong>{row.title}</strong>
                <small>
                  {modelLabel(row.model)}
                  {row.owned ? '' : ' · watch'}
                </small>
              </span>
            </button>
            <div className="session-row-actions">
              <button
                type="button"
                aria-label={`Preview chat: ${row.title}`}
                data-preview-chat={row.id}
                onClick={(event) => showPreview(row, event.currentTarget, true)}
                onFocus={(event) => showPreview(row, event.currentTarget)}
              >
                <Info size={13} />
              </button>
              <button
                type="button"
                data-trash-session-id={row.id}
                aria-label={`Move chat to Trash: ${row.title}`}
                title={row.busy ? 'Stop this chat before moving it to Trash' : 'Move to Trash'}
                disabled={disabled || !!pending || row.busy}
                onClick={() => change(row, true)}
              >
                <Trash2 size={13} />
              </button>
            </div>
          </div>
        ))}
        {!visible.length && (
          <p className="chat-list-empty">
            {search ? 'No matching chats.' : 'Your chats will appear here.'}
          </p>
        )}
      </nav>
      {undo && (
        <div className="chat-trash-undo" role="status">
          <span>Chat moved to Trash.</span>
          <button disabled={!!pending || disabled} onClick={() => change(undo, false)}>
            Undo
          </button>
        </div>
      )}
      {preview &&
        createPortal(
          <div
            id="chat-summary-preview"
            role="tooltip"
            className="chat-summary-preview"
            style={{ top: preview.top, left: preview.left }}
          >
            <Summary session={preview.row} brief />
          </div>,
          document.body,
        )}
      {trashOpen && (
        <Dialog
          open
          onOpenChange={() => {
            setTrashOpen(false);
            loadSequence.current += 1;
          }}
          title="Chat Trash"
          description="Deleted chats stay on this computer. Restore a chat whenever you need it."
        >
          <div className="chat-trash-body">
            {issue && <p role="alert">{issue}</p>}
            <Button variant="outline" disabled={loading || !!pending} onClick={loadTrash}>
              Refresh Trash
            </Button>
            {loading ? (
              <p role="status">Loading deleted chats…</p>
            ) : !trash.length ? (
              <p>Trash is empty.</p>
            ) : (
              trash.map((row) => (
                <article className="chat-trash-row" key={row.id}>
                  <div>
                    <Summary session={row} />
                  </div>
                  <Button
                    variant="outline"
                    disabled={disabled || !!pending}
                    aria-label={`Restore chat: ${row.title}`}
                    onClick={() => change(row, false)}
                  >
                    <RotateCcw size={14} />
                    Restore
                  </Button>
                </article>
              ))
            )}
          </div>
        </Dialog>
      )}
    </>
  );
}
