import type { RequiredCheck } from '@/lib/api';

const labels = {
  passed: 'Passed',
  missing: 'Not run',
  failed: 'Failed',
  denied: 'Not allowed',
  unanswered: 'No answer in time',
  stale: 'Files or environment changed',
  unavailable: 'Could not compare files',
  background_running: 'Background work in progress',
};

export function RequiredCommands({ commands }: { commands: string[] }) {
  return (
    <div className="check-results">
      <strong>Required checks</strong>
      <ul>
        {commands.map((command) => (
          <li key={command}>
            <code>{command}</code>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Used for the historical turn outcome and the refreshed verification receipt. */
export function RequiredChecks({ checks }: { checks: RequiredCheck[] }) {
  const passed = checks.filter((check) => check.status === 'passed').length;
  return (
    <div className="check-results">
      <strong>
        Required checks · {passed} of {checks.length} passed
      </strong>
      <ul>
        {checks.map(({ command, status }) => (
          <li key={command}>
            <code>{command}</code>
            <span className={status === 'passed' ? 'check-passed' : ''}>
              {labels[status] || 'Unknown'}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
