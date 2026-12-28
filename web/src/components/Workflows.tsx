import { useState } from 'react';
import { Dialog } from './ui/dialog';
import { Button } from './ui/button';
import { GitSetup, useGitSetup } from './work/GitSetup';
import type { Data } from '@/lib/api';
import { tools, type ToolChoice } from '@/lib/tools';
export function Workflows({
  view,
  start,
  onClose,
  run,
}: {
  view: Data;
  /** What was picked in the message box or in search. */
  start?: ToolChoice;
  onClose: () => void;
  run: (a: string, d: Data) => void;
}) {
  const [action, setAction] = useState(start?.action || 'review'),
    [text, setText] = useState(''),
    [role, setRole] = useState('explore'),
    [check, setCheck] = useState(''),
    [name, setName] = useState(start?.name || ''),
    [base, setBase] = useState(''),
    [values, setValues] = useState<Data>({});
  const needsGit = action === 'delegate' && role === 'edit';
  const git = useGitSetup(needsGit);
  const submit = () => {
    if (!git.ready) return;
    let data: Data = {};
    if (action === 'review') data = { base };
    if (action === 'delegate') data = { tasks: [{ role, task: text }] };
    if (action === 'start_process') data = { command: text };
    if (action === 'mcp') data = { name };
    if (['skill', 'recipe', 'command'].includes(action)) data = { name, arguments: text, values };
    if (action === 'replay') data = { session: name, base, check };
    run(action, data);
    onClose();
  };
  return (
    <Dialog
      open
      onOpenChange={onClose}
      title="Tools"
      description="The same tools as the smok command has."
    >
      <div className="settings-body">
        {needsGit && <GitSetup git={git} />}
        <label>
          Tool
          <select
            value={action}
            onChange={(e) => {
              setAction(e.target.value);
              setName('');
              setValues({});
            }}
          >
            {tools.map((tool) => (
              <option key={tool.action} value={tool.action}>
                {tool.title}
              </option>
            ))}
          </select>
        </label>
        {['delegate', 'start_process', 'skill', 'recipe', 'command'].includes(action) && (
          <label>
            {action === 'start_process'
              ? 'Command'
              : action === 'skill' || action === 'recipe' || action === 'command'
                ? 'Arguments'
                : 'Task'}
            <textarea value={text} onChange={(e) => setText(e.target.value)} rows={4} />
          </label>
        )}
        {action === 'delegate' && (
          <label>
            Role
            <select value={role} onChange={(e) => setRole(e.target.value)}>
              {['explore', 'plan', 'edit', 'review'].map((r) => (
                <option key={r}>{r}</option>
              ))}
            </select>
          </label>
        )}
        {['review', 'replay'].includes(action) && (
          <label>
            Base Git revision (optional)
            <input value={base} onChange={(e) => setBase(e.target.value)} />
          </label>
        )}
        {action === 'replay' && (
          <label>
            Task ID
            <input value={name} onChange={(e) => setName(e.target.value)} />
          </label>
        )}
        {action === 'replay' && (
          <label>
            Check command (optional)
            <input
              value={check}
              onChange={(e) => setCheck(e.target.value)}
              placeholder="python -m pytest"
            />
          </label>
        )}
        {action === 'mcp' && (
          <label>
            Server
            <select value={name} onChange={(e) => setName(e.target.value)}>
              <option value="">Choose a server</option>
              {(view.extensions?.mcp_servers || []).map((s: Data) => (
                <option key={s.name} value={s.name}>
                  {s.name}
                </option>
              ))}
            </select>
          </label>
        )}
        {['skill', 'recipe', 'command'].includes(action) && (
          <>
            <label>
              Which one
              <select
                value={name}
                onChange={(e) => {
                  setName(e.target.value);
                  setValues({});
                }}
              >
                <option value="">Choose one</option>
                {(
                  view.extensions?.[
                    action === 'skill' ? 'skills' : action === 'recipe' ? 'recipes' : 'commands'
                  ] || []
                ).map((d: Data) => (
                  <option key={d.name} value={d.name}>
                    {d.name} · {d.description}
                  </option>
                ))}
              </select>
            </label>
            {Object.entries(
              (
                view.extensions?.[
                  action === 'skill' ? 'skills' : action === 'recipe' ? 'recipes' : 'commands'
                ] || []
              ).find((d: Data) => d.name === name)?.parameters || {},
            ).map(([key, value]) => (
              <label key={key}>
                {key}
                {value === null ? ' (required)' : ''}
                <input
                  value={values[key] ?? value ?? ''}
                  onChange={(e) => setValues({ ...values, [key]: e.target.value })}
                />
              </label>
            ))}
          </>
        )}
        {action === 'compact' && (
          <p className="muted">
            Sums up the older messages and keeps the recent ones and your pinned files. It asks the
            model once.
          </p>
        )}
        {action === 'handoff' && (
          <p className="muted">
            Writes a summary of this task that you can edit, in the project’s .smok folder.
          </p>
        )}
        <p className="muted">
          Comparing models, second opinions, experiments and handing off to another app are under
          the + beside the message.
        </p>
      </div>
      <div className="dialog-footer">
        <Button variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button disabled={!git.ready} onClick={submit}>
          Start it
        </Button>
      </div>
    </Dialog>
  );
}
