import { useState } from 'react';
import { Square } from 'lucide-react';
import type { Data, WorkbenchRun } from '@/lib/api';
import {
  downloadText,
  evidenceText,
  mark,
  running,
  runName,
  runState,
  experimentChecks,
  type CheckEvidence,
} from '@/lib/work';
import { useStep, useWork } from '@/hooks/useProjectWork';
import { FileChanges } from '../DiffView';
import { Issue, SettingRow } from '../SettingsField';
import { Button } from '../ui/button';
import { StepStatus, type WorkChat } from './WorkPage';

const notes: Record<string, string> = {
  measured: 'The result is recorded. What it means is for you to decide.',
  verified: 'The command passed on the files it was given. It says nothing about other files.',
  denied: 'It was not allowed, so the command did not run.',
  unanswered: 'Nobody answered in time, so the command did not run.',
  timed_out: 'It ran out of time. Read what it printed before you try again.',
  inconclusive: 'The result doesn’t settle it.',
};
const names = ['A', 'B'];

/** The result in one sentence, where the kind of experiment allows one. */
function answer(run: WorkbenchRun) {
  const result = run.result;
  if (run.kind === 'promise' && typeof result?.detects_deliberate_break === 'boolean')
    return result.detects_deliberate_break
      ? 'It passes on your files and fails on the broken version, so it notices this kind of break.'
      : 'It didn’t tell your files and the broken version apart.';
  if (run.kind !== 'hypotheses' || !result?.result) return '';
  if (typeof result.supported_prediction === 'number') {
    const title = result.hypotheses?.[result.supported_prediction]?.title;
    return `The result fits explanation ${names[result.supported_prediction]}${title ? `: ${title}` : '.'}`;
  }
  return 'The result fits neither explanation, or both of them.';
}

/** The page as it was, with the elements that were found on it. A note about one can be kept. */
function Capture({ capture, index }: { capture: Data; index: number }) {
  const { change } = useWork();
  const step = useStep();
  const elements: Data[] = capture.elements || [];
  const [selected, setSelected] = useState('');
  const [note, setNote] = useState('');
  const [path, setPath] = useState('');
  const [hint, setHint] = useState('');
  const element = elements.find((item) => item.selector === selected);
  const viewport = capture.viewport || { width: 1280, height: 720 };
  const name = capture.url || `page ${index + 1}`;
  const choose = (selector: string) => {
    setSelected(selector);
    setHint('');
  };
  return (
    <div className="run-capture">
      <button
        type="button"
        className="run-picture"
        aria-label={`Look closer at ${name}`}
        onClick={(event) => {
          const image = event.currentTarget.querySelector('img')!;
          const bounds = image.getBoundingClientRect();
          const x = ((event.clientX - bounds.left) / bounds.width) * viewport.width;
          const y = ((event.clientY - bounds.top) / bounds.height) * viewport.height;
          const matches = elements
            .filter(
              ({ rect }) =>
                rect &&
                x >= rect.x &&
                x <= rect.x + rect.width &&
                y >= rect.y &&
                y <= rect.y + rect.height,
            )
            .sort((a, b) => a.rect.width * a.rect.height - b.rect.width * b.rect.height);
          choose(matches[0]?.selector || '');
          if (!matches.length) setHint('Nothing was found at that point. Choose from the list.');
        }}
      >
        <img src={capture.screenshot} alt={`Picture of ${name}`} />
        {element?.rect && (
          <span
            aria-hidden="true"
            style={{
              left: `${(element.rect.x / viewport.width) * 100}%`,
              top: `${(element.rect.y / viewport.height) * 100}%`,
              width: `${(element.rect.width / viewport.width) * 100}%`,
              height: `${(element.rect.height / viewport.height) * 100}%`,
            }}
          />
        )}
      </button>
      {elements.length ? (
        <label>
          Part of the page
          <select
            aria-label={`Part of ${name}`}
            value={selected}
            onChange={(event) => choose(event.target.value)}
          >
            <option value="">Click the picture, or choose here</option>
            {elements.map((item) => (
              <option key={item.selector} value={item.selector}>
                {item.tag}: {item.text || item.selector}
              </option>
            ))}
          </select>
        </label>
      ) : (
        <p>The parts of this page were not recorded.</p>
      )}
      {hint && <p role="status">{hint}</p>}
      {element && (
        <form
          onSubmit={async (event) => {
            event.preventDefault();
            const text = [
              `UI capture: ${name}`,
              `Selector: ${element.selector}`,
              `Element: ${element.tag} ${element.text || ''}`,
              ...(element.source_hint
                ? [`Page-provided source hint (unverified): ${element.source_hint.value}`]
                : []),
              `Note: ${note}`,
            ].join('\n');
            const saved = await step.perform(
              'Saving',
              () =>
                change('add_annotation', {
                  kind: 'note',
                  text,
                  ...(path.trim() ? { path: path.trim() } : {}),
                }),
              'Saved under Plans and notes.',
            );
            if (saved) setNote('');
          }}
        >
          <fieldset className="settings-fieldset" disabled={!!step.pending}>
            <p>
              <code>{element.selector}</code>
            </p>
            {element.source_hint && (
              <p>
                The page says it comes from <code>{element.source_hint.value}</code>. That is not
                confirmed.
              </p>
            )}
            <label>
              What should change here?
              <textarea
                aria-label="What should change here?"
                rows={2}
                maxLength={2000}
                value={note}
                onChange={(event) => setNote(event.target.value)}
              />
            </label>
            <label>
              Its file, if you know it
              <input value={path} onChange={(event) => setPath(event.target.value)} />
            </label>
            <div className="settings-buttons">
              <Button variant="outline" disabled={!note.trim()}>
                Save note
              </Button>
            </div>
          </fieldset>
        </form>
      )}
      <StepStatus step={step} />
      {!!(capture.console_errors?.length || capture.page_errors?.length) && (
        <details className="settings-advanced">
          <summary>Errors from the page</summary>
          <pre>
            {[...(capture.console_errors || []), ...(capture.page_errors || [])].join('\n')}
          </pre>
        </details>
      )}
    </div>
  );
}

const outcome = (row: Data) =>
  row.status
    ? runState(row.status === 'passed' ? 'verified' : row.status)
    : row.exit_code !== undefined && row.exit_code !== null
      ? `Exit code ${row.exit_code}`
      : 'Recorded';

function Commands({ checks }: { checks: CheckEvidence[] }) {
  return checks.map((check, index) => (
    <div className="run-check" key={index}>
      <p>
        <span className={check.ok ? 'state-passed' : 'state-failed'}>
          {check.ok ? 'Succeeded' : 'Failed'}
        </span>{' '}
        <code>{check.command}</code>
      </p>
      <pre>{check.output || 'It printed nothing.'}</pre>
    </div>
  ));
}

function PartResult({ run, part }: { run: WorkbenchRun; part: Data }) {
  const text = part.output || part.stdout || part.visible_text;
  // A folder that depends on this one has a result from before the change and one from after.
  const checks = text ? [] : experimentChecks({ ...run, result: { runs: [part] } });
  return checks.length ? <Commands checks={checks} /> : <pre>{text || evidenceText(part)}</pre>;
}

/** One experiment, hand-off or question, while it runs and afterwards. */
export function RunCard({ run, chat }: { run: WorkbenchRun; chat: WorkChat }) {
  const step = useStep();
  const { result } = run;
  const active = running(run);
  const parts: Data[] = Array.isArray(result?.runs) ? result.runs : [];
  const checks = parts.length ? [] : experimentChecks(run);
  const words = answer(run);
  const text: string = result?.text || (run.kind === 'consultation' ? result?.output : '') || '';
  return (
    <SettingRow
      state={mark(run.status)}
      title={runName(run)}
      note={
        <>
          {runState(run.status)}
          {run.started_at && ` · ${new Date(run.started_at).toLocaleString()}`}
        </>
      }
      below={
        <div className="run-body" id={`run-${run.id}`}>
          {run.error && <Issue>{run.error}</Issue>}
          {run.persistence_error && <Issue>{run.persistence_error}</Issue>}
          {words && (
            <p>
              <strong>{words}</strong>
            </p>
          )}
          {run.kind !== 'consultation' && notes[run.status] && <p>{notes[run.status]}</p>}
          {run.freshness && !run.freshness.current && (
            <p>
              <strong>Out of date.</strong> {run.freshness.reason}
            </p>
          )}
          {run.freshness?.current && (
            <p>
              <strong>Still true for the files as they are now.</strong>
            </p>
          )}
          {active && run.live_output && <pre aria-label="Live output">{run.live_output}</pre>}
          {active && !run.live_output && <p>Nothing to show yet.</p>}
          {text && <div className="run-text">{text}</div>}
          <Commands checks={checks} />
          {parts.length > 0 && (
            <div className="run-parts">
              {parts.map((part, index) => (
                <section
                  key={index}
                  aria-label={part.label || part.name || part.url || `Version ${index + 1}`}
                >
                  <h4>{part.label || part.name || part.url || `Version ${index + 1}`}</h4>
                  <p>{outcome(part)}</p>
                  {typeof part.screenshot === 'string' &&
                    part.screenshot.startsWith('data:image/png;base64,') && (
                      <Capture capture={part} index={index} />
                    )}
                  {part.error && <Issue>{part.error}</Issue>}
                  <PartResult run={run} part={part} />
                </section>
              ))}
            </div>
          )}
          {result?.test_source && (
            <>
              <div className="settings-buttons">
                <Button
                  variant="outline"
                  onClick={() => downloadText('smok-recorded-ui-test.py', result.test_source)}
                >
                  Download it as a test
                </Button>
              </div>
              <details className="settings-advanced">
                <summary>Read the test</summary>
                <pre>{result.test_source}</pre>
              </details>
            </>
          )}
          {result?.visible_text_diff && (
            <details className="settings-advanced" open>
              <summary>Differences in the text</summary>
              <FileChanges diff={result.visible_text_diff} paths={[]} />
            </details>
          )}
          {result?.patch && (
            <details className="settings-advanced" open>
              <summary>What would change</summary>
              <p>This is a proposal. Your files are as they were.</p>
              <FileChanges diff={result.patch} paths={[]} />
            </details>
          )}
          {!!result?.conflicts?.length && (
            <p>
              Later work touches the same lines, so this can’t be taken back by itself:{' '}
              {result.conflicts.join(', ')}
            </p>
          )}
          {result && (
            <details className="settings-advanced">
              <summary>Everything that was recorded</summary>
              {result.limitation && <p>{result.limitation}</p>}
              <pre>{evidenceText(result)}</pre>
            </details>
          )}
          <StepStatus step={step} />
        </div>
      }
    >
      {active && (
        <Button
          variant="outline"
          disabled={!!step.pending || run.owned === false}
          title={run.owned === false ? 'It was started in another window' : undefined}
          onClick={() =>
            void step.perform('Stopping', () => chat.launch(`/workbench/runs/${run.id}/cancel`, {}))
          }
        >
          <Square size={13} aria-hidden="true" />
          Stop it
        </Button>
      )}
    </SettingRow>
  );
}

export function RunList({
  runs,
  chat,
  title,
  empty,
}: {
  runs: WorkbenchRun[];
  chat: WorkChat;
  title: string;
  empty?: string;
}) {
  if (!runs.length && !empty) return null;
  return (
    <section aria-label={title}>
      <h2>{title}</h2>
      {runs.length ? (
        <ul className="settings-list">
          {runs.map((run) => (
            <RunCard key={run.id} run={run} chat={chat} />
          ))}
        </ul>
      ) : (
        <p>{empty}</p>
      )}
    </section>
  );
}
