# Verdell

Verdell is an orchestrator for AI agent work. It plans a job, delegates the pieces to several coding agents, and sets
acceptance criteria before any work starts. It then reviews the real deliverables and evidence (files, test output,
captures), not the agents' own reports. It grades, sends revisions, and leaves the final call to a human.

## How it fits together

- **Verdell** plans. It turns an intent into a job: a set of pieces, each with an owner, dependencies and the criteria
  the result is graded against. It also writes the grade and keeps the project's memory of what worked.
- **Members** do the work. A member is a named agent with an identity, a set of capabilities (read, write, run
  commands, research, and so on) and a route: the program and model it works through. A route can be a command line
  coding agent you are already signed in to (`claude`, `codex`, `agy`) or an API model through
  [Hermes Agent](https://github.com/NousResearch/hermes-agent), which Verdell uses unmodified as its runtime.
- **The validator** is a member with read-only access and one job: open the deliverables and check each criterion,
  answering PASS, FAIL or CANNOT CHECK with evidence. It never grades and never decides.
- **The review loop.** When a piece is delivered, the validator checks it, then Verdell grades the artifacts against
  the criteria, the project's Canon (accepted project rules) and its locked references. A member's summary of its own
  work is treated as a claim. Below the bar, the piece goes back with at most five fixes; after three failed passes it
  stops and asks you.
- **You stay in charge.** Every Canon entry is only proposed until you accept it. Under Guided autonomy no job starts
  without your START. Decisions, approvals and anything that spends money wait in **Needs You**.

Everything runs locally: one Python server (`verdell serve`) with a SQLite store and a browser UI.

Needle is a private add-on and not included. Verdell installs and runs without it: when Needle is not installed,
Verdell logs one line and ranks project and member context with its own built-in keyword matcher.

## Quick start

Requirements: Linux or macOS, Python 3.14, [uv](https://docs.astral.sh/uv/), git, Node.js 18 or later (for the UI),
and at least one coding agent command line program you are signed in to (`claude`, `codex` or `agy`).

```bash
git clone https://github.com/pinkandred/verdell-public.git verdell
git clone --branch v0.23.5 --depth 1 https://github.com/NousResearch/hermes-agent.git
cd verdell

# Python environment. Hermes's lock is applied as overrides, the way its own `uv sync` applies it.
uv venv --python 3.14 .venv
(cd ../hermes-agent && uv export --frozen --no-hashes --no-emit-project --format requirements-txt) \
  | grep -vE '^\s*(-e|#|$)' > /tmp/hermes-lock.txt
uv pip install --python .venv/bin/python --overrides /tmp/hermes-lock.txt -e ../hermes-agent -e '.[dev]'

# The UI
(cd ui && npm ci && npm run build)

# Run it
.venv/bin/verdell serve
```

Open <http://127.0.0.1:17650>. Data is kept in `~/.local/share/verdell-next/app` (set `VERDELL_DATA_DIR` or pass
`--data-dir` to change it).

### Try the example project

`packs/example` is a small job: write a `slugify()` function with unit tests, then a README for it. Two members do
the pieces, a validator checks them, and Verdell grades the result.

```bash
mkdir -p ~/verdell-example && git -C ~/verdell-example init
.venv/bin/verdell pack apply packs/example --job packs/example/jobs/slugify.json
```

Then open the UI. The project **Slugify** has three proposed Canon entries and one START waiting in Needs You. Accept
the Canon you agree with, press START, and follow the pieces in the Workshop. Edit `packs/example/members.json` first
if you want different programs or models for the members.

### API keys

Members that work through a signed-in command line program need no key. For API routes, put keys in the
environment or in `~/.config/verdell/secrets.env` (mode 0600). `.env.example` lists the names Verdell reads. Verdell
never stores a key in its database and never passes one to a command line program.

### Tests

```bash
scripts/run_tests.sh            # architecture, unit, compat, integration, proof, application
(cd ui && npm test)
```

`scripts/run_tests.sh` runs each group in its own memory-capped process with a throwaway home folder, so no real
credentials are visible to the tests. It uses `systemd-run --user`; elsewhere, run
`.venv/bin/python -m pytest tests/<group>` directly.

## Adding an agent member

A member is defined by a few lines of JSON. The quickest way is a pack: add an entry to `members` in a
`members.json` (see `packs/example/members.json`) and apply the pack again. Applying is idempotent: it creates
new members, rewrites changed ones, and leaves everything else alone.

```json
{
  "name": "Sam Ortiz",
  "role": "frontend engineer",
  "route": {"program": "claude", "model": "claude-sonnet-5-5"},
  "capabilities": ["workspace.read", "workspace.write", "commands", "artifact.read", "artifact.submit", "canon.read"],
  "validator": false,
  "triggers": ["ui", "css"],
  "rubric": ["Every change is shown in a screenshot of the running page"],
  "identity": {
    "philosophy": "What the user sees is the only thing that counts.",
    "directives": "Run the page and capture it before you hand over.",
    "aesthetic": "Quiet layouts, clear type.",
    "temperament": "Careful.",
    "voice": "Short and concrete."
  }
}
```

- `route.program` is `claude`, `codex` or `agy` for a signed-in command line program. Verdell finds the binary on
  `PATH` (override with `VERDELL_CLI_CLAUDE`, `VERDELL_CLI_CODEX`, `VERDELL_CLI_AGY`).
- `capabilities` are what the member may do. The full list is `Capability` in `src/verdell/collective.py`. A grant
  is enforced per program: tool lists and a pre-tool hook for `claude` and `agy`, the sandbox mode for `codex`.
- `triggers` and `rubric` decide which work suits the member and what its work is always checked for.
- Set `"validator": true` on exactly one read-only member to make it the project's independent validator.
- Optionally, `craft` backs the member with a specialist handbook and checks (`src/verdell/crafts/`).

To add a new command line program as a route, add its adapter in `src/verdell/runtime/cli_adapters.py` and its
provider name in `PROVIDERS` in `src/verdell/runtime/cli_backend.py`. `docs/RUNNER.md` explains how each program is
held to its grant.

## Further reading

- `docs/VERDELL_ON_HERMES.md`: how the product works, layer by layer.
- `docs/RUNNER.md`: how the command line programs run and are held to their grants.
- `docs/LAB.md`, `docs/HOME.md`, `docs/UNATTENDED.md`, `docs/PRACTICE_MEMORY.md`: individual parts of the product.
- `docs/HERMES_COMPATIBILITY.md`: the pinned Hermes release and the compatibility suite that gates updates.

## Licence

Verdell is free software: you can redistribute it and modify it under the terms of the GNU Affero General Public
License, version 3 or (at your option) any later version. If you run a modified version as a network service, you
must offer its users the corresponding source. See [LICENSE](LICENSE).

Copyright (C) 2026 the Verdell contributors.
