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
