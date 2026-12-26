import { useState } from 'react';
import { Dialog } from './ui/dialog';
import { Button } from './ui/button';
import { GitSetup, useGitSetup } from './work/GitSetup';
import type { Data } from '@/lib/api';
export function Workflows({
  view,
  onClose,
  run,
}: {
  view: Data;
  onClose: () => void;
  run: (a: string, d: Data) => void;
}) {
  const [action, setAction] = useState('review'),
    [text, setText] = useState(''),
    [role, setRole] = useState('explore'),
    [check, setCheck] = useState(''),
    [name, setName] = useState(''),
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
  const options = [
    ['review', 'Review changes'],
    ['reload', 'Reload extensions'],
    ['compact', 'Compact context'],
    ['handoff', 'Export handoff'],
    ['delegate', 'Delegate a task'],
    ['replay', 'Replay a session'],
    ['start_process', 'Start background command'],
    ['mcp', 'Connect MCP server'],
    ['skill', 'Run skill'],
    ['recipe', 'Run recipe'],
    ['command', 'Run custom command'],
  ];
  return (
    <Dialog
      open
      onOpenChange={onClose}
      title="Workspace tools"
      description="Run the same workflows available in the CLI."
    >
      <div className="settings-body">
        {needsGit && <GitSetup git={git} />}
        <label>
          Workflow
          <select
            value={action}
            onChange={(e) => {
              setAction(e.target.value);
              setName('');
              setValues({});
            }}
          >
            {options.map(([v, l]) => (
              <option key={v} value={v}>
                {l}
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
            Session ID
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
              Extension
              <select
                value={name}
                onChange={(e) => {
                  setName(e.target.value);
                  setValues({});
                }}
              >
                <option value="">Choose an extension</option>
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
            Summarizes older complete exchanges, keeping recent messages and your pins. Uses one
            model request.
          </p>
        )}
        {action === 'handoff' && (
          <p className="muted">
            Creates an editable session summary in the workspace metadata folder.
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
          Run workflow
        </Button>
      </div>
    </Dialog>
  );
}
