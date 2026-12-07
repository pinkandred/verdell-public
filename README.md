# Verdell

Coding agents grade their own work: a run ends with the agent's report that it is done, and that report is usually
all you get. Verdell checks the real deliverables instead (files, test output, captures), and leaves the final call to
a human.

**Status:** Early. Used daily to run a large private creative project.

![Verdell's Workshop: the example job's pieces on the left, four decisions waiting in Needs You on the right](docs/img/workshop-needs-you.png)

*The example project in the Workshop. The job's pieces wait for their START; Canon and the START wait in Needs You.*

![The example project's Collective: Ada Park, Python engineer; Rowan Hale, technical writer; Milo, validator](docs/img/collective-crew.png)

*The example project's Collective: two members do the pieces, and a validator grades them against the Canon.*

![A proposed Canon entry opened in Needs You, stating exactly what a slug is](docs/img/workshop-canon-review.png)

*A proposed Canon entry, opened for review. Nothing becomes Canon until you accept it.*

Verdell is an orchestrator for AI agent work. It plans a job, delegates the pieces to several agents, and sets
acceptance criteria before any work starts. It then reviews the deliverables and evidence, not the agents' own
reports. It grades, sends revisions, and asks you before anything is final.

## How it fits together

- **Verdell** plans. It turns an intent into a job: a set of pieces, each with an owner, dependencies and the criteria
  the result is graded against. It also writes the grade and keeps the project's memory of what worked.
- **Members** do the work. A member is a named agent with an identity, a set of capabilities (read, write, run
  commands, research, and so on) and a route: the program and model it works through. See [Routes](#routes).
- **The validator** is a member with read-only access and one job: open the deliverables and check each criterion,
  answering PASS, FAIL or CANNOT CHECK with evidence. It never grades and never decides.
- **The review loop.** When a piece is delivered, the validator checks it, then Verdell grades the artifacts against
  the criteria, the project's Canon (accepted project rules) and its locked references. A member's summary of its own
  work is treated as a claim. Below the bar, the piece goes back with at most five fixes; after three failed passes it
  stops and asks you.
- **You stay in charge.** Every Canon entry is only proposed until you accept it. Under Guided autonomy no job starts
  without your START. Decisions, approvals and anything that spends money wait in **Needs You**.

Everything runs locally: one Python server (`verdell serve`) with a SQLite store and a browser UI. Verdell uses
[Hermes Agent](https://github.com/NousResearch/hermes-agent), unmodified, as its runtime.

Needle is a private add-on and not included. Verdell installs and runs without it: when Needle is not installed,
Verdell logs one line and ranks project and member context with its own built-in keyword matcher.

## Quick start

Requirements: Linux or macOS, [uv](https://docs.astral.sh/uv/), git, Node.js 18 or later (for the UI), and at least
one route a member can work through (see [Routes](#routes)). uv fetches Python 3.14 if you do not have it.

```bash
git clone https://github.com/pinkandred/verdell-public.git verdell
cd verdell
scripts/install.sh
.venv/bin/verdell serve
```

Open <http://127.0.0.1:17650>.

`scripts/install.sh` clones the pinned Hermes Agent release into `.deps/hermes-agent`, builds the Python environment
in `.venv`, and builds the UI. It is safe to run again: it only does what is missing or out of date, and it stops
with a plain message when something is wrong. Set `VERDELL_HERMES_DIR` to use a Hermes checkout you already have (it
must be at the pinned release), or `VERDELL_SKIP_UI=1` to skip the UI.

Data is kept in `~/.local/share/verdell/app` (set `VERDELL_DATA_DIR` or pass `--data-dir` to change it). Data from
an older build in `~/.local/share/verdell-next` is moved there once, on first start, and a link is left at the old
place.

### Try the example project

`packs/example` is a small job: write a `slugify()` function with unit tests, then a README for it. Two members do
the pieces, a validator checks them, and Verdell grades the result. A third member, on Grok, joins if you are signed
in to Grok.

```bash
mkdir -p ~/verdell-example && git -C ~/verdell-example init
.venv/bin/verdell pack apply packs/example --job packs/example/jobs/slugify.json
```

Then open the UI. The project **Slugify** has three proposed Canon entries and one START waiting in Needs You. Accept
the Canon you agree with, press START, and follow the pieces in the Workshop. Edit `packs/example/members.json` first
if you want different programs or models for the members.

### Manual install

What `scripts/install.sh` does, step by step:

```bash
git clone https://github.com/pinkandred/verdell-public.git verdell
git clone --branch v0.23.5 --depth 1 https://github.com/NousResearch/hermes-agent.git verdell/.deps/hermes-agent
cd verdell

# Python environment. Hermes's lock is applied as overrides, the way its own `uv sync` applies it.
uv venv --python 3.14 .venv
(cd .deps/hermes-agent && uv export --frozen --no-hashes --no-emit-project --format requirements-txt) \
  | grep -vE '^\s*(-e|#|$)' > /tmp/hermes-lock.txt
uv pip install --python .venv/bin/python --overrides /tmp/hermes-lock.txt -e .deps/hermes-agent -e '.[dev]'

# The UI
(cd ui && npm ci && npm run build)

# Run it
.venv/bin/verdell serve
```

### API keys

Members that work through a signed-in command line program, or a Grok sign-in, need no key. For API routes, put
keys in the environment or in `~/.config/verdell/secrets.env` (mode 0600). `.env.example` lists the names Verdell
reads. Verdell never stores a key in its database and never passes one to a command line program.

### Tests

```bash
scripts/run_tests.sh            # architecture, unit, compat, integration, proof, application
(cd ui && npm test)
```

`scripts/run_tests.sh` runs each group in its own memory-capped process with a throwaway home folder, so no real
credentials are visible to the tests. It uses `systemd-run --user`; elsewhere, run
`.venv/bin/python -m pytest tests/<group>` directly.

## Routes

A route is how a member reaches its model. Every route holds the member to its grant (see `capabilities` below).

| Route | In `members.json` | Sign-in | How the grant is held |
|---|---|---|---|
| Claude Code | `{"program": "claude", "model": "claude-sonnet-5-5"}` | `claude` signed in | tool list and a pre-tool hook |
| Codex | `{"program": "codex", "model": "gpt-6.2-sol"}` | `codex` signed in | sandbox mode |
| Antigravity (Gemini) | `{"program": "agy", "model": "<model>"}` | `agy` signed in | tool list and a pre-tool hook |
| Grok | `{"account": "xai-oauth", "model": "grok-4.7"}` | Grok subscription, through Hermes | Hermes is given only the granted tools; a pre-tool hook keeps them in the workspace |
| Any API model | `{"account": "<account>", "model": "<model>"}` | API key (`xai`, `anthropic`, `openrouter`, ...) | as for Grok |

For a command line route, Verdell finds the binary on `PATH` (override with `VERDELL_CLI_CLAUDE`, `VERDELL_CLI_CODEX`,
`VERDELL_CLI_AGY`).

**Grok.** Grok was one of Verdell's earliest crew members and runs through Hermes on a Grok (SuperGrok) sign-in,
with no API key. Sign in once, into Verdell's own Hermes home:

```bash
HERMES_HOME=~/.local/share/verdell/app/hermes .venv/bin/hermes auth add xai-oauth
```

Settings shows the account as **Grok**; once signed in, members can use it and you can ask for it by name in
conversation ("have Grok look at this"). With an xAI API key instead, set `XAI_API_KEY` and use the `xai` account.
In the example pack, the Grok member (Juno Reyes, a test engineer) is optional and the validator stays on Claude.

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

- `route` is one of the forms in [Routes](#routes).
- `capabilities` are what the member may do. The full list is `Capability` in `src/verdell/collective.py`.
- `triggers` and `rubric` decide which work suits the member and what its work is always checked for.
- Set `"validator": true` on exactly one read-only member to make it the project's independent validator.
- Set `"optional": true` for a member that should join only where its route can run (signed in, program installed).
  Applying the pack names any member it left out, with the reason; apply again after signing in to add it.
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
