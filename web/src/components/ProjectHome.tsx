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
  LoaderCircle,
  Plus,
  RefreshCw,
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

const steps = ['Name and place', 'What it is for', 'What you already know'];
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
                Go to another project, open a folder or create one.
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
      <div className="ph-shell">
        <header className="ph-header">
          <button
            type="button"
            className="ph-brand"
            aria-label="Smok project home"
            disabled={disabled}
            onClick={() => changeScreen('home')}
          >
            Smok
          </button>
          {current && onClose && !compact && (
            <Button className="ph-return" variant="ghost" disabled={disabled} onClick={onClose}>
              <ArrowLeft size={16} />
              <span>Back to {folderName(current)}</span>
            </Button>
          )}
        </header>

        <div className="ph-feedback" aria-live="polite">
          {data?.warning && data.warning !== issue && (
            <div className="ph-alert" role="alert">
              <CircleAlert size={18} />
              <span>{data.warning}</span>
            </div>
          )}
          {issue && (
            <div className="ph-alert" role="alert" ref={errorBox} tabIndex={-1}>
              <CircleAlert size={18} />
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
                  Try again
                </Button>
              )}
            </div>
          )}
          {(notice || launch) && (
            <div className="ph-notice" role="status">
              <Check size={18} />
              <span>{notice || `${launch?.project.name} is ready to open.`}</span>
              {launch?.opened === 'none' && (
                <Button
                  variant="outline"
                  disabled={disabled}
                  onClick={() => open(false, launch.project.path)}
                >
                  Open it again <ArrowRight size={16} />
                </Button>
              )}
            </div>
          )}
          {pending && (
            <div className="ph-progress" role="status">
              <LoaderCircle size={16} />
              {pending}…
            </div>
          )}
        </div>

        {screen === 'home' ? (
          <>
            <section className="ph-hero">
              <img src="/brand/dragon_mascot_512.png" alt="" />
              <h1 ref={heading} tabIndex={-1}>
                Which project?
              </h1>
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
                  <span>A new folder, with a few words about what it is for</span>
                </span>
                <ArrowRight size={18} />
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
                  <span>A project that is already on this computer</span>
                </span>
                <ArrowRight size={18} />
              </button>
            </section>

            <section className="ph-recents" aria-labelledby="ph-recent-heading">
              <div className="ph-section-heading">
                <h2 id="ph-recent-heading">Your projects</h2>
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
                  <RefreshCw size={16} />
                </Button>
              </div>
              {data?.recent.length ? (
                <div className="ph-project-grid">
                  {data.recent.map((project) => (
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
                        <Folder size={20} aria-hidden="true" />
                        <span className="ph-project-info">
                          <span className="ph-project-title">
                            {project.name}
                            {project.path === current && (
                              <span className="ph-current-badge">Open now</span>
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
                        <X size={16} />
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
                    <strong>{data ? 'No projects yet' : 'Looking for your projects…'}</strong>
                    <p>
                      {data
                        ? 'Create one or open a folder. It is listed here from then on.'
                        : 'This takes a moment.'}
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
                <ArrowLeft size={16} /> All projects
              </button>
              <h1>{screen === 'create' ? 'Create a project' : 'Open a folder'}</h1>
              <p>
                {screen === 'create'
                  ? 'A few words now help Smok build what you have in mind.'
                  : 'Smok works with the files in it and keeps its tasks and notes there.'}
              </p>
              {screen === 'create' && (
                <ol className="ph-steps" aria-label="Project setup progress">
                  {steps.map((label, index) => (
                    <li
                      key={label}
                      className={index === step ? 'is-current' : index < step ? 'is-complete' : ''}
                      aria-current={index === step ? 'step' : undefined}
                    >
                      <span>{index < step ? <Check size={16} /> : index + 1}</span>
                      {label}
                    </li>
                  ))}
                </ol>
              )}
            </aside>

            {screen === 'open' ? (
              <form
                className="ph-form"
                onSubmit={(event) => {
                  event.preventDefault();
                  if (path.trim()) open();
                }}
              >
                <h2 ref={heading} tabIndex={-1}>
                  Which folder?
                </h2>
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
                    Open project <ArrowRight size={16} />
                  </Button>
                </div>
              </form>
            ) : (
              <form className="ph-form" onSubmit={submitBrief}>
                <p className="ph-field-note">Step {step + 1} of 3</p>
                <h2 ref={heading} tabIndex={-1}>
                  {step === 0
                    ? 'Name and place'
                    : step === 1
                      ? 'What is it for?'
                      : 'Anything you already know'}
                </h2>
                <p className="ph-form-intro">
                  {step === 0
                    ? 'Smok makes a new folder for it.'
                    : step === 1
                      ? 'Plain words are fine. You can change them later.'
                      : 'You can leave both open.'}
                </p>
                {step === 0 && (
                  <>
                    <label>
                      Project name
                      <input
                        value={brief.name}
                        onChange={(event) => changeBrief('name', event.target.value)}
                        placeholder="My project"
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
                      <span>The new folder</span>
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
                        <option value="">Not decided yet</option>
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
                      <strong>{brief.name}</strong>
                      <p>{brief.goal}</p>
                      {brief.audience && (
                        <p className="ph-preview-audience">For {brief.audience}</p>
                      )}
                      <code>{destination(brief)}</code>
                    </div>
                    <p className="ph-field-note">
                      Smok makes the folder and saves this in PROJECT.md. No model starts until you
                      ask for something.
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
                        <ArrowLeft size={16} /> Back
                      </>
                    ) : (
                      'Cancel'
                    )}
                  </Button>
                  <Button type="submit" disabled={disabled}>
                    {step === 2 ? 'Create project' : 'Continue'}
                    <ArrowRight size={16} />
                  </Button>
                </div>
              </form>
            )}
          </section>
        )}
      </div>
    </main>
  );
}
