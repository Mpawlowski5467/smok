import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import {
  AtSign,
  Columns2,
  FlaskConical,
  ImagePlus,
  MessagesSquare,
  Plus,
  Send,
} from 'lucide-react';
import { Button } from './ui/button';
import type { WorkPageName } from './work/WorkPage';

type Item = {
  id: string;
  icon: ReactNode;
  title: string;
  note: string;
  disabled?: boolean;
  run: () => void;
};

/** The + beside the message: what to add to it, and the bigger ways to get something done. */
export function StartMenu({
  disabled,
  writable,
  vision,
  onImage,
  onMention,
  onOpen,
}: {
  disabled: boolean;
  /** The message can be typed in now. */
  writable: boolean;
  vision: boolean;
  onImage: () => void;
  onMention: () => void;
  onOpen: (page: WorkPageName) => void;
}) {
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const id = useId();
  const items: Item[] = [
    {
      id: 'image',
      icon: <ImagePlus size={18} />,
      title: 'Add an image',
      note: vision ? 'Or drag it onto your message' : 'For models that can see. This one can’t',
      disabled: !writable,
      run: onImage,
    },
    {
      id: 'mention',
      icon: <AtSign size={18} />,
      title: 'Mention a file',
      note: 'Or type @ in your message',
      disabled: !writable,
      run: onMention,
    },
    {
      id: 'compare',
      icon: <Columns2 size={18} />,
      title: 'Compare two models',
      note: 'Both try it in separate copies; you pick one',
      run: () => onOpen('compare'),
    },
    {
      id: 'opinion',
      icon: <MessagesSquare size={18} />,
      title: 'Get a second opinion',
      note: 'Ask another model without changing files',
      run: () => onOpen('opinion'),
    },
    {
      id: 'experiment',
      icon: <FlaskConical size={18} />,
      title: 'Run an experiment',
      note: 'Test two explanations, or undo just one part',
      run: () => onOpen('experiment'),
    },
    {
      id: 'handoff',
      icon: <Send size={18} />,
      title: 'Hand off',
      note: 'Continue in Codex or Claude Code',
      run: () => onOpen('handoff'),
    },
  ];
  const choices = () => [
    ...(menu.current?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)') || []),
  ];
  useEffect(() => {
    if (!open) return;
    choices()[0]?.focus();
    const outside = (event: PointerEvent) => {
      if (
        event.target instanceof Node &&
        !menu.current?.contains(event.target) &&
        !button.current?.contains(event.target)
      )
        setOpen(false);
    };
    window.addEventListener('pointerdown', outside);
    return () => window.removeEventListener('pointerdown', outside);
  }, [open]);
  return (
    <div className="start-menu">
      <Button
        ref={button}
        variant="ghost"
        size="icon"
        disabled={disabled}
        aria-label="More ways to start"
        title="More ways to start"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen(!open)}
        onKeyDown={(event) => {
          if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return;
          event.preventDefault();
          setOpen(true);
        }}
      >
        <Plus size={18} />
      </Button>
      {open && (
        <div
          ref={menu}
          id={id}
          role="menu"
          aria-label="More ways to start"
          onKeyDown={(event) => {
            const list = choices();
            const at = list.indexOf(document.activeElement as HTMLButtonElement);
            const next =
              event.key === 'ArrowDown'
                ? list[(at + 1) % list.length]
                : event.key === 'ArrowUp'
                  ? list[(at + list.length - 1) % list.length]
                  : event.key === 'Home'
                    ? list[0]
                    : event.key === 'End'
                      ? list.at(-1)
                      : undefined;
            if (next) {
              event.preventDefault();
              next.focus();
            } else if (event.key === 'Escape') {
              // Closing the menu must not also stop a running turn.
              event.preventDefault();
              setOpen(false);
              button.current?.focus();
            } else if (event.key === 'Tab') setOpen(false);
          }}
        >
          {items.map((item) => (
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              key={item.id}
              disabled={item.disabled}
              aria-labelledby={`${id}-${item.id}`}
              aria-describedby={`${id}-${item.id}-note`}
              onClick={() => {
                // The page or field that opens next takes focus from here.
                button.current?.focus();
                setOpen(false);
                item.run();
              }}
            >
              <span aria-hidden="true">{item.icon}</span>
              <span>
                <strong id={`${id}-${item.id}`}>{item.title}</strong>
                <small id={`${id}-${item.id}-note`}>{item.note}</small>
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
