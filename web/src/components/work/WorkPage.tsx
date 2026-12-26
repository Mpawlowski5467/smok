import { useCallback, useEffect, useMemo, useRef, type ReactNode, type Ref } from 'react';
import { ArrowLeft, Menu, PanelRightClose, PanelRightOpen, Square } from 'lucide-react';
import type { Data, SessionView, SmokEvent } from '@/lib/api';
import { useWork, type Step } from '@/hooks/useProjectWork';
import { Issue } from '../SettingsField';
import { Button } from '../ui/button';
import { CompareModels } from './CompareModels';
import { Experiments } from './Experiments';
import { HandOff } from './HandOff';
import { SecondOpinion } from './SecondOpinion';
import { Tasks } from './Tasks';
import '../settings.css';
import '../review.css';
import './work.css';

const pages = {
  compare: {
    title: 'Compare two models',
    about:
      'Each model works on the same task in its own copy, and both run the same check. Your files stay as they are until you pick one.',
  },
  opinion: {
    title: 'Get a second opinion',
    about: 'Ask another model what it thinks. It can’t change any files.',
  },
  experiment: {
    title: 'Run an experiment',
    about: 'Find something out before you change anything. Each experiment works in a copy.',
  },
  handoff: {
    title: 'Hand off',
    about:
      'Continue this work in Codex, Claude Code or another model. You read the exact message before it goes anywhere.',
  },
  tasks: {
    title: 'Tasks and notes',
    about: 'What there is to do in this project, and what Smok should keep in mind while doing it.',
  },
} as const;
export type WorkPageName = keyof typeof pages;
export type WorkTarget = {
  page: WorkPageName;
  /** A comparison, or an experiment that should be in view. */
  id?: string;
};

/** What the pages need from the chat they belong to. */
export type WorkChat = {
  view: SessionView;
  models: Data[];
  sessions: Data[];
  /** The chat is open here and nothing is running in it. */
  idle: boolean;
  /** Starts one of the chat's own actions. Fails with the reason if it can't start. */
  act: (action: string, data?: Data) => Promise<void>;
  /** Starts something in the background that belongs to this chat. */
  launch: (path: string, data: Data) => Promise<Data>;
  open: (target: WorkTarget) => void;
  select: (id: string) => unknown;
  /** Back to the conversation. */
  back: () => void;
};

/** What a page needs before it can do its work, with the one step that gets there. */
export function Needs({
  chat,
  build = false,
  onBuild,
}: {
  chat: WorkChat;
  /** Its work runs commands or changes copies, which Plan does not allow. */
  build?: boolean;
  onBuild: () => void;
}) {
  if (chat.idle && build && chat.view.state?.mode === 'plan')
    return (
      <div className="work-needs" role="status">
        <span>This chat is set to Plan, where nothing may run or change files.</span>
        <Button variant="outline" onClick={onBuild}>
          Switch to Build
        </Button>
      </div>
    );
  return null;
}

export function StepStatus({ step }: { step: Step }) {
  return (
    <>
      <Issue>{step.issue}</Issue>
      <p role="status" className="work-step">
        {step.pending ? step.pending + '…' : step.notice}
      </p>
    </>
  );
}

/** A page over the chat, which keeps its place underneath. The Review panel stays beside it. */
export function WorkPage({
  target,
  events,
  notice,
  asks,
  reviewOpen,
  reviewButton,
  onReview,
  onSessions,
  onResume,
  onStop,
  onBuild,
  view,
  models,
  sessions,
  idle,
  act,
  launch,
  open,
  select,
  back,
}: WorkChat & {
  target: WorkTarget;
  events: SmokEvent[];
  notice: ReactNode;
  /** Anything waiting for an answer, so it can be answered without leaving. */
  asks: ReactNode;
  reviewOpen: boolean;
  reviewButton: Ref<HTMLButtonElement>;
  onReview: () => void;
  onSessions: () => void;
  onResume: () => void;
  onStop: () => void;
  onBuild: () => void;
}) {
  const { snapshot, issue, refresh } = useWork();
  const { title, about } = pages[target.page];
  const heading = useRef<HTMLHeadingElement>(null);
  const body = useRef<HTMLDivElement>(null);
  useEffect(() => {
    body.current?.scrollTo({ top: 0 });
    heading.current?.focus({ preventScroll: true });
  }, [target.page]);
  // The same object until something in it changes, unlike the events, so that a page
  // that doesn't read those is not drawn again for each word of an answer.
  const chat = useMemo<WorkChat>(
    () => ({ view, models, sessions, idle, act, launch, open, select, back }),
    [view, models, sessions, idle, act, launch, open, select, back],
  );
  const build = useRef(onBuild);
  useEffect(() => {
    build.current = onBuild;
  });
  const props = { chat, onBuild: useCallback(() => build.current(), []) };
  return (
    <main className="work-page settings-page" aria-labelledby="work-title">
      <div className="work-top">
        <Button
          className="mobile-only"
          variant="ghost"
          size="icon"
          aria-label="Open sessions"
          onClick={onSessions}
        >
          <Menu size={18} />
        </Button>
        <Button variant="ghost" onClick={back}>
          <ArrowLeft size={16} />
          Back to chat
        </Button>
        {view.busy && view.owned && (
          <Button variant="outline" className="work-stop" onClick={onStop}>
            <Square size={13} aria-hidden="true" />
            Stop
          </Button>
        )}
        <Button
          ref={reviewButton}
          variant="ghost"
          className="work-review"
          aria-expanded={reviewOpen}
          onClick={onReview}
        >
          {reviewOpen ? <PanelRightClose size={17} /> : <PanelRightOpen size={17} />}
          Review
        </Button>
      </div>
      <div className="settings-scroll" ref={body}>
        <div className="settings-content">
          {notice}
          <header>
            <h1 id="work-title" ref={heading} tabIndex={-1}>
              {title}
            </h1>
            <p>{about}</p>
          </header>
          {!view.owned && (
            <div className="work-needs" role="status">
              <span>
                You are looking at a saved chat.{' '}
                {target.page === 'tasks'
                  ? 'Open it to continue a task from here.'
                  : 'Open it to start something here.'}
              </span>
              <Button variant="outline" onClick={onResume}>
                Open this chat
              </Button>
            </div>
          )}
          {target.page === 'compare' ? (
            <CompareModels {...props} events={events} id={target.id} />
          ) : !snapshot ? (
            <>
              {issue ? (
                <>
                  <Issue>{issue}</Issue>
                  <div className="settings-buttons">
                    <Button variant="outline" onClick={() => void refresh()}>
                      Try again
                    </Button>
                  </div>
                </>
              ) : (
                <p role="status">Reading this project’s record…</p>
              )}
            </>
          ) : target.page === 'opinion' ? (
            <SecondOpinion {...props} events={events} snapshot={snapshot} />
          ) : target.page === 'experiment' ? (
            <Experiments {...props} snapshot={snapshot} shown={target.id} />
          ) : target.page === 'handoff' ? (
            <HandOff {...props} snapshot={snapshot} />
          ) : (
            <Tasks {...props} snapshot={snapshot} />
          )}
        </div>
      </div>
      {asks && <div className="work-asks">{asks}</div>}
    </main>
  );
}
