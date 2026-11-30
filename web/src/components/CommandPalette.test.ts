import { describe, expect, it } from 'vitest';
import { matchCommands, type PaletteCommand } from './CommandPalette';

const command = (id: string, label: string, group = 'Actions', keywords = ''): PaletteCommand => ({
  id,
  label,
  group,
  keywords,
  run: () => {},
});
const commands = [
  command('new', 'New chat', 'Actions', 'session create'),
  command('plan', 'Switch to Plan mode', 'Actions', 'agent mode'),
  command('build', 'Switch to Build mode', 'Actions', 'agent mode'),
  command('s1', 'Fix the parser', 'Recent sessions', 'switch go open chat'),
];
const ids = (query: string) => matchCommands(commands, query).map((item) => item.id);

describe('matchCommands', () => {
  it('lists everything for an empty or blank query, in the given order', () => {
    expect(ids('')).toEqual(['new', 'plan', 'build', 's1']);
    expect(ids('   ')).toEqual(['new', 'plan', 'build', 's1']);
  });

  it('matches labels without regard to case', () => {
    expect(ids('PLAN')).toEqual(['plan']);
  });

  it('requires every word, in any order', () => {
    expect(ids('mode switch')).toEqual(['plan', 'build']);
    expect(ids('mode build')).toEqual(['build']);
    expect(ids('mode parser')).toEqual([]);
  });

  it('also matches keywords and the group name', () => {
    expect(ids('create')).toEqual(['new']);
    expect(ids('recent')).toEqual(['s1']);
    expect(ids('chat')).toEqual(['new', 's1']);
  });
});
