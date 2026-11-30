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
};
export type SmokEvent = {
  type: string;
  data: Data;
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
  pending: Data[];
  revision?: number;
};
export type VerificationReport = {
  task_id?: string | null;
  checkpoint: number | null;
  checkpoints?: number[];
  changed_files: string[];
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
  title: string;
  status: string;
  dependencies: string[];
  steps: { id: string; title: string; status: string }[];
  activity?: Data[];
  suggestions?: { kind: string; message: string }[];
  session_id?: string;
  receipt?: Data;
};
export type WorkbenchRun = {
  id: string;
  kind: string;
  status: string;
  session_id: string;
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
export async function api<T = any>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const response = await fetch('/api' + path, {
    method,
    headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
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

export function mergeEvent(events: SmokEvent[], event: SmokEvent): SmokEvent[] {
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
  return [...events, event].slice(-400);
}
export const number = (n: number = 0) =>
  new Intl.NumberFormat('en-US', {
    notation: n >= 10000 ? 'compact' : 'standard',
    maximumFractionDigits: 1,
  }).format(n);
export const money = (n: number = 0) => '$' + n.toFixed(n > 0 && n < 0.01 ? 4 : 2);
