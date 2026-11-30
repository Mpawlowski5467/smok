// Accessible shadcn/ui dialog pattern, backed by Radix (MIT).
import * as DialogPrimitive from '@radix-ui/react-dialog';
import { X } from 'lucide-react';
import { useState, type ReactNode } from 'react';

// The app opens dialogs from state, not from a Radix trigger, so the element to return
// focus to is remembered here. A dialog opened from inside another dialog returns to
// the element that opened the first one.
let lastOpener: Element | null = null;
function currentOpener() {
  const active = document.activeElement;
  if (active && active !== document.body && !active.closest('[role="dialog"]')) lastOpener = active;
  return lastOpener;
}

export function Dialog({
  open,
  onOpenChange,
  title,
  description,
  children,
  wide = false,
  className = '',
  onCloseAutoFocus,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  title: string;
  description?: string;
  children: ReactNode;
  wide?: boolean;
  className?: string;
  /** Runs after the dialog is gone; prevent the event to place focus yourself. */
  onCloseAutoFocus?: (event: Event) => void;
}) {
  const [opener] = useState(currentOpener);
  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="dialog-overlay" />
        <DialogPrimitive.Content
          className={'dialog-content ' + (wide ? 'dialog-wide ' : '') + className}
          onCloseAutoFocus={(event) => {
            onCloseAutoFocus?.(event);
            if (event.defaultPrevented) return;
            event.preventDefault();
            // Leave focus alone if something else (another dialog) has taken it.
            const active = document.activeElement;
            if (opener instanceof HTMLElement && opener.isConnected)
              if (!active || active === document.body) opener.focus({ preventScroll: true });
          }}
        >
          <div className="dialog-heading">
            <div>
              <DialogPrimitive.Title>{title}</DialogPrimitive.Title>
              <DialogPrimitive.Description>
                {description || 'Smok workspace controls'}
              </DialogPrimitive.Description>
            </div>
            <DialogPrimitive.Close
              className="button button-icon button-ghost"
              aria-label="Close dialog"
            >
              <X size={18} />
            </DialogPrimitive.Close>
          </div>
          {children}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
