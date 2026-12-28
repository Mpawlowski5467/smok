import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { ArrowUpRight, Check, GitBranch, LoaderCircle, RefreshCw } from 'lucide-react';
import { Button } from './ui/button';
import { changedFiles, FileChange } from './DiffView';
import { useDraft, useStep } from '@/hooks/useProjectWork';
import { api, type Data, type SmokEvent, type VerificationReport } from '@/lib/api';
import type { DiffFile } from '@/lib/diff';
import {
  branchName,
  draftBody,
  draftMessage,
  standingChecks,
  taskFiles,
  type GitFile,
  type GitReady,
  type GitView,
  type PullRequestPlace,
} from '@/lib/git';
import { plural } from '@/lib/work';
import './git-steps.css';

type StepName = 'commit' | 'push' | 'pull-request';
type Draft = {
  picked?: string[];
  message?: string;
  onNew?: boolean;
  branch?: string;
  target?: string;
  base?: string;
  title?: string;
  body?: string;
  draft?: boolean;
};
const reason = (error: unknown) => String(error).replace(/^Error: /, '');

/** What went wrong in a sentence, and below it what the program itself printed. */
function Problem({ text }: { text: string }) {
  const [words, ...output] = text.split('\n\n');
  return (
    <div role="alert" className="git-problem">
      <p className="text-danger">{words}</p>
      {!!output.length && <pre>{output.join('\n\n')}</pre>}
    </div>
  );
}

function FileRow({
  file,
  diff,
  picked,
  disabled,
  onPick,
}: {
  file: GitFile;
  diff?: DiffFile;
  picked: boolean;
  disabled: boolean;
  onPick: (picked: boolean) => void;
}) {
  const remark =
    file.obstacle ||
    [
      file.secret && 'The name suggests that it holds a password or a key.',
      file.partly_staged && 'You staged only a part of it. The whole file would be committed.',
    ]
      .filter(Boolean)
      .join(' ');
  return (
    <li>
      <input
        type="checkbox"
        aria-label={`Commit ${file.path}`}
        checked={picked}
        disabled={disabled || !file.id}
        onChange={(event) => onPick(event.target.checked)}
      />
      <div>
        <FileChange
          open={false}
          file={{
            ...(diff || {
              path: file.path,
              added: 0,
              removed: 0,
              sections: [],
              notes: ['No text preview for this file.'],
            }),
            state:
              file.change === 'added'
                ? 'created'
                : file.change === 'deleted'
                  ? 'deleted'
                  : 'changed',
          }}
        />
        {remark && <p className={file.secret ? 'git-warning' : 'muted'}>{remark}</p>}
      </div>
    </li>
  );
}

function Files({
  name,
  files,
  diffs,
  picked,
  disabled,
  onPick,
}: {
  name: string;
  files: GitFile[];
  diffs: Map<string, DiffFile>;
  picked: Set<string>;
  disabled: boolean;
  onPick: (paths: string[], picked: boolean) => void;
}) {
  const able = files.filter((file) => file.id);
  const chosen = able.filter((file) => picked.has(file.path)).length;
  if (!files.length) return null;
  return (
    <div role="group" aria-label={name}>
      <label className="check git-files-heading">
        <input
          type="checkbox"
          checked={!!chosen && chosen === able.length}
          ref={(box) => {
            if (box) box.indeterminate = !!chosen && chosen < able.length;
          }}
          disabled={disabled || !able.length}
          onChange={() =>
            onPick(
              able.map((file) => file.path),
              chosen < able.length,
            )
          }
        />
        {name} ({files.length})
      </label>
      <ul className="git-files">
        {files.map((file) => (
          <FileRow
            key={file.path}
            file={file}
            diff={diffs.get(file.path)}
            picked={picked.has(file.path)}
            disabled={disabled}
            onPick={(value) => onPick([file.path], value)}
          />
        ))}
      </ul>
    </div>
  );
}

function Commits({ commits, count }: { commits: GitReady['remote']['commits']; count: number }) {
  if (!commits?.length) return null;
  return (
    <ul className="git-commits">
      {commits.slice(0, 10).map((commit) => (
        <li key={commit.id}>
          <code>{commit.id.slice(0, 7)}</code> {commit.subject}
        </li>
      ))}
      {count > 10 && <li className="muted">and {count - 10} more</li>}
    </ul>
  );
}

function Step({
  number,
  name,
  done,
  children,
}: {
  number: number;
  name: string;
  done: boolean;
  children: ReactNode;
}) {
  return (
    <section className="git-step" aria-label={name}>
      <h3>
        <span className={'git-number' + (done ? ' git-done' : '')}>
          {done ? <Check size={14} role="img" aria-label="Done" /> : number}
        </span>
        {name}
      </h3>
      {children}
    </section>
  );
}

/**
 * From changed files to a pull request in three steps. Everything on screen is read from
 * the repository, so work done in a terminal shows as well. Each button does the one thing
 * it names, and the server refuses it if what is shown here is no longer true.
 */
export function GitSteps({
  id,
  title,
  busy,
  editable,
  events,
  report,
  onChanged,
}: {
  id: string;
  title: string;
  busy: boolean;
  editable: boolean;
  events: SmokEvent[];
  report?: VerificationReport;
  /** Files may have changed, because a commit hook can do that. */
  onChanged: () => void;
}) {
  const path = `/sessions/${id}/git`;
  const [view, setView] = useState<GitView>();
  const [unread, setUnread] = useState('');
  const [reading, setReading] = useState(false);
  const [place, setPlace] = useState<{ key: string; value?: PullRequestPlace; error?: string }>();
  const [at, setAt] = useState<StepName>();
  const [draft, change] = useDraft<Draft>(`${id}:git`, {});
  const step = useStep();
  const request = useRef(0);

  const load = useCallback(async () => {
    const sequence = ++request.current;
    setReading(true);
    try {
      const value = await api<GitView>(path);
      if (sequence !== request.current) return;
      setView(value);
      setUnread('');
    } catch (error) {
      if (sequence === request.current) setUnread(reason(error));
    } finally {
      if (sequence === request.current) setReading(false);
    }
  }, [path]);
  useEffect(() => {
    if (busy) return;
    void load();
    const again = () => void load();
    window.addEventListener('focus', again);
    return () => {
      window.removeEventListener('focus', again);
      request.current += 1;
    };
  }, [busy, load]);

  const git = view?.state === 'ready' ? view : undefined;
  const remote = git?.remote;
  // GitHub is asked only about a branch that is there, and again when it has changed.
  const key =
    git?.branch && remote?.name && remote.exists
      ? [remote.url, git.branch, git.head, remote.ahead].join()
      : '';
  const ask = useCallback(
    async (about: string) => {
      setPlace({ key: about });
      try {
        const value = await api<PullRequestPlace>(path + '/pull-request');
        setPlace((last) => (last?.key === about ? { key: about, value } : last));
      } catch (error) {
        const words = reason(error);
        setPlace((last) => (last?.key === about ? { key: about, error: words } : last));
      }
    },
    [path],
  );
  useEffect(() => {
    if (key) void ask(key);
  }, [key, ask]);

  const diffs = useMemo(
    () => new Map(changedFiles(git?.diff || '', []).map((file) => [file.path, file])),
    [git?.diff],
  );
  const own = useMemo(() => taskFiles(report), [report]);

  if (busy && !step.pending)
    return (
      <p className="review-empty" role="status">
        <strong>Smok is working</strong>
        You can commit when it finishes.
      </p>
    );
  if (!git)
    return (
      <section>
        {unread ? (
          <Problem text={unread} />
        ) : !view ? (
          <p role="status" className="muted">
            Reading the repository…
          </p>
        ) : (
          <Problem text={'message' in view ? view.message : ''} />
        )}
        {view && 'can_initialize' in view && view.can_initialize && (
          <>
            <p className="muted">
              Setting it up makes a hidden .git folder here. It does not commit or send anything.
            </p>
            <Button
              disabled={!editable || !!step.pending}
              onClick={() =>
                void step.perform('Setting up Git', async () => {
                  await api('/project/git', 'POST');
                  await load();
                })
              }
            >
              Set up Git for this project
            </Button>
          </>
        )}
        {step.issue && <Problem text={step.issue} />}
      </section>
    );

  const locked = !editable || !!step.pending;
  const perform = async (
    name: StepName,
    words: string,
    body: object,
    after?: (result: Data) => void,
  ) => {
    setAt(name);
    await step.perform(words, async () => {
      try {
        const result = await api<Data>(`${path}/${name}`, 'POST', body);
        after?.(result);
      } finally {
        // Also after a refusal: it usually means that something here is out of date.
        await load();
        if (name === 'commit') onChanged();
      }
    });
  };
  const outcome = (name: StepName) =>
    at === name && (
      <>
        {step.issue && <Problem text={step.issue} />}
        {step.pending && (
          <div className="button-row git-running" role="status">
            <LoaderCircle size={16} className="state-working" aria-hidden="true" />
            {step.pending}…
            <Button
              size="sm"
              variant="outline"
              onClick={() => void api(path + '/stop', 'POST').catch(() => undefined)}
            >
              Stop
            </Button>
          </div>
        )}
      </>
    );

  const first = !git.head;
  const picked = new Set(
    git.files
      .filter((file) =>
        draft.picked
          ? file.id && draft.picked.includes(file.path)
          : file.id && !file.secret && own.has(file.path),
      )
      .map((file) => file.path),
  );
  const pick = (paths: string[], value: boolean) => {
    const next = new Set(picked);
    for (const name of paths)
      if (value) next.add(name);
      else next.delete(name);
    change({ picked: [...next] });
  };
  const message = draft.message ?? draftMessage(events, title);
  // Others work from the main branch, so a change to it starts on one of its own.
  const onNew =
    !first &&
    (!git.branch || (draft.onNew ?? (git.branch === git.default_branch && !!remote?.name)));
  const newBranch = draft.branch ?? branchName(message);
  const where = onNew ? newBranch.trim() : git.branch;
  const hooks = git.hooks.filter((name) => name !== 'pre-push');
  const inTask = git.files.filter((file) => own.has(file.path));
  const others = git.files.filter((file) => !own.has(file.path));

  const commitStep = (
    <Step number={1} name="Commit" done={!git.files.length && !!git.last_commit}>
      {git.files.length ? (
        git.unfinished ? (
          <p>Git is in the middle of {git.unfinished}. Finish it in a terminal first.</p>
        ) : (
          <form
            onSubmit={(event) => {
              event.preventDefault();
              void perform(
                'commit',
                'Making the commit',
                {
                  head: git.head,
                  branch: git.branch,
                  new_branch: onNew ? where : null,
                  files: git.files
                    .filter((file) => picked.has(file.path))
                    .map((file) => ({ path: file.path, id: file.id })),
                  message,
                },
                () =>
                  change({
                    picked: undefined,
                    message: undefined,
                    branch: undefined,
                    onNew: undefined,
                    // Written before this commit, so they would not mention it.
                    title: undefined,
                    body: undefined,
                  }),
              );
            }}
          >
            <Files
              name="Changed in this task"
              files={inTask}
              diffs={diffs}
              picked={picked}
              disabled={locked}
              onPick={pick}
            />
            <Files
              name={inTask.length ? 'Other changes in the project' : 'Changes in the project'}
              files={others}
              diffs={diffs}
              picked={picked}
              disabled={locked}
              onPick={pick}
            />
            {git.diff_truncated && (
              <p className="muted">There are too many changes to show the text of them all.</p>
            )}
            {git.more_files > 0 && (
              <p className="muted">
                {plural(git.more_files, 'more file')} changed. Commit them in a terminal.
              </p>
            )}
            {!first && (
              <fieldset disabled={locked}>
                <legend>Where</legend>
                {git.branch && (
                  <label className="check">
                    <input
                      type="radio"
                      name="git-where"
                      checked={!onNew}
                      onChange={() => change({ onNew: false })}
                    />
                    <span>
                      On <code>{git.branch}</code>
                      {git.branch === git.default_branch && ', the main branch'}
                    </span>
                  </label>
                )}
                <label className="check">
                  <input
                    type="radio"
                    name="git-where"
                    checked={onNew}
                    onChange={() => change({ onNew: true })}
                  />
                  On a new branch
                </label>
                {onNew && (
                  <input
                    aria-label="Name of the new branch"
                    value={newBranch}
                    maxLength={200}
                    spellCheck={false}
                    onChange={(event) => change({ branch: event.target.value })}
                  />
                )}
              </fieldset>
            )}
            <label>
              Message
              <textarea
                rows={3}
                value={message}
                maxLength={20000}
                disabled={locked}
                onChange={(event) => change({ message: event.target.value })}
              />
            </label>
            <p className="muted">
              {git.author ? `The author is ${git.author}.` : 'Git does not know your name yet.'}
              {hooks.length > 0 &&
                ` This project’s own ${hooks.join(' and ')} ${hooks.length > 1 ? 'hooks run' : 'hook runs'} first.`}
            </p>
            <Button disabled={locked || !picked.size || !message.trim() || !where}>
              {picked.size
                ? `Commit ${plural(picked.size, 'file')} to ${where || '…'}`
                : 'Choose files to commit'}
            </Button>
          </form>
        )
      ) : (
        <p className="muted">
          {git.last_commit ? (
            <>
              Everything is committed. The last one is <code>{git.last_commit.id.slice(0, 7)}</code>{' '}
              {git.last_commit.subject}
            </>
          ) : (
            'There is nothing to commit yet.'
          )}
        </p>
      )}
      {outcome('commit')}
    </Step>
  );

  const ahead = remote?.ahead || 0;
  const main = git.branch === git.default_branch;
  const address = remote?.repository || remote?.url;
  const pushStep = (
    <Step number={2} name="Push" done={!!remote?.exists && !ahead && !remote.behind}>
      {!remote?.name ? (
        <p className="muted">
          {remote?.several
            ? 'This repository has several remotes and none is set for this branch. Push it once in a terminal to choose one.'
            : 'This repository has no remote, so its commits stay on this computer.'}
        </p>
      ) : !git.branch ? (
        <p className="muted">Commit on a branch first.</p>
      ) : remote.behind ? (
        <p>
          <code>{git.branch}</code> on {address} has {plural(remote.behind, 'commit')} that{' '}
          {remote.behind === 1 ? 'is' : 'are'} not here. Pull {remote.behind === 1 ? 'it' : 'them'}{' '}
          in a terminal first.
        </p>
      ) : !ahead && remote.exists ? (
        <p className="muted">
          <code>{git.branch}</code> on {address} has every commit.
        </p>
      ) : !git.head ? (
        <p className="muted">There is no commit to push yet.</p>
      ) : (
        <>
          <Commits commits={remote.commits} count={ahead} />
          <p className="muted">
            {main
              ? `This goes straight to ${git.branch}, the main branch.`
              : remote.exists
                ? `This adds to ${git.branch}, which is there already.`
                : `This makes the branch ${git.branch} there.`}{' '}
            The address is <code>{remote.url}</code>
            {(remote.addresses || 1) > 1 &&
              ` and ${plural(remote.addresses! - 1, 'other', 'others')}`}
            .{git.hooks.includes('pre-push') && ' This project’s own pre-push hook runs first.'}
          </p>
          <Button
            disabled={locked}
            onClick={() =>
              void perform('push', 'Pushing', {
                head: git.head,
                branch: git.branch,
                remote: remote.name,
                url: remote.url,
              })
            }
          >
            Push {ahead ? plural(ahead, 'commit') : git.branch} to {address}
          </Button>
        </>
      )}
      {outcome('push')}
    </Step>
  );

  const known = place?.key === key ? place : undefined;
  const found = known?.value;
  const targets = found?.state === 'ready' ? found.targets : [];
  const target = targets.find((item) => item.repository === draft.target) || targets[0];
  const commits = remote?.branch_commits || [];
  const heading =
    draft.title ?? (commits.length === 1 ? commits[0].subject : draftMessage([], title));
  const body = draft.body ?? draftBody(commits, standingChecks(report), git.files.length);
  const base = draft.base ?? target?.base ?? '';
  const outside = (url: string, words: string) => (
    <a href={url} target="_blank" rel="noreferrer">
      {words}
      <ArrowUpRight size={14} aria-hidden="true" />
    </a>
  );
  const pullStep = (
    <Step number={3} name="Pull request" done={found?.state === 'open'}>
      {!remote?.name || !remote.exists ? (
        <p className="muted">
          {remote?.name && !remote.repository
            ? 'Smok opens pull requests on github.com only.'
            : 'Push the branch first.'}
        </p>
      ) : known?.error ? (
        <>
          <Problem text={known.error} />
          <Button variant="outline" size="sm" onClick={() => void ask(key)}>
            Ask GitHub again
          </Button>
        </>
      ) : !found ? (
        <p role="status" className="muted">
          Asking GitHub…
        </p>
      ) : found.state === 'open' ? (
        <p>
          {outside(
            found.pull_request.url,
            `#${found.pull_request.number} ${found.pull_request.title}`,
          )}{' '}
          is open{found.pull_request.draft && ' as a draft'} on {found.repository}.
          {ahead > 0 && ' Push to add the new commits to it.'}
        </p>
      ) : found.state === 'by_hand' ? (
        <>
          <p>{found.message}</p>
          {!ahead && <p>{outside(found.url, 'Open it on GitHub instead')}</p>}
        </>
      ) : found.state !== 'ready' ? (
        <p className="muted">{found.message}</p>
      ) : ahead > 0 ? (
        <p className="muted">Push the new commits first.</p>
      ) : (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void perform(
              'pull-request',
              'Opening the pull request',
              {
                head: git.head,
                branch: git.branch,
                repository: target.repository,
                base: base.trim(),
                title: heading,
                body,
                draft: !!draft.draft,
              },
              ({ repository, number, title, draft, url }) => {
                change({ title: undefined, body: undefined, base: undefined, draft: undefined });
                // GitHub's list can take a moment to have it, so it is not asked for that.
                const pull_request = { number, title, draft, url };
                setPlace({ key, value: { state: 'open', repository, pull_request } });
              },
            );
          }}
        >
          {targets.length > 1 && (
            <label>
              Repository
              <select
                value={target.repository}
                disabled={locked}
                onChange={(event) => change({ target: event.target.value, base: undefined })}
              >
                {targets.map((item) => (
                  <option key={item.repository}>{item.repository}</option>
                ))}
              </select>
            </label>
          )}
          <label>
            Merge into
            <input
              value={base}
              maxLength={200}
              spellCheck={false}
              disabled={locked}
              onChange={(event) => change({ base: event.target.value })}
            />
          </label>
          <label>
            Title
            <input
              value={heading}
              maxLength={256}
              disabled={locked}
              onChange={(event) => change({ title: event.target.value })}
            />
          </label>
          <label>
            Description
            <textarea
              rows={8}
              value={body}
              maxLength={60000}
              disabled={locked}
              onChange={(event) => change({ body: event.target.value })}
            />
          </label>
          <label className="check">
            <input
              type="checkbox"
              checked={!!draft.draft}
              disabled={locked}
              onChange={(event) => change({ draft: event.target.checked })}
            />
            Open it as a draft
          </label>
          <p className="muted">
            {target.private
              ? 'Everyone with access to the repository can read it.'
              : 'The repository is public, so anyone can read it.'}
          </p>
          <Button disabled={locked || !heading.trim() || !base.trim()}>
            Open pull request on {target.repository}
          </Button>
        </form>
      )}
      {outcome('pull-request')}
    </Step>
  );

  return (
    <>
      <div className="git-branch">
        <GitBranch size={16} aria-hidden="true" />
        <span>
          {git.branch ? <code>{git.branch}</code> : 'No branch'}
          {address && <span className="muted"> · {address}</span>}
        </span>
        <Button
          variant="ghost"
          size="icon"
          aria-label="Read the repository again"
          disabled={reading || !!step.pending}
          onClick={() => {
            void load();
            if (key) void ask(key);
          }}
        >
          <RefreshCw size={15} />
        </Button>
      </div>
      {unread && <Problem text={unread} />}
      {!editable && <p className="muted">Continue this task here to commit or push.</p>}
      {commitStep}
      {pushStep}
      {pullStep}
    </>
  );
}
