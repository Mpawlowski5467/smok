import { useEffect, useRef, useState, type FormEvent } from 'react';
import * as DialogPrimitive from '@radix-ui/react-dialog';
import {
  ArrowLeft,
  ArrowRight,
  Check,
  ChevronRight,
  CircleAlert,
  Folder,
  FolderOpen,
  Layers3,
  LoaderCircle,
  Plus,
  RefreshCw,
  Sparkles,
  X,
} from 'lucide-react';
import { api } from '@/lib/api';
import { saveWorkspaceForNavigation } from '@/lib/project-navigation';
import { Button } from './ui/button';
import './project-home.css';

type Project = {
  path: string;
  name: string;
  last_opened?: string;
  exists?: boolean;
  goal?: string;
  audience?: string;
  kind?: string;
  stack?: string;
  warning?: string;
};
type ProjectIndex = {
  mode: 'projects' | 'workspace';
  host: 'desktop' | 'browser';
  current: Project | null;
  recent: Project[];
  default_parent: string;
  can_choose_directory: boolean;
  warning?: string;
};
type OpenedProject = {
  project: Project;
  opened: 'current' | 'none';
  url?: string;
  error?: string;
  warning?: string;
};
type Screen = 'home' | 'open' | 'create';
type Brief = {
  name: string;
  parent: string;
  goal: string;
  audience: string;
  kind: string;
  stack: string;
};

const steps = ['A place to begin', 'The idea', 'Make it yours'];
const kinds = ['Web app', 'Desktop app', 'Mobile app', 'API / service', 'Library / tool', 'Other'];
const issueText = (error: unknown) => String(error).replace(/^Error: /, '');
const folderName = (path: string) =>
  path
    .replace(/[\\/]+$/, '')
    .split(/[\\/]/)
    .at(-1) || path;
const destination = (brief: Brief) =>
  `${brief.parent.replace(/[\\/]+$/, '')}/${brief.name.trim() || 'your-project'}`;

export function ProjectDialog({
  currentPath,
  onClose,
}: {
  currentPath: string;
  onClose: () => void;
}) {
  const returnFocus = useRef(document.activeElement as HTMLElement | null);
  return (
    <DialogPrimitive.Root open onOpenChange={(open) => !open && onClose()}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="dialog-overlay" />
        <DialogPrimitive.Content
          className="dialog-content project-dialog"
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            if (returnFocus.current?.isConnected) returnFocus.current.focus();
          }}
        >
          <div className="dialog-heading">
            <div>
              <DialogPrimitive.Title>Projects</DialogPrimitive.Title>
              <DialogPrimitive.Description>
                Switch projects, open a folder, or start something new.
              </DialogPrimitive.Description>
            </div>
            <DialogPrimitive.Close
              className="button button-icon button-ghost"
              aria-label="Close projects"
            >
              <X size={18} />
            </DialogPrimitive.Close>
          </div>
          <ProjectHome currentPath={currentPath} onClose={onClose} compact />
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

function openedDate(value?: string) {
  if (!value) return 'Ready when you are';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return 'Recently opened';
  return new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric' }).format(date);
}

export function ProjectHome({
  currentPath,
  onClose,
  compact = false,
}: {
  currentPath?: string;
  onClose?: () => void;
  compact?: boolean;
}) {
  const [data, setData] = useState<ProjectIndex>();
  const [screen, setScreen] = useState<Screen>('home');
  const [step, setStep] = useState(0);
  const [path, setPath] = useState('');
  const [brief, setBrief] = useState<Brief>({
    name: '',
    parent: '',
    goal: '',
    audience: '',
    kind: '',
    stack: '',
  });
  const [pending, setPending] = useState('');
  const [issue, setIssue] = useState('');
  const [notice, setNotice] = useState('');
  const [launch, setLaunch] = useState<OpenedProject>();
  const mounted = useRef(true);
  const busy = useRef(false);
  const revision = useRef(0);
  const heading = useRef<HTMLHeadingElement>(null);
  const errorBox = useRef<HTMLDivElement>(null);
  const initialScreen = useRef(true);
  const current = currentPath || data?.current?.path;
  const disabled = !!pending;

  const reload = async () => {
    const request = ++revision.current;
    const result = await api<ProjectIndex>('/projects');
    if (mounted.current && request === revision.current) {
      setData(result);
      setBrief((previous) => ({ ...previous, parent: previous.parent || result.default_parent }));
    }
    return result;
  };

  const perform = async (label: string, task: () => Promise<void>) => {
    if (busy.current) return;
    busy.current = true;
    setPending(label);
    setIssue('');
    setNotice('');
    try {
      await task();
    } catch (error) {
      if (mounted.current) setIssue(issueText(error));
    } finally {
      busy.current = false;
      if (mounted.current) setPending('');
    }
  };

  useEffect(() => {
    mounted.current = true;
    void perform('Loading projects', async () => {
      await reload();
    });
    return () => {
      mounted.current = false;
      revision.current += 1;
    };
  }, []);

  useEffect(() => {
    if (initialScreen.current) initialScreen.current = false;
    else heading.current?.focus();
  }, [screen, step]);

  useEffect(() => {
    if (issue) errorBox.current?.focus();
  }, [issue]);

  const changeScreen = (next: Screen) => {
    if (busy.current) return;
    setIssue('');
    setNotice('');
    setLaunch(undefined);
    setScreen(next);
  };
  const changeBrief = (key: keyof Brief, value: string) =>
    setBrief((previous) => ({ ...previous, [key]: value }));

  const chooseFolder = (purpose: 'open' | 'parent') =>
    perform('Choosing a folder', async () => {
      const result = await api<{ path: string | null }>('/projects/choose-folder', 'POST', {
        purpose,
      });
      if (!mounted.current || !result.path) return;
      if (purpose === 'open') setPath(result.path);
      else changeBrief('parent', result.path);
    });

  const open = (create = false, selectedPath = path) => {
    if (busy.current) return;
    if (!create && current === selectedPath.trim() && onClose) {
      onClose();
      return;
    }
    void perform(create ? 'Creating your project' : 'Opening your project', async () => {
      const result = await api<OpenedProject>(
        create ? '/projects/create' : '/projects/open',
        'POST',
        create
          ? Object.fromEntries(Object.entries(brief).map(([key, value]) => [key, value.trim()]))
          : { path: selectedPath.trim() },
      );
      if (!mounted.current) return;
      if (result.opened === 'current' && result.url) {
        try {
          saveWorkspaceForNavigation();
          window.location.assign(result.url);
        } catch (error) {
          setLaunch({ ...result, opened: 'none' });
          setScreen('home');
          setNotice(`${result.project.name} is ready to open.`);
          throw error;
        }
        return;
      }
      if (result.opened === 'current' && onClose) {
        onClose();
        return;
      }
      setLaunch(result.opened === 'none' ? result : undefined);
      setIssue(result.error || result.warning || result.project.warning || '');
      setNotice(
        create
          ? `${result.project.name} is ready. Your project brief is saved in PROJECT.md.`
          : `${result.project.name} ${result.opened === 'current' ? 'is open.' : 'is ready to open.'}`,
      );
      setScreen('home');
      if (create) {
        setStep(0);
        setBrief({ name: '', parent: brief.parent, goal: '', audience: '', kind: '', stack: '' });
      }
      try {
        await reload();
      } catch {
        if (mounted.current)
          setIssue(
            'Your project is ready, but the recent project list could not refresh. Try Refresh projects.',
          );
      }
    });
  };

  const submitBrief = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy.current) return;
    if (step === 0) {
      const name = brief.name.trim();
      if (!name || ['.', '..'].includes(name) || /[\\/]/.test(name)) {
        setIssue(
          'Choose a project name without slashes. Smok will create a folder with this name.',
        );
        return;
      }
      if (!brief.parent.trim()) {
        setIssue('Choose an existing parent folder for your project.');
        return;
      }
    }
    if (step === 1 && !brief.goal.trim()) {
      setIssue('Add a short description of what you want to build.');
      return;
    }
    setIssue('');
    if (step < 2) setStep((value) => value + 1);
    else open(true);
  };

  return (
    <main
      className={'project-home' + (compact ? ' project-home-compact' : '')}
      aria-label="Smok projects"
    >
      <div className="ph-grain" aria-hidden="true" />
      <div className="ph-shell">
        <header className="ph-header">
          <button
            type="button"
            className="ph-brand"
            aria-label="Smok project home"
            disabled={disabled}
            onClick={() => changeScreen('home')}
          >
            <img src="/brand/dragon_logo.png" alt="" />
            <span>
              smok<span className="ph-brand-dot">.</span>
            </span>
            <span className="ph-brand-caption">A little fire. A lot of possibility.</span>
          </button>
          {current && onClose && !compact && (
            <Button className="ph-return" variant="ghost" disabled={disabled} onClick={onClose}>
              <ArrowLeft size={15} />
              <span>Back to {folderName(current)}</span>
            </Button>
          )}
        </header>

        <div className="ph-feedback" aria-live="polite">
          {data?.warning && data.warning !== issue && (
            <div className="ph-alert" role="alert">
              <CircleAlert size={17} />
              <span>{data.warning}</span>
            </div>
          )}
          {issue && (
            <div className="ph-alert" role="alert" ref={errorBox} tabIndex={-1}>
              <CircleAlert size={17} />
              <span>{issue}</span>
              {!data && (
                <Button
                  variant="ghost"
                  disabled={disabled}
                  onClick={() =>
                    void perform('Loading projects', async () => {
                      await reload();
                    })
                  }
                >
                  Retry
                </Button>
              )}
            </div>
          )}
          {(notice || launch) && (
            <div className="ph-notice" role="status">
              <Check size={17} />
              <span>{notice || `${launch?.project.name} is ready to open.`}</span>
              {launch?.opened === 'none' && (
                <Button
                  variant="outline"
                  disabled={disabled}
                  onClick={() => open(false, launch.project.path)}
                >
                  Retry open <ArrowRight size={13} />
                </Button>
              )}
            </div>
          )}
          {pending && (
            <div className="ph-progress" role="status">
              <LoaderCircle size={15} />
              {pending}…
            </div>
          )}
        </div>

        {screen === 'home' ? (
          <>
            <section className="ph-hero">
              <div className="ph-hero-copy">
                <p className="ph-eyebrow">
                  <span /> YOUR IDEAS, AT HOME
                </p>
                <h1 ref={heading} tabIndex={-1}>
                  Good things start
                  <br />
                  with a little <em>spark.</em>
                </h1>
                <p className="ph-lede">
                  Pick up where you left off, or give your next idea a place to grow.
                </p>
              </div>
              <div className="ph-hearth" aria-hidden="true">
                <div className="ph-orbit ph-orbit-outer" />
                <div className="ph-orbit ph-orbit-inner" />
                <span className="ph-spark ph-spark-one" />
                <span className="ph-spark ph-spark-two" />
                <span className="ph-spark ph-spark-three" />
                <img src="/brand/dragon_mascot_512.png" alt="" />
                <span className="ph-hearth-label">READY TO MAKE SOMETHING</span>
              </div>
            </section>

            <section className="ph-actions" aria-label="Start a project">
              <button
                type="button"
                className="ph-action ph-action-create"
                aria-label="Create a project"
                disabled={disabled || !data}
                onClick={() => changeScreen('create')}
              >
                <span className="ph-action-icon">
                  <Plus size={22} />
                </span>
                <span className="ph-action-copy">
                  <strong>Create a project</strong>
                  <span>A fresh folder. A clear idea. Your next chapter.</span>
                </span>
                <ArrowRight size={19} />
              </button>
              <button
                type="button"
                className="ph-action"
                aria-label="Open folder"
                disabled={disabled || !data}
                onClick={() => changeScreen('open')}
              >
                <span className="ph-action-icon">
                  <FolderOpen size={22} />
                </span>
                <span className="ph-action-copy">
                  <strong>Open folder</strong>
                  <span>Bring an existing project into Smok.</span>
                </span>
                <ArrowRight size={19} />
              </button>
            </section>

            <section className="ph-recents" aria-labelledby="ph-recent-heading">
              <div className="ph-section-heading">
                <div>
                  <h2 id="ph-recent-heading">Your projects</h2>
                  <p>Room for more than one good idea.</p>
                </div>
                <Button
                  variant="ghost"
                  aria-label="Refresh projects"
                  title="Refresh projects"
                  disabled={disabled}
                  onClick={() =>
                    void perform('Refreshing projects', async () => {
                      await reload();
                    })
                  }
                >
                  <RefreshCw size={15} />
                </Button>
              </div>
              {!!data?.recent.length ? (
                <div className="ph-project-grid">
                  {data.recent.map((project, index) => (
                    <article
                      className={
                        'ph-project' + (project.path === current ? ' ph-project-current' : '')
                      }
                      key={project.path}
                    >
                      <button
                        type="button"
                        className="ph-project-open"
                        disabled={disabled || project.exists === false}
                        aria-label={`Open ${project.name}`}
                        onClick={() => open(false, project.path)}
                      >
                        <span className={`ph-folder ph-folder-${index % 3}`}>
                          <Folder size={21} />
                        </span>
                        <span className="ph-project-info">
                          <span className="ph-project-title">
                            {project.name}
                            {project.path === current && (
                              <span className="ph-current-badge">CURRENT</span>
                            )}
                          </span>
                          <span className="ph-project-path" title={project.path}>
                            {project.path}
                          </span>
                          <span className="ph-project-meta">
                            {project.exists === false
                              ? 'Folder unavailable'
                              : project.kind || 'Project'}
                            <span>·</span>
                            {openedDate(project.last_opened)}
                          </span>
                        </span>
                        <ChevronRight size={16} className="ph-project-arrow" />
                      </button>
                      <button
                        type="button"
                        className="ph-forget"
                        title="Remove from recents"
                        aria-label={`Remove ${project.name} from recents`}
                        disabled={disabled}
                        onClick={() =>
                          void perform('Updating recent projects', async () => {
                            await api('/projects/forget', 'POST', { path: project.path });
                            await reload();
                            if (mounted.current)
                              setNotice(
                                `${project.name} was removed from recents. Its files are unchanged.`,
                              );
                          })
                        }
                      >
                        <X size={13} />
                      </button>
                    </article>
                  ))}
                </div>
              ) : (
                <div className="ph-empty">
                  <span>
                    <Folder size={22} />
                  </span>
                  <div>
                    <strong>
                      {data ? 'Your first project belongs here.' : 'Finding your projects…'}
                    </strong>
                    <p>
                      {data
                        ? 'Create something new or open a folder. Smok will remember it for next time.'
                        : 'Your recent work will appear in a moment.'}
                    </p>
                  </div>
                </div>
              )}
            </section>
          </>
        ) : (
          <section className="ph-flow">
            <aside className="ph-flow-aside">
              <button
                type="button"
                className="ph-back"
                disabled={disabled}
                onClick={() => changeScreen('home')}
              >
                <ArrowLeft size={15} /> All projects
              </button>
              <p className="ph-eyebrow">
                {screen === 'create' ? 'FROM A SMALL BEGINNING' : 'WELCOME BACK'}
              </p>
              <h1>
                {screen === 'create' ? (
                  <>
                    Every great project
                    <br />
                    starts <em>somewhere.</em>
                  </>
                ) : (
                  <>
                    Make yourself
                    <br />
                    <em>at home.</em>
                  </>
                )}
              </h1>
              <p>
                {screen === 'create'
                  ? 'A few details now give Smok the context to help you build what you have in mind.'
                  : 'Open a project folder to work with its files, conversations, and workspace tools.'}
              </p>
              {screen === 'create' && (
                <ol className="ph-steps" aria-label="Project setup progress">
                  {steps.map((label, index) => (
                    <li
                      key={label}
                      className={index === step ? 'is-current' : index < step ? 'is-complete' : ''}
                      aria-current={index === step ? 'step' : undefined}
                    >
                      <span>
                        {index < step ? <Check size={13} /> : String(index + 1).padStart(2, '0')}
                      </span>
                      {label}
                    </li>
                  ))}
                </ol>
              )}
              <div className="ph-flow-dragon" aria-hidden="true">
                <img src="/brand/dragon_cli.png" alt="" />
                <span>Small steps. Good company.</span>
              </div>
            </aside>

            {screen === 'open' ? (
              <form
                className="ph-form"
                onSubmit={(event) => {
                  event.preventDefault();
                  if (path.trim()) open();
                }}
              >
                <span className="ph-form-icon">
                  <FolderOpen size={24} />
                </span>
                <h2 ref={heading} tabIndex={-1}>
                  Open an existing project
                </h2>
                <p className="ph-form-intro">Choose the folder you want to work in.</p>
                <label>
                  Project folder
                  <div className="ph-path-field">
                    <input
                      aria-label="Project folder"
                      value={path}
                      onChange={(event) => setPath(event.target.value)}
                      placeholder={
                        data?.default_parent
                          ? `${data.default_parent}/my-project`
                          : '/path/to/my-project'
                      }
                      maxLength={4096}
                      required
                      autoComplete="off"
                      spellCheck={false}
                      disabled={disabled}
                    />
                    {data?.can_choose_directory && (
                      <Button
                        type="button"
                        variant="outline"
                        disabled={disabled}
                        onClick={() => void chooseFolder('open')}
                      >
                        Browse…
                      </Button>
                    )}
                  </div>
                </label>
                {!data?.can_choose_directory && (
                  <p className="ph-field-note">
                    Enter the full path to a folder on the computer running Smok.
                  </p>
                )}
                <div className="ph-plain-note">
                  <Layers3 size={17} />
                  <span>
                    Switch projects here whenever you need. Your other projects keep their
                    conversations and work in progress.
                  </span>
                </div>
                <div className="ph-form-footer">
                  <Button
                    type="button"
                    variant="ghost"
                    disabled={disabled}
                    onClick={() => changeScreen('home')}
                  >
                    Cancel
                  </Button>
                  <Button type="submit" disabled={disabled || !path.trim()}>
                    Open project <ArrowRight size={15} />
                  </Button>
                </div>
              </form>
            ) : (
              <form className="ph-form" onSubmit={submitBrief}>
                <div className="ph-form-topline">
                  <span className="ph-form-icon">
                    {step === 0 ? (
                      <Folder size={23} />
                    ) : step === 1 ? (
                      <Sparkles size={23} />
                    ) : (
                      <Layers3 size={23} />
                    )}
                  </span>
                  <span>STEP {step + 1} OF 3</span>
                </div>
                <h2 ref={heading} tabIndex={-1}>
                  {step === 0
                    ? 'Give it a home.'
                    : step === 1
                      ? 'Tell us about the idea.'
                      : 'A little more direction.'}
                </h2>
                <p className="ph-form-intro">
                  {step === 0
                    ? 'Start with a name and a place for your files.'
                    : step === 1
                      ? 'Plain language is perfect. You can refine the details later.'
                      : 'Share your preferences, or leave room to explore.'}
                </p>
                {step === 0 && (
                  <>
                    <label>
                      Project name
                      <input
                        value={brief.name}
                        onChange={(event) => changeBrief('name', event.target.value)}
                        placeholder="My next great idea"
                        maxLength={80}
                        required
                        autoComplete="off"
                        disabled={disabled}
                      />
                    </label>
                    <label>
                      Parent folder
                      <div className="ph-path-field">
                        <input
                          aria-label="Parent folder"
                          value={brief.parent}
                          onChange={(event) => changeBrief('parent', event.target.value)}
                          placeholder="/path/to/projects"
                          maxLength={4096}
                          required
                          autoComplete="off"
                          spellCheck={false}
                          disabled={disabled}
                        />
                        {data?.can_choose_directory && (
                          <Button
                            type="button"
                            variant="outline"
                            disabled={disabled}
                            onClick={() => void chooseFolder('parent')}
                          >
                            Browse…
                          </Button>
                        )}
                      </div>
                    </label>
                    <div className="ph-destination">
                      <span>YOUR NEW PROJECT FOLDER</span>
                      <code>{destination(brief)}</code>
                    </div>
                  </>
                )}
                {step === 1 && (
                  <>
                    <label>
                      What are you building?
                      <textarea
                        aria-label="What are you building?"
                        value={brief.goal}
                        onChange={(event) => changeBrief('goal', event.target.value)}
                        placeholder="A simple way to…"
                        maxLength={4000}
                        rows={4}
                        required
                        disabled={disabled}
                      />
                    </label>
                    <label>
                      Who is it for? <span className="ph-optional">Optional</span>
                      <input
                        aria-label="Who is it for?"
                        value={brief.audience}
                        onChange={(event) => changeBrief('audience', event.target.value)}
                        placeholder="My team, independent makers, just me…"
                        maxLength={1000}
                        disabled={disabled}
                      />
                    </label>
                  </>
                )}
                {step === 2 && (
                  <>
                    <label>
                      Project type <span className="ph-optional">Optional</span>
                      <select
                        aria-label="Project type"
                        value={brief.kind}
                        onChange={(event) => changeBrief('kind', event.target.value)}
                        disabled={disabled}
                      >
                        <option value="">Still exploring</option>
                        {kinds.map((kind) => (
                          <option key={kind}>{kind}</option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Preferred stack <span className="ph-optional">Optional</span>
                      <input
                        aria-label="Preferred stack"
                        value={brief.stack}
                        onChange={(event) => changeBrief('stack', event.target.value)}
                        placeholder="Any tools or languages you have in mind"
                        maxLength={200}
                        disabled={disabled}
                      />
                    </label>
                    <div className="ph-brief-preview">
                      <span className="ph-eyebrow">YOUR STARTING POINT</span>
                      <strong>{brief.name}</strong>
                      <p>{brief.goal}</p>
                      {brief.audience && (
                        <p className="ph-preview-audience">For {brief.audience}</p>
                      )}
                      <code>{destination(brief)}</code>
                    </div>
                    <p className="ph-field-note">
                      Smok will create the folder and save your brief in PROJECT.md. You choose when
                      to ask a model to start building.
                    </p>
                  </>
                )}
                <div className="ph-form-footer">
                  <Button
                    type="button"
                    variant="ghost"
                    disabled={disabled}
                    onClick={() => {
                      setIssue('');
                      if (step > 0) setStep((value) => value - 1);
                      else changeScreen('home');
                    }}
                  >
                    {step > 0 ? (
                      <>
                        <ArrowLeft size={14} /> Back
                      </>
                    ) : (
                      'Cancel'
                    )}
                  </Button>
                  <Button type="submit" disabled={disabled}>
                    {step === 2 ? 'Create project' : 'Continue'}
                    <ArrowRight size={15} />
                  </Button>
                </div>
              </form>
            )}
          </section>
        )}
        <footer className="ph-footer">
          <span className="ph-footer-mark">
            <span /> YOUR WORK. YOUR WORKSPACE.
          </span>
          <span>One place to start. Space to keep going.</span>
        </footer>
      </div>
    </main>
  );
}
