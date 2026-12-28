import { ExternalLink, Plus, RefreshCw } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useSettings } from '@/hooks/useSettings';
import { api, type Data } from '@/lib/api';
import { activeRun, AgentRuns } from './AgentRuns';
import { ConfirmButton, errorText, Issue, SettingRow, useSaving } from './SettingsField';
import { Button } from './ui/button';

export type NativeProvider = 'codex' | 'claude-code';
type Account = {
  /** The provider the server signs in to, and what its login is called. */
  provider: string;
  login: string;
  native?: NativeProvider;
  title: string;
  install?: string;
};
const accounts: Account[] = [
  {
    provider: 'openai',
    login: 'codex',
    native: 'codex',
    title: 'Codex',
    install: 'npm install -g @openai/codex',
  },
  {
    provider: 'anthropic',
    login: 'claude-code',
    native: 'claude-code',
    title: 'Claude Code',
    install: 'npm install -g @anthropic-ai/claude-code',
  },
  { provider: 'openrouter', login: 'openrouter', title: 'OpenRouter' },
];
const waiting = (login?: Data) => !!login && ['starting', 'waiting'].includes(login.status);
/** A slow answer from before must not bring back a sign-in that has finished. */
const mergeLogin = (previous: Data | undefined, value: Data | undefined) =>
  previous?.id && previous.id === value?.id && !waiting(previous) && waiting(value)
    ? previous
    : value;

export function SettingsAccounts({
  onUseModel,
  onUseAccount,
  onModels,
  onModelsChanged,
}: {
  onUseModel: (model: string) => void;
  onUseAccount: (provider: NativeProvider) => Promise<void> | void;
  onModels: () => void;
  onModelsChanged: () => void;
}) {
  const { settings, refresh } = useSettings();
  const alive = useRef(true);
  const operation = useRef(0);
  const [data, setData] = useState<Data>();
  const [native, setNative] = useState<Data[]>();
  const [login, setLogin] = useState<Data>();
  const [pending, setPending] = useState('');
  const [issue, setIssue] = useState<{ at: string; text: string }>();
  const [agentRunning, setAgentRunning] = useState(false);
  const [adding, setAdding] = useState<string>();
  const perform = async (
    at: string,
    name: string,
    task: (current: () => boolean) => Promise<void>,
  ) => {
    const revision = ++operation.current;
    const current = () => alive.current && revision === operation.current;
    setPending(name);
    setIssue(undefined);
    try {
      await task(current);
    } catch (error) {
      if (current()) setIssue({ at, text: errorText(error) });
    } finally {
      if (current()) setPending('');
    }
  };
  const checkAccounts = async (current: () => boolean) => {
    const result = await api('/connections/native/status', 'POST');
    if (!current()) return;
    setNative(result.connections || []);
    const open = (result.logins || [])
      .filter(waiting)
      .sort((a: Data, b: Data) => String(b.created_at).localeCompare(String(a.created_at)))[0];
    setLogin((old) => (waiting(old) ? old : open || old));
  };
  useEffect(() => {
    alive.current = true;
    void perform('accounts', 'Checking your accounts', async (current) => {
      const result = await api('/connections');
      if (!current()) return;
      setData(result);
      setLogin((result.logins || []).find(waiting));
      setAgentRunning((result.runs || []).some(activeRun));
      await checkAccounts(current);
    });
    return () => {
      alive.current = false;
      operation.current += 1;
    };
  }, []);

  useEffect(() => {
    if (!waiting(login) || !login?.id) return;
    let valid = true;
    let timer: ReturnType<typeof setTimeout>;
    const identifier = login.id;
    const poll = async () => {
      try {
        const result = await api(`/connections/logins/${identifier}`);
        if (!valid) return;
        setLogin((old) => (old?.id === identifier && waiting(old) ? mergeLogin(old, result) : old));
      } catch {
        // The sign-in goes on in the browser; the next look can still find it done.
      }
      if (valid) timer = setTimeout(poll, 1000);
    };
    timer = setTimeout(poll, 500);
    return () => {
      valid = false;
      clearTimeout(timer);
    };
  }, [login?.id, login?.status]);

  const refreshSettings = useRef(refresh);
  const modelsChanged = useRef(onModelsChanged);
  useEffect(() => {
    refreshSettings.current = refresh;
    modelsChanged.current = onModelsChanged;
  });
  useEffect(() => {
    if (login?.status !== 'completed') return;
    let valid = true;
    void Promise.all([refreshSettings.current(), api('/connections/native/status', 'POST')])
      .then(([, result]) => {
        if (!valid) return;
        setNative(result.connections || []);
        modelsChanged.current();
      })
      .catch(() => {
        if (valid)
          setIssue({ at: 'accounts', text: 'You’re signed in. Check again to see the account.' });
      });
    return () => {
      valid = false;
    };
  }, [login?.id, login?.status]);

  const signIn = (account: Account) =>
    perform(account.provider, `Opening the ${account.title} sign-in`, async (current) => {
      // One sign-in at a time: the browser page of the one before stops counting.
      if (waiting(login) && login?.provider !== account.login) {
        const cancelled = await api(`/connections/logins/${login!.id}/cancel`, 'POST');
        if (!current()) return;
        setLogin((old) => mergeLogin(old, cancelled));
      }
      const result = await api(`/connections/providers/${account.provider}/authorize`, 'POST', {
        method: 'account',
      });
      if (current()) setLogin((old) => mergeLogin(old, result.login));
    });
  const busy = !!pending || agentRunning;
  const secrets: Data[] = settings.secrets || [];
  const providers: Data[] = data?.providers || [];
  const keyTitle = (name: string) =>
    [
      ...new Set(
        providers
          .filter((row) => row.api_key_env === name && row.id !== 'openai-chat')
          .map((row) => row.label.replace(/ API( .*)?$/, '')),
      ),
    ].join(', ') || (name === settings.web_search?.key ? 'Web search' : name);
  const describe = (account: Account) => {
    const row = native?.find((item) => item.id === account.native);
    if (!account.native) {
      const connected = secrets.find((item) => item.name === 'OPENROUTER_API_KEY')?.configured;
      return {
        connected,
        note: connected
          ? 'Connected. Uses your OpenRouter credits'
          : 'Uses your OpenRouter credits. Its key, and any keys saved here before, go to your system’s key store',
      };
    }
    if (!native) return { connected: false, note: 'Checking…', busy: true };
    if (row?.ready) return { connected: true, note: `Signed in through the ${account.title} app` };
    if (!row?.installed)
      return {
        connected: false,
        note: (
          <>
            Not installed. Run <code>{account.install}</code>, then sign in
          </>
        ),
      };
    if (row.authenticated)
      return {
        connected: false,
        note: 'Signed in with an API account, which bills separately. Sign in with your plan to use it for tasks',
      };
    return { connected: false, note: 'Installed, not signed in', error: row.error };
  };
  return (
    <>
      {issue?.at === 'accounts' && <Issue>{issue.text}</Issue>}
      {agentRunning && (
        <p role="status">
          An agent is running, at the bottom of this page. Sign-ins and keys can change when it
          ends.
        </p>
      )}
      <ul className="settings-list" aria-label="Accounts">
        {accounts.map((account) => {
          const { connected, note, busy: checking, error } = describe(account);
          const here = login?.provider === account.login ? login : undefined;
          return (
            <SettingRow
              key={account.provider}
              state={checking ? 'busy' : connected ? 'ok' : 'none'}
              title={account.title}
              note={
                <>
                  {note}
                  {error && !connected && <div>{error}</div>}
                </>
              }
              below={
                <>
                  {issue?.at === account.provider && <Issue>{issue.text}</Issue>}
                  {here && !(connected && here.status === 'completed') && (
                    <SignIn
                      login={here}
                      title={account.title}
                      disabled={!!pending}
                      onOpen={() =>
                        perform(account.provider, 'Opening the page', async (current) => {
                          const result = await api(`/connections/logins/${here.id}/open`, 'POST');
                          if (!current()) return;
                          setLogin((old) => mergeLogin(old, result.login || result));
                          if (result.opened === false)
                            setIssue({
                              at: account.provider,
                              text: here.command
                                ? 'The browser could not be opened. Run the command below instead.'
                                : 'The browser could not be opened. Open your browser and try again.',
                            });
                        })
                      }
                      onCancel={() =>
                        perform(account.provider, 'Cancelling the sign-in', async (current) => {
                          const result = await api(`/connections/logins/${here.id}/cancel`, 'POST');
                          if (current()) setLogin((old) => mergeLogin(old, result));
                        })
                      }
                    />
                  )}
                </>
              }
            >
              {connected
                ? account.native && (
                    <Button
                      variant="outline"
                      disabled={busy}
                      aria-label={'Use in this task: ' + account.title}
                      onClick={() =>
                        void perform(account.provider, 'Choosing a model', async () => {
                          await onUseAccount(account.native!);
                        })
                      }
                    >
                      Use in this task
                    </Button>
                  )
                : !waiting(here) &&
                  !checking && (
                    <Button
                      variant="outline"
                      disabled={busy}
                      aria-label={'Sign in to ' + account.title}
                      onClick={() => void signIn(account)}
                    >
                      Sign in
                    </Button>
                  )}
            </SettingRow>
          );
        })}
      </ul>
      <div className="settings-buttons">
        <Button
          variant="outline"
          disabled={busy}
          onClick={() =>
            void perform('accounts', 'Checking your accounts', async (current) => {
              await checkAccounts(current);
              if (current()) onModelsChanged();
            })
          }
        >
          <RefreshCw size={15} aria-hidden="true" />
          Check again
        </Button>
        <Button variant="outline" onClick={onModels}>
          See the models
        </Button>
        <span role="status" className="settings-progress">
          {pending && pending + '…'}
        </span>
      </div>

      <section aria-labelledby="api-keys">
        <h2 id="api-keys">API keys</h2>
        <p>
          {settings.credential_storage?.mode === 'keyring'
            ? 'Kept in your system’s key store. '
            : 'Kept in a private file in this project’s .smok folder. '}
          Smok never shows a saved key again. Providers bill keys by use.
        </p>
        <ul className="settings-list" aria-label="API keys">
          {secrets
            .filter((secret) => secret.configured || secret.saved)
            .map((secret) => (
              <SavedKey
                key={secret.name}
                secret={secret}
                title={keyTitle(secret.name)}
                disabled={busy}
              />
            ))}
          {!secrets.some((secret) => secret.configured || secret.saved) && (
            <SettingRow state="none" title="No keys yet" note="Your subscriptions don’t need one" />
          )}
        </ul>
        {adding === undefined ? (
          <div className="settings-buttons">
            <Button variant="outline" disabled={!data || busy} onClick={() => setAdding('openai')}>
              <Plus size={16} aria-hidden="true" />
              Add a key
            </Button>
            <Button variant="outline" disabled={!data || busy} onClick={() => setAdding('local')}>
              <Plus size={16} aria-hidden="true" />
              Connect a server
            </Button>
          </div>
        ) : (
          <ProviderForm
            key={adding}
            providers={providers}
            initial={adding}
            disabled={busy}
            onClose={() => setAdding(undefined)}
            onModels={onModels}
            onUseModel={onUseModel}
          />
        )}
        <KeyStorage />
      </section>
      {data && (
        <AgentRuns
          initial={data.runs || []}
          accounts={native || []}
          signingIn={waiting(login)}
          onRunning={setAgentRunning}
        />
      )}
    </>
  );
}

function SignIn({
  login,
  title,
  disabled,
  onOpen,
  onCancel,
}: {
  login: Data;
  title: string;
  disabled: boolean;
  onOpen: () => void;
  onCancel: () => void;
}) {
  const open = waiting(login);
  return (
    <section className="settings-card" aria-label={`Sign-in to ${title}`}>
      <strong>
        {login.status === 'completed'
          ? 'Signed in'
          : open
            ? // The browser step is done; the key is saved once the running turn ends.
              login.pending_save
              ? 'Authorized, saving your key'
              : 'Finish signing in, in your browser'
            : `Sign-in ${String(login.status || 'stopped').replaceAll('_', ' ')}`}
      </strong>
      <p role="status">{login.message}</p>
      {login.error && <Issue>{login.error}</Issue>}
      {open && (
        <p>
          {login.pending_save
            ? 'Nothing more is needed in your browser.'
            : 'This page notices by itself when you’re done.'}
        </p>
      )}
      {login.command && <pre>{login.command}</pre>}
      {open && (
        <div className="settings-buttons">
          {login.url && (
            <Button variant="outline" disabled={disabled} onClick={onOpen}>
              <ExternalLink size={15} aria-hidden="true" />
              Open the page again
            </Button>
          )}
          {login.id && (
            <Button variant="ghost" disabled={disabled} onClick={onCancel}>
              Cancel sign-in
            </Button>
          )}
        </div>
      )}
    </section>
  );
}

function SavedKey({ secret, title, disabled }: { secret: Data; title: string; disabled: boolean }) {
  const saving = useSaving();
  const [replacing, setReplacing] = useState(false);
  const [key, setKey] = useState('');
  return (
    <SettingRow
      state="ok"
      title={title}
      note={
        <>
          <code>{secret.name}</code> ·{' '}
          {secret.saved ? 'Saved on this computer' : 'From the environment Smok started in'}
        </>
      }
      below={
        <>
          <Issue>{saving.issue}</Issue>
          {replacing && (
            <form
              className="settings-inline"
              onSubmit={async (event) => {
                event.preventDefault();
                if (await saving.save(() => ({ secrets: { [secret.name]: key.trim() } }))) {
                  setKey('');
                  setReplacing(false);
                }
              }}
            >
              <input
                autoFocus
                type="password"
                autoComplete="new-password"
                aria-label={`New key for ${title}`}
                placeholder="Paste the new key"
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
                  setReplacing(false);
                }}
              >
                Cancel
              </Button>
            </form>
          )}
        </>
      }
    >
      {!replacing && (
        <Button
          variant="outline"
          disabled={disabled}
          aria-label={`Replace the key for ${title}`}
          onClick={() => setReplacing(true)}
        >
          Replace
        </Button>
      )}
      {secret.saved && (
        <ConfirmButton
          label="Remove"
          name={`the key for ${title}`}
          question="Remove this key?"
          confirm="Remove it"
          disabled={disabled}
          onConfirm={() => void saving.save(() => ({ secrets: { [secret.name]: null } }))}
        />
      )}
    </SettingRow>
  );
}

function KeyStorage() {
  const { settings, run } = useSettings();
  const saving = useSaving();
  const storage = settings.credential_storage;
  if (!storage || storage.mode !== 'file' || !storage.available) return null;
  return (
    <div className="settings-card">
      <strong>Your system’s key store is safer</strong>
      <p>
        It protects keys with your computer’s own sign-in. New keys go there too, and the file is
        emptied.
      </p>
      <Issue>{saving.issue}</Issue>
      <div className="settings-buttons">
        <Button
          variant="outline"
          onClick={() =>
            void saving.perform(() =>
              run((value) =>
                api('/settings/credentials/migrate', 'POST', { revision: value.revision }),
              ),
            )
          }
        >
          {settings.secrets?.some((secret: Data) => secret.saved)
            ? 'Move saved keys there'
            : 'Keep keys there'}
        </Button>
      </div>
    </div>
  );
}

/** Saves a key on its own, or a key, an address and a model together. */
function ProviderForm({
  providers,
  initial,
  disabled,
  onClose,
  onModels,
  onUseModel,
}: {
  providers: Data[];
  initial: string;
  disabled: boolean;
  onClose: () => void;
  onModels: () => void;
  onUseModel: (model: string) => void;
}) {
  const { settings, run, save } = useSettings();
  const saving = useSaving();
  const [id, setId] = useState(initial);
  const [key, setKey] = useState('');
  const [address, setAddress] = useState('');
  const [model, setModel] = useState('');
  const [found, setFound] = useState<Data[]>([]);
  const [makeDefault, setMakeDefault] = useState(false);
  const [notice, setNotice] = useState('');
  const [saved, setSaved] = useState<string>();
  const [busy, setBusy] = useState(false);
  const provider = providers.find((row) => row.id === id);
  // A server of your own has no fixed address and is only useful with a model.
  const own = ['custom', 'local', 'ollama'].includes(id);
  const configured = !!settings.secrets?.find(
    (secret: Data) => secret.name === provider?.api_key_env,
  )?.configured;
  const body = () => ({
    ...(key.trim() ? { api_key: key.trim() } : {}),
    ...(own && address.trim() ? { base_url: address.trim() } : {}),
  });
  const perform = async (work: () => Promise<void>) => {
    setBusy(true);
    setNotice('');
    await saving.perform(work);
    setBusy(false);
  };
  if (!provider) return null;
  const submit = () =>
    perform(async () => {
      const name = model.trim();
      if (!name) {
        await save(() => ({ secrets: { [provider.api_key_env]: key.trim() } }));
        setSaved('');
        setNotice('Key saved. Its models appear under Models in a moment.');
      } else {
        let result: Data = {};
        await run(async (value) => {
          result = await api(`/connections/providers/${id}/connect`, 'POST', {
            ...body(),
            revision: value.revision,
            model: name,
            make_default: makeDefault,
          });
          return result.settings;
        });
        setSaved(result.model);
        setNotice('Saved. Smok hasn’t tried this model yet.');
      }
      setKey('');
    });
  return (
    <form
      className="settings-card"
      aria-label={own ? 'Connect a server' : 'Add a key'}
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <h3>{own ? 'Connect a server' : 'Add a key'}</h3>
      <label>
        Provider
        <select
          aria-label="Provider"
          value={id}
          onChange={(event) => {
            setId(event.target.value);
            setKey('');
            setAddress('');
            setModel('');
            setFound([]);
            setSaved(undefined);
            setNotice('');
            saving.setIssue('');
          }}
        >
          {providers.map((row) => (
            <option key={row.id} value={row.id}>
              {row.label}
            </option>
          ))}
        </select>
      </label>
      <p>
        {provider.note}{' '}
        <a href={provider.docs_url} target="_blank" rel="noreferrer">
          Read about it
        </a>
      </p>
      {own && (
        <label>
          Address
          <input
            value={address}
            onChange={(event) => setAddress(event.target.value)}
            placeholder={id === 'custom' ? 'https://your-provider.example/v1' : provider.base_url}
            spellCheck={false}
            autoComplete="off"
          />
        </label>
      )}
      <div className="setting-field">
        <label>
          API key
          <input
            type="password"
            autoComplete="new-password"
            maxLength={4096}
            value={key}
            onChange={(event) => setKey(event.target.value)}
            placeholder={
              configured
                ? 'Already saved. Leave empty to keep it'
                : provider.key_required
                  ? 'Paste your key'
                  : 'Only if the server asks for one'
            }
          />
        </label>
        <p className="setting-hint">
          Saved as <code>{provider.api_key_env}</code>
        </p>
      </div>
      {provider.console_url && (
        <div className="settings-buttons">
          <Button
            type="button"
            variant="outline"
            disabled={busy || disabled}
            onClick={() =>
              void perform(async () => {
                const result = await api(`/connections/providers/${id}/authorize`, 'POST', {
                  method: 'api_key',
                });
                setNotice(result.message || '');
              })
            }
          >
            <ExternalLink size={15} aria-hidden="true" />
            Get a key
          </Button>
        </div>
      )}
      <div className="setting-field">
        <label>
          {own ? 'Model' : 'Model, if you want one now'}
          <input
            value={model}
            onChange={(event) => {
              setModel(event.target.value);
              setSaved(undefined);
            }}
            list="provider-models"
            placeholder="Its exact name"
            maxLength={200}
            spellCheck={false}
            autoComplete="off"
          />
        </label>
        <datalist id="provider-models">
          {found.map((row) => (
            <option key={row.id} value={row.id} />
          ))}
        </datalist>
        <div className="settings-buttons">
          <Button
            type="button"
            variant="outline"
            disabled={busy || disabled || (provider.key_required && !configured && !key.trim())}
            onClick={() =>
              void perform(async () => {
                const result = await api(`/connections/providers/${id}/models`, 'POST', body());
                setFound(result.models);
                setNotice(
                  result.models.length
                    ? `Found ${result.models.length} ${result.models.length === 1 ? 'model' : 'models'}. Start typing a name to see them.`
                    : 'It listed no models. You can type an exact name.',
                );
              })
            }
          >
            <RefreshCw size={15} aria-hidden="true" />
            Find models
          </Button>
        </div>
      </div>
      {model.trim() && (
        <label className="setting-tick">
          <input
            type="checkbox"
            checked={makeDefault}
            onChange={(event) => setMakeDefault(event.target.checked)}
          />
          Use it for new tasks
        </label>
      )}
      <Issue>{saving.issue}</Issue>
      <p role="status">{notice}</p>
      <div className="settings-buttons">
        <Button disabled={busy || disabled || (own ? !model.trim() : !key.trim() && !model.trim())}>
          {model.trim() ? 'Save connection' : 'Save key'}
        </Button>
        {saved && (
          <Button type="button" variant="outline" onClick={() => onUseModel(saved)}>
            Use in this task
          </Button>
        )}
        {saved === '' && (
          <Button type="button" variant="outline" onClick={onModels}>
            See the models
          </Button>
        )}
        <Button type="button" variant="ghost" onClick={onClose}>
          {saved === undefined ? 'Cancel' : 'Done'}
        </Button>
      </div>
    </form>
  );
}
