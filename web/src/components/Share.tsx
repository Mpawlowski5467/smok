import { useEffect, useRef, useState } from 'react';
import { Copy, Link, Trash2 } from 'lucide-react';
import { Dialog } from './ui/dialog';
import { Button } from './ui/button';
import { Prose } from './Transcript';
import { api, type Data } from '@/lib/api';
export function SharedSession({ id }: { id: string }) {
  const [data, setData] = useState<Data>(),
    [error, setError] = useState('');
  useEffect(() => {
    api('/shares/' + id)
      .then(setData)
      .catch((e) => setError(String(e)));
  }, [id]);
  return (
    <div className="shared-page">
      <header>
        <img src="/brand/dragon_mascot_512.png" alt="" />
        <strong>Smok</strong>
        <span className="pill">Read only</span>
      </header>
      {error ? (
        <div role="alert">{error}</div>
      ) : data ? (
        <>
          <h1>{data.title}</h1>
          <p className="muted">
            A copy of a task as it was when it was shared. Pictures are left out.
          </p>
          <ShareMessages messages={data.messages} />
        </>
      ) : (
        <p>Loading the shared task…</p>
      )}
    </div>
  );
}
function ShareMessages({ messages }: { messages: Data[] }) {
  return (
    <>
      {messages.map((m, i) => (
        <article key={i} className="share-message">
          <div className="message-label">
            {m.role === 'assistant' ? 'Smok' : 'You and the results of steps'}
          </div>
          {m.content.map((b: Data, j: number) =>
            b.type === 'text' ? (
              <Prose key={j} text={b.text} />
            ) : (
              <details key={j}>
                <summary>{b.name || 'Result of a step'}</summary>
                <pre>{b.content || b.arguments}</pre>
              </details>
            ),
          )}
        </article>
      ))}
    </>
  );
}
export function ShareDialog({
  id,
  onClose,
  onError,
}: {
  id: string;
  onClose: () => void;
  onError: (e: string) => void;
}) {
  const [tools, setTools] = useState(false),
    [preview, setPreview] = useState<Data>(),
    [shares, setShares] = useState<Data[]>([]),
    [busy, setBusy] = useState(false),
    [created, setCreated] = useState(''),
    [issue, setIssue] = useState('');
  const alive = useRef(true);
  useEffect(
    () => () => {
      alive.current = false;
    },
    [],
  );
  const report = (error: string) => {
    if (!alive.current) return;
    setIssue(error);
    onError(error);
  };
  const refresh = () => api('/shares').then(setShares);
  useEffect(() => {
    refresh().catch((e) => report(String(e)));
  }, []);
  const inspect = async () => {
    setBusy(true);
    setIssue('');
    try {
      setPreview(await api(`/sessions/${id}/share-preview`, 'POST', { include_tools: tools }));
    } catch (e) {
      report(String(e));
    } finally {
      setBusy(false);
    }
  };
  const create = async () => {
    setBusy(true);
    setIssue('');
    try {
      const s = await api(`/sessions/${id}/shares`, 'POST', {
        include_tools: tools,
        digest: preview?.digest,
      });
      setCreated(s.url);
      setPreview(undefined);
      await refresh();
    } catch (e) {
      report(String(e));
    } finally {
      setBusy(false);
    }
  };
  const copy = async () => {
    setIssue('');
    try {
      await navigator.clipboard.writeText(created);
    } catch {
      report('The link could not be copied. Select it and copy it yourself.');
    }
  };
  return (
    <Dialog
      open
      onOpenChange={onClose}
      title="Share a read-only copy"
      description="The link works on this computer while Smok runs, for 7 days."
      wide
    >
      <div className="settings-body">
        {issue && <div role="alert">{issue}</div>}
        <p className="muted">
          Read the exact text before you share it. Messages can contain details of your project or
          secrets. Pictures, settings and permissions are left out.
        </p>
        <label className="check">
          <input
            type="checkbox"
            checked={tools}
            onChange={(e) => {
              setTools(e.target.checked);
              setPreview(undefined);
            }}
          />
          Include the steps and what they returned
        </label>
        <Button variant="outline" onClick={inspect} disabled={busy}>
          Show me the text
        </Button>
        {preview && (
          <>
            <div className="share-preview">
              <ShareMessages messages={preview.snapshot.messages} />
            </div>
            <Button disabled={busy} onClick={create}>
              <Link size={18} />
              Create the link
            </Button>
          </>
        )}
        {created && (
          <div className="created-link">
            <a href={created} target="_blank" rel="noreferrer">
              {created}
            </a>
            <Button aria-label="Copy the link" variant="ghost" size="icon" onClick={copy}>
              <Copy size={18} />
            </Button>
          </div>
        )}
        <h3>Links that still work</h3>
        {shares.length === 0 && <p className="muted">None.</p>}
        {shares.map((s) => (
          <div className="rule-row" key={s.id}>
            <a href={s.url} target="_blank" rel="noreferrer">
              {s.title}
            </a>
            <Button
              aria-label={'Remove the link to ' + s.title}
              title="Remove this link"
              variant="ghost"
              size="icon"
              onClick={() =>
                api('/shares/' + s.id, 'DELETE')
                  .then(refresh)
                  .catch((e) => report(String(e)))
              }
            >
              <Trash2 size={18} />
            </Button>
          </div>
        ))}
      </div>
    </Dialog>
  );
}
