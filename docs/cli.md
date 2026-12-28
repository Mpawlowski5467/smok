# CLI and configuration reference

[Back to Smok](../README.md) · [Setup](setup.md) · [Documentation index](README.md)

This reference covers commands, tools, sessions, model profiles, budgets, and
execution boundaries. Start with the repository quick start for installation.

## Run

The browser app is included in the Python package. A local macOS desktop build is
available under `desktop/src-tauri/target/release/bundle/macos/Smok.app`; it includes
Python and opens a workspace picker. The native build is currently verified on Apple Silicon.

Requires Python 3.12+, [uv](https://docs.astral.sh/uv/), Git, ripgrep (`rg`), and a
tool-capable model endpoint. The optional `lsp` extra installs the Python language server.

Use **See setup** on the start page of the desktop app, or `smok --doctor --model
ollama/YOUR_INSTALLED_MODEL` in the CLI. Local checks create no session and make no
network request. Add `--probe-model` to request the endpoint's model list; generation
and tool support remain a separate check. Add `--smoke-model` for an explicit generation
and file-read test in a disposable workspace: at most three requests, a 16,000-token
budget, 512 output tokens per request (or the profile's lower limit), and 45 seconds.
Hosted API charges may apply. `--json` emits a machine-readable report, including
usage for the generation check. See [setup details](setup.md).

```sh
uv sync --dev --extra lsp
uv run smok --model ollama/qwen3.6:27b-mlx
# Or open the browser app:
uv run smok --gui --model ollama/qwen3.6:27b-mlx
```

This uses the existing Qwen model tested on the development machine. On another
machine, select the exact name from `ollama list`; Smok does not download models.
To work on another repository:

```sh
uv run smok -C /absolute/path/to/repo --model ollama/YOUR_INSTALLED_MODEL
```

Ask Smok to inspect a file, make a change, and run a check. Reads and searches run
immediately. Edits show a diff; shell commands show the command and execution backend.
The default permission mode asks before edits, shell execution, and language-server
startup. Enter `y` to allow once, `a` to remember approval, or Enter/`n` to deny.

| Command | Behavior |
| --- | --- |
| **Tab**, `/mode plan`, `/mode build` | Switch between investigation and implementation |
| `/permissions ask` | Ask for actions unless a saved rule permits them |
| `/permissions auto-edit` | Approve file edits; keep asking for commands and server startup |
| `/permissions full-auto` | Approve all available actions in the current mode |
| `/allow git status` | Save a shell argument pattern for the current backend, image, and network settings |
| `/rules`, `/rules clear` | Inspect or clear saved approvals |
| `/checks add COMMAND` | Require an exact shell command for the next ordinary Build prompt |
| `/checks`, `/checks list`, `/checks clear` | Show or clear pending checks without changing approvals |
| `/undo` | Restore the latest changed turn if its files still match |
| `/checkpoints` | List checkpoint history |
| `/model provider/model` | Switch model while keeping conversation history |
| `/model` | Show the selected model |
| `/sessions` | List saved sessions in this workspace |
| `/compact` | Summarize older history and retain recent exchanges |
| `/handoff` | Export an editable summary for a fresh session |
| `/context` | Inspect estimated token shares and complete history groups |
| `/context pin path/to/file` | Include fresh file contents in subsequent turns |
| `/context drop path/to/file`, `/context drop group:3` | Remove a pin or a complete history group |
| `/map [query]` | Inspect a relevance-ranked Python/JS/TS repository outline |
| `/todos` | Inspect the model-maintained task list |
| `/usage`, `/cost [provider/model]` | Inspect usage and preview configured costs |
| `/extensions`, `/reload` | Inspect or reload local extensions; reload disconnects MCP sessions |
| `/skill NAME`, `/recipe NAME key=value` | Run a skill or parameterized workflow |
| `/COMMAND key=value` | Run an installed Markdown command, including `PLUGIN/COMMAND` |
| `/mcp [SERVER]` | List servers or request a connection |
| `/review [BASE]` | Review uncommitted changes or committed changes against a branch |
| `/clear` | Clear conversation, pins, todos, pending checks, and file reads. Retain usage totals. |
| `/help`, `/exit` | Show help or leave Smok |

Plan mode removes `write_file`, `edit_file`, and `run_shell` from the model's tools
and rejects calls to them in the core, even under full-auto. Hooks are suspended;
MCP tools require an explicit local `read_only` list. Server startup still follows
permissions. Tab toggles mode at the prompt; Ctrl-Space completes slash commands.

## Required checks

Use required checks when you know which commands must pass before Smok can mark a
Build prompt complete. For example, in an interactive session, enter these lines
one at a time and review the proposed edits and commands.

```text
/checks add python -m pytest -q tests/test_parser.py
/checks add python -m ruff check src/parser.py
Fix the parser's handling of empty inputs and verify the change.
```

In a script, repeat `--require-check` for each command. This example assumes the
project already has saved approvals for the requested actions. A one-shot prompt
denies new approval requests.

```sh
uv run smok -C /path/to/project -p "Fix the parser's handling of empty inputs." \
  --require-check 'python -m pytest -q tests/test_parser.py' \
  --require-check 'python -m ruff check src/parser.py'
```

Smok tells the model which checks to request. **Adding a check neither runs it nor
grants permission.** Use up to eight distinct single-line commands, each with 1–500
printable characters, no surrounding whitespace, and at most 2,000 characters in
total. Keep secrets out of commands. The model sees them and session logs can
contain them.

The list applies once, including when a turn fails. In interactive mode, the flag
prepares the next ordinary prompt. Slash commands leave the list pending unless
you change it with `/checks` or clear the conversation. Switch to Build or use
`/checks clear` before sending a Plan prompt. Resume starts without pending checks.
The flag is separate from the `--check` option for council and replay.
The built-in `/checks` reserves the name `checks`. If an existing Markdown command
uses that name, rename it in its front matter or move it into a namespaced plugin.

Each command must run separately through the primary agent's foreground
`run_shell` tool. Only the latest attempt with the exact command text counts.
Smok compares the observed source files and environment before and after the
command and again at completion. The scan covers up to 5,000 files, 64 MiB per file
and 256 MiB total. It excludes Git-ignored untracked files, symlinks, common secret
and dependency paths, installed packages and remote state. A passing check cannot
establish test coverage or detect changes reverted between observations.

The terminal shows each result. JSONL `required_checks` events include `checks`,
`passed` and `retrying`. Each check has a `command` and one of these statuses.

| Status | Meaning |
| --- | --- |
| `passed` | The command succeeded and the observations match. |
| `missing` | No matching foreground attempt was recorded. |
| `failed` | The tool call failed, including a nonzero exit or timeout. |
| `denied` | The command lacked approval. |
| `stale` | The observed files or environment changed. |
| `unavailable` | Smok could not establish a stable comparison. |
| `background_running` | A background job may still be changing files. |

If only missing, failed or stale checks remain, Smok can ask the model to address
them once within the existing budget. A final response with unmet requirements
ends the turn with `reason: "checks_unmet"` and exit code 2 for `-p`. The usual
timeout, cancellation and budget limits still apply. `--no-self-check` only disables
the model's diff review. Required checks remain in force.

## Extensions and review

Put skills, commands, recipes, and declarative plugin bundles in `.smok-extensions/`.
Only skill names and descriptions enter the prompt; full instructions load on demand.
The agent can author these files and call `reload_extensions` mid-session. Matching
hooks require approval alongside the action, including edits under `auto-edit`.

MCP stdio and Streamable HTTP servers are configured in `.smok/settings.json` and
started on demand. Tools are namespaced by server and keep the same approval path.
Playwright MCP provides browser navigation, accessibility snapshots, interactions,
and saved screenshots. `web_fetch` retrieves bounded source text; `web_search` uses
Brave or a configured SearXNG JSON endpoint. Brave requires an environment API key.

```sh
uv run smok --extensions
uv run smok --command dev/check --param target=src/app.py
uv run smok --recipe dev/change --param task="Add pagination"
uv run smok --review
uv run smok --review main
```

The `dev` commands require installing the bundled example. See the
[extension setup guide](extensions.md) for its layout, settings, permissions,
Playwright installation, hooks, and complete examples. Review runs in plan mode and
reports findings with file/line references; its findings and severity are model judgments.

## Coding tools

- `read_file` returns numbered lines with `offset` and `limit`; UTF-8 files up to
  16 MiB are supported, with bounded output. Existing files must be read before edits.
  Reading the same range again while the file is unchanged returns a one-line
  "unchanged" note instead of the content; the earlier result stays valid for edits.
  A read that stops before the end of the file ends with the lines left and the offset
  to continue from. Lines are numbered from 1; an offset of 0 is read as 1. An offset
  past the last line returns a one-line explanation and does not count as a read.
- A response that contains only read-only lookups (`read_file`, `list_dir`, `grep`,
  `glob`, `read_output`, `repo_map`) runs them concurrently. Any other tool, approval
  request, or matching hook in the response keeps the whole response sequential.
- `edit_file` replaces one exact, unique string and shows a unified diff. Ambiguous
  matches, stale reads, and files changed during approval are refused. When the text
  would match once with one leading space removed from every line, the refusal says so:
  that space is the one after `|` in `read_file` output, copied by mistake. When the
  text differs from the file only in the spaces or tabs on empty lines, the refusal says
  that too. When the text is what the file held before an earlier `edit_file` call, the
  refusal shows what stands in its place now, or says that the same edit is already
  applied. `write_file` supports new files and complete replacements. Both write
  atomically.
  A `write_file` call that would cut a file of 40 lines or more to under half its
  length is refused once with the reason; the same call sent again is applied.
- Successful writes retain their exact known contents for follow-up edits. External
  changes still require a fresh read; hooks, context resets, and resumed sessions
  invalidate that knowledge.
- `grep` and `glob` use ripgrep with bounded output. Ordinary traversal honors ignore
  files; explicit include globs follow ripgrep's override behavior. `.git`, `.smok`,
  `.venv`, `node_modules`, and Python caches stay excluded from search.
- Root `AGENTS.md` is loaded into the system prompt. Nested instructions are loaded
  as their scopes are visited, and file edits are blocked until applicable new or
  changed guidance has been read. Deeper guidance applies within its directory.
- `lsp_diagnostics`, `lsp_definition`, and `lsp_references` use stdio LSP. Position
  inputs are 1-based Unicode characters; locations return 1-based UTF-16 columns.
  Raw diagnostic ranges follow LSP's 0-based convention. Open documents are refreshed
  after changes. Unversioned reports are marked `version_verified: false`. Missing reports and timeouts are errors, not clean checks.
- After changed work, a self-check pass supplies the actual checkpoint diff and
  recorded command results to the model before turn completion. Related edits can
  reach a shell check before review; without a shell tool, review starts immediately.
  If the model skips checks, its draft completion is withheld until review. Further
  edits require a fresh review. The pass shares the turn's iteration budget; it does not
  guarantee correctness or turn unrun checks into passing checks.
- `write_todos` maintains up to 30 session tasks, with at most one in progress.
  It works in plan mode and does not grant file permissions.
- `repo_map` extracts names and line numbers using Tree-sitter for Python,
  JavaScript/JSX, and TypeScript/TSX. Outlines rank prompt terms, pinned paths, and
  symbol references. Discovery honors ignore rules and caps at 500 supported files;
  each file is limited to 256 KiB. Outlines do not satisfy read-before-edit checks.
- Results longer than 12,000 characters have a saved output ID. `read_output`
  retrieves pages by character offset, including after resume. Selected file ranges
  and command/search capture are retained up to 16 MiB; exceeding that cap is explicitly
  marked and the remainder cannot be recovered. Archives live under `.smok/outputs/`.

## Sessions and context

Every logged session has an ID, displayed at startup and in the `turn_started` JSON
event. Resume within the same workspace:

```sh
uv run smok -C /path/to/repo --sessions
uv run smok -C /path/to/repo --continue
uv run smok -C /path/to/repo --resume SESSION_ID -p "Continue the repair."
uv run smok -C /path/to/repo --continue --compact
uv run smok -C /path/to/repo --continue --export-handoff
uv run smok -C /path/to/repo --handoff /path/to/summary.json -p "Continue."
```

Resume restores history, todos, pinned paths, mode, model selection, working context
limits, and cumulative usage. Current project permissions and environment credentials
are loaded again. File-read grants are cleared, pinned files are refreshed, and pending
tools are never replayed automatically. Reuse `--config` for custom endpoints/profiles.
One process can open a given session at a time. A partial final JSONL record from a
crash is discarded; a damaged complete record is rejected. Older 0.1/0.2 event-only
logs can be listed but cannot be resumed.

Schema 3 journals store repeated image data once in private, content-addressed blobs.
The active JSONL file rotates at 256 MiB while retaining the session ID and writer
lock; prior segments remain alongside it. Schema 2 sessions remain resumable and
upgrade on their next write. Keep all segment archives and `.smok/session-images/`
when copying a session: full replay needs the complete archive sequence, and image
references require their blobs. Rotation does not delete old data or cap total disk
usage; the GUI reads a bounded recent history window.

At 80% of the configured context allowance (`compact_at`), Smok first clears large
tool outputs from older exchanges, which needs no model request. Outside the last four
complete history groups (`keep_recent`), each output over 1,500 characters keeps its
first 300 characters and a `read_output` reference to the full text. A file whose
`read_file` output was cleared must be read again before it is edited. JSON output
reports this step as a `context_pruned` event.

Only if that is not enough does Smok spend a model request to summarize older history
into goal, files touched, decisions, open todos, and notes. It retains the last four
complete history groups by default; a tool call and all its results always stay together.
Compaction clears file-read grants and preserves original history if generation or
validation fails. Summaries are lossy: the append-only journal retains earlier states.
Pins, the current todo list, and project guidance stay outside the summarized history.
Pinned files and project guidance are part of the system prompt; the repository
outline and todo list are sent after the conversation on each request, so updating
them does not change the system prompt.
If a recent exchange or fixed context cannot fit, Smok stops before generation and
asks you to drop context or adjust the working limit.

`/handoff` summarizes the whole conversation, folding large histories in bounded
requests, and saves an owner-only JSON file in `.smok/handoffs/`. Edit that file before
using `--handoff FILE`; the fresh session starts with that reference text and its own
history and usage totals. A handoff does not transfer approvals or replay actions.

## Usage and budgets

```sh
uv run smok --context-window 32768 --max-output-tokens 4096 --max-turns 8 \
  --budget-tokens 150000 --model ollama/YOUR_INSTALLED_MODEL
```

`--max-iterations` caps model requests per user turn, including compaction and review. The
default is 30. A limit you give is saved with the session, so `--resume` keeps it until you
give another.
`--turn-timeout 180` adds a saved 180-second turn deadline covering routing, approvals,
and active work. `--turn-timeout 0` clears a saved deadline. Expiry preserves partial
work and usage and reports an incomplete turn; see [reliability](reliability.md).
`--max-turns`, `--budget-tokens`, and `--budget-usd` apply to the current CLI invocation;
resuming starts a new run budget while retaining session totals. `/clear` does not reset
either usage ledger or the run's turn count. Before each generation, Smok reserves the
input estimate plus the full output allowance. An interrupted request without final
usage is charged that reserved estimate so it cannot silently become free.

Final usage comes from the provider when available. Anthropic also supports a
preflight token-count request; that count is provider-estimated, not an exact billing
promise. Other endpoints use a configurable UTF-8 byte heuristic (default 3 bytes per
token). `/context` always labels its component breakdown as estimated. Model working
limits default to 32,768 tokens, not an advertised context window. Verify limits with
your endpoint before increasing them.

Cost previews and dollar budgets require explicit per-million-token prices in your
model profile; unknown prices display as `null` and block dollar-budget requests.
Cache reads and writes are counted separately, and preview reservations assume a cold
cache. `local: true` means zero API inference cost, excluding hardware and electricity;
set it to `false` with prices for a paid compatible endpoint. Estimates and configured
prices are guardrails, not a provider billing cap. `/cost` compares the current model
with named models in the supplied config, or one explicitly selected model.

## Checkpoints and undo

By default, every turn captures before/after snapshots in a separate Git object
store under `.smok/checkpoints/`. Smok does not commit, stash, or reset your repository
and does not change its Git index or HEAD. In the app you can
[commit, push and open a pull request](gui.md#commit-push-and-open-a-pull-request)
yourself. Pre-existing staged and dirty changes survive undo. `smok -C /path/to/repo --undo` also works without contacting a model.

Undo preflights every changed path and refuses the operation if any differs from the
end-of-turn snapshot. Files created during the turn are removed; deleted files and
previous contents/modes/symlinks are restored. Unrelated later files remain untouched.
Snapshots include tracked files and nonignored untracked files, up to 50,000 files
and 1 GiB in total. File, directory, and symlink transitions are supported. Empty
directories observed at a file/directory transition are retained; unrelated existing
empty directories are not captured. Avoid concurrent manual edits during a turn:
snapshots capture workspace changes, not authorship.

Limits degrade instead of failing the turn:

- A file larger than 16 MiB, or a special file such as a socket, is not copied. A
  change to it is still detected and listed as not restorable; undo restores every
  other path and leaves that file exactly as it is.
- If the workspace exceeds the file-count or total-size limit before or during a
  turn, Smok reports that undo and full workspace review are unavailable. Edits
  still apply. With self-review enabled, the model can still review diffs recorded
  by the file tools. Ignore large generated folders to restore checkpoints.
- A file that Smok's own `write_file` or `edit_file` changes is recorded even when Git
  ignores it (for example `.env`), so undo restores it. Ignored files changed by shell
  commands, excluded metadata, and effects outside the workspace are still not restored.

Unchanged files are not re-read between snapshots (matched by inode, size, and
modification and change times, and never for a file modified within the last two
seconds). Restore and conflict checks always read the actual bytes. Each boundary's
file map is stored once under `.smok/checkpoints/maps/`, so the history file stays
small however long the session runs; history written by earlier versions is read
as-is and converted on its next save. `smok --cleanup-apply` also packs the object
store with `git gc`; every saved blob is reachable from the checkpoint commits, so no
undo data is removed.

Cancelled turns retain an end snapshot when cleanup succeeds. A hard crash has no
reliable end boundary; Smok preserves the before snapshot and refuses automatic undo
of that interrupted turn. A later turn archives it as abandoned. `--no-checkpoints`
explicitly disables snapshots and undo. Without checkpoints, self-check can review
file-tool diffs but cannot discover shell-only changes.

## Storage cleanup

`.smok/` grows with use. `--cleanup` lists what can be removed and removes nothing;
`--cleanup-apply` removes the listed items. Neither creates a session or contacts a model.

```sh
uv run smok -C /path/to/repo --cleanup
uv run smok -C /path/to/repo --cleanup --older-than 7
uv run smok -C /path/to/repo --cleanup-apply --older-than 7
```

| Item | Selected when |
| --- | --- |
| Tool-output archives (`.smok/outputs/*.txt`) | Last modified more than `--older-than DAYS` ago |
| Team-run folders (`.smok/team/runs/*`) | Folder last modified more than `--older-than DAYS` ago |
| Share snapshots (`.smok/shares/*.json`) | Their expiry time has passed, regardless of `--older-than` |

`--older-than` takes a whole number of days from 0 to 3650 and defaults to 30. The
listing gives a count and size for each kind. Worktrees inside a removed team run are
unregistered through Git (`git worktree remove --force`, then `git worktree prune`)
before the folder is deleted. Symlinks are skipped, and a path outside this workspace's
`.smok/` is refused. Sessions and checkpoints are never removed. `--cleanup-apply` also
packs the checkpoint object store with `git gc`; this removes no checkpoint or undo
data and is refused while a turn is unfinished.

A removed output archive can no longer be retrieved with `read_output`, including from
a resumed session that still refers to its ID. A removed team run can no longer be
inspected or accepted. Removal is not reversible.

## Project settings and shell execution

`/permissions`, `/allow`, and remembered approvals are saved in `.smok/settings.json`.
CLI overrides apply only to that run. An example configuration:

```json
{
  "permissions": "ask",
  "allow_rules": [
    {
      "tool": "run_shell", "match": "argv", "command": "git status",
      "sandbox": {"backend": "host", "image": "python:3.12-slim", "network": false}
    }
  ],
  "sandbox": {"backend": "host", "image": "python:3.12-slim", "network": false}
}
```

Argument rules match the complete token count; a wildcard matches within one
argument. Shell operators, substitution, pipelines, redirection, and newlines require
separate approval. Remembered commands match the exact command string; remembered
file grants match the exact resolved file, and still ask before a change that removes a
function, method or class, or makes the file at least 20 lines shorter. Where nobody can
answer, as with `-p`, such a change is denied. Manually configured `file_edit` rules can
use `"match": "glob"`, which never asks. Review local settings before using an unfamiliar workspace.
Shell grants also bind the backend, image, and network settings. Changing that scope
requires renewed approval; a prepared command is rejected if its scope changes while
approval is pending. Older shell rules without a `sandbox` scope remain visible but
do not authorize execution. Approve them again or recreate them with `/allow`.

The default **host** backend runs commands with your user's permissions and network
access. Approval and workspace file checks do not provide OS isolation.

Provider API keys are withheld from processes started on the host: `run_shell`
commands, extension hooks, background jobs, language servers, and the Git commands
Smok runs itself start without any environment variable that a bundled profile, a
resolved custom profile, or a key saved in the GUI names as its `api_key_env`. Other
variables, such as `GITHUB_TOKEN`, pass through unchanged. A project's own tests that
need a provider key will not see it when Smok runs them. Matching is by variable name
only; see
[architecture](architecture.md#tool-execution) for the exact scope.

To use the optional Docker shell backend, start Docker and install the chosen image
yourself:

```sh
uv run smok --sandbox docker --sandbox-image python:3.12-slim \
  --model ollama/YOUR_INSTALLED_MODEL
```

Containers mount only the selected workspace, with existing `.git` and `.smok`
metadata overlaid read-only. They run as the current UID/GID with dropped capabilities,
resource limits, a read-only root filesystem, and a temporary `/tmp`. Networking is
disabled by default; `--sandbox-network` explicitly enables it. Smok neither pulls
images nor falls back to the host when Docker fails. Timeout/cancellation removes the
named container. Choose an image with the tools your project needs; host virtual
environments usually cannot run in Linux containers.

Docker shell execution rejects linked Git worktrees and external Git directories
represented by a `.git` pointer file, as well as symlinked metadata. Use a standalone
clone with its Git directory inside the workspace. External Git metadata is never
mounted automatically; this also limits Docker shell checks in detached team candidates.

Docker applies to `run_shell`. Model HTTP calls and configured language servers run
on the host. LSP server startup is executable code and needs approval; the LSP client
rejects server-initiated workspace edits. Additional servers can be configured with
`lsp_servers` entries containing `language`, `extensions`, `command` (an argv list),
and optional `settings`. The default Python command is `pylsp`.

## Providers

Use actual model IDs available to your account or endpoint. Set credentials in your
shell; `.env.example` documents variables but `.env` is not automatically loaded.
Smok uses these key variables for its own model requests and does not pass them to
commands, hooks, background jobs, language servers, or Git commands it starts; see
[shell execution](#project-settings-and-shell-execution).

| Prefix | Endpoint | Key variable |
| --- | --- | --- |
| `ollama/` | `http://127.0.0.1:11434/v1` | Optional `OLLAMA_API_KEY` |
| `anthropic/` | Anthropic Messages | `ANTHROPIC_API_KEY` |
| `openai/` | OpenAI Responses | `OPENAI_API_KEY` |
| `openai-chat/` | OpenAI Chat Completions | `OPENAI_API_KEY` |
| `gemini/` | Gemini OpenAI-compatible endpoint | `GEMINI_API_KEY` |
| `openrouter/` | OpenRouter | `OPENROUTER_API_KEY` |
| `local/` | `http://127.0.0.1:1234/v1` | Optional `SMOK_API_KEY` |

**Settings → Accounts and keys** in the app also includes xAI, Mistral, DeepSeek, Moonshot/Kimi,
Z.ai, Together, Fireworks, Groq, Cerebras, and Custom APIs. It offers separate
native runs through your signed-in Codex or Claude Code installation. See
[model connections](connections.md) for the full provider list, setup, and billing boundaries.

```sh
uv run smok --model anthropic/YOUR_MODEL_ID
uv run smok --model openai/YOUR_MODEL_ID
uv run smok --model local/YOUR_MODEL_ID --base-url http://127.0.0.1:1234/v1
```

Optional YAML overrides (`--config models.yaml`) merge into bundled profiles:

```yaml
default_model: ollama/my-coder
models:
  ollama/my-coder:
    context_window: 32768
    max_output_tokens: 8192
    timeout_seconds: 300
    compact_at: 0.8
    keep_recent: 4
    chars_per_token: 3.0 # UTF-8 bytes per estimated token
    repo_map_tokens: 1500 # set 0 to disable automatic outlines
```

For paid models, add a `prices` mapping with verified `input`, `output`, `cache_read`,
and `cache_write` USD rates per million tokens. No remote rates are bundled or guessed.
Anthropic profiles enable `count_tokens` and `prompt_cache`; either can be disabled in
an override. Explicit ephemeral cache markers cover the tool schema, stable system
prefix, and history boundary. Cache hits depend on the endpoint's minimum sizes and
prefix reuse; sending a marker does not prove a hit. Compatible endpoints accept
optional `reasoning_effort` controls; supported values depend on the model. GUI image
input requires an explicitly vision-capable profile. These adapter paths have local
protocol tests; live frontier reasoning, vision, and cache billing remain unverified.
Gemini/OpenRouter/LM Studio routes have not been verified against live endpoints.

Since 0.12.2, compatible profiles also accept optional `temperature` (0–2) and
`top_p` (0–1). Set these under the model's YAML entry or in Settings → Models.
Null omits a field; zero is sent explicitly. CLI session resume retains the selected
values. Omitting a field uses endpoint behavior, which may override installed model
parameters. See [evaluation controls and the sampling audit](evaluation.md).

### Default model

With no `--model`, `SMOK_MODEL`, saved default or `default_model` in `--config`, a new
session starts on a model installed in Ollama. The app and the CLI use the same order:

1. a model whose tools already worked in this project's app chats
2. a model with settings tested by Smok
3. the bundled default, `ollama/qwen3.6:27b`
4. the first remaining name alphabetically

Only installed local models that advertise tool support qualify. Embedding, hidden and
Ollama cloud models are skipped, and Smok never picks a hosted model or a subscription
for you. The CLI names its choice in the welcome panel, or on stderr with `--prompt` and
`--json`. Nothing is saved as your default. If no model qualifies, the CLI says why and
exits without creating a session. A project with [team routes](teamwork.md) starts anyway,
because its routes can supply the models.

**Tested settings.** `tuned` in
[`profiles.yaml`](../src/smok/models/profiles.yaml) holds settings measured on two exact
Ollama tags. The CLI and app start from them whenever that model is used, including with
`--model`. Your own profile, Settings and flags take precedence field by field.

| Model | Settings | Recorded result |
| --- | --- | --- |
| `ollama/gemma4:26b` | Lean prompt, minimal tools, no thinking, 65,536-token context, temperature 1.0, top-p 0.95 | 7/7 known tasks, against 2/7 with the general defaults ([receipt](evidence/gemma-default-settings.json)) |
| `ollama/qwen3.6:27b-mlx` | No thinking | 5/8 attempts, against 2/8 ([report](model-qualification-results.md)) |

**Gemma starts with six tools:** `read_file`, `list_dir`, `read_output`, `write_file`,
`edit_file` and `run_shell`. Built-in search, extensions, MCP servers and team tools are
off, even if you configured them. The CLI says so when it starts, and the app says so
above the message box. To restore them, choose **Use all tools** in that notice, set
**Tool set** to `full` in **Settings → Models**, or use a `--config` file:

```yaml
models:
  ollama/gemma4:26b:
    tool_set: full
```

In the same comparison, Gemma passed 5/7 with every tool available.

Other models keep the general defaults. The evidence is a
[small set of local runs](model-results.md), not a general recommendation. To opt out
completely, set the fields yourself, for example `context_mode: auto`, `prompt_style: full`,
`tool_set: full` and `reasoning_effort: null`. Evaluation commands ignore tested settings,
so their baselines stay comparable. `--runner` also ignores both features; give it an
explicit model.

## One task or JSON events

```sh
uv run smok --mode plan -p "Read README.md and explain this project."
uv run smok --json --permissions auto-edit -p "Fix the typo in README.md."
```

`-p` emits JSONL by default. `--json` and `--no-input` deny **new approval requests**; saved rules and selected
permission modes still apply. `--yes` aliases `--permissions full-auto` for this run.
Exit code `0` indicates model or action completion. Setup and standalone action errors
return `1`. Provider and context errors during a turn, time or budget limits,
[unmet required checks](#required-checks) and failed recipe steps return `2`.
Exit code `130` indicates interruption.
Completion still requires checking the model's work.
`--no-self-check` disables the automatic review pass.

Sessions write owner-only JSONL files under `.smok/sessions/`, including conversation
state, prompts, and tool outputs. `--no-log` disables session persistence and cannot
be combined with resume; checkpoints and output archives remain enabled. Add `.smok/`
to the repository's ignore file. JSONL records are capped at 16 MiB and each journal
segment at 256 MiB. Rotation retains all prior segments; archive retention and image
blobs must be managed together. Use compaction or a handoff if an individual saved
state approaches the record limit.
An already oversized state is rejected before model generation. Remove older
exchanges with `/context drop group:N` before retrying recovery; this action needs no
model request. An oversized new prompt is rejected without adding it to history.
