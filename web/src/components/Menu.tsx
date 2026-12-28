import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { Button } from './ui/button';
import './menu.css';

export type MenuItem = {
  id: string;
  icon: ReactNode;
  title: string;
  note: string;
  disabled?: boolean;
  run: () => void;
};

/** A button that opens a list of things to do, each with a line saying what it does. */
export function Menu({
  label,
  icon,
  items,
  disabled,
  className = '',
}: {
  label: string;
  icon: ReactNode;
  items: MenuItem[];
  disabled?: boolean;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const id = useId();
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
    <div className={'menu ' + className}>
      <Button
        ref={button}
        variant="ghost"
        size="icon"
        disabled={disabled}
        aria-label={label}
        title={label}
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
        {icon}
      </Button>
      {open && (
        <div
          ref={menu}
          id={id}
          role="menu"
          aria-label={label}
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
