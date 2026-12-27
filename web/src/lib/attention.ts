/** A request that waits for an answer, in any task of this project, in the words to show. */
export type WaitingRequest = {
  id: string;
  session_id: string;
  title: string;
  body: string;
  /** Little time is left before Smok goes on without it. */
  soon: boolean;
};
type Notice = { close: () => void };

/** Nobody looks at a page that is hidden or behind another window. */
export const away = () => document.hidden || !document.hasFocus();

export type Access = NotificationPermission | 'unsupported';
export const notificationAccess = (): Access =>
  'Notification' in window ? Notification.permission : 'unsupported';

/** Shows each request once, once more when little time is left, and takes back answered ones. */
export function createNotices(show: (request: WaitingRequest) => Notice | undefined) {
  const known = new Map<string, { soon: boolean; notice?: Notice }>();
  return {
    /** True if a new request came while the person was away, and nothing told them. */
    update(requests: WaitingRequest[], now: { away: boolean; allowed: boolean }) {
      let missed = false;
      for (const [id, { notice }] of known) {
        if (requests.some((request) => request.id === id)) continue;
        notice?.close();
        known.delete(id);
      }
      for (const request of requests) {
        const before = known.get(request.id);
        if (before && before.soon === request.soon) continue;
        const notice = now.away && now.allowed ? show(request) : undefined;
        known.set(request.id, { soon: request.soon, notice: notice || before?.notice });
        missed ||= now.away && !notice;
      }
      return missed;
    },
    clear() {
      for (const { notice } of known.values()) notice?.close();
    },
  };
}

export const pageTitle = (waiting: number) =>
  waiting ? `(${waiting}) Smok needs your answer` : 'Smok';

const signs = ['pointermove', 'pointerdown', 'keydown', 'wheel'] as const;
/** Calls `tell` once, at the first thing a person does in this window. Again if it failed. */
export function onReturn(tell: () => Promise<unknown>) {
  let told = false;
  const notice = (event: Event) => {
    // A page that changes under a resting pointer can report a move over no distance.
    const { type, movementX, movementY } = event as PointerEvent;
    if (told || (type === 'pointermove' && !movementX && !movementY)) return;
    told = true;
    tell().catch(() => {
      told = false;
    });
  };
  for (const sign of signs) window.addEventListener(sign, notice, { capture: true, passive: true });
  return () => {
    for (const sign of signs) window.removeEventListener(sign, notice, { capture: true });
  };
}
