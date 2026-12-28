import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '@/lib/api';
import {
  away,
  createNotices,
  onReturn,
  notificationAccess,
  pageTitle,
  type WaitingRequest,
} from '@/lib/attention';

const icon = '/brand/dragon_cli.png';
function notify(title: string, options: NotificationOptions & { renotify?: boolean }) {
  try {
    return new Notification(title, { icon, ...options });
  } catch {
    return undefined; // Some browsers offer the name, but not from a page.
  }
}

/** Tells the person about requests in any task here while they look elsewhere. */
export function useAttention({
  requests,
  unattended,
  connected,
  desktop,
  saved,
  open,
}: {
  requests: WaitingRequest[];
  /** Smok has stopped asking, because nobody answered. */
  unattended: boolean;
  connected: boolean;
  /** The app around this page shows the notifications. */
  desktop: boolean;
  /** What the person chose before, in any project. Nothing: not asked yet. */
  saved?: boolean | null;
  open: (session: string) => void;
}) {
  const [chosen, setChosen] = useState<boolean>();
  const [access, setAccess] = useState(notificationAccess);
  const [missed, setMissed] = useState(false);
  const wanted = chosen ?? saved ?? undefined;
  const allowed = !desktop && access === 'granted' && wanted !== false;

  const opener = useRef(open);
  useEffect(() => {
    opener.current = open;
  });
  const [notices] = useState(() =>
    createNotices((request) => {
      const notice = notify(request.title, {
        body: request.body,
        // Two tabs with the same project show it once.
        tag: 'smok-' + request.id,
        renotify: request.soon,
      });
      if (notice)
        notice.onclick = () => {
          window.focus();
          notice.close();
          opener.current(request.session_id);
        };
      return notice;
    }),
  );
  useEffect(() => {
    if (notices.update(requests, { away: away(), allowed })) setMissed(true);
  }, [notices, requests, allowed]);
  useEffect(() => {
    const clear = () => notices.clear();
    window.addEventListener('pagehide', clear);
    return () => window.removeEventListener('pagehide', clear);
  }, [notices]);

  // An open window says nothing about who is there, so only what a person does counts.
  useEffect(() => {
    if (unattended) return onReturn(() => api('/here', 'POST'));
  }, [unattended]);

  const waiting = connected ? requests.length : 0;
  useEffect(() => {
    document.title = pageTitle(waiting);
  }, [waiting]);

  // It may have been changed in the browser's own settings in the meantime.
  useEffect(() => {
    const look = () => setAccess(notificationAccess());
    window.addEventListener('focus', look);
    return () => window.removeEventListener('focus', look);
  }, []);
  // The desktop app names the task of a notification that was clicked.
  useEffect(() => {
    const asked = (event: Event) => {
      const { detail } = event as CustomEvent;
      if (typeof detail === 'string') opener.current(detail);
    };
    window.addEventListener('smok:open-task', asked);
    return () => window.removeEventListener('smok:open-task', asked);
  }, []);

  const choose = useCallback(
    async (on: boolean) => {
      if (on && !desktop) {
        const answer = await Notification.requestPermission();
        setAccess(answer);
        if (answer === 'denied') setMissed(false);
        if (answer !== 'granted') return;
      }
      await api('/notifications', 'PUT', { on });
      setChosen(on);
      setMissed(false);
      if (on && !desktop)
        notify('Notifications are on', {
          body: 'Smok tells you here when it needs your answer.',
          tag: 'smok-on',
        });
    },
    [desktop],
  );
  return {
    desktop,
    access,
    on: wanted !== false && (desktop || access === 'granted'),
    /** A request came while nobody looked, and Smok may still ask to tell them next time. */
    offer: missed && !desktop && access === 'default' && wanted !== false,
    choose,
  };
}
export type Attention = ReturnType<typeof useAttention>;
