import { useMemo, useState } from 'react';
import { Check, CircleAlert, CircleX, LoaderCircle, Undo2 } from 'lucide-react';
import type { Data, SmokEvent } from '@/lib/api';
import { asked, letter, readComparison, type Comparison, type Version } from '@/lib/comparison';
import { parseDiff } from '@/lib/diff';
import { plural } from '@/lib/work';
import { useDraft, useStep } from '@/hooks/useProjectWork';
import { FileChanges } from '../DiffView';
import { Issue } from '../SettingsField';
import { Button } from '../ui/button';
import { GitSetup, useGitSetup } from './GitSetup';
import { Needs, StepStatus, type WorkChat } from './WorkPage';

const numbers = ['No', 'One', 'Two', 'Three'];

/** The server's own words for this are about councils and merging by hand. */
const plainIssue = (issue: string) =>
  /workspace changed since/.test(issue)
    ? 'Your files changed after this comparison, so a version can’t simply be added to them. Compare again to get versions that fit.'
    : issue;

function VersionCard({
  version,
  running,
  label,
  choose,
  disabled,
}: {
  version: Version;
  running: boolean;
  label: (model: string) => string;
  choose?: () => void;
  disabled: boolean;
}) {
  const [open, setOpen] = useState(false);
  const { check, problem, files, diff } = version;
  const [added, removed] = useMemo(
    () =>
      parseDiff(diff).reduce(
        ([plus, minus], file) => [plus + file.added, minus + file.removed],
        [0, 0],
      ),
    [diff],
  );
  const waiting = running && !version.finished;
  const Icon = waiting ? LoaderCircle : version.usable ? Check : check ? CircleX : CircleAlert;
  const changes = files.length
    ? `${plural(files.length, 'file')}, ${plural(added, 'line')} added, ${removed} removed`
    : 'No files changed';
  return (
    <section
      className="compare-version"
      aria-label={`Version ${version.letter}`}
      data-usable={version.usable}
    >
      <div className="compare-heading">
        <h3>{label(version.model)}</h3>
        <span>Version {version.letter}</span>
      </div>
      <p
        className={
          'compare-check ' +
          (waiting ? 'state-working-text' : version.usable ? 'state-passed' : 'state-failed')
        }
      >
        <Icon
          size={17}
          className={waiting ? 'check-state state-working' : 'check-state'}
          aria-hidden="true"
        />
        {waiting
          ? 'Working in its copy…'
          : check
            ? check.ok
              ? 'Check passed'
              : 'Check failed'
            : 'Not finished'}
      </p>
      {!waiting && (
        <>
          {problem && <p>{problem}</p>}
          {version.summary && <p className="compare-summary">{version.summary}</p>}
          <p>{changes}</p>
          <div className="settings-buttons">
            {choose && (
              <Button disabled={disabled} onClick={choose}>
                Use this version
              </Button>
            )}
            {(files.length > 0 || check) && (
              <Button variant="outline" aria-expanded={open} onClick={() => setOpen(!open)}>
                {open ? 'Hide changes' : 'See changes'}
              </Button>
            )}
          </div>
          {open && (
            <div className="compare-changes">
              <FileChanges diff={diff} paths={files} />
              {version.cut && (
                <p>Only the first part is shown. All of it is used if you pick it.</p>
              )}
              {check && (
                <details className="review-fold">
                  <summary>What the check printed</summary>
                  <pre>{check.output || 'Nothing.'}</pre>
                </details>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}

function Versions({
  comparison,
  chat,
  label,
  onBuild,
  onNone,
}: {
  comparison: Comparison;
  chat: WorkChat;
  label: (model: string) => string;
  onBuild: () => void;
  onNone: () => void;
}) {
  const step = useStep();
  const { state, versions, used, undoable } = comparison;
  const running = state === 'running';
  const usable = versions.filter((version) => version.usable);
  const chosen = versions.find((version) => version.index === used);
  const others = versions.filter((version) => version.index !== used);
  const build = chat.view.state?.mode === 'build';
  const count = numbers[versions.length] || String(versions.length);
  return (
    <>
      <div className="compare-title">
        {chosen ? (
          <>
            <h2>Version {chosen.letter} is in your files</h2>
            <p>
              {label(chosen.model)} made it.{' '}
              {others.map((version) => `Version ${version.letter}`).join(' and ')}{' '}
              {others.length === 1 ? 'was' : 'were'} not used.
            </p>
          </>
        ) : running ? (
          <>
            <h2>{count} models are working on it</h2>
            <p>Each one has its own copy. You can go back to the task and they keep going.</p>
          </>
        ) : state === 'stopped' ? (
          <>
            <h2>This comparison didn’t finish</h2>
            <p>Your files haven’t changed.</p>
          </>
        ) : (
          <>
            <h2>
              {count} versions are ready.{' '}
              {usable.length === 0
                ? 'None passed the check.'
                : usable.length === 1
                  ? 'One passed the check.'
                  : 'Pick one.'}
            </h2>
            <p>Your files haven’t changed yet.</p>
          </>
        )}
      </div>
      {comparison.task && <blockquote className="compare-task">{comparison.task}</blockquote>}
      <Issue>{plainIssue(comparison.issue)}</Issue>
      <Needs chat={chat} build onBuild={onBuild} />
      {chosen && (
        <div className="settings-buttons">
          {undoable ? (
            <Button
              variant="outline"
              disabled={!chat.idle || !build || !!step.pending}
              onClick={() => void step.perform('Taking it out', () => chat.act('undo'))}
            >
              <Undo2 size={15} aria-hidden="true" />
              Undo and pick again
            </Button>
          ) : (
            <p>More has happened since. To go back, use Changes in the Review panel.</p>
          )}
        </div>
      )}
      <div className="compare-versions" data-count={versions.length}>
        {versions.map((version) => (
          <VersionCard
            key={version.index}
            version={version}
            running={running}
            label={label}
            disabled={!chat.idle || !build || !!step.pending}
            choose={
              state === 'ready' && !chosen && version.usable
                ? () =>
                    void step.perform('Putting it in your files', () =>
                      chat.act('accept', { run: comparison.id, candidate: version.index }),
                    )
                : undefined
            }
          />
        ))}
      </div>
      <StepStatus step={step} />
      {!running && (
        <div className="settings-buttons">
          <Button variant="outline" onClick={onNone}>
            {chosen || state === 'stopped' || !usable.length ? 'Compare again' : 'Keep neither'}
          </Button>
        </div>
      )}
    </>
  );
}

/** Comparisons made in another chat or in the terminal, which this chat has no events for. */
function Earlier({ chat, known }: { chat: WorkChat; known?: string }) {
  const rows: Data[] = (chat.view.team?.runs || []).filter(
    (row: Data) => row.kind === 'council' && row.id !== known,
  );
  const [run, setRun] = useState('');
  const [version, setVersion] = useState(0);
  const step = useStep();
  if (!rows.length) return null;
  const row = rows.find((item) => item.id === run) || rows[0];
  const build = chat.view.state?.mode === 'build';
  const count = row.versions || 3;
  return (
    <details className="settings-advanced">
      <summary>Use a version from an earlier comparison</summary>
      <div className="settings-advanced-body">
        <p>
          It goes into your files only if they are still as they were when that comparison started.
        </p>
        <div className="settings-grid">
          <label>
            Comparison
            <select
              aria-label="Comparison"
              value={row.id}
              onChange={(event) => {
                setRun(event.target.value);
                setVersion(0);
              }}
            >
              {rows.map((item) => (
                <option key={item.id} value={item.id}>
                  {asked(item.task).split('\n')[0].slice(0, 80) || 'Comparison'} · {item.id}
                </option>
              ))}
            </select>
          </label>
          <label>
            Version
            <select
              aria-label="Version"
              value={Math.min(version, count - 1)}
              onChange={(event) => setVersion(Number(event.target.value))}
            >
              {Array.from({ length: count }, (_, index) => (
                <option key={index} value={index}>
                  Version {letter(index)}
                  {row.selected === index ? ' · passed first' : ''}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="settings-buttons">
          <Button
            variant="outline"
            disabled={!chat.idle || !build || !!step.pending}
            onClick={() =>
              void step.perform(
                'Putting it in your files',
                () =>
                  chat.act('accept', {
                    run: row.id,
                    candidate: Math.min(version, count - 1),
                  }),
                'Sent. The conversation shows whether it fitted.',
              )
            }
          >
            Use that version
          </Button>
        </div>
        <StepStatus step={step} />
      </div>
    </details>
  );
}

type Draft = { task: string; models: string[]; check: string; none: string };
const empty: Draft = { task: '', models: [], check: '', none: '' };
/** With more models than this, the rest of the form would be too far down. */
const some = 6;

export function CompareModels({
  chat,
  events,
  id,
  onBuild,
}: {
  chat: WorkChat;
  events: SmokEvent[];
  /** The comparison to show, if one was opened from the chat. */
  id?: string;
  onBuild: () => void;
}) {
  const [draft, setDraft] = useDraft<Draft>(`${chat.view.id}:compare`, empty);
  const comparison = useMemo(
    () => readComparison(events, chat.view.busy, id),
    [events, chat.view.busy, id],
  );
  // One that was opened from the chat is shown again, even if neither version was kept.
  const shown = !!comparison && (!!id || comparison.id !== draft.none);
  const [all, setAll] = useState(false);
  const git = useGitSetup(!shown);
  const step = useStep();
  const label = (name: string) =>
    chat.models.find((model) => model.name === name)?.label || name || 'Model';
  const build = chat.view.state?.mode === 'build';
  if (shown)
    return (
      <Versions
        comparison={comparison}
        chat={chat}
        label={label}
        onBuild={onBuild}
        onNone={() => {
          const newest = readComparison(events, chat.view.busy);
          setDraft({ none: newest?.id || comparison.id, task: draft.task || comparison.task });
          chat.open({ page: 'compare' });
        }}
      />
    );
  const chosen = draft.models.filter((name) => chat.models.some((model) => model.name === name));
  // This chat's own model comes first: it is the one most often compared with another.
  const own = (name: string) => name === chat.view.model;
  const listed = [...chat.models]
    .sort((a, b) => Number(own(b.name)) - Number(own(a.name)))
    .filter((model, index) => all || index < some || chosen.includes(model.name));
  const ready = !!draft.task.trim() && chosen.length >= 2 && !!draft.check.trim();
  return (
    <>
      <Needs chat={chat} build onBuild={onBuild} />
      <GitSetup git={git} quiet />
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (!ready || !git.ready) return;
          void step
            .perform(
              'Starting',
              () => chat.act('council', { task: draft.task, models: chosen, check: draft.check }),
              'Making the copies. The versions appear here.',
            )
            .then((started) => {
              // The new one replaces the form as soon as it is under way.
              if (started && id) chat.open({ page: 'compare' });
            });
        }}
      >
        <fieldset className="settings-fieldset">
          <label>
            What should they do?
            <textarea
              aria-label="What should they do?"
              rows={4}
              value={draft.task}
              onChange={(event) => setDraft({ task: event.target.value })}
              placeholder="Say it as you would in a message. They can’t see the conversation so far."
            />
          </label>
          <fieldset className="work-choices">
            <legend>Which models? Pick two or three.</legend>
            {listed.map((model) => (
              <label key={model.name}>
                <input
                  type="checkbox"
                  checked={chosen.includes(model.name)}
                  disabled={chosen.length >= 3 && !chosen.includes(model.name)}
                  onChange={(event) =>
                    setDraft({
                      models: event.target.checked
                        ? [...chosen, model.name]
                        : chosen.filter((name) => name !== model.name),
                    })
                  }
                />
                <span>
                  {model.label || model.name}
                  {model.label && model.label !== model.name && <small>{model.name}</small>}
                </span>
              </label>
            ))}
            {listed.length < chat.models.length && (
              <div className="settings-buttons">
                <Button type="button" variant="ghost" onClick={() => setAll(true)}>
                  Show all {chat.models.length} models
                </Button>
              </div>
            )}
            {chat.models.length < 2 && (
              <p>There is only one model here. Add another under Settings, Models.</p>
            )}
          </fieldset>
          <label>
            Which command shows that it works?
            <input
              aria-label="Which command shows that it works?"
              value={draft.check}
              spellCheck={false}
              autoComplete="off"
              onChange={(event) => setDraft({ check: event.target.value })}
              placeholder="python -m pytest"
            />
          </label>
          <p className="setting-hint">
            {chat.view.permissions === 'full-auto'
              ? 'Edits and commands in the copies run without asking, as set for this task.'
              : 'Edits and commands in the copies ask you first, the same way as always.'}
          </p>
          <div className="settings-buttons">
            <Button disabled={!ready || !git.ready || !chat.idle || !build || !!step.pending}>
              Compare them
            </Button>
            {chat.view.busy && !step.pending && (
              <span className="setting-hint">Smok is working in this task.</span>
            )}
          </div>
          <StepStatus step={step} />
        </fieldset>
      </form>
      <Earlier chat={chat} />
    </>
  );
}
