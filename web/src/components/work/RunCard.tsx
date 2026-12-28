import { Square } from 'lucide-react';
import type { WorkbenchRun } from '@/lib/api';
import { mark, running, runName, runState } from '@/lib/work';
import { useStep } from '@/hooks/useProjectWork';
import { Issue, SettingRow } from '../SettingsField';
import { Button } from '../ui/button';
import { StepStatus, type WorkChat } from './WorkPage';

/** One question to another model, while it is answered and afterwards. */
export function RunCard({ run, chat }: { run: WorkbenchRun; chat: WorkChat }) {
  const step = useStep();
  const { result } = run;
  const active = running(run);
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
          {active && <p>Nothing to show yet.</p>}
          {result?.output && <div className="run-text">{result.output}</div>}
          {result && (
            <details className="settings-advanced">
              <summary>Everything that was recorded</summary>
              <pre>{JSON.stringify(result, null, 2)}</pre>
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
