export type ProjectDraft = {
  prompt: string;
  attachments: { name: string; media_type: string; data: string }[];
  revision: number;
};
type WorkspaceNavigation = { selected: string; drafts: Record<string, ProjectDraft> };
const storageKey = 'smok.workspace-navigation.v1';
let saveCurrentWorkspace: (() => void) | undefined;

// sessionStorage is private to this browser tab and project origin. Desktop
// projects retain their webviews; browser navigation needs this small handoff.
export function restoreWorkspaceNavigation(): WorkspaceNavigation {
  const empty = { selected: '', drafts: {} };
  try {
    const raw = sessionStorage.getItem(storageKey);
    if (!raw || raw.length > 5_000_000) return empty;
    const value = JSON.parse(raw);
    if (
      value?.version !== 1 ||
      typeof value.selected !== 'string' ||
      !value.drafts ||
      typeof value.drafts !== 'object' ||
      Array.isArray(value.drafts)
    )
      return empty;
    const drafts: Record<string, ProjectDraft> = {};
    for (const [id, item] of Object.entries(value.drafts)) {
      const draft = item as ProjectDraft;
      if (
        !id ||
        id.length > 200 ||
        !draft ||
        typeof draft.prompt !== 'string' ||
        !Number.isSafeInteger(draft.revision) ||
        draft.revision < 0 ||
        !Array.isArray(draft.attachments) ||
        !draft.attachments.every(
          (attachment) =>
            attachment &&
            typeof attachment.name === 'string' &&
            typeof attachment.media_type === 'string' &&
            typeof attachment.data === 'string',
        )
      )
        continue;
      Object.defineProperty(drafts, id, { value: draft, enumerable: true, writable: true });
    }
    return { selected: value.selected, drafts };
  } catch {
    return empty;
  }
}

export const restoredWorkspaceSelection = () => restoreWorkspaceNavigation().selected;

export function registerWorkspaceNavigation(save: () => void) {
  saveCurrentWorkspace = save;
  return () => {
    if (saveCurrentWorkspace === save) saveCurrentWorkspace = undefined;
  };
}

export function persistWorkspaceNavigation(value: WorkspaceNavigation) {
  if (!value.selected) return;
  const drafts = Object.fromEntries(
    Object.entries(value.drafts).filter(([, draft]) => draft.prompt || draft.attachments.length),
  );
  try {
    const serialized = JSON.stringify({ version: 1, selected: value.selected, drafts });
    if (serialized.length > 5_000_000) throw new Error('Draft storage is full.');
    sessionStorage.setItem(storageKey, serialized);
  } catch {
    if (Object.keys(drafts).length)
      throw new Error(
        'Your draft could not be saved for switching projects. Copy it somewhere safe or clear it, then try again.',
      );
  }
}

export function saveWorkspaceForNavigation() {
  saveCurrentWorkspace?.();
}
