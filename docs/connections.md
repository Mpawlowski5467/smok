# Model and native-agent connections

Updated 29 November 2026. Provider access, model availability, and subscription
terms can change. This guide describes the connection boundary; the
[provider evidence](provider-capabilities.md) records what has actually been tested.

## Connect a model to your chat

Open **Settings → Accounts and keys** and choose **Sign in** beside Codex or Claude Code.
This launches the browser flow of the installed official app. Complete sign-in yourself
in the provider's browser window; Smok tracks completion, cancellation and a five-minute
deadline. Coming back to the page finds a sign-in that is still waiting. Starting
another one cancels it first.

After subscription sign-in, **Use in this chat** selects that account's model in
the current chat. The **Active model** picker groups connected account models,
installed local models, API models, and saved profiles. **Look for models again** updates
the list without generating text. **Add a key**, further down the page, remains
available as an alternative billing and connection method. If the official CLI is
missing, its row gives the installation command; Smok does not install it or collect account passwords.

Selecting a local, API, OpenAI account, or Anthropic account model keeps the same
composer, conversation, draft, Review panel, and workspace. Smok continues to run
its tool, approval, checkpoint, budget, and workflow loop. Tasks, comparisons and the other
chat controls remain available. Selecting a model in a saved chat resumes that
chat when its writer lock is available; selection itself never starts generation.
**Run a task inside Codex or Claude Code**, at the bottom of the page, remains an explicit
advanced workflow.

Ollama discovery includes installed tags and checks their capabilities without loading
them. Embedding-only models stay visible but are disabled for chat. The compatible
local server is also queried when running; models stored only on disk need a serving
application before Smok can use them. Discovery does not download models or create
saved profiles. It uses the effective loopback provider endpoints; explicit saved
profiles with different endpoints remain separate. Hosted API catalogs are queried
only for providers with a configured key. Results are cached for up to a minute.

The picker also shows reported context limits. Ollama distinguishes trained capacity,
configured context, and loaded allocation; native Codex distinguishes its default
window from the maximum allowed override. Claude Code learns the actual allocation
from successful results. Missing provider metadata stays Unknown. See
[automatic context limits](gui.md#automatic-context-limits) for working-budget policy,
manual overrides, and subscription cache behavior.

OpenRouter has its own **Sign in**, using its documented PKCE flow.
Authorization creates a key billed to your OpenRouter credits, saves it in the OS
credential store, and adds its models to the list. Existing project API keys move to
that store as its row says. If secure storage is unavailable, use
the explicit API-key setup instead. Browser passwords, authorization codes and keys
are never returned in Smok's status responses. The ephemeral callback listener
closes after completion, cancellation, expiry or shutdown.

For Gemini, xAI, Mistral, DeepSeek, Kimi, Z.ai, Together, Fireworks, Groq and Cerebras,
choose **Add a key** and the provider. **Get a key** opens its official API-key console.
Sign in there, create a key, and paste it into Smok to finish. Opening that page alone does not connect the account
or transfer a website subscription. For your own endpoints, choose **Connect a server**.
No sign-in action performs model generation.

| Path | Who runs the coding loop | Credentials and billing | Review and recovery |
| --- | --- | --- | --- |
| Smok chat with a local model | Smok | Local server; no hosted subscription required | Smok tools, approvals, budgets, journals, checkpoints, and verification view |
| Smok chat with a hosted API | Smok | Your provider API key and account; API charges or account credits apply | The same Smok controls, within the documented execution limits |
| Smok chat with a connected subscription | Smok, using the official unmodified Codex or Claude Code CLI as its model transport | The CLI's own subscription sign-in; no API billing fallback | The same chat history, Smok tools, approvals, checkpoints, tasks, and workflows; token/output accounting limits are described below |
| Advanced native agent run | The installed, unmodified Codex CLI or Claude Code | The CLI's own sign-in and your account's entitlements or explicitly enabled API billing | A separate run with native permissions; it is not a Smok chat or Smok checkpoint |

Choose **Run a task inside Codex or Claude Code** explicitly for the last path. It has its own permission
choice and stop control. Its usage/cost can be unknown; Smok's chat token/dollar
budgets do not constrain that separate native loop. Save a Git checkpoint before
allowing native edits and review the resulting diff. A successful native run does
not prove that the final files were tested.

Smok does not provide its own Claude.ai or ChatGPT OAuth flow, collect native
session tokens, or convert subscription credentials into API calls. Sign in through
the official CLI. API keys saved in Smok settings are separate from credentials
managed by those CLIs; see [credential storage](gui.md#settings-and-credentials).

## Connected subscriptions in Smok chats

Account selectors use `native:codex:MODEL` or `native:claude-code:MODEL`. These are
model choices in the ordinary Smok chat, not a separate conversation or a request
to transfer provider credentials. The installed official CLI runs in an empty
temporary directory with its built-in tools disabled. It returns structured text
and tool requests; Smok executes requested tools through its existing mode,
permission, workspace, checkpoint, and journal controls. Your public conversation
history and tool results are passed to the selected model. Private provider
continuation state is excluded when switching transports.

Responses become visible after each structured model call completes, rather than
streaming individual tokens. Stop, turn deadlines, and Smok request limits still
apply. The CLI may perform internal retries, and the token budget and requested
output allowance are estimates rather than provider hard caps. Smok does not assign
a USD price to subscription usage. Check your provider account for subscription
allowance and limits.

This transport requires subscription authentication. An API-authenticated native
CLI is not a selectable chat account route and never becomes an automatic billing
fallback. Add the provider's API key under **API keys** for API usage. Advanced native runs retain their separate explicit API-billing option.

## Hosted API connections for Smok chats

Obtain a key from the provider's official developer console. Add it under **Settings →
Accounts and keys** or supply its named environment variable when launching Smok. Avoid
putting keys in prompts, model IDs, checked-in YAML, or URL query strings. A native
desktop app launched from the Finder may not inherit your terminal's environment;
use Settings or launch it from the configured environment.

Smok uses a provider key for its own requests to that provider. The key's environment
variable is removed from host shell commands, extension hooks, background jobs,
language servers, and Git commands that Smok starts, so a project test that needs a
provider key will not see it. Other variables, such as `GITHUB_TOKEN`, are passed
through. A project server started for another project begins from the environment as
it was before saved keys were injected, so one project's saved keys do not reach
another. See
[architecture](architecture.md#tool-execution) for the exact scope.

Saving a key alone lists the provider's models under **Settings → Models**. To save one
model with it, choose **Find models** and use the returned exact model ID.
Discovery contacts the selected endpoint and sends its authentication, but does
not generate text. A model-list response is evidence of listing access, not of
successful tool use, image support, price, or task quality. Unsupported listing
endpoints are reported explicitly; a manually entered model still needs a check.
The optional generation/tool check performs inference and can incur charges.
Blank prices mean unknown cost, not free usage.

The provider catalog covers OpenAI, Anthropic, Gemini, xAI, Mistral, DeepSeek,
Moonshot/Kimi, Z.ai, OpenRouter, Together, Fireworks, Groq, and Cerebras, plus
Ollama/local servers and explicit custom compatible endpoints. These entries are
connection presets, not a claim that every model or service feature is supported.
Use the catalog's displayed endpoint and key name; model IDs and access come from
your account. The `openai` route uses Responses; `openai-chat` is the compatible
Chat Completions route. Other compatible providers may implement only part of the
OpenAI-shaped protocol. See [CLI configuration](cli.md) for explicit profiles.

The key names below are Smok's presets, matching
[`profiles.yaml`](../src/smok/models/profiles.yaml). Use a provider-issued API key
for the selected service, not a browser cookie or native CLI token.

| Provider ID | API-key environment variable | Requirement |
| --- | --- | --- |
| `openai`, `openai-chat` | `OPENAI_API_KEY` | Required |
| `anthropic` | `ANTHROPIC_API_KEY` | Required |
| `gemini` | `GEMINI_API_KEY` | Required |
| `xai` | `XAI_API_KEY` | Required |
| `mistral` | `MISTRAL_API_KEY` | Required |
| `deepseek` | `DEEPSEEK_API_KEY` | Required |
| `moonshot` | `MOONSHOT_API_KEY` | Required |
| `zai` | `ZAI_API_KEY` | Required; preset is the general API, not the Coding Plan endpoint |
| `openrouter` | `OPENROUTER_API_KEY` | Required |
| `together` | `TOGETHER_API_KEY` | Required |
| `fireworks` | `FIREWORKS_API_KEY` | Required |
| `groq` | `GROQ_API_KEY` | Required |
| `cerebras` | `CEREBRAS_API_KEY` | Required |
| `ollama` | `OLLAMA_API_KEY` | Optional for the default local server |
| `local`, `custom` | `SMOK_API_KEY` | As required by your endpoint; custom URL must be explicit |

### OpenAI and Anthropic APIs

OpenAI API access uses `OPENAI_API_KEY`; signing into Codex with ChatGPT does not
authorize Smok API requests. API-key usage follows the OpenAI Platform account's
billing. [Official OpenAI authentication guidance](https://learn.chatgpt.com/docs/auth)
distinguishes subscription sign-in from usage-based API access.

Anthropic API access uses `ANTHROPIC_API_KEY` from your Claude Console organization.
Eligible linked subscription accounts may have API credits, but an API key remains
the credential for this route. The October 7, 2026 update says Max, Ultra, and Team
monthly API credits cover eligible API-key use from a linked Console organization;
plan-authenticated Agent SDK and `claude -p` usage still draws on subscription
limits. Check the current [Claude plan guidance](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan)
and your account balance rather than assuming either path is unlimited or free.

### Gemini

Smok uses the Gemini Developer API compatibility endpoint
`https://generativelanguage.googleapis.com/v1beta/openai` with `GEMINI_API_KEY`.
Create the key in [Google AI Studio](https://aistudio.google.com/apikey). Google
documents compatible requests and model listing in its
[OpenAI compatibility guide](https://aistudio.google.com/docs/openai).

Smok does not import Google sign-in tokens or wrap Gemini CLI subscription access.
Google explicitly prohibits third-party software from harvesting or reusing
Gemini CLI OAuth to reach its backend; its documented third-party-agent route is
a Google AI Studio or Vertex AI key. Smok's built-in Gemini preset is the Developer
API route, not an implementation of every Vertex AI authentication option.
[Gemini CLI FAQ](https://geminicli.com/docs/resources/faq/)
and [terms](https://geminicli.com/docs/resources/tos-privacy/).

You can use Google's CLI independently with the sign-in methods it supports,
including eligible Google AI Pro/Ultra accounts. That does not make those
entitlements available to Smok API chats. Follow the official
[Gemini CLI authentication guide](https://geminicli.com/docs/get-started/authentication/).

### Moonshot/Kimi and OpenRouter

Moonshot's international API uses `https://api.moonshot.ai/v1` with
`MOONSHOT_API_KEY`; discover account-visible model IDs through `/models`.
Use Custom or an explicit CLI profile for a different regional endpoint and obtain
a key for that service. The [official Kimi model-list documentation](https://platform.kimi.ai/docs/api/list-models)
describes IDs and capability fields; a Kimi website login is not an API key.

OpenRouter uses `https://openrouter.ai/api/v1` with `OPENROUTER_API_KEY`.
Its [official OAuth PKCE flow](https://openrouter.ai/docs/guides/overview/auth/oauth)
allows browser authorization without manually copying a key. Smok uses S256 PKCE,
an unpredictable callback path, state verification on successful callbacks, a
single-use code exchange, and a loopback-only listener. OpenRouter omits state when
access is denied; a denial is accepted only at that attempt's unpredictable path.
Its [model catalog API](https://openrouter.ai/docs/api/api-reference/models/list-all-models-and-their-properties)
exposes available models and supported parameters. Availability through a router
does not establish that a direct-provider subscription pays for those requests.
Use browser authorization or an OpenRouter API key and review that account's routing
and billing settings.

## Install and authenticate the official native CLIs

Install the tools yourself from their official distribution. Smok detects and
invokes an installed CLI; it does not bundle a replacement or sign in for you.
After installation, open a new terminal if the command is not on `PATH`. Use the
same local user account as Smok, then refresh the native connection status.

### Codex

One supported installation method is:

```sh
npm install -g @openai/codex
codex --version
codex login
```

Complete the official browser flow with your own account. Smok can also open the
installed CLI's own browser sign-in flow. Use `codex login status`
in a terminal to inspect your selected authentication method. The official
[CLI installation guide](https://learn.chatgpt.com/docs/cli) also provides native
installers and Homebrew. [Authentication documentation](https://learn.chatgpt.com/docs/auth)
covers ChatGPT sign-in, API keys, organization controls, and headless login.

Smok connects through the CLI's documented local app-server and obtains the
available model list there. This is account/version dependent, not a fixed list
of models promised by Smok. See the [official app-server reference](https://learn.chatgpt.com/docs/app-server).
Choose an explicit Codex model before starting; Smok does not inherit a potentially
unrelated custom-provider model from your CLI's defaults. Organization-managed
policies still apply and can prevent a requested configuration or run.
If a custom CLI model catalog shadows OpenAI's choices, Smok preserves that
configuration and reads the installed official CLI's bundled catalog with
`codex debug models --bundled`. Hidden entries are excluded. This fallback lists
OpenAI model choices without claiming current account entitlement; update Codex
to refresh it. Older CLIs without that command receive an actionable discovery
error. Smok does not infer providers from custom model names or import native tokens.
The Smok chat transport requires subscription sign-in. API billing in an advanced
native run requires a deliberate opt-in; check its reported authentication kind.

### Claude Code

On macOS, one supported installation method is:

```sh
brew install --cask claude-code
claude --version
claude auth login
```

Selecting Anthropic in Smok starts this official login command with its subscription
option. The unmodified CLI opens the browser and stores its own credentials; Smok
discards the command's output and verifies authentication after it exits.
Complete Anthropic's own sign-in flow with your own account. The official
[setup guide](https://code.claude.com/docs/en/setup) provides other operating-system
installers, and the [authentication guide](https://code.claude.com/docs/en/authentication)
describes subscription, Console, and cloud-provider access. Keep the binary
unmodified and use a version supporting Smok's restricted native-run options.

Smok's displayed `sonnet`, `opus`, and `haiku` choices are CLI aliases, not an
account-verified model catalog. Your account and installed version determine access.
In the advanced native-run panel, leaving the model empty uses the CLI default.
Both account transport and advanced native runs use Claude Code's
noninteractive interface, so subscription use follows its current `claude -p`
rules described above. The normal chat account transport refuses API authentication;
the advanced native-run opt-in is a billing acknowledgement, not an alternative
authentication mechanism.

Anthropic permits an end user to sign in to the unmodified Claude Code binary with
their own subscription, including when another product runs that binary. This
does not authorize an application to collect Claude.ai tokens or offer its own
Claude.ai login. Offering Claude Code in a product also requires the applicable
Commercial Terms, preserves built-in authentication methods, and cannot resell or
intermediate users' usage. Each user's agreement and usage limits still apply.
See [Anthropic's legal and compliance requirements](https://code.claude.com/docs/en/legal-and-compliance).
Smok is an independent project and does not claim provider endorsement.

<a id="native-permissions-and-retention"></a>

## Advanced native-run permissions and retention

These rules apply to tasks inside the official apps, not account models in the ordinary
Smok chat. Advanced native runs start read-only unless you explicitly select workspace writes.
Read-only Codex runs use the official `codex exec` command with `--ignore-rules`,
`--ignore-user-config`, a read-only sandbox, and approval policy `never`.
Unsupported CLI versions fail before starting a task. Smok explicitly disables
discovered MCP servers using inert transport definitions; native sign-in remains
inside Codex. Commands cannot request escalation.
Workspace-write Codex runs use an ephemeral app-server thread with native
`untrusted` approval policy and reviewer `user`, with each approval scoped to the
request shown.
Claude Code is restricted to
read/search tools, with edit/write tools added only for workspace writes. This
Claude Code connection does not expose a shell tool or interactive permission
prompts. Neither run inherits Smok's remembered shell approvals.
Unexpected Codex approval requests are still declined in read-only mode. A native
completion status alone does not prove the requested task succeeded.
Workspace-write runs retain native execution rules, which may authorize commands
outside the sandbox. Their app-server interface does not offer the CLI's
`--ignore-rules` switch; see [Codex rules](https://learn.chatgpt.com/docs/agent-configuration/rules).
Read-only runs explicitly ignore those rules.

Smok checks the native account type before starting a task and excludes API-key
environment variables unless API billing is explicitly enabled. When it is enabled,
each CLI receives only its own provider's key: Codex receives `OPENAI_API_KEY`, and
Claude Code receives `ANTHROPIC_API_KEY` and `ANTHROPIC_AUTH_TOKEN`. Do not switch
native sign-in methods while a task starts: a separate `codex exec` process loads
its own native credentials after that check. Smok does not enforce
`forced_login_method`, because a mismatch can [log the native user out](https://learn.chatgpt.com/docs/auth#enforce-a-login-method-or-workspace).

Smok disables user/project extensions and hooks for this connection; enforced
organization policy may still apply. It bounds the run duration and displayed
output, and keeps only the recent native runs in server
memory; restarting Smok loses that run history. An output truncation indicator
means the displayed transcript is incomplete. Native tools still run as your
local user within their own restrictions, and their file access, configuration,
and sandbox behavior are not Smok's file-tool policy. Review their permissions
before submitting private context or allowing writes.

## Limits and troubleshooting

Named API connections reject hidden environment or profile endpoint overrides.
A launch `--base-url` must agree with the selected endpoint. Use **Custom** for
a different service or remove the override; keys are never sent to an undisplayed
endpoint by discovery. Stop background jobs before starting an advanced native run.

- **Missing CLI:** install the official executable and ensure Smok's process can
  resolve it. Restart a desktop app after changing its environment.
- **Signed out or expired login:** select the provider or start sign-in again from
  its account card. Smok refreshes on completion. For a failed browser launch, use
  **Open sign-in page** when available, or the displayed official CLI command.
  Do not paste token files or session cookies into Smok's API-key fields.
- **Unexpected billing:** inspect the native CLI's authentication method or the
  API endpoint/account selected for a Smok chat. A subscription name alone does
  not identify the billing path.
- **Unavailable model:** refresh discovery and use an exact returned ID, or check
  the CLI alias against your account. A catalog row is not live qualification.
- **Permissions or denied tools:** account models in Smok chats use the normal Smok
  policy. Advanced native runs use their selected native policy; Smok's remembered
  shell rules do not grant those native tools access.
- **Recovery:** account-model chats use Smok's saved journal and checkpoints, including
  after switching models. Advanced native output remains separate and transient;
  use version control to review and restore native edits. Smok does not silently
  escalate a failed chat into an advanced native run.

No real provider sign-in, subscription inference, or hosted API generation is
implied by deterministic connection tests. Review the dated
[validation log](validation.md) for actual verification scope.
