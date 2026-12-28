import { Check, Circle, CircleAlert, LoaderCircle } from 'lucide-react';
import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { useSettings } from '@/hooks/useSettings';
import type { SettingsEdit } from '@/lib/settings-queue';
import { Button } from './ui/button';

export const errorText = (error: unknown) => String(error).replace(/^Error: /, '');

/** Saves a change and keeps its problem next to the control that made it. */
export function useSaving() {
  const { save, report } = useSettings();
  const [issue, setIssue] = useState('');
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  const fail = (error: unknown) => {
    if (alive.current) setIssue(errorText(error));
    else report(error);
  };
  /** For changes that are more than settings fields. */
  const perform = async (work: () => Promise<unknown>) => {
    setIssue('');
    try {
      await work();
      return true;
    } catch (error) {
      fail(error);
      return false;
    }
  };
  return {
    issue,
    setIssue,
    fail,
    perform,
    save: (edit: SettingsEdit) => perform(() => save(edit)),
  };
}

export function Issue({ children, id }: { children: string; id?: string }) {
  return children ? (
    <p className="setting-issue" role="alert" id={id}>
      {children}
    </p>
  ) : null;
}

/** Text that saves when it is left or on Enter; Escape puts the saved text back. */
export function TextSetting({
  label,
  value,
  hint,
  unit,
  placeholder,
  parse,
  edit,
  numeric = false,
}: {
  label: string;
  value: string;
  hint?: ReactNode;
  unit?: string;
  placeholder?: string;
  /** Turns the text into a value, or throws the reason it cannot be used. */
  parse: (text: string) => unknown;
  edit: (value: any) => SettingsEdit;
  numeric?: boolean;
}) {
  const id = useId();
  const [draft, setDraft] = useState<string>();
  const { issue, setIssue, fail, save } = useSaving();
  const typed = useRef(draft);
  const update = (text?: string) => {
    typed.current = text;
    setDraft(text);
  };
  const commit = async () => {
    const text = typed.current;
    if (text === undefined) return;
    if (text.trim() === value) {
      setIssue('');
      return update();
    }
    let parsed;
    try {
      parsed = parse(text.trim());
    } catch (error) {
      return fail(error);
    }
    // Keep what was typed until it is saved, and longer if it could not be.
    if ((await save(edit(parsed))) && typed.current === text) update();
  };
  // Leaving the page with the field still focused saves it too.
  const leave = useRef(commit);
  useEffect(() => {
    leave.current = commit;
  });
  useEffect(() => () => void leave.current(), []);
  return (
    <div className="setting-field">
      <label htmlFor={id}>{label}</label>
      <div className="setting-input">
        <input
          id={id}
          value={draft ?? value}
          inputMode={numeric ? 'decimal' : undefined}
          placeholder={placeholder}
          spellCheck={false}
          autoComplete="off"
          aria-describedby={`${id}-hint`}
          aria-invalid={!!issue}
          onChange={(event) => update(event.target.value)}
          onBlur={() => void commit()}
          onKeyDown={(event) => {
            if (event.nativeEvent.isComposing) return;
            if (event.key === 'Enter') void commit();
            if (event.key === 'Escape' && draft !== undefined) {
              event.preventDefault();
              setIssue('');
              update();
            }
          }}
        />
        {unit && <span aria-hidden="true">{unit}</span>}
      </div>
      <div id={`${id}-hint`}>
        <Issue>{issue}</Issue>
        {hint && !issue && <p className="setting-hint">{hint}</p>}
      </div>
    </div>
  );
}

export function ChoiceSetting({
  label,
  value,
  options,
  hint,
  edit,
}: {
  label: string;
  value: string;
  options: readonly (readonly [value: string, label: string])[];
  hint?: ReactNode;
  edit: (value: string) => SettingsEdit;
}) {
  const id = useId();
  const { issue, save } = useSaving();
  return (
    <div className="setting-field">
      <label htmlFor={id}>{label}</label>
      <select
        id={id}
        value={value}
        aria-describedby={`${id}-hint`}
        onChange={(event) => void save(edit(event.target.value))}
      >
        {options.map(([key, text]) => (
          <option key={key} value={key}>
            {text}
          </option>
        ))}
      </select>
      <div id={`${id}-hint`}>
        <Issue>{issue}</Issue>
        {hint && !issue && <p className="setting-hint">{hint}</p>}
      </div>
    </div>
  );
}

export function CheckSetting({
  label,
  hint,
  checked,
  disabled,
  edit,
}: {
  label: string;
  hint?: ReactNode;
  checked: boolean;
  disabled?: boolean;
  edit: (checked: boolean) => SettingsEdit;
}) {
  const id = useId();
  const { issue, save } = useSaving();
  return (
    <div className="setting-check">
      <input
        id={id}
        type="checkbox"
        checked={checked}
        disabled={disabled}
        aria-describedby={`${id}-hint`}
        onChange={(event) => void save(edit(event.target.checked))}
      />
      <div>
        <label htmlFor={id}>{label}</label>
        <div id={`${id}-hint`}>
          {hint && <p className="setting-hint">{hint}</p>}
          <Issue>{issue}</Issue>
        </div>
      </div>
    </div>
  );
}

const icons = { ok: Check, none: Circle, warn: CircleAlert, bad: CircleAlert, busy: LoaderCircle };
/** One line of a list: what it is, how it stands, and what can be done about it. */
export function SettingRow({
  state,
  title,
  note,
  children,
  below,
}: {
  state?: keyof typeof icons;
  title: ReactNode;
  note?: ReactNode;
  /** Buttons at the end of the line. */
  children?: ReactNode;
  below?: ReactNode;
}) {
  const Icon = state && icons[state];
  return (
    <li className="setting-row">
      <div className="setting-line">
        {Icon && (
          <Icon
            size={state === 'none' ? 10 : 18}
            className={'setting-icon state-' + state}
            aria-hidden="true"
          />
        )}
        <div className="setting-text">
          <strong>{title}</strong>
          {note && <div>{note}</div>}
        </div>
        {children && <div className="setting-actions">{children}</div>}
      </div>
      {below}
    </li>
  );
}

/** Asks once more, in place, before something that can't be brought back. */
export function ConfirmButton({
  label,
  name,
  question,
  confirm,
  onConfirm,
  disabled,
}: {
  label: string;
  /** What it acts on, for people who hear the button rather than see its row. */
  name: string;
  question: string;
  confirm: string;
  onConfirm: () => void;
  disabled?: boolean;
}) {
  const [asking, setAsking] = useState(false);
  const first = useRef<HTMLButtonElement>(null);
  const again = useRef<HTMLButtonElement>(null);
  const answered = useRef(false);
  useEffect(() => {
    if (asking) again.current?.focus();
    else if (answered.current) first.current?.focus();
  }, [asking]);
  const close = () => {
    answered.current = true;
    setAsking(false);
  };
  if (!asking)
    return (
      <Button
        ref={first}
        variant="outline"
        disabled={disabled}
        aria-label={`${label} ${name}`}
        onClick={() => setAsking(true)}
      >
        {label}
      </Button>
    );
  return (
    <div
      className="setting-confirm"
      role="group"
      aria-label={question}
      onKeyDown={(event) => {
        if (event.key !== 'Escape') return;
        event.preventDefault();
        close();
      }}
    >
      <span>{question}</span>
      <Button
        ref={again}
        variant="outline"
        onClick={() => {
          close();
          onConfirm();
        }}
      >
        {confirm}
      </Button>
      <Button variant="ghost" onClick={close}>
        Keep it
      </Button>
    </div>
  );
}
