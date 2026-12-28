export type Data = Record<string, any>;
export type ContextLimitsData = {
  model_max_tokens: number | null;
  model_max_source: string | null;
  runtime_context_tokens: number | null;
  runtime_source: string | null;
  runtime_configured_tokens: number | null;
  runtime_configured_source: string | null;
  max_output_tokens: number | null;
  output_source: string | null;
  effective_context_percent: number | null;
  working_tokens: number;
  output_reserve_tokens: number;
  mode: 'auto' | 'manual';
  source: string;
  notes: string[];
  requested_context_tokens: number | null;
  manual_context_tokens?: number | null;
  /** Nobody here set the limit: it comes with the settings Smok tested the model with. */
  tested?: boolean;
};
export type SmokEvent = {
  type: string;
  data: Data;
  /** Counts the events of a session that Smok sends while it works. */
  number?: number;
  /** Browser-only identity and arrival state; never sent back to the model. */
  uiKey?: number;
  live?: boolean;
};
export type SessionView = Data & {
  id: string;
  title: string;
  owned: boolean;
  busy: boolean;
  state: Data | null;
  events: SmokEvent[];
  /** The number of the last one of these events. */
  last_event?: number;
  pending: Data[];
  revision?: number;
};
export type RequiredCheck = {
  command: string;
  status:
    | 'passed'
    | 'missing'
    | 'failed'
    | 'denied'
    | 'unanswered'
    | 'stale'
    | 'unavailable'
    | 'background_running';
};
export type VerificationReport = {
  required_checks?: RequiredCheck[];
  task_id?: string | null;
  /** What made these changes: a prompt, a workflow, or "undo" and "restore". */
  action?: string | null;
  checkpoint: number | null;
  checkpoints?: number[];
  changed_files: string[];
  /** Files whose last change by the model was refused, so that it was never written. */
  unmade?: string[];
  /** Files whose last change the person turned down. */
  turned_down?: string[];
  /** Where an earlier message brought the task, when the last one changed nothing itself. */
  stands?: Pick<VerificationReport, 'action' | 'changed_files' | 'required_checks'>;
  /** What earlier messages of the task brought, oldest first. */
  standing?: Pick<VerificationReport, 'action' | 'changed_files' | 'required_checks'>[];
  diff: string;
  completion: string | null;
  checks: {
    command: string;
    ok: boolean;
    output?: string;
    workspace?: string;
    source?: string;
    attribution?: string;
    matches_current_files?: boolean;
  }[];
  workers?: {
    id: string;
    workspace: string;
    changed_files: string[];
    diff: string;
    complete: boolean;
    diff_truncated?: boolean;
  }[];
  final_bytes_verified: boolean;
  current_file_checks?: number;
  detail: string;
  busy: boolean;
};
export type AcceptanceNotes = {
  items: { text: string; done: boolean }[];
  remaining: string;
  revision: number;
  stored: boolean;
};
export type WorkbenchTask = {
  id: string;
  required_checks?: string[];
  verification_stale?: boolean;
  title: string;
  status: string;
  dependencies: string[];
  steps: { id: string; title: string; status: string }[];
  activity?: Data[];
  suggestions?: { kind: string; message: string }[];
  session_id?: string;
  receipt?: Data & { required_checks?: RequiredCheck[] };
};
export type WorkbenchRun = {
  id: string;
  kind: string;
  status: string;
  session_id: string;
  /** For a hand-off: the app that carries on. */
  engine?: string;
  /** For a consultation: the model that was asked. */
  model?: string;
  command?: string;
  promise_id?: string;
  finished_at?: string;
  task_id?: string;
  started_at?: string;
  result?: Data;
  error?: string;
  pending?: Data[];
  native_id?: string;
  owned?: boolean;
  freshness?: { current: boolean; reason: string };
  persistence_error?: string;
  activity_cursor?: number | string;
  live_output?: string;
  native_status?: string;
};
export type WorkbenchSnapshot = {
  revision: number;
  scope: {
    level: 'small_repair' | 'cleanup' | 'redesign';
    constraints: string[];
    enforcement?: string;
  };
  tasks: WorkbenchTask[];
  decisions: {
    id: string;
    title: string;
    options: string[];
    resolution: string | null;
    reason?: string;
    task_id?: string;
    source?: string;
  }[];
  promises: {
    id: string;
    title: string;
    check: string;
    approved: boolean;
    stale?: boolean;
    receipt?: Data;
  }[];
  consumers: { id: string; name: string; path: string; check: string }[];
  annotations: { id: string; text: string; kind: string; task_id?: string; path?: string }[];
  outcomes: {
    id: string;
    title: string;
    task_id?: string;
    paths: string[];
    checks: string[];
    attribution?: string;
    source?: string;
  }[];
  experiments: Data[];
  runs: WorkbenchRun[];
};
export type HandoffPacket = {
  text: string;
  files: (string | Data)[];
  digest: string;
  excluded?: { path: string; reason: string }[];
};
/** Shown while Smok restarts or is closed. It says nothing any more once it is back. */
export const unreachable = 'Smok does not answer. If it is restarting, try again in a moment.';
export async function api<T = any>(path: string, method = 'GET', body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch('/api' + path, {
      method,
      headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (cause) {
    // Each browser has its own words for this, such as "TypeError: Failed to fetch".
    throw new Error(unreachable, { cause });
  }
  // An empty or non-JSON body (proxy page, crash) must not surface as a parser error.
  const result = await response.json().catch(() => null);
  if (result === null && response.ok && response.status !== 204)
    throw new Error('Smok returned an unreadable response. Retry, or restart the app.');
  if (result === null && !response.ok)
    throw new Error(`The request failed (HTTP ${response.status}). Retry, or restart the app.`);
  if (!response.ok)
    throw new Error(
      typeof result.detail === 'string'
        ? result.detail
        : 'The request could not be completed. Check the form values.',
    );
  return result;
}

function durableEventIdentity(event: SmokEvent): string | undefined {
  const id = event.data.id ?? event.data.request_id;
  if (typeof id === 'string' || typeof id === 'number')
    return JSON.stringify([event.type, event.data.worker ?? null, 'id', id]);
  if (event.type === 'turn_started' && typeof event.data.started_at === 'number')
    return JSON.stringify([event.type, event.data.worker ?? null, 'start', event.data.started_at]);
}

/** Longest suffix of the old log that is also a prefix of its newer snapshot. */
function suffixOverlap(previous: readonly string[] | string, incoming: readonly string[] | string) {
  if (!incoming.length) return 0;
  const fallback = new Uint32Array(incoming.length);
  for (let i = 1, length = 0; i < incoming.length; i++) {
    while (length && incoming[i] !== incoming[length]) length = fallback[length - 1];
    if (incoming[i] === incoming[length]) length++;
    fallback[i] = length;
  }
  let length = 0;
  for (let i = 0; i < previous.length; i++) {
    while (length && (length === incoming.length || previous[i] !== incoming[length]))
      length = fallback[length - 1];
    if (previous[i] === incoming[length]) length++;
  }
  return length;
}

/** Keep open rows and streamed paragraphs mounted when a snapshot replaces the log. */
export function reconcileEventSnapshot(
  previous: SmokEvent[],
  incoming: SmokEvent[],
  nextKey: () => number,
): SmokEvent[] {
  const signature = (event: SmokEvent) =>
    durableEventIdentity(event) || JSON.stringify([event.type, event.data]);
  // Each payload is serialized once; overlap matching is linear in the log length.
  const previousSignatures = previous.map(signature);
  const incomingSignatures = incoming.map(signature);
  const last = previous.at(-1);
  const streaming = last && ['text_delta', 'reasoning_delta'].includes(last.type);
  const stableLength = previous.length - (streaming ? 1 : 0);
  const overlap = suffixOverlap(previousSignatures.slice(0, stableLength), incomingSignatures);
  const retained = new Map<number, SmokEvent>();
  for (let i = 0; i < overlap; i++) retained.set(i, previous[stableLength - overlap + i]);
  const continuation = incoming[overlap];
  if (
    streaming &&
    continuation?.type === last.type &&
    continuation.data.worker === last.data.worker &&
    continuation.data.kind === last.data.kind &&
    typeof last.data.text === 'string' &&
    typeof continuation.data.text === 'string'
  ) {
    const oldText = last.data.text;
    const newText = continuation.data.text;
    if (
      overlap > 0 ||
      newText.startsWith(oldText) ||
      (newText.length === 100000 && suffixOverlap(oldText, newText) >= Math.min(32, oldText.length))
    )
      retained.set(overlap, last);
  }
  // Stable IDs also survive snapshots whose surrounding context has changed.
  const identified = new Map<string, SmokEvent>();
  for (const event of previous) {
    const identity = durableEventIdentity(event);
    if (identity) identified.set(identity, event);
  }
  const reserved = new Set([...retained.values()].map((event) => event.uiKey));
  const used = new Set<number>();
  return incoming.map((event, index) => {
    let uiKey = retained.get(index)?.uiKey;
    const identifiedKey = identified.get(incomingSignatures[index])?.uiKey;
    if (uiKey === undefined && identifiedKey !== undefined && !reserved.has(identifiedKey))
      uiKey = identifiedKey;
    // Some providers reuse tool IDs; never assign one React key to two rows.
    if (uiKey === undefined || used.has(uiKey)) uiKey = nextKey();
    used.add(uiKey);
    return { ...event, uiKey, live: false };
  });
}

/**
 * Put a longer, older window of the same log in front of the events already held.
 *
 * The rows on screen keep their objects (and so their keys, open state and any text
 * still streaming); only the part of `incoming` that precedes them is added. Either
 * window may be slightly ahead of the other while a turn runs. Returns nothing when the
 * two cannot be lined up, so the caller can fall back to replacing the log.
 */
export function prependEarlierEvents(
  previous: SmokEvent[],
  incoming: SmokEvent[],
  nextKey: () => number,
): SmokEvent[] | undefined {
  const used = new Set(previous.map((event) => event.uiKey));
  const adopt = (event: SmokEvent) => {
    let uiKey = nextKey();
    while (used.has(uiKey)) uiKey = nextKey();
    return { ...event, uiKey, live: false };
  };
  if (!previous.length) return incoming.map(adopt);
  const signature = (event: SmokEvent) =>
    durableEventIdentity(event) || JSON.stringify([event.type, event.data]);
  const streamed = (event?: SmokEvent) =>
    !!event && ['text_delta', 'reasoning_delta'].includes(event.type);
  // A paragraph still being written differs between the two windows; line up the rest.
  const held = previous
    .slice(0, previous.length - (streamed(previous.at(-1)) ? 1 : 0))
    .map(signature);
  const settled = incoming.slice(0, incoming.length - (streamed(incoming.at(-1)) ? 1 : 0));
  const fetched = settled.map(signature);
  if (!held.length) return;
  // Usually the fetched window ends where the held rows begin and run on.
  let start = fetched.length - suffixOverlap(fetched, held);
  if (start === fetched.length) {
    // Otherwise the fetched window may already contain newer events than the socket
    // has delivered: look for the held rows inside it.
    start = -1;
    search: for (let at = 0; at + held.length <= fetched.length; at++) {
      for (let i = 0; i < held.length; i++) if (fetched[at + i] !== held[i]) continue search;
      start = at;
      break;
    }
    if (start < 0) return;
  }
  return [...settled.slice(0, start).map(adopt), ...previous];
}

/** Rows kept in the browser unless a longer history was loaded for the session. */
export const defaultEventCap = 400;

export function mergeEvent(
  events: SmokEvent[],
  event: SmokEvent,
  cap = defaultEventCap,
): SmokEvent[] {
  const last = events.at(-1);
  if (
    ['text_delta', 'reasoning_delta'].includes(event.type) &&
    last?.type === event.type &&
    last.data.worker === event.data.worker &&
    last.data.kind === event.data.kind
  )
    return [
      ...events.slice(0, -1),
      {
        ...event,
        uiKey: last.uiKey,
        live: last.live,
        data: { ...event.data, text: (last.data.text + event.data.text).slice(-100000) },
      },
    ];
  return [...events, event].slice(-cap);
}
export const number = (n: number = 0) =>
  new Intl.NumberFormat('en-US', {
    notation: n >= 10000 ? 'compact' : 'standard',
    maximumFractionDigits: 1,
  }).format(n);
export const money = (n: number = 0) => '$' + n.toFixed(n > 0 && n < 0.01 ? 4 : 2);
