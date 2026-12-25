import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  persistWorkspaceNavigation,
  registerWorkspaceNavigation,
  restoredWorkspaceSelection,
  restoreWorkspaceNavigation,
  saveWorkspaceForNavigation,
} from './project-navigation';

const storageKey = 'smok.workspace-navigation.v1';
const empty = { selected: '', drafts: {}, queued: {} };
const draft = (prompt: string, revision = 1) => ({ prompt, attachments: [], revision });
const image = { name: 'a.png', media_type: 'image/png', data: 'AAAA' };

let stored: Map<string, string>;
let failWrites = false;
beforeEach(() => {
  stored = new Map();
  failWrites = false;
  vi.stubGlobal('sessionStorage', {
    getItem: (key: string) => stored.get(key) ?? null,
    setItem: (key: string, value: string) => {
      if (failWrites) throw new DOMException('Quota exceeded', 'QuotaExceededError');
      stored.set(key, value);
    },
  });
});
afterEach(() => vi.unstubAllGlobals());
const store = (value: unknown) =>
  stored.set(storageKey, typeof value === 'string' ? value : JSON.stringify(value));

describe('restoreWorkspaceNavigation', () => {
  it('starts empty when nothing was saved', () => {
    expect(restoreWorkspaceNavigation()).toEqual(empty);
    expect(restoredWorkspaceSelection()).toBe('');
  });

  it('starts empty when storage is unavailable', () => {
    vi.stubGlobal('sessionStorage', {
      getItem: () => {
        throw new DOMException('Denied', 'SecurityError');
      },
    });
    expect(restoreWorkspaceNavigation()).toEqual(empty);
  });

  it.each([
    ['unparseable text', '{not json'],
    ['another version', { version: 2, selected: 's1', drafts: {} }],
    ['a selection that is not text', { version: 1, selected: 7, drafts: {} }],
    ['missing drafts', { version: 1, selected: 's1' }],
    ['drafts in a list', { version: 1, selected: 's1', drafts: [] }],
    ['a null payload', 'null'],
  ])('ignores %s', (_, value) => {
    store(value);
    expect(restoreWorkspaceNavigation()).toEqual(empty);
  });

  it('ignores a payload larger than five million characters', () => {
    store({ version: 1, selected: 's1', drafts: { s1: draft('x'.repeat(5_000_000)) } });
    expect(restoreWorkspaceNavigation()).toEqual(empty);
  });

  it('restores the selection and every well-formed draft', () => {
    const drafts = {
      s1: draft('Unsent thought', 3),
      s2: { ...draft('', 1), attachments: [image] },
    };
    store({ version: 1, selected: 's2', drafts });
    expect(restoreWorkspaceNavigation()).toEqual({ selected: 's2', drafts, queued: {} });
    expect(restoredWorkspaceSelection()).toBe('s2');
  });

  it('drops malformed drafts and keeps the rest', () => {
    store({
      version: 1,
      selected: 's1',
      drafts: {
        good: draft('Keep me'),
        ['x'.repeat(201)]: draft('Identifier too long'),
        nothing: null,
        promptless: { attachments: [], revision: 1 },
        negative: draft('Negative revision', -1),
        fractional: draft('Fractional revision', 1.5),
        unlisted: { prompt: 'No attachment list', attachments: 'a.png', revision: 1 },
        partial: { prompt: 'Bad attachment', attachments: [{ name: 'a.png' }], revision: 1 },
        hollow: { prompt: 'Empty attachment', attachments: [null], revision: 1 },
      },
    });
    expect(restoreWorkspaceNavigation()).toEqual({
      selected: 's1',
      drafts: { good: draft('Keep me') },
      queued: {},
    });
  });

  it('retains a check-only draft separately from checks on a queued message', () => {
    const value = {
      selected: 's1',
      drafts: { s1: { ...draft(''), checks: 'npm test\nnpm run build' } },
      queued: { s1: { prompt: 'Fix it', attachments: [], checks: 'npm run lint' } },
    };
    persistWorkspaceNavigation(value);
    expect(restoreWorkspaceNavigation()).toEqual(value);
  });

  it('restores well-formed queued follow-ups and drops the rest', () => {
    store({
      version: 1,
      selected: 's1',
      drafts: {},
      queued: {
        s1: { prompt: 'Then run the tests', attachments: [image], extra: 'ignored' },
        blank: { prompt: '   ', attachments: [] },
        promptless: { attachments: [] },
        unlisted: { prompt: 'No attachment list' },
        partial: { prompt: 'Bad attachment', attachments: [{ name: 'a.png' }] },
        nothing: null,
        ['x'.repeat(201)]: { prompt: 'Identifier too long', attachments: [] },
      },
    });
    expect(restoreWorkspaceNavigation().queued).toEqual({
      s1: { prompt: 'Then run the tests', attachments: [image] },
    });
  });

  it('ignores a queue that is not a map', () => {
    store({ version: 1, selected: 's1', drafts: {}, queued: [{ prompt: 'x', attachments: [] }] });
    expect(restoreWorkspaceNavigation()).toEqual({ selected: 's1', drafts: {}, queued: {} });
  });

  it('stores a draft named __proto__ as data, not as a prototype', () => {
    store(
      `{"version":1,"selected":"s1","drafts":{"__proto__":${JSON.stringify(draft('Sneaky'))}}}`,
    );
    const { drafts } = restoreWorkspaceNavigation();
    expect(Object.keys(drafts)).toEqual(['__proto__']);
    expect(Object.getPrototypeOf(drafts)).toBe(Object.prototype);
    expect(({} as Record<string, unknown>).prompt).toBeUndefined();
  });
});

describe('persistWorkspaceNavigation', () => {
  it('writes nothing before a session is selected', () => {
    persistWorkspaceNavigation({ selected: '', drafts: { s1: draft('Unsent') } });
    expect(stored.size).toBe(0);
  });

  it('saves the selection with only the drafts that hold something', () => {
    persistWorkspaceNavigation({
      selected: 's1',
      drafts: {
        s1: draft('Unsent thought', 4),
        s2: draft('', 9),
        s3: { ...draft('', 2), attachments: [image] },
      },
    });
    expect(JSON.parse(stored.get(storageKey)!)).toEqual({
      version: 1,
      selected: 's1',
      drafts: { s1: draft('Unsent thought', 4), s3: { ...draft('', 2), attachments: [image] } },
    });
  });

  it('round-trips through restore', () => {
    const value = {
      selected: 's1',
      drafts: { s1: { ...draft('Hi', 2), attachments: [image] } },
      queued: { s2: { prompt: 'Then run the tests', attachments: [image] } },
    };
    persistWorkspaceNavigation(value);
    expect(restoreWorkspaceNavigation()).toEqual(value);
  });

  it('saves a queued follow-up even when no draft is open, and omits an empty queue', () => {
    persistWorkspaceNavigation({
      selected: 's1',
      drafts: {},
      queued: { s1: { prompt: 'Then run the tests', attachments: [] } },
    });
    expect(JSON.parse(stored.get(storageKey)!)).toEqual({
      version: 1,
      selected: 's1',
      drafts: {},
      queued: { s1: { prompt: 'Then run the tests', attachments: [] } },
    });
    persistWorkspaceNavigation({ selected: 's1', drafts: {}, queued: {} });
    expect(JSON.parse(stored.get(storageKey)!)).toEqual({ version: 1, selected: 's1', drafts: {} });
  });

  it('tells the user when a queued follow-up cannot be saved', () => {
    failWrites = true;
    expect(() =>
      persistWorkspaceNavigation({
        selected: 's1',
        drafts: {},
        queued: { s1: { prompt: 'Then run the tests', attachments: [] } },
      }),
    ).toThrow('could not be saved for switching projects');
  });

  it('tells the user when a draft cannot be saved', () => {
    failWrites = true;
    expect(() =>
      persistWorkspaceNavigation({ selected: 's1', drafts: { s1: draft('Unsent') } }),
    ).toThrow('Your draft could not be saved for switching projects.');
  });

  it('refuses a draft too large to restore later', () => {
    expect(() =>
      persistWorkspaceNavigation({
        selected: 's1',
        drafts: { s1: draft('x'.repeat(5_000_001)) },
      }),
    ).toThrow('Your draft could not be saved for switching projects.');
    expect(stored.size).toBe(0);
  });

  it('stays quiet about a storage failure when there is no draft to lose', () => {
    failWrites = true;
    expect(() =>
      persistWorkspaceNavigation({ selected: 's1', drafts: { s1: draft('') } }),
    ).not.toThrow();
  });
});

describe('saveWorkspaceForNavigation', () => {
  it('does nothing while no workspace is registered', () => {
    expect(() => saveWorkspaceForNavigation()).not.toThrow();
  });

  it('runs the registered save until it is unregistered', () => {
    const save = vi.fn();
    const unregister = registerWorkspaceNavigation(save);
    saveWorkspaceForNavigation();
    expect(save).toHaveBeenCalledTimes(1);
    unregister();
    saveWorkspaceForNavigation();
    expect(save).toHaveBeenCalledTimes(1);
  });

  it('keeps the newest workspace when an older one unregisters late', () => {
    const first = vi.fn();
    const second = vi.fn();
    const unregisterFirst = registerWorkspaceNavigation(first);
    const unregisterSecond = registerWorkspaceNavigation(second);
    unregisterFirst();
    saveWorkspaceForNavigation();
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledTimes(1);
    unregisterSecond();
  });

  it('lets a failing save reach the caller so navigation can be cancelled', () => {
    const unregister = registerWorkspaceNavigation(() => {
      throw new Error('Draft storage is full.');
    });
    expect(() => saveWorkspaceForNavigation()).toThrow('Draft storage is full.');
    unregister();
  });
});
