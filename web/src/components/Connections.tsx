import { useEffect, useRef, useState } from 'react';
import { ExternalLink, KeyRound, Plug, RefreshCw, Square } from 'lucide-react';
import { api, type Data } from '@/lib/api';
import { Button } from './ui/button';
import { Dialog } from './ui/dialog';

const activeRun = (run?: Data) =>
  !!run && ['starting', 'running', 'awaiting_approval'].includes(run.status);
const activeLogin = (login?: Data) => !!login && ['starting', 'waiting'].includes(login.status);
const mergeLogin = (previous: Data | undefined, value: Data | undefined) =>
  previous?.id && previous.id === value?.id && !activeLogin(previous) && activeLogin(value)
    ? previous
    : value;
const nativeForProvider = (provider: string) =>
  provider === 'anthropic'
    ? 'claude-code'
    : ['openai', 'openai-chat'].includes(provider)
      ? 'codex'
      : null;

function mergeRun(rows: Data[], value: Data) {
  const previous = rows.find((row) => row.id === value.id);
  if (
    previous &&
    (previous.cursor > value.cursor ||
      (previous.cursor === value.cursor && !activeRun(previous) && activeRun(value)))
  )
    return rows;
  return previous
    ? rows.map((row) => (row.id === value.id ? value : row))
    : [...rows, value].slice(-20);
}

function configuredProviders(providers: Data[], settings: Data) {
  return providers.map((row) => ({
    ...row,
    configured: !!settings.secrets?.find((secret: Data) => secret.name === row.api_key_env)
      ?.configured,
  }));
}

export function Connections({
  onClose,
  onSaved,
  onUseModel,
  onUseNative,
}: {
  onClose: () => void;
  onSaved: (settings: Data) => void;
  onUseModel: (model: string) => void;
  onUseNative?: (provider: 'codex' | 'claude-code', model?: string) => void;
}) {
  const alive = useRef(true);
  const runPanel = useRef<HTMLElement>(null);
  const operation = useRef(0);
  const [tab, setTab] = useState('Providers');
  const [data, setData] = useState<Data>();
  const [native, setNative] = useState<Data[]>([]);
  const [provider, setProvider] = useState('openai');
  const [method, setMethod] = useState('account');
  const [authorization, setAuthorization] = useState<Data>();
  const [nativeProvider, setNativeProvider] = useState('codex');
  const [key, setKey] = useState('');
  const [endpoint, setEndpoint] = useState('');
  const [model, setModel] = useState('');
  const [models, setModels] = useState<Data[]>([]);
  const [nativeModels, setNativeModels] = useState<Data[]>([]);
  const [nativeModel, setNativeModel] = useState('');
  const [makeDefault, setMakeDefault] = useState(false);
  const [savedModel, setSavedModel] = useState('');
  const [login, setLogin] = useState<Data>();
  const [prompt, setPrompt] = useState('');
  const [permission, setPermission] = useState('read-only');
  const [seconds, setSeconds] = useState(300);
  const [allowApi, setAllowApi] = useState(false);
  const [runId, setRunId] = useState('');
  const [runs, setRuns] = useState<Data[]>([]);
  const [pending, setPending] = useState('');
  const [issue, setIssue] = useState('');
  const [notice, setNotice] = useState('');

  const run = runs.find((row) => row.id === runId);
  const approvalCount = run?.approvals?.length || 0;
  useEffect(() => {
    if (tab === 'Native agent runs' && runId) runPanel.current?.scrollIntoView({ block: 'start' });
  }, [runId, approvalCount]);
  const activeIds = runs
    .filter(activeRun)
    .map((row) => row.id)
    .sort()
    .join(',');
  const hasActiveRun = !!activeIds;
  const saveRun = (value: Data) => setRuns((rows) => mergeRun(rows, value));
  const perform = async (name: string, task: (current: () => boolean) => Promise<void>) => {
    const revision = ++operation.current;
    const current = () => alive.current && revision === operation.current;
    setPending(name);
    setIssue('');
    setNotice('');
    try {
      await task(current);
    } catch (error) {
      if (current()) setIssue(String(error).replace(/^Error: /, ''));
    } finally {
      if (current()) setPending('');
    }
  };
  const restoreLogin = (rows: Data[]) => {
    const waiting = rows
      .filter(activeLogin)
      .sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)))[0];
    if (!waiting) return false;
    setLogin(waiting);
    setProvider(
      waiting.provider === 'codex'
        ? 'openai'
        : waiting.provider === 'claude-code'
          ? 'anthropic'
          : waiting.provider,
    );
    setMethod('account');
    if (['codex', 'claude-code'].includes(waiting.provider)) setNativeProvider(waiting.provider);
    return true;
  };
  useEffect(() => {
    alive.current = true;
    void perform('Loading connections', async (current) => {
      const result = await api('/connections');
      if (!current()) return;
      setData({ ...result, providers: configuredProviders(result.providers, result.settings) });
      setRuns(result.runs || []);
      setRunId((result.runs || []).find(activeRun)?.id || (result.runs || []).at(-1)?.id || '');
      const restored = restoreLogin(result.logins || []);
      onSaved(result.settings);
      const accounts = await api('/connections/native/status', 'POST');
      if (current()) {
        setNative(accounts.connections || []);
        if (!restored) restoreLogin(accounts.logins || []);
      }
    });
    return () => {
      alive.current = false;
      operation.current += 1;
    };
  }, []);

  useEffect(() => {
    if (!activeIds) return;
    let valid = true;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      const results = await Promise.allSettled(
        activeIds.split(',').map((id) => api(`/connections/runs/${id}`)),
      );
      if (!valid) return;
      for (const result of results) {
        if (result.status === 'fulfilled') saveRun(result.value);
        else setIssue('Could not refresh the active agent run. Retrying…');
      }
      timer = setTimeout(poll, 1200);
    };
    timer = setTimeout(poll, 300);
    return () => {
      valid = false;
      clearTimeout(timer);
    };
  }, [activeIds]);

  useEffect(() => {
    if (!activeLogin(login) || !login?.id) return;
    let valid = true;
    let timer: ReturnType<typeof setTimeout>;
    const identifier = login.id;
    const poll = async () => {
      try {
        const result = await api(`/connections/logins/${identifier}`);
        if (!valid) return;
        setLogin((old) =>
          old?.id === identifier && activeLogin(old) ? mergeLogin(old, result) : old,
        );
      } catch {
        if (valid) setIssue('Could not refresh sign-in status. Retrying…');
      }
      if (valid) timer = setTimeout(poll, 1000);
    };
    timer = setTimeout(poll, 500);
    return () => {
      valid = false;
      clearTimeout(timer);
    };
  }, [login?.id, login?.status]);

  useEffect(() => {
    if (login?.status !== 'completed') return;
    let valid = true;
    void Promise.all([api('/connections'), api('/connections/native/status', 'POST')])
      .then(([result, accounts]) => {
        if (!valid) return;
        setData({ ...result, providers: configuredProviders(result.providers, result.settings) });
        setNative(accounts.connections || []);
        setIssue('');
        onSaved(result.settings);
      })
      .catch(() => {
        if (valid) setIssue('Sign-in completed. Refresh connections to update account details.');
      });
    return () => {
      valid = false;
    };
  }, [login?.id, login?.status]);

  const selected = data?.providers.find((row: Data) => row.id === provider);
  const account = native.find((row) => row.id === nativeProvider);
  const accountProvider = selected?.native_provider || nativeForProvider(provider);
  const providerAccount = native.find((row) => row.id === accountProvider);
  const supportsAccount = selected?.auth_methods?.includes('account') || !!accountProvider;
  const providerLogin = login?.provider === (accountProvider || provider) ? login : undefined;
  const connectedAccount = accountProvider
    ? providerAccount?.ready ||
      (providerLogin?.status === 'completed' &&
        providerLogin.authenticated &&
        providerLogin.auth_kind !== 'api')
    : selected?.configured ||
      (providerLogin?.status === 'completed' && providerLogin.authenticated);
  const accountLabel =
    selected?.account_label ||
    (provider === 'anthropic' ? 'Sign in with Anthropic' : 'Sign in with OpenAI');
  const showApiForm =
    method === 'api_key' ||
    !supportsAccount ||
    (!accountProvider && (selected?.configured || providerLogin?.status === 'completed'));
  const customEndpoint = ['custom', 'local', 'ollama'].includes(provider);
  const providerBody = () => ({
    ...(key ? { api_key: key } : {}),
    ...(customEndpoint && endpoint ? { base_url: endpoint } : {}),
  });
  const authorize = (id: string, nextMethod: string) =>
    perform(
      nextMethod === 'account' ? 'Opening account sign-in' : 'Opening provider setup',
      async (current) => {
        const target = nativeForProvider(id) || id;
        if (activeLogin(login) && (login?.provider !== target || nextMethod !== 'account')) {
          const cancelled = await api(`/connections/logins/${login!.id}/cancel`, 'POST');
          if (!current()) return;
          setLogin((old) => mergeLogin(old, cancelled));
        }
        if (id !== provider) {
          setKey('');
          setModel('');
          setModels([]);
          setSavedModel('');
          setEndpoint(
            id === 'custom'
              ? ''
              : data?.providers.find((row: Data) => row.id === id)?.base_url || '',
          );
        }
        setProvider(id);
        setMethod(nextMethod);
        setAuthorization(undefined);
        if (login?.provider !== target || nextMethod !== 'account') setLogin(undefined);
        const result = await api(`/connections/providers/${id}/authorize`, 'POST', {
          method: nextMethod,
        });
        if (!current()) return;
        setAuthorization(result);
        setLogin((old) => mergeLogin(old, result.login));
        if (result.native_provider) setNativeProvider(result.native_provider);
        if (!result.login) setNotice(result.message || '');
      },
    );
  const chooseProvider = (id: string) => {
    const row = data?.providers.find((item: Data) => item.id === id);
    const nextMethod =
      row?.auth_methods?.includes('account') || nativeForProvider(id) ? 'account' : 'api_key';
    void authorize(id, nextMethod);
  };
  const checkNative = () =>
    perform('Checking accounts', async (current) => {
      const result = await api('/connections/native/status', 'POST');
      if (current()) {
        setNative(result.connections);
        setLogin((old) =>
          activeLogin(old) || old?.provider === nativeProvider
            ? old
            : (result.logins || []).find(
                (row: Data) => row.provider === nativeProvider && activeLogin(row),
              ),
        );
      }
    });
  const chooseNativeProvider = (id: string) =>
    perform('Selecting coding agent', async (current) => {
      if (activeLogin(login) && login?.provider !== id) {
        const cancelled = await api(`/connections/logins/${login!.id}/cancel`, 'POST');
        if (!current()) return;
        setLogin((old) => mergeLogin(old, cancelled));
      }
      setNativeProvider(id);
      setNativeModel('');
      setNativeModels([]);
      setPermission('read-only');
      setAllowApi(false);
      if (login?.provider !== id) setLogin(undefined);
    });
  const connect = () =>
    perform('Saving connection', async (current) => {
      const result = await api(`/connections/providers/${provider}/connect`, 'POST', {
        ...providerBody(),
        revision: data?.settings.revision,
        model,
        make_default: makeDefault,
      });
      if (!current()) return;
      onSaved(result.settings);
      setData(
        (old) =>
          old && {
            ...old,
            settings: result.settings,
            providers: configuredProviders(old.providers, result.settings),
          },
      );
      setKey('');
      setSavedModel(result.model);
      setNotice(result.message);
    });
  const start = () =>
    perform('Starting agent', async (current) => {
      const result = await api('/connections/runs', 'POST', {
        provider: nativeProvider,
        prompt,
        model: nativeModel || null,
        permission,
        seconds,
        allow_api_billing: allowApi,
      });
      if (current()) {
        saveRun(result);
        setRunId(result.id);
      }
    });
  const decide = (approval: string, decision: string) =>
    perform('Sending decision', async (current) => {
      const result = await api(`/connections/runs/${run!.id}/approvals`, 'POST', {
        approval_id: approval,
        decision,
      });
      if (current()) saveRun(result);
    });
  const loginCard = (value: Data) => (
    <section className="form-card connection-sign-in" aria-label="Official sign-in status">
      <p className="muted small">
        {value.provider === 'codex'
          ? 'OpenAI / Codex'
          : value.provider === 'claude-code'
            ? 'Anthropic / Claude Code'
            : 'OpenRouter'}
      </p>
      <strong>
        {value.status === 'completed'
          ? 'Account connected'
          : activeLogin(value)
            ? // The browser step is done; the key is saved once the running turn ends.
              value.pending_save
              ? 'Authorized · saving your key'
              : 'Waiting for browser sign-in'
            : `Sign-in ${String(value.status || 'instructions').replaceAll('_', ' ')}`}
      </strong>
      <p role="status">{value.message}</p>
      {value.error && (
        <p role="alert" className="text-danger">
          {value.error}
        </p>
      )}
      <div className="row-actions">
        {value.url && activeLogin(value) && (
          <Button
            variant="outline"
            onClick={() =>
              perform('Opening sign-in page', async (current) => {
                const result = await api(`/connections/logins/${value.id}/open`, 'POST');
                if (current()) {
                  setLogin((old) => mergeLogin(old, result.login || result));
                  if (result.opened === false)
                    setIssue(
                      value.command
                        ? 'The browser could not be opened. Use the official tool’s sign-in command below.'
                        : 'The browser could not be opened. Open your default browser and retry.',
                    );
                }
              })
            }
          >
            <ExternalLink size={14} />
            Open sign-in page
          </Button>
        )}
        {value.id && activeLogin(value) && (
          <Button
            variant="outline"
            onClick={() =>
              perform('Cancelling sign-in', async (current) => {
                const result = await api(`/connections/logins/${value.id}/cancel`, 'POST');
                if (current()) setLogin((old) => mergeLogin(old, result));
              })
            }
          >
            Cancel sign-in
          </Button>
        )}
      </div>
      {value.command && <pre>{value.command}</pre>}
      {activeLogin(value) && (
        <p className="muted small">
          {value.pending_save
            ? 'Nothing more is needed in your browser. This updates when the key has been saved.'
            : 'Smok will update automatically after you finish in your browser.'}
        </p>
      )}
    </section>
  );
  return (
    <Dialog
      open
      onOpenChange={onClose}
      title="Model connections"
      description="Choose a provider to sign in or connect an API key."
      wide
    >
      <div className="settings-tabs">
        {['Providers', 'Native agent runs'].map((name) => (
          <Button
            key={name}
            variant={tab === name ? 'outline' : 'ghost'}
            onClick={() => setTab(name)}
          >
            {name === 'Native agent runs' ? <Plug size={15} /> : <KeyRound size={15} />}
            {name}
          </Button>
        ))}
      </div>
      <div className="settings-body connections-body">
        {issue && (
          <p role="alert" className="text-danger">
            {issue}
          </p>
        )}
        {notice && <p role="status">{notice}</p>}
        {pending && (
          <p className="muted" role="status">
            {pending}…
          </p>
        )}
        {tab === 'Providers' && hasActiveRun && (
          <p className="muted" role="status">
            An agent is running. Open Native agent runs to view or stop it before changing
            connections.
          </p>
        )}
        {tab === 'Providers' && data && (
          <fieldset disabled={!!pending || hasActiveRun} className="connection-form">
            <label>
              Provider
              <select
                aria-label="API provider"
                value={provider}
                onChange={(event) => chooseProvider(event.target.value)}
              >
                {data.providers.map((row: Data) => (
                  <option key={row.id} value={row.id}>
                    {row.label}
                  </option>
                ))}
              </select>
            </label>
            {selected && (
              <>
                {supportsAccount && (
                  <div className="row-actions" aria-label="Connection method">
                    {['account', 'api_key'].map((value) => (
                      <Button
                        key={value}
                        variant={method === value ? 'outline' : 'ghost'}
                        aria-pressed={method === value}
                        onClick={() => {
                          if (value !== method) void authorize(provider, value);
                        }}
                      >
                        {value === 'account' ? 'Account sign-in' : 'API key'}
                      </Button>
                    ))}
                  </div>
                )}
                {supportsAccount && method === 'account' && (
                  <section className="form-card" aria-label="Provider account connection">
                    <strong>
                      {accountProvider === 'codex'
                        ? 'Use your ChatGPT account'
                        : accountProvider === 'claude-code'
                          ? 'Use your Claude account'
                          : 'Use your OpenRouter account'}
                    </strong>
                    <p className="muted">
                      {accountProvider
                        ? `Sign in through the official ${accountProvider === 'codex' ? 'Codex' : 'Claude Code'} app on this computer. Then run tasks here with your account’s available models and limits.`
                        : 'Authorize Smok to use your OpenRouter credits. The key is saved in your OS credential store; existing project keys move there too.'}
                    </p>
                    {providerAccount?.ready && !providerLogin && (
                      <p role="status">Account connected · {providerAccount.title}</p>
                    )}
                    {providerAccount && !providerAccount.installed && (
                      <p className="muted small">
                        Install {accountProvider === 'codex' ? 'Codex' : 'Claude Code'} first, then
                        select Sign in again.{' '}
                        <code>
                          {accountProvider === 'codex'
                            ? 'npm install -g @openai/codex'
                            : 'npm install -g @anthropic-ai/claude-code'}
                        </code>
                      </p>
                    )}
                    {providerAccount?.error && !providerAccount.ready && (
                      <p className="muted small">{providerAccount.error}</p>
                    )}
                    {providerLogin && loginCard(providerLogin)}
                    {!activeLogin(providerLogin) && !connectedAccount && (
                      <Button onClick={() => void authorize(provider, 'account')}>
                        <ExternalLink size={14} />
                        {accountLabel}
                      </Button>
                    )}
                    {accountProvider && connectedAccount && (
                      <Button
                        onClick={() => {
                          if (onUseNative && ['codex', 'claude-code'].includes(accountProvider)) {
                            onUseNative(accountProvider as 'codex' | 'claude-code');
                            return;
                          }
                          setNativeProvider(accountProvider);
                          setNativeModel('');
                          setNativeModels([]);
                          setPermission('read-only');
                          setAllowApi(false);
                          setTab('Native agent runs');
                        }}
                      >
                        Use connected model
                      </Button>
                    )}
                    {accountProvider && (
                      <p className="muted small">
                        Sign in with your subscription to use these models in Smok chats. Your
                        conversation and workspace tools stay available when you switch models.
                      </p>
                    )}
                  </section>
                )}
                {showApiForm && (
                  <>
                    <p className="muted">
                      {customEndpoint
                        ? 'Connect a model endpoint running on your computer or a server you choose.'
                        : 'API access is billed by the provider. A chat subscription usually does not include API usage. Saving a connection does not generate tokens.'}
                    </p>
                    {!customEndpoint && method === 'api_key' && (
                      <section className="form-card" aria-label="Provider API setup">
                        <p>
                          {authorization?.provider === provider && authorization.message
                            ? authorization.message
                            : 'Sign in to the provider console, create an API key, and paste it below to finish connecting.'}
                        </p>
                        <Button
                          variant="outline"
                          onClick={() => void authorize(provider, 'api_key')}
                        >
                          <ExternalLink size={14} />
                          Open provider console
                        </Button>
                      </section>
                    )}
                    <p className="muted small">
                      {selected.note}{' '}
                      <a href={selected.docs_url} target="_blank" rel="noreferrer">
                        Provider documentation <ExternalLink size={12} />
                      </a>
                    </p>
                    <label>
                      API endpoint
                      <input
                        value={
                          customEndpoint
                            ? endpoint || (provider === 'custom' ? '' : selected.base_url)
                            : selected.base_url
                        }
                        readOnly={!customEndpoint}
                        onChange={(event) => setEndpoint(event.target.value)}
                        placeholder="https://your-provider.example/v1"
                      />
                    </label>
                    <label>
                      {selected.api_key_env}
                      <input
                        type="password"
                        value={key}
                        autoComplete="off"
                        onChange={(event) => setKey(event.target.value)}
                        maxLength={4096}
                        placeholder={
                          selected.configured
                            ? 'Configured — leave blank to keep it'
                            : selected.key_required
                              ? 'Paste your API key'
                              : 'Optional API key'
                        }
                      />
                    </label>
                    <p className="muted small">
                      Saved using this workspace’s credential storage. OS credential migration is
                      available in Settings.
                    </p>
                    <Button
                      variant="outline"
                      onClick={() =>
                        perform('Discovering models', async (current) => {
                          const result = await api(
                            `/connections/providers/${provider}/models`,
                            'POST',
                            providerBody(),
                          );
                          if (current()) {
                            setModels(result.models);
                            setNotice(
                              result.models.length
                                ? `${result.models.length} models returned${result.truncated ? ' (list limited)' : ''}. Availability does not establish tool support.`
                                : 'No models returned. You can enter an exact model ID.',
                            );
                          }
                        })
                      }
                    >
                      <RefreshCw size={14} />
                      Discover models
                    </Button>
                    <label>
                      Model ID
                      <input
                        value={model}
                        onChange={(event) => {
                          setModel(event.target.value);
                          setSavedModel('');
                        }}
                        list="provider-model-options"
                        placeholder="Choose a discovered model or enter its exact ID"
                        maxLength={200}
                      />
                    </label>
                    <datalist id="provider-model-options">
                      {models.map((row) => (
                        <option key={row.id} value={row.id} />
                      ))}
                    </datalist>
                    <label className="check">
                      <input
                        type="checkbox"
                        checked={makeDefault}
                        onChange={(event) => setMakeDefault(event.target.checked)}
                      />
                      Use as the default for new chats
                    </label>
                    <Button disabled={!model.trim()} onClick={connect}>
                      Save API connection
                    </Button>
                    {savedModel && (
                      <Button variant="outline" onClick={() => onUseModel(savedModel)}>
                        Use model {savedModel}
                      </Button>
                    )}
                  </>
                )}
              </>
            )}
          </fieldset>
        )}
        {tab === 'Native agent runs' && (
          <>
            <fieldset disabled={!!pending || hasActiveRun} className="connection-form">
              <p className="muted">
                Use the official Codex or Claude Code installation on this computer. Sign-in stays
                with that tool; Smok does not copy subscription tokens.
              </p>
              <label>
                Coding agent
                <select
                  aria-label="Coding agent"
                  value={nativeProvider}
                  onChange={(event) => void chooseNativeProvider(event.target.value)}
                >
                  <option value="codex">Codex / ChatGPT</option>
                  <option value="claude-code">Claude Code / Claude plan</option>
                </select>
              </label>
              <div className="row-actions">
                <Button variant="outline" onClick={checkNative}>
                  <RefreshCw size={14} />
                  Check account status
                </Button>
                <Button
                  variant="outline"
                  disabled={hasActiveRun || activeLogin(login)}
                  onClick={() =>
                    perform('Preparing sign-in', async (current) => {
                      const result = await api(
                        `/connections/native/${nativeProvider}/login`,
                        'POST',
                      );
                      if (current()) setLogin((old) => mergeLogin(old, result));
                    })
                  }
                >
                  Sign in with official tool
                </Button>
              </div>
              {account && (
                <section className="form-card" aria-label="Native account status">
                  <strong>{account.title}</strong>
                  <p>
                    {account.installed
                      ? `Installed${account.version ? ` · ${account.version}` : ''}`
                      : 'Not installed'}
                  </p>
                  <p>
                    {account.authenticated ? `Signed in · ${account.auth_kind}` : 'Not signed in'}
                  </p>
                  {account.error && <p className="text-danger">{account.error}</p>}
                  {account.login?.command && <code>{account.login.command}</code>}
                </section>
              )}
              {login && loginCard(login)}
              <Button
                variant="outline"
                onClick={() =>
                  perform('Listing agent models', async (current) => {
                    const result = await api(
                      `/connections/native/${nativeProvider}/models`,
                      'POST',
                    );
                    if (current()) {
                      setNativeModels(result.models);
                      setNotice(result.note || 'Models returned by your coding agent.');
                    }
                  })
                }
              >
                List agent models
              </Button>
              <label>
                Agent model
                <input
                  value={nativeModel}
                  onChange={(event) => setNativeModel(event.target.value)}
                  list="native-model-options"
                  placeholder={
                    nativeProvider === 'codex'
                      ? 'Choose a Codex model from List agent models'
                      : 'Official agent’s configured default'
                  }
                  maxLength={200}
                />
              </label>
              <datalist id="native-model-options">
                {nativeModels.map((row) => (
                  <option key={row.id} value={row.id}>
                    {row.label}
                  </option>
                ))}
              </datalist>
              <p className="muted">
                These runs are separate from Smok chats and use the coding agent’s own tools and
                account limits. API keys configured in Smok are used through the Providers tab.
              </p>
              <label>
                Agent task
                <textarea
                  aria-label="Agent task"
                  value={prompt}
                  onChange={(event) => setPrompt(event.target.value)}
                  rows={4}
                  maxLength={16000}
                  placeholder="Describe the task for this coding agent"
                />
              </label>
              <div className="form-grid">
                <label>
                  Agent file access
                  <select
                    aria-label="Agent file access"
                    value={permission}
                    onChange={(event) => setPermission(event.target.value)}
                  >
                    <option value="read-only">Read only</option>
                    <option value="workspace-write">Allow workspace edits</option>
                  </select>
                </label>
                <label>
                  Agent time limit (seconds)
                  <input
                    type="number"
                    min={10}
                    max={900}
                    value={seconds}
                    onChange={(event) => setSeconds(Number(event.target.value))}
                  />
                </label>
              </div>
              <label className="check">
                <input
                  type="checkbox"
                  checked={allowApi}
                  onChange={(event) => setAllowApi(event.target.checked)}
                />
                Allow native API billing if the official tool is signed in with an API account
              </label>
              <p className="muted small">
                Cost is unknown here. Starting a run uses your account allowance or, if explicitly
                enabled, API billing. Smok’s chat budgets do not apply.
              </p>
              <Button
                disabled={
                  !data ||
                  !prompt.trim() ||
                  (nativeProvider === 'codex' && !nativeModel.trim()) ||
                  activeLogin(login) ||
                  hasActiveRun ||
                  !Number.isInteger(seconds) ||
                  seconds < 10 ||
                  seconds > 900
                }
                onClick={start}
              >
                Start agent run
              </Button>
              {hasActiveRun && (
                <p className="muted small" role="status">
                  An agent is still working. Finish or stop that run before starting another.
                </p>
              )}
            </fieldset>
            {runs.length > 0 && (
              <label>
                Recent agent runs
                <select
                  aria-label="Recent agent runs"
                  value={runId}
                  onChange={(event) => setRunId(event.target.value)}
                >
                  {runs.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.provider} · {item.status.replaceAll('_', ' ')} · {item.created_at}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {hasActiveRun && !activeRun(run) && (
              <Button variant="outline" onClick={() => setRunId(runs.find(activeRun)!.id)}>
                Show active agent run
              </Button>
            )}
            {run && (
              <section ref={runPanel} className="form-card" aria-label="Connected agent run">
                <div className="row-between">
                  <strong>
                    {run.provider} · {run.status.replaceAll('_', ' ')}
                  </strong>
                  {activeRun(run) && (
                    <Button
                      variant="outline"
                      disabled={!!pending}
                      onClick={() =>
                        perform('Stopping agent', async (current) => {
                          const result = await api(`/connections/runs/${run.id}/cancel`, 'POST');
                          if (current()) saveRun(result);
                        })
                      }
                    >
                      <Square size={13} />
                      Stop agent run
                    </Button>
                  )}
                </div>
                {run.error && (
                  <p role="alert" className="text-danger">
                    {run.error}
                  </p>
                )}
                {(run.approvals || []).map((approval: Data) => (
                  <section className="form-card" key={approval.id}>
                    <strong>Agent approval requested</strong>
                    <p>{approval.reason || approval.method}</p>
                    {approval.command && <pre>{approval.command}</pre>}
                    {approval.cwd && <p>Directory: {approval.cwd}</p>}
                    <pre className="connection-output">
                      {JSON.stringify(approval.details, null, 2)}
                    </pre>
                    <div className="row-actions">
                      <Button disabled={!!pending} onClick={() => decide(approval.id, 'accept')}>
                        Approve agent action
                      </Button>
                      <Button
                        disabled={!!pending}
                        variant="outline"
                        onClick={() => decide(approval.id, 'decline')}
                      >
                        Deny agent action
                      </Button>
                    </div>
                  </section>
                ))}
                <pre className="connection-output" aria-label="Agent output">
                  {run.output || 'Waiting for the coding agent…'}
                </pre>
                {run.truncated && (
                  <p className="muted small">
                    Some output or events were omitted because this run reached the display limit.
                  </p>
                )}
                <p className="muted small">
                  Cost: unknown. Closing this dialog keeps an active run working; Stop cancels it.
                  Only recent runs remain available until this workspace server closes.
                </p>
              </section>
            )}
          </>
        )}
      </div>
    </Dialog>
  );
}
