import type { Checkpoint } from './ReviewPanel';
import { Button } from './ui/button';

export function FileNames({ paths }: { paths: string[] }) {
  return (
    <ul className="undone-files">
      {paths.slice(0, 20).map((path) => (
        <li key={path}>
          <code>{path}</code>
        </li>
      ))}
      {paths.length > 20 && <li>and {paths.length - 20} more</li>}
    </ul>
  );
}

/** What an undo would take back. */
export type UndoTarget = {
  change: Checkpoint;
  /** It is not the change of the last message, which is the one on screen. */
  older: boolean;
};

/** Undoing always says first which files it would put back, and to what. */
export function UndoQuestion({
  target: { change, older },
  confirm,
  keep,
  disabled,
  undo,
  onClose,
}: {
  target: UndoTarget;
  confirm: string;
  keep: string;
  disabled: boolean;
  undo: () => Promise<void>;
  onClose: () => void;
}) {
  const paths = change.changes || [];
  return (
    <div className="undo-ask" role="group" aria-label="Undo these changes?">
      <p>
        {older ? 'This is an earlier change in this project, maybe from another task. ' : ''}
        {paths.length === 1
          ? 'This file goes back to how it was before checkpoint '
          : `These ${paths.length} files go back to how they were before checkpoint `}
        {change.id}:
      </p>
      <FileNames paths={paths} />
      <div className="button-row">
        <Button
          disabled={disabled}
          onClick={async () => {
            onClose();
            await undo();
          }}
        >
          {confirm}
        </Button>
        <Button variant="ghost" onClick={onClose}>
          {keep}
        </Button>
      </div>
    </div>
  );
}
