import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { Search } from 'lucide-react';
import { api } from '@/lib/api';
import { Dialog } from './ui/dialog';
import { taskGroup, taskTitle } from './SessionList';
import './command-palette.css';

export type PaletteCommand = {
  id: string;
  label: string;
  group: string;
  /** A shortcut or a short detail shown at the end of the row. */
  hint?: string;
  /** Extra words a search should match. */
  keywords?: string;
  disabled?: boolean;
  /** The command opens its own dialog, which takes focus itself. */
  opensPanel?: boolean;
  run: () => void;
};

export function matchCommands(commands: PaletteCommand[], query: string) {
  const terms = query.toLowerCase().split(/\s+/).filter(Boolean);
  return commands.filter((command) => {
    const text = `${command.label} ${command.group} ${command.keywords || ''}`.toLowerCase();
    return terms.every((term) => text.includes(term));
  });
}

type MessageMatch = { role: string; text: string };
type SearchResult = { id: string; title: string; updated: string; matches: MessageMatch[] };
type SearchOutcome = { query: string; results: SearchResult[]; complete: boolean; issue?: string };

/** The snippet with each occurrence of the search text marked. */
function Marked({ text, term }: { text: string; term: string }) {
  const parts: (string | { hit: string })[] = [];
  const lower = text.toLowerCase();
  const needle = term.toLowerCase();
  let from = 0;
  for (let at = lower.indexOf(needle); needle && at >= 0; at = lower.indexOf(needle, from)) {
    if (at > from) parts.push(text.slice(from, at));
    parts.push({ hit: text.slice(at, at + needle.length) });
    from = at + needle.length;
  }
  parts.push(text.slice(from));
  return (
    <>
      {parts.map((part, index) =>
        typeof part === 'string' ? part : <mark key={index}>{part.hit}</mark>,
      )}
    </>
  );
}

/**
 * Tasks whose messages contain the searched text. The request waits until the typing
 * pauses, and an answer is used only for the text that is still in the box.
 */
function useMessageSearch(query: string) {
  const term = query.trim();
  const searchable = term.length >= 2 && term.length <= 200;
  const [outcome, setOutcome] = useState<SearchOutcome>();
  const sequence = useRef(0);
  useEffect(() => {
    const request = ++sequence.current;
    if (!searchable) return;
    const timer = setTimeout(async () => {
      try {
        const found = await api<{ results: SearchResult[]; complete: boolean }>(
          `/sessions/search?query=${encodeURIComponent(term)}&limit=30`,
        );
        if (request === sequence.current)
          setOutcome({ query: term, results: found.results || [], complete: !!found.complete });
      } catch (error) {
        if (request === sequence.current)
          setOutcome({
            query: term,
            results: [],
            complete: true,
            issue: String(error).replace(/^Error: /, ''),
          });
      }
    }, 300);
    return () => clearTimeout(timer);
  }, [term, searchable]);
  return { term, searchable, outcome: outcome?.query === term ? outcome : undefined };
}

export function CommandPalette({
  listCommands,
  onOpenTask,
  onClose,
  onFinished,
}: {
  /** Everything there is to choose from now. */
  listCommands: () => PaletteCommand[];
  onOpenTask: (id: string) => void;
  onClose: () => void;
  /** Called once the palette is gone after running a command that opened nothing. */
  onFinished: () => void;
}) {
  const [query, setQuery] = useState('');
  const commands = useMemo(() => listCommands(), [listCommands]);
  const { term, searchable, outcome } = useMessageSearch(query);
  const found = useMemo(() => {
    const named = matchCommands(commands, query);
    // With nothing typed, the newest tasks are enough; typing looks through all of them.
    const shown = query.trim()
      ? named
      : named.filter(
          (command, index) =>
            command.group !== taskGroup ||
            index - named.findIndex((item) => item.group === taskGroup) < 6,
        );
    const listed = new Set(shown.map((command) => command.id));
    // A task found only by its title is already in the list above.
    const messages = (outcome?.results || []).filter(
      (row) =>
        !listed.has('session-' + row.id) || row.matches.some((match) => match.role !== 'title'),
    );
    return { shown, messages };
  }, [commands, query, outcome]);
  const matches: (PaletteCommand & { found?: SearchResult })[] = useMemo(
    () => [
      ...found.shown,
      ...found.messages.map((row) => ({
        id: 'message-' + row.id,
        group: 'In messages',
        label: taskTitle(row.title),
        found: row,
        run: () => onOpenTask(row.id),
      })),
    ],
    [found, onOpenTask],
  );
  const [chosen, setChosen] = useState('');
  // Fall back to the first command that can run whenever the choice is filtered away.
  const active =
    matches.find((command) => command.id === chosen && !command.disabled) ||
    matches.find((command) => !command.disabled);
  const list = useRef<HTMLDivElement>(null);
  const ran = useRef<PaletteCommand>(undefined);
  const base = useId();
  const optionId = (command: PaletteCommand) => `${base}-${command.id}`;
  useEffect(() => {
    if (active)
      list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' });
  }, [active]);
  const move = (step: number) => {
    const enabled = matches.filter((command) => !command.disabled);
    if (!enabled.length) return;
    const index = active ? enabled.indexOf(active) : -1;
    setChosen(enabled[(index + step + enabled.length) % enabled.length].id);
  };
  const run = (command: PaletteCommand) => {
    if (command.disabled) return;
    ran.current = command;
    // Close first: commands that open a panel replace the palette in the same update.
    onClose();
    command.run();
  };
  const groups = [...new Set(matches.map((command) => command.group))];
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      title="Search or jump to…"
      description="↑ ↓ to choose · ↵ to open · Esc to close"
      className="command-palette"
      onCloseAutoFocus={(event) => {
        if (!ran.current) return;
        event.preventDefault();
        if (!ran.current.opensPanel) onFinished();
      }}
    >
      <div className="palette-search">
        <Search size={14} aria-hidden="true" />
        <input
          role="combobox"
          aria-label="Search"
          aria-expanded="true"
          aria-controls={base + '-list'}
          aria-autocomplete="list"
          aria-activedescendant={active ? optionId(active) : undefined}
          autoFocus
          autoComplete="off"
          spellCheck={false}
          placeholder="Tasks, messages, settings and actions"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.nativeEvent.isComposing) return;
            if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
              event.preventDefault();
              move(event.key === 'ArrowDown' ? 1 : -1);
            } else if (event.key === 'Enter') {
              event.preventDefault();
              if (active) run(active);
            }
          }}
        />
      </div>
      <div
        className="palette-list"
        role="listbox"
        id={base + '-list'}
        aria-label="Results"
        ref={list}
      >
        {groups.map((group) => (
          <div role="group" aria-label={group} key={group}>
            <div className="palette-group" aria-hidden="true">
              {group}
            </div>
            {matches
              .filter((command) => command.group === group)
              .map((command) => (
                <div
                  key={command.id}
                  id={optionId(command)}
                  role="option"
                  aria-selected={command === active}
                  aria-disabled={command.disabled || undefined}
                  data-search-session-id={command.found?.id}
                  className={'palette-option' + (command.found ? ' search-result' : '')}
                  onMouseMove={() => {
                    if (!command.disabled && command !== active) setChosen(command.id);
                  }}
                  // Keep focus in the search box so typing continues to narrow the list.
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => run(command)}
                >
                  <span>{command.label}</span>
                  {command.hint && <small>{command.hint}</small>}
                  {command.found?.matches.map((match, index) => (
                    <small key={index}>
                      <b>
                        {match.role === 'user'
                          ? 'You'
                          : match.role === 'assistant'
                            ? 'Smok'
                            : 'Title'}
                      </b>
                      <Marked text={match.text} term={term} />
                    </small>
                  ))}
                </div>
              ))}
          </div>
        ))}
        {!matches.length && (outcome || !searchable) && !outcome?.issue && (
          <p className="palette-empty" role="status">
            Nothing matches.
          </p>
        )}
      </div>
      {searchable && (!outcome || outcome.issue || !outcome.complete) && (
        <p
          className={'palette-note' + (outcome?.issue ? ' text-danger' : '')}
          role={outcome?.issue ? 'alert' : 'status'}
        >
          {!outcome
            ? 'Looking through your messages…'
            : outcome.issue ||
              'The search stopped early, so older tasks were not looked through. Try a more specific phrase.'}
        </p>
      )}
    </Dialog>
  );
}
