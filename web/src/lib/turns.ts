import type { Data, SmokEvent } from './api';
import { sameChange } from './diff';

const alerts = ['error', 'budget_exhausted', 'turn_time_limit'];
const userTurn = (event: SmokEvent) =>
  event.type === 'turn_started' && !event.data.worker && !event.data.internal;

/** The prompt the person most recently sent, as recorded by the main agent. */
export function lastUserPrompt(
  events: SmokEvent[],
):
  | { prompt: string; checks?: string[]; images: { media_type: string; data: string }[] }
  | undefined {
  for (let i = events.length - 1; i >= 0; i--) {
    const event = events[i];
    if (!userTurn(event)) continue;
    if (typeof event.data.prompt !== 'string' || !event.data.prompt.trim()) return;
    const images = Array.isArray(event.data.images) ? event.data.images : [];
    return {
      prompt: event.data.prompt,
      checks: event.data.required_checks,
      images: images
        .filter(
          (image: Data) => typeof image?.media_type === 'string' && typeof image?.data === 'string',
        )
        .map(({ media_type, data }: Data) => ({ media_type, data })),
    };
  }
}

/** Whether the person already refused this change in this message, exactly or but for spaces. */
export function turnedDown(events: SmokEvent[], item: Data): ReturnType<typeof sameChange> {
  if (typeof item.diff !== 'string') return;
  const refused = new Set<string>();
  for (let i = events.length - 1; i >= 0; i--) {
    const { type, data } = events[i];
    if (data.worker) continue;
    if (userTurn(events[i])) return;
    // One that ran out of time may never have been seen.
    if (type === 'permission_resolved' && data.approved === false && !data.unanswered)
      refused.add(data.id);
    else if (
      type === 'approval_pending' &&
      refused.has(data.id) &&
      data.path === item.path &&
      data.workspace === item.workspace
    ) {
      const same = sameChange(String(data.diff), item.diff);
      if (same) return same;
    }
  }
}

/** Whether the last message ended with words from the model, and not in the middle of its steps. */
export function gaveAnswer(events: SmokEvent[]): boolean {
  for (let i = events.length - 1; i >= 0; i--) {
    const { type, data } = events[i];
    if (data.worker) continue;
    if (type === 'text_delta' && String(data.text || '').trim()) return true;
    if (type === 'tool_result' || type === 'tool_call' || userTurn(events[i])) return false;
  }
  return false;
}

/**
 * Index of the row that should offer recovery: the last error banner of the latest user
 * turn, or its unsuccessful ending. -1 when that turn completed or cannot be resent.
 */
export function recoveryRow(events: SmokEvent[]): number {
  let alert = -1;
  let ending = -1;
  for (let i = events.length - 1; i >= 0; i--) {
    const event = events[i];
    if (event.data.worker) continue;
    if (userTurn(event))
      return typeof event.data.prompt === 'string' && event.data.prompt.trim()
        ? alert >= 0
          ? alert
          : ending
        : -1;
    if (event.type === 'turn_finished') {
      // Once the prompt has completed, a later failure belongs to some other action
      // (compaction, a restore), and resending the prompt would not repeat it.
      if (event.data.reason === 'complete') return -1;
      if (ending < 0) ending = i;
    } else if (alerts.includes(event.type) && alert < 0) alert = i;
  }
  return -1;
}
