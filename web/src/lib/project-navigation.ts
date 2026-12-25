export type ProjectDraft = {
  prompt: string;
  checks?: string;
  attachments: { name: string; media_type: string; data: string }[];
  revision: number;
};
/** One follow-up per session, waiting for the running turn to finish. */
export type QueuedMessage = Omit<ProjectDraft, 'revision'>;
type WorkspaceNavigation = {
  selected: string;
  drafts: Record<string, ProjectDraft>;
  queued?: Record<string, QueuedMessage>;
};
const validAttachments = (value: unknown) =>
  Array.isArray(value) &&
  value.every(
    (attachment) =>
      attachment &&
      typeof attachment.name === 'string' &&
      typeof attachment.media_type === 'string' &&
      typeof attachment.data === 'string',
  );
const storageKey = 'smok.workspace-navigation.v1';
let saveCurrentWorkspace: (() => void) | undefined;

// sessionStorage is private to this browser tab and project origin. Desktop
// projects retain their webviews; browser navigation needs this small handoff.
export function restoreWorkspaceNavigation(): Required<WorkspaceNavigation> {
  const empty = { selected: '', drafts: {}, queued: {} };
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
        (draft.checks !== undefined && typeof draft.checks !== 'string') ||
        !Number.isSafeInteger(draft.revision) ||
        draft.revision < 0 ||
        !validAttachments(draft.attachments)
      )
        continue;
      Object.defineProperty(drafts, id, { value: draft, enumerable: true, writable: true });
    }
    // Saved by newer pages only; older payloads simply have no queue.
    const queued: Record<string, QueuedMessage> = {};
    if (value.queued && typeof value.queued === 'object' && !Array.isArray(value.queued))
      for (const [id, item] of Object.entries(value.queued)) {
        const message = item as QueuedMessage;
        if (
          !id ||
          id.length > 200 ||
          !message ||
          typeof message.prompt !== 'string' ||
          !message.prompt.trim() ||
          (message.checks !== undefined && typeof message.checks !== 'string') ||
          !validAttachments(message.attachments)
        )
          continue;
        Object.defineProperty(queued, id, {
          value: {
            prompt: message.prompt,
            attachments: message.attachments,
            ...(message.checks ? { checks: message.checks } : {}),
          },
          enumerable: true,
          writable: true,
        });
      }
    return { selected: value.selected, drafts, queued };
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
    Object.entries(value.drafts).filter(
      ([, draft]) => draft.prompt || draft.attachments.length || draft.checks,
    ),
  );
  const queued = Object.fromEntries(
    Object.entries(value.queued || {}).filter(([, message]) => message.prompt.trim()),
  );
  const unsent = Object.keys(drafts).length + Object.keys(queued).length;
  try {
    const serialized = JSON.stringify({
      version: 1,
      selected: value.selected,
      drafts,
      ...(Object.keys(queued).length ? { queued } : {}),
    });
    if (serialized.length > 5_000_000) throw new Error('Draft storage is full.');
    sessionStorage.setItem(storageKey, serialized);
  } catch {
    if (unsent)
      throw new Error(
        'Your draft could not be saved for switching projects. Copy it somewhere safe or clear it, then try again.',
      );
  }
}

export function saveWorkspaceForNavigation() {
  saveCurrentWorkspace?.();
}
