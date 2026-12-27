import { memo, useMemo, type ReactNode } from 'react';
import { FileText } from 'lucide-react';
import { parseDiff, type DiffFile, type DiffSection } from '@/lib/diff';

/** One edit with line numbers. The numbers and signs are not part of a copied selection. */
export const DiffLines = memo(function DiffLines({ section }: { section: DiffSection }) {
  return (
    <div className="edit-lines" role="group" aria-label="Proposed changes">
      {section.lines.map((line, index) => (
        <div
          key={index}
          className={line.sign === '+' ? 'added' : line.sign === '-' ? 'removed' : undefined}
        >
          <span className="edit-number">{line.number}</span>
          <span className="edit-sign">{line.sign}</span>
          <span className="edit-text">{line.text || ' '}</span>
          {line.unended && <span className="edit-unended">no line break at the end</span>}
        </div>
      ))}
    </div>
  );
});

export function EditBlock({ heading, children }: { heading: ReactNode; children: ReactNode }) {
  return (
    <div className="edit-block">
      <div className="edit-heading">{heading}</div>
      {children}
    </div>
  );
}

const states = { created: 'New file', deleted: 'Deleted', changed: '' };

function FileChange({ file, open, note }: { file: DiffFile; open: boolean; note?: string }) {
  return (
    <details className="file-change" open={open}>
      <summary>
        <FileText size={15} aria-hidden="true" />
        <code>{file.path || 'Other changes'}</code>
        {states[file.state] && <span className="muted">{states[file.state]}</span>}
        {note && <span className="muted">{note}</span>}
        {!!file.sections.length && (
          <span
            className="file-counts"
            aria-label={`${file.added} lines added, ${file.removed} removed`}
          >
            <span className="count-added">+{file.added}</span>
            <span className="count-removed">−{file.removed}</span>
          </span>
        )}
      </summary>
      {file.notes.map((note, index) => (
        <p className="muted" key={index}>
          {note}
        </p>
      ))}
      {file.sections.map((section, index) => (
        <EditBlock key={index} heading={`Line ${section.start}`}>
          <DiffLines section={section} />
        </EditBlock>
      ))}
    </details>
  );
}

/** Every changed file. Files the diff has no text for are still listed by name. */
export const FileChanges = memo(function FileChanges({
  diff,
  paths,
  only,
  note,
}: {
  diff: string;
  paths: string[];
  /** Leave out every other file of the diff. */
  only?: string[];
  /** A word about every file, beside its name. */
  note?: string;
}) {
  const files = useMemo(() => {
    const parsed = parseDiff(diff).filter((file) => !only || only.includes(file.path));
    const shown = new Set(parsed.map((file) => file.path));
    const rest = paths
      .filter((path) => !shown.has(path))
      .map((path): DiffFile => ({
        path,
        state: 'changed',
        added: 0,
        removed: 0,
        notes: ['No text preview for this file.'],
        sections: [],
      }));
    return [...parsed, ...rest];
  }, [diff, paths, only]);
  // A long list starts folded, so the file names can be read first.
  return files.map((file, index) =>
    file.path || file.sections.length ? (
      <FileChange key={index + file.path} file={file} open={files.length <= 4} note={note} />
    ) : (
      <p className="muted" key={index}>
        {file.notes.join(' ')}
      </p>
    ),
  );
});
