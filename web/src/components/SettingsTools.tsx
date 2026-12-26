import { Plus } from 'lucide-react';
import { useState } from 'react';
import { useSettings } from '@/hooks/useSettings';
import type { Data } from '@/lib/api';
import { ConfirmButton, Issue, SettingRow, useSaving } from './SettingsField';
import { Button } from './ui/button';

const lines = (text: string) =>
  text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);

export function SettingsTools({ servers }: { servers: Data[] }) {
  const { settings } = useSettings();
  const saving = useSaving();
  const [editing, setEditing] = useState<string>();
  const configured = Object.entries<Data>(settings.mcp_servers || {});
  const live = (name: string) => servers.find((row) => row.name === name && row.connected);
  return (
    <>
      <Issue>{saving.issue}</Issue>
      <ul className="settings-list" aria-label="Tools">
        <WebSearch />
        {configured.map(([name, server]) => {
          const on = server.enabled !== false;
          const connected = live(name);
          return (
            <SettingRow
              key={name}
              state={on ? 'ok' : 'none'}
              title={name}
              note={
                <>
                  {!on
                    ? 'Off'
                    : connected
                      ? `Connected in this chat, ${connected.tools} ${connected.tools === 1 ? 'tool' : 'tools'}`
                      : 'On. A task connects to it when it needs it, and asks you first'}
                  <div>
                    <code>{server.url ?? [server.command, ...(server.args || [])].join(' ')}</code>
                  </div>
                </>
              }
              below={
                editing === name && (
                  <ServerForm name={name} server={server} onClose={() => setEditing(undefined)} />
                )
              }
            >
              {editing !== name && (
                <Button
                  variant="outline"
                  aria-label={'Change ' + name}
                  onClick={() => setEditing(name)}
                >
                  Change
                </Button>
              )}
              <Button
                variant="outline"
                aria-label={`Turn ${on ? 'off' : 'on'} ${name}`}
                onClick={() =>
                  void saving.save((current) => {
                    const { enabled: _enabled, ...rest } = current.mcp_servers?.[name] || server;
                    return {
                      mcp_servers: {
                        ...current.mcp_servers,
                        [name]: on ? { ...rest, enabled: false } : rest,
                      },
                    };
                  })
                }
              >
                {on ? 'Turn off' : 'Turn on'}
              </Button>
            </SettingRow>
          );
        })}
      </ul>
      {editing === '' ? (
        <ServerForm onClose={() => setEditing(undefined)} />
      ) : (
        <div className="settings-buttons">
          <Button variant="outline" onClick={() => setEditing('')}>
            <Plus size={16} aria-hidden="true" />
            Add an MCP server
          </Button>
        </div>
      )}
      <p className="setting-hint">
        MCP servers run as programs on this computer, also when commands run in Docker. A model with
        a smaller tool set, under Models, doesn’t use any of these.
      </p>
    </>
  );
}

function WebSearch() {
  const { settings } = useSettings();
  const saving = useSaving();
  const [adding, setAdding] = useState(false);
  const [key, setKey] = useState('');
  const search: Data = settings.web_search || {};
  if (!search.provider) return null;
  const secret = (value: string | null) => () => ({ secrets: { [search.key]: value } });
  return (
    <SettingRow
      state={search.ready ? 'ok' : 'none'}
      title="Web search"
      note={
        search.provider === 'searxng'
          ? 'On, through your SearXNG server. Smok asks before each search'
          : search.ready
            ? 'On, through Brave Search. Smok asks before each search'
            : 'Off. It needs a Brave Search key'
      }
      below={
        <>
          <Issue>{saving.issue}</Issue>
          {adding && (
            <form
              className="settings-inline"
              onSubmit={async (event) => {
                event.preventDefault();
                if (await saving.save(secret(key.trim()))) {
                  setKey('');
                  setAdding(false);
                }
              }}
            >
              <input
                autoFocus
                type="password"
                autoComplete="new-password"
                aria-label="Brave Search key"
                placeholder="Paste your Brave Search key"
                maxLength={4096}
                value={key}
                onChange={(event) => setKey(event.target.value)}
              />
              <Button disabled={!key.trim()}>Save key</Button>
              <Button
                type="button"
                variant="ghost"
                onClick={() => {
                  setKey('');
                  setAdding(false);
                }}
              >
                Cancel
              </Button>
            </form>
          )}
        </>
      }
    >
      {search.provider === 'brave' &&
        !adding &&
        (search.saved ? (
          <ConfirmButton
            label="Turn off"
            name="web search"
            question="Remove its key? You’d have to paste it again."
            confirm="Turn it off"
            onConfirm={() => void saving.save(secret(null))}
          />
        ) : (
          !search.ready && (
            <Button
              variant="outline"
              aria-label="Add a key for web search"
              onClick={() => setAdding(true)}
            >
              Add a key
            </Button>
          )
        ))}
    </SettingRow>
  );
}

function ServerForm({
  name = '',
  server,
  onClose,
}: {
  name?: string;
  server?: Data;
  onClose: () => void;
}) {
  const saving = useSaving();
  const [label, setLabel] = useState(name);
  const [remote, setRemote] = useState(server?.url !== undefined);
  const [url, setUrl] = useState<string>(server?.url || '');
  const [command, setCommand] = useState<string>(server?.command || '');
  const [args, setArgs] = useState<string>((server?.args || []).join('\n'));
  const [variables, setVariables] = useState<string>((server?.env_vars || []).join('\n'));
  const [readOnly, setReadOnly] = useState<string>((server?.read_only || []).join('\n'));
  const [headers, setHeaders] = useState<string>(
    Object.entries(server?.headers_env || {})
      .map(([key, value]) => `${key}=${value}`)
      .join('\n'),
  );
  const submit = async () => {
    const title = label.trim();
    // Settings this form doesn't show, such as a tool list or a time limit, stay.
    const {
      command: _command,
      args: _args,
      url: _url,
      env_vars: _env,
      headers_env: _headers,
      read_only: _read,
      ...kept
    } = server || {};
    const config: Data = {
      ...kept,
      ...(remote
        ? {
            url: url.trim(),
            ...(lines(headers).length
              ? {
                  headers_env: Object.fromEntries(
                    lines(headers).map((line) => {
                      const [key, ...value] = line.split('=');
                      return [key.trim(), value.join('=').trim()];
                    }),
                  ),
                }
              : {}),
          }
        : { command: command.trim(), args: lines(args) }),
      ...(lines(variables).length ? { env_vars: lines(variables) } : {}),
      ...(lines(readOnly).length ? { read_only: lines(readOnly) } : {}),
    };
    const saved = await saving.save((current) => {
      const others = { ...current.mcp_servers };
      delete others[name];
      if (others[title]) throw Error('Another server already has this name.');
      return { mcp_servers: { ...others, [title]: config } };
    });
    if (saved) onClose();
  };
  return (
    <form
      className="settings-card"
      aria-label={name ? 'Change ' + name : 'Add an MCP server'}
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      {!name && <h2>Add an MCP server</h2>}
      <div className="settings-grid">
        <label>
          Name
          <input
            autoFocus
            value={label}
            onChange={(event) => setLabel(event.target.value)}
            placeholder="playwright"
            spellCheck={false}
            autoComplete="off"
          />
        </label>
        <label>
          What it is
          <select
            aria-label="What it is"
            value={remote ? 'http' : 'stdio'}
            onChange={(event) => setRemote(event.target.value === 'http')}
          >
            <option value="stdio">A command on this computer</option>
            <option value="http">A web address</option>
          </select>
        </label>
      </div>
      {remote ? (
        <label>
          Address
          <input
            value={url}
            onChange={(event) => setUrl(event.target.value)}
            placeholder="https://"
            spellCheck={false}
            autoComplete="off"
          />
        </label>
      ) : (
        <div className="settings-grid">
          <label>
            Command
            <input
              value={command}
              onChange={(event) => setCommand(event.target.value)}
              placeholder="npx"
              spellCheck={false}
              autoComplete="off"
            />
          </label>
          <label>
            Its arguments, one per line
            <textarea
              aria-label="Its arguments, one per line"
              rows={2}
              value={args}
              onChange={(event) => setArgs(event.target.value)}
              placeholder={'-y\n@playwright/mcp@latest'}
              spellCheck={false}
            />
          </label>
        </div>
      )}
      <details className="settings-advanced">
        <summary>Advanced: environment, Plan mode</summary>
        <div className="settings-advanced-body">
          <label>
            Environment variables it may read, one name per line
            <textarea
              aria-label="Environment variables it may read, one name per line"
              rows={2}
              value={variables}
              onChange={(event) => setVariables(event.target.value)}
              spellCheck={false}
            />
          </label>
          <label>
            Its tools that only read, one per line. Plan mode can use these
            <textarea
              aria-label="Its tools that only read, one per line. Plan mode can use these"
              rows={2}
              value={readOnly}
              onChange={(event) => setReadOnly(event.target.value)}
              spellCheck={false}
            />
          </label>
          {remote && (
            <label>
              Headers from the environment, one Header=NAME per line
              <textarea
                aria-label="Headers from the environment, one Header=NAME per line"
                rows={2}
                value={headers}
                onChange={(event) => setHeaders(event.target.value)}
                spellCheck={false}
              />
            </label>
          )}
        </div>
      </details>
      <Issue>{saving.issue}</Issue>
      <div className="settings-buttons">
        <Button disabled={!label.trim() || !(remote ? url : command).trim()}>
          {name ? 'Save changes' : 'Add it'}
        </Button>
        <Button type="button" variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        {name && (
          <ConfirmButton
            label="Remove"
            name={name}
            question="Remove this server?"
            confirm="Remove it"
            onConfirm={() =>
              void saving.save((current) => {
                const { [name]: _gone, ...others } = current.mcp_servers || {};
                return { mcp_servers: others };
              })
            }
          />
        )}
      </div>
    </form>
  );
}
