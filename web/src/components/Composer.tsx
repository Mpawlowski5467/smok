import { useEffect, useId, useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { ArrowUp, Clock, ListChecks, ListPlus, Mic, Sparkles, Square, X } from 'lucide-react';
import { Button } from './ui/button';
import { StartMenu } from './StartMenu';
import type { WorkPageName } from './work/WorkPage';
import { api } from '@/lib/api';
import { insertMention, mentionAt, type Mention } from '@/lib/mentions';
import type { QueuedMessage } from '@/lib/project-navigation';
import { requiredChecks } from '@/lib/required-checks';
import type { Attachment } from '@/hooks/useSessionWorkspace';
import './composer.css';

type FileMatches = { paths: string[]; more: boolean; incomplete: boolean };

/**
 * File suggestions for an `@fragment` at the caret. Requests are debounced and a
 * response is used only if it answers the fragment that is still being typed.
 */
function useFileMentions(mention: Mention | undefined) {
  const [result, setResult] = useState<{ query: string; matches?: FileMatches; issue?: string }>();
  const sequence = useRef(0);
  const query = mention?.query;
  useEffect(() => {
    const request = ++sequence.current;
    if (!query) return;
    const timer = setTimeout(async () => {
      try {
        const matches = await api<FileMatches>(
          `/files?query=${encodeURIComponent(query)}&limit=20`,
        );
        if (request === sequence.current) setResult({ query, matches });
      } catch (error) {
        if (request === sequence.current)
          setResult({ query, issue: String(error).replace(/^Error: /, '') });
      }
    }, 140);
    return () => clearTimeout(timer);
  }, [query]);
  // Results for the fragment as it was a keystroke ago stay visible while the next
  // request is in flight; results for an unrelated fragment do not.
  return query && result && (query.startsWith(result.query) || result.query.startsWith(query))
    ? result
    : undefined;
}

export function Composer({
  textareaRef,
  prompt,
  checks,
  build,
  onChecks,
  attachments,
  queued,
  owned,
  selecting,
  editable,
  busy,
  sending,
  stoppable,
  awaitingApproval,
  vision,
  voice,
  onPrompt,
  onRemoveAttachment,
  onFiles,
  onSubmit,
  onStop,
  onVoice,
  onTools,
  onOpen,
  onSendQueued,
  onCancelQueued,
}: {
  textareaRef: RefObject<HTMLTextAreaElement | null>;
  prompt: string;
  checks?: string;
  build: boolean;
  onChecks: (text: string | undefined) => void;
  attachments: Attachment[];
  /** The follow-up waiting for the running turn, if one was queued. */
  queued?: QueuedMessage;
  owned: boolean;
  selecting: boolean;
  editable: boolean;
  busy: boolean;
  sending: boolean;
  stoppable: boolean;
  awaitingApproval: boolean;
  vision: boolean;
  voice: boolean;
  onPrompt: (value: string) => void;
  onRemoveAttachment: (index: number) => void;
  onFiles: (files: FileList | File[]) => void;
  /** Send now, or queue when a turn is running. */
  onSubmit: () => void;
  onStop: () => void;
  onVoice: () => void;
  onTools: () => void;
  /** Opens one of the bigger ways to get something done. */
  onOpen: (page: WorkPageName) => void;
  onSendQueued: () => void;
  onCancelQueued: () => void;
}) {
  const fileInput = useRef<HTMLInputElement>(null);
  const listId = useId();
  const checksId = useId();
  const [caret, setCaret] = useState(0);
  // Suggestions belong to the field while it is being typed in, not to a draft that
  // was restored or switched in behind it.
  const [focused, setFocused] = useState(false);
  const [dismissed, setDismissed] = useState('');
  const [chosen, setChosen] = useState(0);
  const pendingCaret = useRef<number>(undefined);
  const mention = owned && focused ? mentionAt(prompt, caret) : undefined;
  const found = useFileMentions(mention);
  const paths = found?.matches?.paths || [];
  const mentionKey = mention ? `${mention.start}:${mention.query}` : '';
  const open = !!mention && !!found && dismissed !== mentionKey;
  const active = Math.min(chosen, Math.max(0, paths.length - 1));
  // The caret is placed after React has written the new text into the field.
  useLayoutEffect(() => {
    if (pendingCaret.current === undefined) return;
    textareaRef.current?.setSelectionRange(pendingCaret.current, pendingCaret.current);
    pendingCaret.current = undefined;
  }, [prompt, textareaRef]);
  const choose = (path: string) => {
    if (!mention) return;
    const next = insertMention(prompt, caret, mention, path);
    pendingCaret.current = next.caret;
    setCaret(next.caret);
    setChosen(0);
    onPrompt(next.text);
  };
  // Puts an @ where the caret is and lets the suggestions take over from there.
  const mentionFile = () => {
    const at = Math.min(caret, prompt.length);
    const before = prompt.slice(0, at);
    const start = before + (/\S$/.test(before) ? ' @' : '@');
    pendingCaret.current = start.length;
    setCaret(start.length);
    setDismissed('');
    onPrompt(start + prompt.slice(at));
    textareaRef.current?.focus();
  };
  const { error: checkError } = requiredChecks(checks, build);
  const queuedChecks = requiredChecks(queued?.checks, build);
  const canQueue = owned && !selecting && !queued && !!prompt.trim() && !checkError;
  const queueHint =
    queuedChecks.error ||
    (awaitingApproval
      ? 'Waiting for your decision above'
      : busy
        ? 'Sends when this turn finishes'
        : 'Not sent — send it now or cancel');
  return (
    <>
      {queued && (
        <div className="queued-message" role="group" aria-label="Queued message">
          <Clock size={13} aria-hidden="true" />
          <span className="queued-copy">
            <strong>Queued</strong>
            <span className="queued-text" title={queued.prompt}>
              {queued.prompt}
            </span>
            {queued.attachments.length > 0 && (
              <small>
                +{queued.attachments.length} image{queued.attachments.length > 1 ? 's' : ''}
              </small>
            )}
            {queuedChecks.commands.length > 0 && (
              <small title={queuedChecks.commands.join('\n')}>
                {queuedChecks.commands.length} required{' '}
                {queuedChecks.commands.length === 1 ? 'check' : 'checks'}
              </small>
            )}
          </span>
          <small className="queued-hint" role="status">
            {queueHint}
          </small>
          {!busy && (
            <Button
              variant="outline"
              size="sm"
              disabled={!editable || sending || !!queuedChecks.error}
              onClick={onSendQueued}
            >
              Send now
            </Button>
          )}
          <button
            type="button"
            aria-label="Cancel queued message"
            disabled={sending || selecting}
            title="Cancel queued message"
            onClick={onCancelQueued}
          >
            <X size={13} />
          </button>
        </div>
      )}
      <div
        className={'composer ' + (voice ? 'listening' : '')}
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          onFiles(e.dataTransfer.files);
        }}
      >
        {open && (
          <div className="mention-popup">
            {paths.length > 0 ? (
              <ul role="listbox" id={listId} aria-label="Matching files">
                {paths.map((path, index) => {
                  const cut = path.lastIndexOf('/') + 1;
                  return (
                    <li
                      key={path}
                      id={`${listId}-${index}`}
                      role="option"
                      aria-selected={index === active}
                      title={path}
                      // Keep the caret in the message while choosing with the mouse.
                      onMouseDown={(e) => e.preventDefault()}
                      onMouseMove={() => {
                        if (index !== active) setChosen(index);
                      }}
                      onClick={() => choose(path)}
                    >
                      <strong>{path.slice(cut)}</strong>
                      {cut > 0 && <span>{path.slice(0, cut)}</span>}
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p role="status">{found?.issue || `No files match “${found?.query}”.`}</p>
            )}
            {paths.length > 0 && (
              <p className="mention-note">
                ↑ ↓ choose · ↵ or Tab insert · Esc close
                {found?.matches?.more ? ' · more matches, keep typing' : ''}
                {found?.matches?.incomplete ? ' · file list incomplete' : ''}
              </p>
            )}
          </div>
        )}
        {attachments.length > 0 && (
          <div className="attachments">
            {attachments.map((a, i) => (
              <div key={i}>
                <img src={`data:${a.media_type};base64,${a.data}`} alt={a.name} />
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label={'Remove ' + a.name}
                  onClick={() => onRemoveAttachment(i)}
                >
                  <X size={12} />
                </Button>
                <span>{a.name}</span>
              </div>
            ))}
          </div>
        )}
        <textarea
          ref={textareaRef}
          aria-label="Message Smok"
          aria-autocomplete="list"
          aria-controls={open && paths.length ? listId : undefined}
          aria-activedescendant={open && paths.length ? `${listId}-${active}` : undefined}
          value={prompt}
          disabled={!owned || selecting}
          onChange={(e) => {
            setCaret(e.target.selectionStart);
            setChosen(0);
            onPrompt(e.target.value);
          }}
          onSelect={(e) => setCaret(e.currentTarget.selectionStart)}
          onFocus={(e) => {
            setCaret(e.currentTarget.selectionStart);
            setFocused(true);
          }}
          onBlur={() => setFocused(false)}
          placeholder={
            owned
              ? 'Ask Smok to build, fix, or explore… (@ to mention a file)'
              : 'Resume this session to continue the conversation.'
          }
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing) return;
            if (open) {
              if (e.key === 'Escape') {
                // Closing the list must not also stop a running turn.
                e.preventDefault();
                setDismissed(mentionKey);
                return;
              }
              if (paths.length && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
                e.preventDefault();
                const step = e.key === 'ArrowDown' ? 1 : -1;
                setChosen((active + step + paths.length) % paths.length);
                return;
              }
              if (
                paths.length &&
                (e.key === 'Tab' || e.key === 'Enter') &&
                !e.shiftKey &&
                !e.metaKey &&
                !e.ctrlKey
              ) {
                e.preventDefault();
                choose(paths[active]);
                return;
              }
            }
            if (e.key === 'Enter' && !e.shiftKey && !e.metaKey && !e.ctrlKey) {
              e.preventDefault();
              onSubmit();
            }
          }}
        />
        {checks !== undefined && (
          <div className="composer-checks">
            <div className="row-between">
              <label htmlFor={checksId}>Required checks for this message</label>
              <Button
                size="sm"
                variant="ghost"
                aria-label="Clear required checks"
                disabled={!owned || selecting}
                onClick={() => {
                  onChecks(undefined);
                  textareaRef.current?.focus();
                }}
              >
                <X size={12} /> Clear
              </Button>
            </div>
            <textarea
              id={checksId}
              autoFocus
              placeholder={'pytest -q\nruff check .'}
              value={checks}
              spellCheck={false}
              autoCapitalize="off"
              autoCorrect="off"
              disabled={!owned || selecting}
              aria-invalid={!!checkError}
              aria-describedby={checksId + '-hint'}
              onChange={(e) => onChecks(e.target.value)}
            />
            <p id={checksId + '-hint'}>
              Enter up to 8 shell commands, one per line. The model must request each check and pass
              it on the final files. Normal permissions apply. Keep secrets out.
            </p>
            {checkError && (
              <p className="text-danger" role="alert">
                {checkError}
              </p>
            )}
          </div>
        )}
        <div className="composer-controls">
          <input
            hidden
            ref={fileInput}
            type="file"
            multiple
            accept="image/png,image/jpeg,image/webp"
            onChange={(e) => {
              if (e.target.files) onFiles(e.target.files);
              e.target.value = '';
            }}
          />
          <div className="composer-tools">
            <StartMenu
              disabled={selecting}
              writable={editable}
              vision={vision}
              onImage={() => fileInput.current?.click()}
              onMention={mentionFile}
              onOpen={onOpen}
            />
            <Button
              variant="ghost"
              size="icon"
              disabled={!editable}
              aria-label={voice ? 'Stop dictation' : 'Voice input'}
              onClick={onVoice}
            >
              <Mic size={17} />
            </Button>
            <Button variant="ghost" size="sm" disabled={!editable} onClick={onTools}>
              <Sparkles size={14} />
              Tools
            </Button>
            {checks === undefined && build && (
              <Button
                variant="ghost"
                size="sm"
                disabled={!owned || selecting}
                aria-label="Add required checks"
                title="Require checks to pass before this turn can complete"
                onClick={() => onChecks('')}
              >
                <ListChecks size={15} /> Checks
              </Button>
            )}
          </div>
          <div className="send-controls">
            <span>
              {voice
                ? 'Listening… review text before sending'
                : stoppable
                  ? (queued ? '' : '↵ queue · ') + 'Esc stop · ⌘K commands'
                  : '↵ send · ⇧ ↵ newline · ⌘K commands'}
            </span>
            {busy ? (
              <>
                {owned && (
                  <Button
                    size="icon"
                    variant="ghost"
                    aria-label="Queue message"
                    title={
                      queued
                        ? 'One message is already queued'
                        : 'Send this message when the turn finishes (↵)'
                    }
                    disabled={!canQueue}
                    onClick={onSubmit}
                  >
                    <ListPlus size={16} />
                  </Button>
                )}
                <Button
                  size="icon"
                  variant="outline"
                  aria-label="Stop turn"
                  disabled={selecting}
                  title={stoppable ? 'Stop turn (Esc)' : 'Stop turn'}
                  onClick={onStop}
                >
                  <Square size={16} />
                </Button>
              </>
            ) : (
              <Button
                size="icon"
                aria-label="Send message"
                disabled={!prompt.trim() || !editable || sending || !!checkError}
                onClick={onSubmit}
              >
                <ArrowUp size={18} />
              </Button>
            )}
          </div>
        </div>
      </div>
    </>
  );
}
