import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from 'react';
import { ArrowUp, Clock, ListChecks, ListPlus, MicOff, Square, X } from 'lucide-react';
import { Button } from './ui/button';
import { StartMenu } from './StartMenu';
import type { WorkPageName } from './work/WorkPage';
import { api } from '@/lib/api';
import { insertMention, mentionAt, type Mention } from '@/lib/mentions';
import type { QueuedMessage } from '@/lib/project-navigation';
import { requiredChecks } from '@/lib/required-checks';
import { findTools, type Tool, type ToolChoice } from '@/lib/tools';
import { plural } from '@/lib/work';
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

type Suggestion = { key: string; title: string; note: string; pick: () => void };

export function Composer({
  textareaRef,
  fresh,
  calm,
  controls,
  tools,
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
  onTool,
  onOpen,
  onSendQueued,
  onCancelQueued,
}: {
  textareaRef: RefObject<HTMLTextAreaElement | null>;
  /** Nothing has been asked in this task yet. */
  fresh: boolean;
  /** Something else is the next step, so Send does not call for attention. */
  calm: boolean;
  /** Plan or Build, and the model. */
  controls: ReactNode;
  /** What can be run after a "/". */
  tools: Tool[];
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
  onTool: (choice: ToolChoice) => void;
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
  // A "/" that starts the message names a tool instead of a file.
  const command = owned && focused ? /^\/(\S*)$/.exec(prompt)?.[1] : undefined;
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
  const suggestions: Suggestion[] =
    command !== undefined
      ? findTools(tools, command).map((tool) => ({
          key: `${tool.action}:${tool.name || ''}`,
          title: tool.title,
          note: tool.note,
          pick: () => {
            onPrompt('');
            onTool(tool);
          },
        }))
      : (found?.matches?.paths || []).map((path) => {
          const cut = path.lastIndexOf('/') + 1;
          return {
            key: path,
            title: path.slice(cut),
            note: path.slice(0, cut),
            pick: () => choose(path),
          };
        });
  const typed =
    command !== undefined ? `/${command}` : mention ? `${mention.start}:${mention.query}` : '';
  const open =
    dismissed !== typed && (command !== undefined ? editable && !voice : !!mention && !!found);
  const active = Math.min(chosen, Math.max(0, suggestions.length - 1));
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
  const { commands, error: checkError } = requiredChecks(checks, build);
  const [checksOpen, setChecksOpen] = useState(true);
  const showChecks = checks !== undefined && (checksOpen || !!checkError);
  const queuedChecks = requiredChecks(queued?.checks, build);
  const canQueue = owned && !selecting && !queued && !!prompt.trim() && !checkError;
  const queueHint =
    queuedChecks.error ||
    (awaitingApproval
      ? 'Waiting for your answer above'
      : busy
        ? 'Sent when Smok finishes'
        : 'Not sent. Send it now, or remove it');
  return (
    <>
      {queued && (
        <div className="queued-message" role="group" aria-label="Queued message">
          <Clock size={13} aria-hidden="true" />
          <span className="queued-copy">
            <strong>Next</strong>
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
                {plural(queuedChecks.commands.length, 'check')}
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
            {suggestions.length > 0 ? (
              <ul
                role="listbox"
                id={listId}
                aria-label={command !== undefined ? 'Matching tools' : 'Matching files'}
              >
                {suggestions.map((item, index) => (
                  <li
                    key={item.key}
                    id={`${listId}-${index}`}
                    className={command !== undefined ? 'mention-tool' : undefined}
                    role="option"
                    aria-selected={index === active}
                    title={command !== undefined ? undefined : item.key}
                    // Keep the caret in the message while choosing with the mouse.
                    onMouseDown={(e) => e.preventDefault()}
                    onMouseMove={() => {
                      if (index !== active) setChosen(index);
                    }}
                    onClick={item.pick}
                  >
                    <strong>{item.title}</strong>
                    {item.note && <span>{item.note}</span>}
                  </li>
                ))}
              </ul>
            ) : (
              <p role="status">
                {command !== undefined
                  ? `No tool matches “/${command}”.`
                  : found?.issue || `No files match “${found?.query}”.`}
              </p>
            )}
            {suggestions.length > 0 && (
              <p className="mention-note">
                ↑ ↓ choose · ↵ or Tab {command !== undefined ? 'open' : 'insert'} · Esc close
                {command === undefined && found?.matches?.more
                  ? ' · more matches, keep typing'
                  : ''}
                {command === undefined && found?.matches?.incomplete
                  ? ' · file list incomplete'
                  : ''}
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
          aria-controls={open && suggestions.length ? listId : undefined}
          aria-activedescendant={open && suggestions.length ? `${listId}-${active}` : undefined}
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
            !owned
              ? 'Continue this task here to write in it.'
              : busy
                ? 'Write the next message. It waits until Smok finishes.'
                : fresh
                  ? 'Describe the task. Type @ to mention a file, or / for tools.'
                  : 'Reply, or give Smok the next step'
          }
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing) return;
            if (open) {
              if (e.key === 'Escape') {
                // Closing the list must not also stop a running turn.
                e.preventDefault();
                setDismissed(typed);
                return;
              }
              if (suggestions.length && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
                e.preventDefault();
                const step = e.key === 'ArrowDown' ? 1 : -1;
                setChosen((active + step + suggestions.length) % suggestions.length);
                return;
              }
              if (
                suggestions.length &&
                (e.key === 'Tab' || e.key === 'Enter') &&
                !e.shiftKey &&
                !e.metaKey &&
                !e.ctrlKey
              ) {
                e.preventDefault();
                suggestions[active].pick();
                return;
              }
            }
            if (e.key === 'Enter' && !e.shiftKey && !e.metaKey && !e.ctrlKey) {
              e.preventDefault();
              onSubmit();
            }
          }}
        />
        {showChecks && (
          <div className="composer-checks">
            <div className="row-between">
              <label htmlFor={checksId}>Commands that have to pass, one per line</label>
              <Button
                size="sm"
                variant="ghost"
                aria-label="Remove the checks"
                disabled={!owned || selecting}
                onClick={() => {
                  onChecks(undefined);
                  textareaRef.current?.focus();
                }}
              >
                <X size={14} /> Remove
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
              The task counts as checked only when each of these passes on the files as they are at
              the end. Smok still asks before it runs them, as set under Permissions. Leave out
              passwords and keys.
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
              onVoice={onVoice}
              onOpen={onOpen}
            />
            {controls}
            {(build || checks !== undefined) && (
              <Button
                variant="ghost"
                disabled={!owned || selecting}
                aria-expanded={checks === undefined ? undefined : showChecks}
                title="Commands that have to pass before the task counts as checked"
                onClick={() => {
                  if (checks === undefined) onChecks('');
                  setChecksOpen(checks === undefined || !showChecks);
                }}
              >
                <ListChecks size={18} aria-hidden="true" />
                {commands.length ? plural(commands.length, 'check') : 'Add a check'}
              </Button>
            )}
            {voice && (
              <Button variant="outline" onClick={onVoice}>
                <MicOff size={18} aria-hidden="true" />
                Stop dictation
              </Button>
            )}
          </div>
          <div className="send-controls">
            {voice && <span role="status">Listening. Read it before you send it.</span>}
            {busy ? (
              <>
                {owned && !!prompt.trim() && (
                  <Button
                    variant="ghost"
                    title={
                      queued ? 'One message is waiting already' : 'Send it when Smok finishes (↵)'
                    }
                    disabled={!canQueue}
                    onClick={onSubmit}
                  >
                    <ListPlus size={18} aria-hidden="true" />
                    Send next
                  </Button>
                )}
                <Button
                  variant="outline"
                  disabled={selecting}
                  title={stoppable ? 'Stop (Esc)' : 'Stop'}
                  onClick={onStop}
                >
                  <Square size={16} aria-hidden="true" />
                  Stop
                </Button>
              </>
            ) : (
              <Button
                variant={calm && !prompt.trim() ? 'outline' : 'default'}
                aria-label="Send message"
                title="Send (↵). ⇧ ↵ starts a new line"
                disabled={!prompt.trim() || !editable || sending || !!checkError}
                onClick={onSubmit}
              >
                <ArrowUp size={18} aria-hidden="true" />
                Send
              </Button>
            )}
          </div>
        </div>
      </div>
    </>
  );
}
