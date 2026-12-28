/** The `@fragment` being typed at the caret, if any. */
export type Mention = { start: number; query: string };

// `@` must begin a word so e-mail addresses and decorators mid-word are left alone.
const pattern = /(?:^|\s)@([^\s@]{1,200})$/;

export function mentionAt(text: string, caret: number): Mention | undefined {
  const match = pattern.exec(text.slice(0, caret));
  if (!match) return;
  return { start: caret - match[1].length - 1, query: match[1] };
}

/** Replace the fragment with the chosen path and report where the caret belongs. */
export function insertMention(text: string, caret: number, mention: Mention, path: string) {
  const after = text.slice(caret);
  const inserted = path + (/^\s/.test(after) ? '' : ' ');
  return {
    text: text.slice(0, mention.start) + inserted + after,
    caret: mention.start + inserted.length,
  };
}
