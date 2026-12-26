import { describe, expect, it } from 'vitest';
import { allTools, findTools } from './tools';

const extensions = {
  skills: [{ name: 'release', description: 'Prepare a release' }],
  recipes: [],
  commands: [{ name: 'explain' }],
  mcp_servers: [],
};

describe('allTools', () => {
  it('names what the project keeps and leaves out what it has none of', () => {
    const list = allTools(extensions);
    expect(list.slice(0, 2)).toEqual([
      { action: 'skill', name: 'release', title: 'release', note: 'Prepare a release' },
      { action: 'command', name: 'explain', title: 'explain', note: 'Run a custom command' },
    ]);
    const general = list.filter((tool) => !tool.name).map((tool) => tool.action);
    expect(general).toContain('review');
    expect(general).toContain('skill');
    expect(general).not.toContain('recipe');
    expect(general).not.toContain('mcp');
  });

  it('works before the project has answered', () => {
    expect(allTools(undefined).map((tool) => tool.action)).toContain('compact');
  });
});

describe('findTools', () => {
  it('finds a tool by its title, its short name or what a kept one does', () => {
    const list = allTools(extensions);
    expect(findTools(list, 'shorten').map((tool) => tool.action)).toEqual(['compact']);
    expect(findTools(list, 'comp').map((tool) => tool.action)).toEqual(['compact']);
    expect(findTools(list, 'PREPARE').map((tool) => tool.title)).toEqual(['release']);
    expect(findTools(list, 'nothing like it')).toEqual([]);
  });
});
