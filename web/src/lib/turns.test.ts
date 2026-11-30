import { describe, expect, it } from 'vitest';
import type { SmokEvent } from './api';
import { lastUserPrompt, recoveryRow } from './turns';

const event = (type: string, data: Record<string, unknown> = {}): SmokEvent => ({ type, data });
const started = (prompt: string, data: Record<string, unknown> = {}) =>
  event('turn_started', { prompt, ...data });
const finished = (reason: string) => event('turn_finished', { reason });

describe('lastUserPrompt', () => {
  it('finds the most recent prompt the person sent', () => {
    expect(
      lastUserPrompt([started('First'), finished('complete'), started('Second'), event('error')]),
    ).toEqual({ prompt: 'Second', images: [] });
  });

  it('skips internal and worker turns', () => {
    expect(
      lastUserPrompt([
        started('Fix the bug'),
        started('Escalated attempt', { internal: true }),
        started('Worker task', { worker: 'w1' }),
      ]),
    ).toEqual({ prompt: 'Fix the bug', images: [] });
  });

  it('keeps only well-formed image data', () => {
    expect(
      lastUserPrompt([
        started('Describe this', {
          images: [
            { type: 'image', media_type: 'image/png', data: 'AAAA' },
            { media_type: 'image/png' },
            null,
          ],
        }),
      ]),
    ).toEqual({ prompt: 'Describe this', images: [{ media_type: 'image/png', data: 'AAAA' }] });
  });

  it('finds nothing in a log without a usable prompt', () => {
    expect(lastUserPrompt([])).toBeUndefined();
    expect(lastUserPrompt([event('text_delta', { text: 'Hi' })])).toBeUndefined();
    expect(lastUserPrompt([started('Earlier'), started('   ')])).toBeUndefined();
    expect(lastUserPrompt([event('turn_started', { prompt: 7 })])).toBeUndefined();
  });
});

describe('recoveryRow', () => {
  it('offers nothing after a successful turn or while a turn has not failed', () => {
    expect(recoveryRow([])).toBe(-1);
    expect(recoveryRow([started('Hi'), event('text_delta'), finished('complete')])).toBe(-1);
    expect(recoveryRow([started('Hi'), event('tool_call', { id: 'a' })])).toBe(-1);
  });

  it('prefers the error banner over the line that ends the turn', () => {
    expect(recoveryRow([started('Hi'), event('error'), finished('error')])).toBe(1);
    expect(recoveryRow([started('Hi'), event('budget_exhausted'), finished('budget_limit')])).toBe(
      1,
    );
    expect(recoveryRow([started('Hi'), event('turn_time_limit'), finished('time_limit')])).toBe(1);
  });

  it('uses the last banner when a turn reported several', () => {
    expect(recoveryRow([started('Hi'), event('error'), event('model_retry'), event('error')])).toBe(
      3,
    );
  });

  it('uses the ending of a turn that stopped without an error banner', () => {
    expect(recoveryRow([started('Hi'), event('tool_call'), finished('cancelled')])).toBe(2);
    expect(recoveryRow([started('Hi'), finished('iteration_limit')])).toBe(1);
  });

  it('covers a request that failed before the turn could finish', () => {
    expect(recoveryRow([started('Hi'), event('error', { message: 'The action failed.' })])).toBe(1);
  });

  it('looks only at the latest turn the person started', () => {
    expect(recoveryRow([started('Old'), event('error'), finished('error'), started('New')])).toBe(
      -1,
    );
    expect(
      recoveryRow([
        started('Old'),
        event('error'),
        finished('error'),
        started('New'),
        finished('complete'),
      ]),
    ).toBe(-1);
  });

  it('follows an escalation to its outcome', () => {
    const escalated = [
      started('Fix it'),
      finished('stalled'),
      started('Escalated', { internal: true }),
    ];
    expect(recoveryRow([...escalated, event('text_delta'), finished('complete')])).toBe(-1);
    expect(recoveryRow([...escalated, event('error'), finished('error')])).toBe(3);
  });

  it('does not offer to resend a prompt that completed before another action failed', () => {
    expect(
      recoveryRow([
        started('Hi'),
        finished('complete'),
        event('error', { message: 'The action failed.' }),
      ]),
    ).toBe(-1);
  });

  it('ignores worker events', () => {
    expect(
      recoveryRow([
        started('Hi'),
        finished('complete'),
        event('error', { worker: 'w1' }),
        event('turn_finished', { reason: 'error', worker: 'w1' }),
      ]),
    ).toBe(-1);
  });

  it('offers nothing when the prompt to resend is unknown', () => {
    expect(recoveryRow([event('error'), finished('error')])).toBe(-1);
    expect(recoveryRow([event('turn_started', {}), event('error')])).toBe(-1);
  });
});
