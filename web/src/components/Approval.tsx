import { useEffect, useMemo, useState } from 'react';
import { Check, MessageSquareText, TriangleAlert, X } from 'lucide-react';
import { Button } from './ui/button';
import { DiffLines, EditBlock, unseen } from './DiffView';
import { Names } from './Names';
import type { Data, SmokEvent } from '@/lib/api';
import { letter } from '@/lib/comparison';
import { approvalDiffLimit, parseDiff, reviewableHunks } from '@/lib/diff';
import { turnedDown } from '@/lib/turns';
import { plural } from '@/lib/work';
import './review.css';

export type Decide = (
  id: string,
  decision: string,
  extra?: { hunks?: number[]; reason?: string },
) => Promise<void>;

const none: ReadonlySet<number> = new Set();

/**
 * The request that is waiting for an answer, and which of its edits are still ticked.
 * The card and the Review panel show the same request, so they share this state.
 */
export function useApprovalReview(pending: Data[], events: SmokEvent[]) {
  const item: Data | undefined = pending[0];
  const id: string = item?.request_id || '';
  const [skips, setSkips] = useState<{ id: string; edits: ReadonlySet<number> }>({
    id: '',
    edits: none,
  });
  const skipped = skips.id === id ? skips.edits : none;
  const diff = item?.diff;
  const count = item?.hunks;
  // A file change with several separate edits can be accepted in part.
  const edits = useMemo(() => reviewableHunks(diff, count)?.length || 0, [diff, count]);
  const keep = (index: number, kept: boolean) => {
    const next = new Set(skipped);
    if (kept) next.delete(index);
    else next.add(index);
    setSkips({ id, edits: next });
  };
  // The next request appears in the same place as the last one. A second click meant for
  // the last one must not answer it, so the buttons start working after a short moment.
  const [ready, setReady] = useState('');
  useEffect(() => {
    const timer = setTimeout(() => setReady(id), 400);
    return () => clearTimeout(timer);
  }, [id]);
  const again = useMemo(() => item && turnedDown(events, item), [events, item]);
  return { item, id, ready: ready === id, waiting: pending.length, edits, skipped, keep, again };
}
export type ApprovalReview = ReturnType<typeof useApprovalReview>;

/** The question for another model, or nothing if this request is something else. */
const asked = (item: Data): string | undefined =>
  item.name === 'oracle' && typeof item.arguments?.question === 'string'
    ? item.arguments.question
    : undefined;

export function approvalTitle(item: Data) {
  if (asked(item)) return `Ask ${item.extension?.model || 'another model'} for a second opinion?`;
  if (item.diff)
    return `${String(item.diff).startsWith('--- /dev/null') ? 'Create' : 'Change'} ${item.path || 'this file'}?`;
  if (typeof item.arguments?.command === 'string')
    return item.name === 'start_process'
      ? 'Start this command in the background?'
      : 'Run this command?';
  return `Allow ${item.name || item.tool || 'this action'}?`;
}

/** Always given in full: the card scrolls instead of cutting a command short. */
function Request({ item }: { item: Data }) {
  const { command, ...rest } = item.arguments || {};
  const question = asked(item);
  if (question)
    return (
      <>
        <pre className="approval-command" tabIndex={0}>
          {question}
        </pre>
        <p>It can read this project’s files. It can’t change them.</p>
      </>
    );
  if (typeof command === 'string')
    return (
      <>
        <pre className="approval-command" tabIndex={0}>
          {command}
        </pre>
        <p>
          {item.backend === 'docker' ? `Runs in Docker (${item.image})` : 'Runs on this computer'}
          {item.workspace && (
            <>
              , in <code>{item.workspace}</code>
            </>
          )}
          {typeof rest.timeout_seconds === 'number' &&
            `. Stops after ${rest.timeout_seconds} seconds`}
          .
        </p>
      </>
    );
  return (
    <>
      <pre className="approval-command" tabIndex={0}>
        {JSON.stringify(item.arguments || item, null, 2)}
      </pre>
      {item.server_command && (
        <p>
          Starts <code>{item.server_command.join(' ')}</code>
        </p>
      )}
    </>
  );
}

export function ApprovalActions({
  review: { item, id, ready, edits, skipped },
  decide,
  disabled,
}: {
  review: ApprovalReview;
  decide: Decide;
  disabled: boolean;
}) {
  const [sending, setSending] = useState(false);
  // Words for one request. The next one starts without them.
  const [instead, setInstead] = useState<{ id: string; text: string }>();
  if (!item) return null;
  const locked = disabled || sending || !ready;
  const kept = Array.from({ length: edits }, (_, index) => index).filter(
    (index) => !skipped.has(index),
  );
  const partial = kept.length < edits;
  const answer = async (decision: string, extra?: Parameters<Decide>[2]) => {
    setSending(true);
    try {
      await decide(id, decision, extra);
    } finally {
      setSending(false);
    }
  };
  const command = typeof item.arguments?.command === 'string';
  const refuse = item.diff ? 'Turn it down' : command ? 'Don’t run it' : 'Don’t allow';
  if (instead?.id === id) {
    const reason = instead.text.trim();
    return (
      <form
        className="approval-instead"
        onSubmit={(event) => {
          event.preventDefault();
          if (!locked && reason) void answer('deny', { reason });
        }}
        onKeyDown={(event) => {
          if (event.key !== 'Escape') return;
          // It closes this and nothing else: not the panel, and not the work.
          event.preventDefault();
          event.stopPropagation();
          setInstead(undefined);
        }}
      >
        <label>
          What should Smok do instead?
          <input
            autoFocus
            maxLength={2000}
            value={instead.text}
            onChange={(event) => setInstead({ id, text: event.target.value })}
          />
        </label>
        <div className="approval-actions">
          <Button disabled={locked || !reason}>{refuse} and tell Smok</Button>
          <Button type="button" variant="ghost" onClick={() => setInstead(undefined)}>
            Back
          </Button>
        </div>
      </form>
    );
  }
  return (
    <div className="approval-actions">
      <Button
        disabled={locked || (edits > 0 && !kept.length)}
        // With every edit ticked this is the ordinary acceptance.
        onClick={() => void (partial ? answer('partial', { hunks: kept }) : answer('allow'))}
      >
        <Check size={16} aria-hidden="true" />
        {partial
          ? `Accept ${kept.length} of ${edits} edits`
          : edits
            ? edits === 2
              ? 'Accept both edits'
              : `Accept all ${edits} edits`
            : item.diff
              ? 'Accept change'
              : command
                ? 'Run it'
                : 'Allow once'}
      </Button>
      {/* The file is always allowed already, and is asked about for what this change removes. */}
      {!item.asks_again && (
        <Button
          variant="outline"
          disabled={locked || partial}
          title={
            partial
              ? 'This accepts the whole change. Tick every edit to use it.'
              : item.diff
                ? 'Accept this change and later ones to the same file'
                : 'Allow this exact request now and next time'
          }
          onClick={() => void answer('always')}
        >
          {item.diff
            ? 'Always allow this file'
            : command
              ? 'Always allow this command'
              : 'Always allow'}
        </Button>
      )}
      <Button variant="ghost" disabled={locked} onClick={() => void answer('deny')}>
        <X size={16} aria-hidden="true" />
        {refuse}
      </Button>
      <Button
        variant="ghost"
        disabled={locked}
        title={refuse + ', and say what to do instead'}
        onClick={() => setInstead({ id, text: '' })}
      >
        <MessageSquareText size={16} aria-hidden="true" />
        Say what to do instead…
      </Button>
    </div>
  );
}

/** What the change takes away, which is easy to miss among added lines. */
function Removes({ item }: { item: Data }) {
  const { names, more, lines } = item.removes as { names: string[]; more: number; lines: number };
  return (
    <p className="approval-warning">
      <TriangleAlert size={18} aria-hidden="true" />
      <span>
        {names.length ? (
          <>
            This removes <Names names={names} more={more} />.
          </>
        ) : (
          `This makes the file ${lines} lines shorter.`
        )}
        {item.asks_again && ' That is why Smok asks, although you always allow this file.'}
      </span>
    </p>
  );
}

/** Stays above the message box until it is answered, however far the chat is scrolled. */
export function ApprovalCard({
  review,
  decide,
  disabled,
  soon,
  changesVisible,
  onShowChanges,
}: {
  review: ApprovalReview;
  decide: Decide;
  disabled: boolean;
  /** Little time is left to answer. */
  soon: boolean;
  /** The edits are on screen in the Review panel. */
  changesVisible: boolean;
  onShowChanges: () => void;
}) {
  const { item, id, waiting, edits, again } = review;
  // One of several models that are compared asks for its own copy, not for the project.
  const copy = /\/runs\/[^/]+\/candidate-(\d+)$/.exec(item?.workspace || '')?.[1];
  const cut = typeof item?.diff === 'string' && item.diff.length >= approvalDiffLimit;
  const unseenLines = useMemo(
    () =>
      parseDiff(typeof item?.diff === 'string' ? item.diff : '')
        .flatMap((file) => file.sections)
        .flatMap((section) => section.lines)
        .filter((line) => line.sign === '+' && line.only).length,
    [item],
  );
  return (
    <>
      <p className="screen-reader" role="status">
        {item ? 'Smok needs you. ' + approvalTitle(item) : ''}
      </p>
      {item && (
        <section className="approval-card" aria-label="Permission requested" key={id}>
          <div className="approval-request">
            <div className="approval-heading">
              <h2>{approvalTitle(item)}</h2>
              {waiting > 1 && <span>1 of {waiting} waiting</span>}
            </div>
            {soon && (
              <p className="approval-warning" role="status">
                <TriangleAlert size={18} aria-hidden="true" />
                <span>
                  Smok waits at most two more minutes. Without an answer it goes on without this,
                  and asks nothing more until you are back.
                </span>
              </p>
            )}
            {copy && (
              <p>
                Version {letter(Number(copy))} asks this for its own copy. Your files stay as they
                are.
              </p>
            )}
            {item.diff ? (
              <p>
                {edits
                  ? `${edits} edits, shown under Changes. Untick any you don’t want.`
                  : cut
                    ? 'This change is very long. Only its first part is shown under Changes.'
                    : 'The edit is shown under Changes.'}
                {!!unseenLines &&
                  ` On ${plural(unseenLines, 'line')} only spaces or line endings differ.`}
              </p>
            ) : (
              <Request item={item} />
            )}
            {again && (
              <p className="approval-warning">
                <TriangleAlert size={18} aria-hidden="true" />
                <span>
                  {again === 'same'
                    ? 'You turned down this same change before.'
                    : `You turned down nearly the same change before. Only ${
                        again === 'spaces' ? 'spaces or line breaks' : 'line endings'
                      } are different now.`}
                </span>
              </p>
            )}
            {item.removes && <Removes item={item} />}
            {item.diff && !item.asks_again && !item.approval_scope && (
              <p>
                “Always allow this file” holds for every task in this project, until you remove it
                in Settings. Smok still asks before a change that removes a function, a class or
                many lines.
              </p>
            )}
            {item.hooks?.length > 0 && (
              <p>
                Also runs {item.hooks.length} project {item.hooks.length === 1 ? 'hook' : 'hooks'},
                listed under Details.
              </p>
            )}
            <details>
              <summary>Details</summary>
              <pre>{JSON.stringify(item, null, 2)}</pre>
            </details>
          </div>
          <div className="approval-choices">
            {item.diff && !changesVisible && (
              <Button variant="outline" className="approval-show" onClick={onShowChanges}>
                {edits ? 'See the edits' : 'See the edit'}
              </Button>
            )}
            <ApprovalActions review={review} decide={decide} disabled={disabled} />
          </div>
        </section>
      )}
    </>
  );
}

/** The waiting change itself, in the Review panel. */
export function PendingChange({
  review: { item, edits, skipped, keep },
  disabled,
}: {
  review: ApprovalReview;
  disabled: boolean;
}) {
  const diff = item?.diff;
  const sections = useMemo(
    () => (typeof diff === 'string' ? parseDiff(diff).flatMap((file) => file.sections) : []),
    [diff],
  );
  if (!item?.diff) return null;
  return (
    <section className="pending-change" aria-label="Waiting for you">
      <div className="pending-heading">
        <code>{item.path}</code>
        <span>Not written yet</span>
      </div>
      <div role="group" aria-label="Changes in this file">
        {sections.map((section, index) => (
          <EditBlock
            key={index}
            heading={
              edits ? (
                <label>
                  <input
                    type="checkbox"
                    checked={!skipped.has(index)}
                    disabled={disabled}
                    onChange={(event) => keep(index, event.target.checked)}
                  />
                  Edit {index + 1} of {edits}
                  <span className="muted">
                    {[unseen(section), `line ${section.start}`].filter(Boolean).join(' · ')}
                  </span>
                </label>
              ) : (
                [`Line ${section.start}`, unseen(section)].filter(Boolean).join(' · ')
              )
            }
          >
            <div className={skipped.has(index) ? 'edit-skipped' : undefined}>
              <DiffLines section={section} />
            </div>
          </EditBlock>
        ))}
        {!sections.length && <pre className="approval-command">{item.diff}</pre>}
      </div>
    </section>
  );
}
