import { Activity, ArrowLeft, Cpu, KeyRound, Menu, Plug, Shield } from 'lucide-react';
import { useEffect, useMemo, useRef, type ComponentProps, type ReactNode } from 'react';
import { SettingsContext } from '@/hooks/useSettings';
import type { Data } from '@/lib/api';
import type { SettingsQueue, SettingsStatus } from '@/lib/settings-queue';
import { SettingsAccounts } from './SettingsAccounts';
import { SettingsModels } from './SettingsModels';
import { SettingsPermissions } from './SettingsPermissions';
import { SettingsSetup } from './SettingsSetup';
import { SettingsTools } from './SettingsTools';
import { Button } from './ui/button';
import './settings.css';

export type SettingsSection = 'models' | 'accounts' | 'permissions' | 'tools' | 'setup';
const sections = [
  {
    id: 'models',
    Icon: Cpu,
    title: 'Models',
    about:
      'What Smok found on this computer and through your accounts. Changes save as you make them.',
  },
  {
    id: 'accounts',
    Icon: KeyRound,
    title: 'Accounts and keys',
    about: 'Sign in with a subscription, or add an API key. Keys stay on this computer.',
  },
  {
    id: 'permissions',
    Icon: Shield,
    title: 'Permissions',
    about: 'What Smok may do in this project without asking.',
  },
  {
    id: 'tools',
    Icon: Plug,
    title: 'Tools',
    about: 'What models can use besides your files.',
  },
  {
    id: 'setup',
    Icon: Activity,
    title: 'Setup',
    about: 'Smok looks at these by itself when you open this page.',
  },
] as const;
const statusText: Record<SettingsStatus, string> = {
  idle: '',
  saving: 'Saving…',
  waiting: 'A task is running. This saves as soon as it ends.',
  saved: 'Saved',
};

export function SettingsPage({
  section,
  onSection,
  onBack,
  onSessions,
  settings,
  status,
  queue,
  report,
  notice,
  waiting,
  models,
  accounts,
  setup,
  servers,
}: {
  section: SettingsSection;
  onSection: (section: SettingsSection) => void;
  onBack: () => void;
  onSessions: () => void;
  settings: Data;
  status: SettingsStatus;
  queue: SettingsQueue;
  report: (error: unknown) => void;
  notice: ReactNode;
  /** The chat behind this page needs an answer. */
  waiting: boolean;
  models: ComponentProps<typeof SettingsModels>;
  accounts: ComponentProps<typeof SettingsAccounts>;
  setup: ComponentProps<typeof SettingsSetup>;
  servers: Data[];
}) {
  const { title, about } = sections.find((item) => item.id === section)!;
  const heading = useRef<HTMLHeadingElement>(null);
  const body = useRef<HTMLDivElement>(null);
  // Start each section at its top, and say which one it is to people who can't see it.
  useEffect(() => {
    body.current?.scrollTo({ top: 0 });
    heading.current?.focus({ preventScroll: true });
  }, [section]);
  const value = useMemo(
    () => ({
      settings,
      save: queue.save,
      run: queue.run,
      refresh: queue.refresh,
      report,
    }),
    [settings, queue, report],
  );
  return (
    <SettingsContext.Provider value={value}>
      <main className="settings-page" aria-labelledby="settings-title">
        <nav className="settings-nav" aria-label="Settings">
          <div className="settings-back">
            <Button
              className="mobile-only"
              variant="ghost"
              size="icon"
              aria-label="Open sessions"
              onClick={onSessions}
            >
              <Menu size={18} />
            </Button>
            <Button variant="ghost" onClick={onBack}>
              <ArrowLeft size={16} />
              Back to chat
            </Button>
          </div>
          {sections.map(({ id, Icon, title }) => (
            <Button
              key={id}
              variant="ghost"
              aria-current={id === section ? 'page' : undefined}
              onClick={() => onSection(id)}
            >
              <Icon size={17} aria-hidden="true" />
              {title}
            </Button>
          ))}
        </nav>
        <div className="settings-scroll" ref={body}>
          <div className="settings-content">
            {notice}
            {waiting && (
              <div className="settings-waiting" role="status">
                <span>Smok is waiting for your answer in the chat.</span>
                <Button onClick={onBack}>Answer it</Button>
              </div>
            )}
            <header>
              <h1 id="settings-title" ref={heading} tabIndex={-1}>
                {title}
              </h1>
              <p>{about}</p>
            </header>
            {section === 'models' && <SettingsModels {...models} />}
            {section === 'accounts' && <SettingsAccounts {...accounts} />}
            {section === 'permissions' && <SettingsPermissions />}
            {section === 'tools' && <SettingsTools servers={servers} />}
            {section === 'setup' && <SettingsSetup {...setup} />}
          </div>
          <p className={'settings-status status-' + status} role="status" aria-label="Saving">
            {statusText[status]}
          </p>
        </div>
      </main>
    </SettingsContext.Provider>
  );
}
