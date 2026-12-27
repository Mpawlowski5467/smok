import { useId } from 'react';
import type { Attention } from '@/hooks/useAttention';
import { Issue, useSaving } from './SettingsField';

function hint({ desktop, access }: Attention) {
  if (desktop)
    return 'For every project. If nothing appears, allow notifications for Smok in your computer’s settings.';
  if (access === 'unsupported')
    return 'This browser can’t show notifications. The name of the tab changes instead.';
  if (access === 'denied')
    return 'This browser blocks notifications from Smok. Allow them for this address in the browser’s settings. Until then only the name of the tab changes.';
  return 'For every project. The browser asks you whether Smok may do this.';
}

export function SettingsNotifications({ attention }: { attention: Attention }) {
  const id = useId();
  const { issue, perform } = useSaving();
  const { on, access, desktop, choose } = attention;
  return (
    <section aria-labelledby="notifications">
      <h2 id="notifications">Notifications</h2>
      <div className="setting-check">
        <input
          id={id}
          type="checkbox"
          checked={on}
          disabled={!desktop && (access === 'denied' || access === 'unsupported')}
          aria-describedby={`${id}-hint`}
          onChange={(event) => {
            const wanted = event.target.checked;
            void perform(() => choose(wanted));
          }}
        />
        <div>
          <label htmlFor={id}>Tell me when Smok needs an answer and I’m not looking</label>
          <div id={`${id}-hint`}>
            <p className="setting-hint">{hint(attention)}</p>
            <Issue>{issue}</Issue>
          </div>
        </div>
      </div>
    </section>
  );
}
