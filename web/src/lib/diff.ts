/** A unified diff cut into its file header and its `@@` sections, in order. */
export type DiffHunks = { header: string; hunks: string[] };

/** Approval diffs are cut at this length by the server; a cut diff cannot be reviewed in parts. */
export const approvalDiffLimit = 100_000;

export function splitHunks(diff: string): DiffHunks {
  const header: string[] = [];
  const hunks: string[][] = [];
  for (const line of diff.replace(/\n$/, '').split('\n')) {
    if (line.startsWith('@@')) hunks.push([line]);
    else if (hunks.length) hunks.at(-1)!.push(line);
    else header.push(line);
  }
  return { header: header.join('\n'), hunks: hunks.map((lines) => lines.join('\n')) };
}

/**
 * The sections of an approval's diff when each can be accepted on its own: the server
 * counted at least two changes, the diff is complete, and its sections match that count.
 */
export function reviewableHunks(diff: unknown, count: unknown): string[] | undefined {
  if (typeof diff !== 'string' || typeof count !== 'number' || count < 2) return;
  if (diff.length >= approvalDiffLimit) return;
  const { hunks } = splitHunks(diff);
  return hunks.length === count ? hunks : undefined;
}

/** "2 of 3" when a permission was resolved by accepting only some changes. */
export function partialAcceptance(source: unknown): string | undefined {
  return typeof source === 'string' ? /(\d+ of \d+) changes?/.exec(source)?.[1] : undefined;
}

/** `number` is the line in the new file, so a removed line has none. */
export type DiffLine = {
  sign: '+' | '-' | ' ';
  text: string;
  number?: number;
  /** The file ends here without a line break. */
  unended?: boolean;
  /** The line stands on the other side too, and only this about it is different. */
  only?: 'spaces' | 'line ending';
};
export type DiffSection = { start: number; lines: DiffLine[] };
export type DiffFile = {
  path: string;
  /** The file did not exist before, or no longer exists after. */
  state: 'created' | 'deleted' | 'changed';
  added: number;
  removed: number;
  /** Lines the server writes instead of a diff, such as "Binary file changed: …". Remarks
   * about the whole diff are in an entry without a path. */
  notes: string[];
  sections: DiffSection[];
};

const bare = (text: string) => text.replace(/\s+/g, '');

/** Marks lines that are taken out and put back with nothing but other spaces. */
function markSpaces(lines: DiffLine[]) {
  for (let i = 0; i < lines.length; i++) {
    let added = i;
    while (lines[added]?.sign === '-') added += 1;
    let end = added;
    while (lines[end]?.sign === '+') end += 1;
    let from = i;
    for (const line of lines.slice(added, end)) {
      const at = lines
        .slice(from, added)
        .findIndex((old) => old.text !== line.text && bare(old.text) === bare(line.text));
      if (at < 0) continue;
      const old = lines[from + at];
      const ending = old.text.replace(/\r$/, '') === line.text.replace(/\r$/, '');
      old.only = line.only = ending ? 'line ending' : 'spaces';
      from += at + 1;
    }
    i = Math.max(i, end - 1);
  }
}

/** What a section changes, if that can't be seen in it. */
export function unseenChange(section: DiffSection): DiffLine['only'] {
  const changed = section.lines.filter((line) => line.sign !== ' ');
  if (!changed.length || changed.some((line) => !line.only)) return;
  return changed.every((line) => line.only === 'line ending') ? 'line ending' : 'spaces';
}

/** Whether two diffs of one file change the same lines: exactly, or but for what it names. */
export function sameChange(first: string, second: string): 'same' | DiffLine['only'] {
  const [one, two] = [first, second].map((diff) =>
    parseDiff(diff)
      .flatMap((file) => file.sections)
      .flatMap((section) => section.lines)
      .filter((line) => line.sign !== ' '),
  );
  const alike = (seen: (line: DiffLine) => string | undefined) => {
    const [before, now] = [one, two].map((lines) =>
      lines.flatMap((line) => {
        const text = seen(line);
        return text === undefined ? [] : [line.sign + text];
      }),
    );
    return !!before.length && before.join('\n') === now.join('\n');
  };
  if (alike((line) => line.text + (line.unended ? '\n\\' : ''))) return 'same';
  if (alike((line) => (line.only === 'line ending' ? undefined : line.text.replace(/\r$/, ''))))
    return 'line ending';
  if (alike((line) => (line.only ? undefined : bare(line.text) || undefined))) return 'spaces';
}

const checkpointHeading = /^Checkpoint \d+ \((changes|undo)\)$/;
const sectionHeader = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/;
const fileName = (line: string) =>
  line
    .slice(4)
    .replace(/\t.*$/, '')
    .replace(/^(?:a|b|before|after)\//, '');

/** Reads a unified diff of one or more files into numbered lines, one entry per file. */
export function parseDiff(diff: string): DiffFile[] {
  const files: DiffFile[] = [];
  const blank = (path = ''): DiffFile => ({
    path,
    state: 'changed',
    added: 0,
    removed: 0,
    notes: [],
    sections: [],
  });
  let rows = diff.replace(/\n$/, '').split('\n');
  // A receipt names its checkpoints. With only one there is nothing to tell apart.
  if (rows.filter((row) => checkpointHeading.test(row)).length === 1)
    rows = rows.filter((row) => !checkpointHeading.test(row));
  let file: DiffFile | undefined;
  let section: DiffSection | undefined;
  let after = 0;
  for (let i = 0; i < rows.length; i++) {
    const row = rows[i];
    // All three lines are needed: a removed "-- comment" also starts with "--- ".
    if (
      row.startsWith('--- ') &&
      rows[i + 1]?.startsWith('+++ ') &&
      (rows[i + 2] === undefined || rows[i + 2].startsWith('@@'))
    ) {
      const [from, to] = [fileName(row), fileName(rows[i + 1])];
      const path = to === '/dev/null' ? from : to;
      // "Type or mode changed: …" comes just before the same file's text diff.
      const noted = files.at(-1);
      file = noted?.path === path && !noted.sections.length ? noted : blank(path);
      if (from === '/dev/null') file.state = 'created';
      if (to === '/dev/null') file.state = 'deleted';
      if (file !== noted) files.push(file);
      section = undefined;
      i += 1;
      continue;
    }
    const header = sectionHeader.exec(row);
    if (header) {
      if (!file) files.push((file = blank()));
      after = +header[2];
      section = { start: after || +header[1], lines: [] };
      file.sections.push(section);
      continue;
    }
    const sign = row[0];
    if (section && file && (sign === '+' || sign === '-' || sign === ' ' || !row)) {
      if (sign === '+') file.added += 1;
      if (sign === '-') file.removed += 1;
      section.lines.push({
        sign: sign === '+' || sign === '-' ? sign : ' ',
        text: row.slice(1),
        number: sign === '-' ? undefined : after,
      });
      if (sign !== '-') after += 1;
      continue;
    }
    // "\ No newline at end of file" belongs to the line above it.
    if (section && row.startsWith('\\ ')) {
      const last = section.lines.at(-1);
      if (last) last.unended = true;
      continue;
    }
    if (!row.trim()) continue;
    // A line between files stands for a file that has no text diff of its own.
    const path = /: (.+)$/.exec(row)?.[1] || '';
    const last = files.at(-1);
    if (path && last?.path === path) last.notes.push(row);
    else files.push({ ...blank(path), notes: [row] });
    file = section = undefined;
  }
  for (const { sections } of files) for (const { lines } of sections) markSpaces(lines);
  return files;
}
