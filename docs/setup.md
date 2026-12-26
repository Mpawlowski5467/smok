# Setup and local release checks

For API providers, and to sign in to Codex or Claude Code, open **Settings → Accounts and
keys**.
See the [model connections guide](connections.md) for setup and billing details.

Smok provides first-run diagnostics and repeatable artifact checks, introduced in
0.9. The current source preview is 0.12.2. Start with the [quick start](../README.md#quick-start)
or the [documentation index](README.md). External signing, artwork permissions, and package
distribution remain separate from publishing the source repository.

![Setup in Settings, on the desktop](screenshots/setup-desktop.png)

The same controls fit the [mobile layout](screenshots/setup-mobile.png), with the
connection check visible before scrolling through the results.

## First task

Open `Smok.app` and choose a writable project folder, or start the CLI from a source
checkout after `uv sync --locked --dev --extra lsp`.

1. Choose the model you actually have installed or can access. In the desktop app,
   use **Settings → Models**; add a hosted provider key in **Settings → Accounts and
   keys**.
2. Choose **Check setup** on the welcome screen or open **Settings → Setup**. Resolve
   any errors, then choose **Check** beside **Connection to the model**. Use **Test it**
   when ready to send a small model task; hosted API charges may apply.
3. Start in **Plan** with “Inspect this project and explain its entry points.” Switch
   to **Build** for changes and review the proposed diffs and commands before approval.

Smok starts on an [installed Ollama model](cli.md#default-model) when you have not chosen
one. A model you choose must match a name on your endpoint. Smok does not download models.
Without a chosen model, `--doctor` says so; add `--probe-model` to see which one Smok
would use.
The CLI has the same diagnostic:

```sh
uv run smok --doctor -C /path/to/project --model ollama/YOUR_INSTALLED_MODEL
uv run smok --doctor --probe-model --model ollama/YOUR_INSTALLED_MODEL
uv run smok --doctor --smoke-model --model ollama/YOUR_INSTALLED_MODEL
uv run smok --doctor --json --model ollama/YOUR_INSTALLED_MODEL
```

`--doctor` reads runtime, PATH, frontend assets, workspace metadata permissions,
project settings, model configuration, and credential presence. It creates no session
or metadata, changes no saved settings or environment keys, and makes no network
request by default. Executables are checked for presence on PATH, not run. Filesystem
permission checks do not attempt a write. A successful local check does not prove the
model server is reachable.

`--probe-model` explicitly requests `GET <configured-base-url>/models` for an
OpenAI-compatible adapter. It uses configured credentials, a five-second total limit,
a 256 KB response limit, and no redirects or environment proxy. It sends no project
code or prompt and makes no generation request. Catalog availability does not verify
generation, vision, or tool-call support. Adapters without supported discovery and
endpoints without a model-list route report an unverified warning. An absent local
model is an error; a missing hosted entry is a warning because catalogs may be incomplete.

`--doctor --smoke-model` explicitly tests generation and a `read_file` round trip in
a disposable directory. The model must read a random token and return it. Limits are
three model requests, a 16,000-token run budget, at most 512 output tokens per request
(or the profile's lower limit), and 45 seconds overall. Only the read tool is available;
project files, shell commands, and executable extensions are outside this check. It
creates no project session and removes the temporary workspace. The report records
usage and separate generation/tool results. This can incur hosted API charges and
does not establish coding quality, vision support, or shell/Docker readiness. The CLI
runs it only after the preceding setup checks have no errors.

`--json` emits one report object with a schema version and per-check status, detail,
and suggested remedy. API key values, endpoint URLs, and HTTP response bodies are
omitted. Exit 0 means no check reported an error; warnings and skipped connection
checks remain visible. Exit 2 means a setup check failed; invalid command combinations
exit 1. Doctor cannot be combined with a task, runner, or session resume.

Common fixes:

| Finding | Next step |
| --- | --- |
| Git or ripgrep missing | Install the executable, make it available on PATH, then restart Smok. |
| Model not listed | Choose the exact installed model name and the correct endpoint in Settings. |
| Connection failed | Start the model server and check the configured URL and credentials. |
| Credentials missing | Set the profile's key environment variable or save its key in Settings. |
| Invalid project metadata | Correct the relevant `.smok` configuration; metadata symlinks are rejected. |
| Frontend assets missing | Reinstall the wheel or run `npm --prefix web run build` in a checkout. |
| Docker configured | Check its daemon and installed image separately; setup checks do not start Docker. |

The [GUI guide](gui.md) explains approvals, sessions, key storage, sharing, and
desktop prerequisites. OS credential storage is optional: install it with
`uv sync --extra credentials`, then choose **Move saved keys there** in **Settings →
Accounts and keys**. Migration verifies stored values before clearing the local key
file. After opting in, unavailable or locked OS storage causes an error; there is no
plaintext fallback. Environment-only credentials remain supported.

## Optional browser lab

The Workbench browser experiment requires the optional Python Playwright package
and its matching Chromium installation. In a source checkout:

```sh
uv sync --locked --dev --extra browser
uv run --extra browser python -m playwright install chromium
uv run --extra browser smok --gui -C /path/to/project
```

Chromium is a separate local download; normal Smok setup does not install it or
start your project server. Start the local application, open **Workbench → Lab**,
and enter its loopback URL and explicit actions. See the [browser journey limits](gui.md#workbench-browser-journeys).
Packaged builds without Playwright cannot gain it by installing a package into an
unrelated Python environment; use a source launch or a build that includes the
`browser` extra. A native build that includes Playwright still needs its matching
Chromium cache on the computer where it runs.

For a native build with browser support, include the extra during both environment
setup and packaging: `uv sync --locked --dev --group desktop --extra browser`, then
`uv run --group desktop --extra browser python scripts/build_desktop.py`. Install
the matching Chromium version with `uv run --extra browser python -m playwright
install chromium` separately; the app bundle does not contain that browser cache.

The optional live regression check uses disposable local HTTP fixtures and no
model inference. It verifies actions, separate contexts, screenshots, output
comparison, blocked cross-origin resources and redirects, and fixture cleanup:

```sh
SMOK_TEST_BROWSER=1 uv run --extra browser pytest -q tests/test_workbench_browser.py
```

Without `SMOK_TEST_BROWSER=1`, the live Chromium case is skipped; URL validation,
permission and export tests still run. The download and live case are kept separate
from ordinary deterministic checks.

## Verify a local build

After running the Python and browser tests, build and inspect the distributions:

```sh
npm --prefix web run build
uv build
uv run python scripts/check_release.py
```

`check_release.py` verifies versions across Python, uv, npm, Cargo, and Tauri; compares
wheel/source-archive bytes with the checkout; requires current modules, interface
assets, setup guides, tests, graders, and reference repairs; and rejects private
metadata, environment files, eval runs, dependency/build caches, duplicate archive
entries, and links in the source archive. It exits nonzero on failure. CI runs this
after building the frontend and both Python distributions. Its SHA-256 output
identifies local artifacts, not a distribution signature or independent audit.

Build the native app using the [desktop build instructions](gui.md#development-and-checks),
then verify the current macOS bundle:

```sh
uv run python scripts/check_desktop.py
uv run python scripts/check_desktop_lifecycle.py
# Optional alternate app path and a saved report:
uv run python scripts/check_desktop.py --app /path/to/Smok.app --report /tmp/smok-native.json
```

The check verifies versions and the complete bundle signature, then launches the
bundled server in a disposable workspace. It checks authentication, offline diagnostics,
compiled asset parity, saved deadlines, shutdown, listener closure, and session-lock
release. It makes no generation request. It does not exercise native menu interactions
or certify notarization. Both scripts support `--report` for retaining evidence; the
archive checker also accepts `--dist`.

`check_desktop_lifecycle.py` separately uses a local fixture provider and a real
approved background child in disposable workspaces. It exercises both parent-death
and SIGTERM shutdown, then verifies descendant cleanup, closed listeners, and a
readable, unlocked journal. Its two fixture responses per case are synthetic;
no external model inference is requested. It also supports `--app` and `--report`.

Current native validation covers Apple Silicon macOS. Developer ID signing,
hardened-runtime packaging, notarization, other platforms, provider billing/vision,
physical microphone behavior, naming, artwork permissions, and package distribution
remain the release work listed in the [roadmap](roadmap.md).

## Project Python and slow command startup

In **Settings → Setup**, choose **Create one** beside **Project Python** to create this
project's `.venv`, or **Use the project’s** to select one that is there. Creation uses the installed Python and its bundled venv
support without downloading packages. Existing environments must exclude global
site packages; Smok preserves incompatible or incomplete environments and reports
why they cannot be selected. Install the project's dependencies into this environment
as usual.

After selection, host shell commands, hooks, background jobs, Workbench experiments,
and workers use its `bin` directory first on PATH. Branches and disposable experiments
reuse the originating project's environment. Python's inherited `PYTHONHOME` and
`PYTHONPATH` are omitted in this explicit mode. Docker and explicit language-server
configuration keep their existing behavior. This is dependency isolation, not an OS
sandbox. **Use the system Python** restores the inherited host command environment and
keeps `.venv` and its installed packages. Changes wait for idle chats and stopped
background jobs; pending approvals and verification fingerprints include the selected
runtime. Missing selected environments fail clearly rather than falling back.

**Check command startup** runs a bounded print-only Python probe in the workspace.
A slow or failed start triggers one separate bounded trace that can identify a slow
startup directory. It does not rerun project commands or increase their deadlines.
Global editable Python installations can add unrelated project directories to startup;
project isolation avoids those global paths. A fast repeat cannot establish that an
intermittent operating-system access delay is permanently resolved.
