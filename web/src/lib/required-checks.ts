import type { RequiredCheck } from './api';

/** Keep the edited text intact in drafts. Normalize only for a prompt submission. */
export function requiredChecks(text: string | undefined, build: boolean) {
  const lines = text?.split('\n') ?? [];
  const commands = lines.map((line) => line.trim()).filter(Boolean);
  let error: string | undefined;
  // Match Python's str.isprintable(), which permits spaces but no other separators.
  if (lines.some((line) => /[\p{C}\p{Z}]/u.test(line.replaceAll(' ', ''))))
    error = 'Remove tabs, control characters and other non-printing characters from the checks.';
  else if (commands.length && !build)
    error = 'Switch to Build or clear the required checks to send this message.';
  else if (commands.length > 8) error = 'Use up to 8 required checks.';
  else if (new Set(commands).size !== commands.length) error = 'Remove duplicate check commands.';
  else if (commands.some((command) => Array.from(command).length > 500))
    error = 'Use up to 500 characters per check.';
  else if (Array.from(commands.join('')).length > 2000)
    error = 'Use up to 2,000 characters across all checks.';
  return { commands, error };
}

/** Never split a malformed recorded command into multiple commands on retry. */
export function recordedChecks(value: unknown): string | undefined {
  if (value === undefined) return;
  if (
    !Array.isArray(value) ||
    value.some(
      (line) => typeof line !== 'string' || !line || line.trim() !== line || line.includes('\n'),
    )
  )
    throw new Error('The saved checks are unreadable. Enter the message and checks again.');
  return value.join('\n') || undefined;
}

export type CheckState = 'none' | 'passed' | 'failed' | 'stale' | 'missing' | 'unknown';

/** One answer for a set of checks: they count as passed only when every one of them does. */
export function overallCheck(checks: RequiredCheck[] | undefined): CheckState {
  if (!checks?.length) return 'none';
  const some = (...states: RequiredCheck['status'][]) =>
    checks.some((check) => states.includes(check.status));
  if (checks.every((check) => check.status === 'passed')) return 'passed';
  if (some('failed', 'denied')) return 'failed';
  // Before "stale", which says that every check passed once.
  if (some('missing', 'unanswered')) return 'missing';
  if (some('stale')) return 'stale';
  return 'unknown';
}
