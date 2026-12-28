import type { Data } from './api';

/** What the message box offers after a "/", and search offers by name. */
export type ToolChoice = { action: string; name?: string };
export type Tool = ToolChoice & { title: string; note: string };

export const tools: Tool[] = [
  { action: 'review', title: 'Review changes', note: 'Look for mistakes in what changed' },
  { action: 'delegate', title: 'Give a helper a task', note: 'It works in the background' },
  {
    action: 'start_process',
    title: 'Start a background command',
    note: 'Such as a server that keeps running',
  },
  { action: 'skill', title: 'Run a skill', note: 'Instructions your project keeps' },
  { action: 'recipe', title: 'Run a recipe', note: 'Several steps your project keeps' },
  { action: 'command', title: 'Run a custom command', note: 'A prompt your project keeps' },
  { action: 'compact', title: 'Shorten the conversation', note: 'Sum up the older messages' },
  { action: 'handoff', title: 'Write a summary', note: 'To continue somewhere else' },
  { action: 'replay', title: 'Replay an earlier task', note: 'See if it still comes out the same' },
  { action: 'mcp', title: 'Connect an MCP server', note: 'Use its tools in this task' },
  { action: 'reload', title: 'Reload extensions', note: 'After you changed their files' },
];

const kept = [
  ['skill', 'skills'],
  ['recipe', 'recipes'],
  ['command', 'commands'],
] as const;

/** The general tools, and everything the project itself keeps, by name. */
export function allTools(extensions: Data | undefined): Tool[] {
  return [
    ...kept.flatMap(([action, list]) =>
      ((extensions?.[list] || []) as Data[]).map((item) => ({
        action,
        name: String(item.name),
        title: String(item.name),
        note: String(item.description || tools.find((tool) => tool.action === action)!.title),
      })),
    ),
    ...tools.filter(
      ({ action }) =>
        !kept.some(([kind, list]) => kind === action && !extensions?.[list]?.length) &&
        !(action === 'mcp' && !extensions?.mcp_servers?.length),
    ),
  ];
}

export function findTools(list: Tool[], query: string) {
  const text = query.toLowerCase();
  return list.filter((tool) =>
    `${tool.title} ${tool.name ? tool.note : tool.action}`.toLowerCase().includes(text),
  );
}
