# Public repository setup prototype

`python -m smok.project_setup` provides a bounded first slice of the proposed
GitHub-to-working-project workflow. It supports root Python projects with
`pyproject.toml`, `setup.py`, or `requirements.txt`, and Node projects using npm.
Python, Git, and any required Node/npm runtime must already be installed.

Planning fetches a public HTTPS GitHub repository into a temporary inspection
directory, pins its commit, reads regular manifest files, and hashes them. It does
not execute repository setup code or create the requested checkout. The generated
plan names the destination, runtime requirements, dependency commands, explicit
functional check, environment variable names, command deadlines, and cleanup scope.
An ambiguous project name, private repository, non-GitHub URL, pnpm, or Yarn needs
another workflow.

## Review and execute

Use a new destination inside an existing parent directory and a new output file:

```sh
python -m smok.project_setup plan owner/repository ~/Projects/example \
  --revision main \
  --check 'python examples/demo.py --input samples/example.json' \
  --output /tmp/example-setup-plan.json
```

Read the complete plan before executing it. Its `approval` field is a SHA256
fingerprint of the exact plan. Copy that value into the execution command:

```sh
python -m smok.project_setup execute /tmp/example-setup-plan.json \
  --approve APPROVAL_SHA256_FROM_REVIEWED_PLAN
```

Execution refuses an existing destination or runbook, fetches the approved commit,
and checks the manifest hashes again. Python dependencies use a new local `.venv`;
npm uses the checkout's `node_modules`. Installation and the functional check run
on the host and can execute repository or dependency code. Approval covers the
listed commands and that execution boundary; it is not an OS sandbox.

The check is an argv command, not a shell program. Compound shell operators are
rejected; use an explicitly reviewed script when several actions are required.
`--seconds` sets a per-command timeout from 1 to 3600 seconds, defaulting to 600.
The shared process runner terminates remaining child processes when each command
ends or is cancelled. This prototype therefore does not keep a development server
running after a check.

The runbook path is printed in the plan. It is an owner-only JSON file beside the
checkout. A `verified` status means every installation command and the supplied
functional check exited successfully. It does not establish independent coverage
or infer that a web application's main user flow was exercised. Failed and
interrupted runs preserve the checkout, completed command exit statuses, and
eligible cleanup ownership instead of claiming success.

## Credentials and evidence

Pass credential values through named environment variables and quote placeholders
so the invoking shell does not expand them into the saved plan:

```sh
python -m smok.project_setup plan owner/repository ~/Projects/example \
  --check 'python examples/demo.py --api-key ${DEMO_API_KEY}' \
  --env DEMO_API_KEY \
  --output /tmp/example-setup-plan.json
```

Supply `DEMO_API_KEY` in the execution environment using your normal secret
management mechanism. The plan and runbook save its name and placeholder, not its
value. Ambient credentials are not inherited unless their names are explicitly
listed. Setup controls runtime, loader, home, cache, and package-manager settings;
these cannot be overridden through `--env`.

Do not put secrets into literal check arguments or source code embedded in an
argument. Arbitrary application arguments cannot be reliably classified as secrets.
Subprocess output is bounded and is not persisted or included in the runbook;
the saved evidence consists of command names, exit statuses, durations, and timeout
flags. This first slice does not provide automatic diagnosis or repairs from logs.

## Replay at the pinned revision

Create and review a fresh plan from a saved runbook, always using a new destination:

```sh
python -m smok.project_setup replay-plan /path/to/saved-runbook.json \
  ~/Projects/example-replay --output /tmp/example-replay-plan.json
python -m smok.project_setup execute /tmp/example-replay-plan.json \
  --approve APPROVAL_SHA256_FROM_NEW_PLAN
```

Replay pins the original source commit and repeats the functional check. Dependency
reproducibility depends on the project's dependency specifications: npm lockfiles
use `npm ci`; unlocked npm projects use `npm install`; the pip workflow does not
apply uv or Poetry lockfiles. Runtime versions, platform behavior, package indexes,
and external services can still differ. There is no in-place resume after a failed
installation in this prototype; inspect the retained evidence and create a fresh
reviewed plan for a new destination.

## Conservative cleanup

```sh
python -m smok.project_setup cleanup-plan /path/to/saved-runbook.json
python -m smok.project_setup cleanup /path/to/saved-runbook.json \
  --approve APPROVAL_SHA256_FROM_CLEANUP_PLAN
```

Cleanup only offers generated `.venv`, `node_modules`, and `.smok-setup` dependency
or cache directories whose contents still match their recorded fingerprints.
It preflights all resources and refuses changed files, redirected destinations,
and unsupported resource types. The repository, `.git`, generated demonstrations,
and other user files remain. Large or uninspectable resources are excluded from
automatic cleanup; no whole-checkout deletion is performed.

Submodules, Git LFS payloads, Docker services, databases, ports, persistent server
startup, browser-based functional demonstrations, runtime installation, ambiguous
repository discovery, and automatic repairs remain outside this initial slice.
