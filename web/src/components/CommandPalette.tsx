import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { Search } from 'lucide-react';
import { Dialog } from './ui/dialog';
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

export function CommandPalette({
  commands,
  onClose,
  onFinished,
}: {
  commands: PaletteCommand[];
  onClose: () => void;
  /** Called once the palette is gone after running a command that opened nothing. */
  onFinished: () => void;
}) {
  const [query, setQuery] = useState('');
  const matches = useMemo(() => matchCommands(commands, query), [commands, query]);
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
      title="Command palette"
      description="Type to search · ↑ ↓ to choose · ↵ to run · Esc to close"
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
          aria-label="Search commands"
          aria-expanded="true"
          aria-controls={base + '-list'}
          aria-autocomplete="list"
          aria-activedescendant={active ? optionId(active) : undefined}
          autoFocus
          autoComplete="off"
          spellCheck={false}
          placeholder="Search commands and recent sessions…"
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
        aria-label="Commands"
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
                  className="palette-option"
                  onMouseMove={() => {
                    if (!command.disabled && command !== active) setChosen(command.id);
                  }}
                  // Keep focus in the search box so typing continues to narrow the list.
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => run(command)}
                >
                  <span>{command.label}</span>
                  {command.hint && <small>{command.hint}</small>}
                </div>
              ))}
          </div>
        ))}
        {!matches.length && (
          <p className="palette-empty" role="status">
            No matching commands.
          </p>
        )}
      </div>
    </Dialog>
  );
}
