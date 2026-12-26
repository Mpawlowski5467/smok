import { Bot, ChevronRight, Square, Terminal } from 'lucide-react';
import { Button } from './ui/button';
import type { Data } from '@/lib/api';
import { plural, runState } from '@/lib/work';
import './background.css';

/** What each kind of helper is for. */
const helpers: Record<string, string> = {
  council: 'Comparing versions',
  oracle: 'Giving a second opinion',
};

/** Commands and helpers that go on by themselves, folded into one line above the message box. */
export function Background({
  jobs,
  workers,
  disabled,
  onOutput,
  onStop,
}: {
  jobs: Data[];
  workers: Data[];
  disabled: boolean;
  onOutput: (id: string) => void;
  onStop: (id: string) => void;
}) {
  const active = workers.filter((worker) => worker.status === 'running');
  const running = jobs.filter((job) => job.status === 'running').length + active.length;
  if (!jobs.length && !active.length) return null;
  return (
    <details className="background-work">
      <summary>
        <ChevronRight size={16} aria-hidden="true" />
        {running
          ? `Running in the background (${running})`
          : plural(jobs.length, 'background command')}
      </summary>
      <ul>
        {active.map((worker) => (
          <li key={worker.id}>
            <Bot size={18} aria-hidden="true" />
            <span>
              {helpers[worker.role] || 'A helper is working'}
              <small>{worker.model}</small>
            </span>
          </li>
        ))}
        {jobs.map((job) => (
          <li key={job.id} className="job-row">
            <Terminal size={18} aria-hidden="true" />
            <span>
              <code title={job.command}>{job.command}</code>
              <small>{runState(job.status)}</small>
            </span>
            <Button variant="ghost" onClick={() => onOutput(job.id)}>
              Output
            </Button>
            {job.status === 'running' && (
              <Button
                variant="ghost"
                aria-label={`Stop ${job.command}`}
                disabled={disabled}
                onClick={() => onStop(job.id)}
              >
                <Square size={14} aria-hidden="true" />
                Stop
              </Button>
            )}
          </li>
        ))}
      </ul>
    </details>
  );
}
