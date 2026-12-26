import { useId, useState } from 'react';
import { useSettings } from '@/hooks/useSettings';
import type { Data } from '@/lib/api';
import {
  CheckSetting,
  ChoiceSetting,
  Issue,
  SettingRow,
  TextSetting,
  useSaving,
} from './SettingsField';
import { Button } from './ui/button';

const modes = [
  ['ask', 'Ask every time', 'You approve each edit and each command.'],
  ['auto-edit', 'Edit files freely', 'Smok edits without asking, and still asks before commands.'],
  ['full-auto', 'Don’t ask', 'Edits and commands run straight away. Best inside Docker.'],
] as const;

function describeRule(rule: Data) {
  const pattern = !['exact', undefined].includes(rule.match);
  const kinds: Record<string, string> = {
    file_edit: pattern ? 'Edits to files that match' : 'Edits to this file',
    run_shell: pattern ? 'Commands that match' : 'This command',
    lsp: 'Language server',
    extension: 'This exact request to a tool',
  };
  const command = Array.isArray(rule.command) ? rule.command.join(' ') : rule.command;
  return {
    title: rule.path || command || rule.name || rule.key?.slice(0, 12) || rule.tool,
    kind: kinds[rule.tool] || rule.tool,
    where: rule.sandbox?.backend === 'docker' ? ', in Docker' : '',
  };
}

export function SettingsPermissions() {
  const { settings } = useSettings();
  const group = useId();
  const mode = useSaving();
  const list = useSaving();
  // Letting Smok do everything is the one choice worth a second look.
  const [confirming, setConfirming] = useState(false);
  const [adding, setAdding] = useState(false);
  const rules: Data[] = settings.allow_rules || [];
  const sandbox: Data = settings.sandbox || {};
  const choose = (value: string) => {
    if (value === settings.permissions) return setConfirming(false);
    if (value === 'full-auto') return setConfirming(true);
    setConfirming(false);
    void mode.save(() => ({ permissions: value }));
  };
  const inSandbox = (field: string) => (value: unknown) => (current: Data) => ({
    sandbox: { ...current.sandbox, [field]: value },
  });
  return (
    <>
      <fieldset className="permission-modes">
        <legend className="screen-reader">When Smok asks you</legend>
        {modes.map(([value, title, about]) => (
          <div className="permission-mode" key={value}>
            <label>
              <input
                type="radio"
                name={group}
                value={value}
                checked={settings.permissions === value}
                aria-describedby={`${group}-${value}`}
                onChange={() => choose(value)}
                onClick={() => {
                  if (value === settings.permissions) setConfirming(false);
                }}
              />
              <span>
                <strong>{title}</strong>
                <span id={`${group}-${value}`}>{about}</span>
              </span>
            </label>
            {value === 'full-auto' && confirming && (
              <div className="setting-confirm" role="group" aria-label="Stop asking?">
                <span>
                  Smok will edit files and run commands in every task of this project without asking
                  {sandbox.backend === 'docker' ? '.' : ', directly on this computer.'}
                </span>
                <Button
                  onClick={() => {
                    setConfirming(false);
                    void mode.save(() => ({ permissions: 'full-auto' }));
                  }}
                >
                  Stop asking
                </Button>
                <Button variant="outline" onClick={() => setConfirming(false)}>
                  Keep asking
                </Button>
              </div>
            )}
          </div>
        ))}
      </fieldset>
      <Issue>{mode.issue}</Issue>
      <p className="setting-hint">
        This applies to new and open tasks here. One task can still have its own choice, under its
        message box.
      </p>
      <section aria-labelledby="always-allowed">
        <h2 id="always-allowed">Always allowed</h2>
        <Issue>{list.issue}</Issue>
        <ul className="settings-list" aria-label="Always allowed">
          {rules.map((rule, index) => {
            const { title, kind, where } = describeRule(rule);
            return (
              <SettingRow
                key={index + JSON.stringify(rule)}
                state="ok"
                title={<code>{title}</code>}
                note={`${kind}${where}`}
              >
                <Button
                  variant="outline"
                  aria-label={'Remove ' + title}
                  onClick={() => {
                    const same = JSON.stringify(rule);
                    void list.save((current) => {
                      const at = (current.allow_rules || []).findIndex(
                        (item: Data) => JSON.stringify(item) === same,
                      );
                      return {
                        allow_rules: (current.allow_rules || []).filter(
                          (_: Data, i: number) => i !== at,
                        ),
                      };
                    });
                  }}
                >
                  Remove
                </Button>
              </SettingRow>
            );
          })}
          {!rules.length && (
            <SettingRow
              state="none"
              title="Nothing yet"
              note="Choose “Always allow” when Smok asks, and it’s listed here"
            />
          )}
        </ul>
        {adding ? (
          <AddRule onClose={() => setAdding(false)} />
        ) : (
          <div className="settings-buttons">
            <Button variant="outline" onClick={() => setAdding(true)}>
              Allow something else
            </Button>
          </div>
        )}
        <p className="setting-hint">Plan mode never edits files, whatever is allowed here.</p>
      </section>
      <section aria-labelledby="where-commands-run">
        <h2 id="where-commands-run">Where commands run</h2>
        <div className="settings-grid">
          <ChoiceSetting
            label="Commands run"
            value={sandbox.backend || 'host'}
            options={[
              ['host', 'On this computer'],
              ['docker', 'In a Docker container'],
            ]}
            hint="Docker keeps them away from the rest of your files"
            edit={inSandbox('backend')}
          />
          {sandbox.backend === 'docker' && (
            <TextSetting
              label="Docker image"
              value={sandbox.image || ''}
              hint="It must already be on this computer"
              parse={(text) => {
                if (!text) throw Error('Enter an image, such as python:3.12.');
                return text;
              }}
              edit={inSandbox('image')}
            />
          )}
        </div>
        {sandbox.backend === 'docker' && (
          <CheckSetting
            label="Let the container use the network"
            checked={!!sandbox.network}
            edit={inSandbox('network')}
          />
        )}
      </section>
    </>
  );
}

function AddRule({ onClose }: { onClose: () => void }) {
  const saving = useSaving();
  const [tool, setTool] = useState('run_shell');
  const [value, setValue] = useState('');
  const [pattern, setPattern] = useState(false);
  const edits = tool === 'file_edit';
  return (
    <form
      className="settings-card"
      aria-label="Allow something else"
      onSubmit={async (event) => {
        event.preventDefault();
        const rule = {
          tool,
          [edits ? 'path' : 'command']: value.trim(),
          match: pattern ? (edits ? 'glob' : 'argv') : 'exact',
        };
        if (
          await saving.save((current) => ({ allow_rules: [...(current.allow_rules || []), rule] }))
        )
          onClose();
      }}
    >
      <h3>Allow something else</h3>
      <div className="settings-grid">
        <label>
          Without asking, Smok may
          <select
            aria-label="Without asking, Smok may"
            value={tool}
            onChange={(event) => setTool(event.target.value)}
          >
            <option value="run_shell">run a command</option>
            <option value="file_edit">edit a file</option>
          </select>
        </label>
        <label>
          {edits ? 'File in this project' : 'The whole command'}
          <input
            autoFocus
            value={value}
            onChange={(event) => setValue(event.target.value)}
            placeholder={edits ? 'src/app.py' : 'pytest'}
            spellCheck={false}
            autoComplete="off"
          />
        </label>
      </div>
      <label className="setting-tick">
        <input
          type="checkbox"
          checked={pattern}
          onChange={(event) => setPattern(event.target.checked)}
        />
        {edits ? 'This is a pattern, such as docs/*.md' : 'This is a pattern, such as pytest *'}
      </label>
      <Issue>{saving.issue}</Issue>
      <div className="settings-buttons">
        <Button disabled={!value.trim()}>Allow it</Button>
        <Button type="button" variant="ghost" onClick={onClose}>
          Cancel
        </Button>
      </div>
    </form>
  );
}
