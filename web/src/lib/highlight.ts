import type { Root } from 'hast';

/** Returns a token tree, or nothing when the language is not one the grammar set knows. */
export type Highlighter = (language: string, code: string) => Root | undefined;

let loading: Promise<Highlighter> | undefined;
let loaded: Highlighter | undefined;

export const loadedHighlighter = () => loaded;

// The grammars are a separate chunk, fetched the first time a transcript shows
// a fenced block that names its language.
export function loadHighlighter(): Promise<Highlighter> {
  loading ??= import('lowlight')
    .then(({ common, createLowlight }) => {
      const lowlight = createLowlight(common);
      loaded = (language, code) =>
        lowlight.registered(language) ? lowlight.highlight(language, code) : undefined;
      return loaded;
    })
    .catch((error) => {
      // A failed download (offline, stale tab) may succeed on the next block.
      loading = undefined;
      throw error;
    });
  return loading;
}
