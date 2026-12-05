# Verdell on Hermes — how the product works

**Verdell decides what the work means. Hermes does the work.**
Hermes 0.23.5 (`a428f53`), unmodified. Verdell imports Hermes in exactly one module
(`src/verdell/runtime/hermes_backend.py`; enforced by `tests/architecture`).

## Layers

```
UI (ui/, Verdell Light)            VERDELL | COLLECTIVE | WORKSHOP | COUNCIL · Projects · ACTIVE / NEEDS YOU / RECENT · Settings
  │ HTTP (application/http.py)
Product service (application/)    conversations, proposals → projects, snapshots, uploads, references, Council
  │
Work service (work.py)             who works · on which route · with what context · which grants · where · autonomy ladder
  │  schedules.py  attention.py  canon.py  access.py  autonomy.py  studio_tools.py
Runner (orchestration.py)          one LaunchPlan → one Hermes execution; live registry; directions inbox; finish listeners
  │
Adapter (runtime/hermes_backend.py) + plugin (runtime/hermes_plugin.py) + bridge (runtime/bridge.py)
  │
Hermes                             AIAgent loop, providers, tools, terminal, files, web, browser, MCP, delegation,
                                   skills, memory, sessions, steer/interrupt, cron scheduler, completion queue
```

Storage: Verdell meaning in `<data>/verdell.db` (+ content store); Hermes runtime state in `<data>/hermes`
(its own `HERMES_HOME`: `state.db`, `cron/`, `skills/`, `memories/`, managed `config.yaml`). One Hermes home per
Verdell instance, never `~/.hermes`, never per member.

## Two working systems

COLLECTIVE (creative orchestration: everything below about crystallization, the Collective and Godot)
and LAB (software and systems work on a folder Chris already works in). LAB turns are ordinary Verdell
`conversation` executions on a LAB project whose workspace is the repository; `WorkService.plan_for` hands them to
`LabService.shape_launch` for the LAB prompt and the turn's grant. Checkpoints, isolated copies (Try It), proof and Show Me are in
`src/verdell/lab/`. What any project knows (the Project Brain: memory, sessions, archive, Remember) is a project
capability in `src/verdell/brain/`, and who does the work (automatic routing, choice in words) is in
`src/verdell/model_choice.py`; neither is LAB-specific. See `docs/LAB.md`.

## Every kind of work is a Hermes execution

| Verdell work | Kind | Identity | Route role | Grants | Workspace |
|---|---|---|---|---|---|
| Front-door turn (with/without project) | `conversation` | Verdell | conversation | Verdell default (incl. schedule, work direction, Canon record) | project workspace, else `<data>/conversations/<session>` |
| Chat with a member | `member_chat` | member | member → project → worker | member grant or Collective default | project workspace |
| Workshop work piece | `piece` | piece owner | member → project → worker | Collective default, background | project workspace |
| Background work | `task` | Verdell or member | as above | background (no scheduling/directing) | project, else `<data>/workspaces/_studio/<slug>` |
| Scheduled run | `scheduled` | Verdell or member | as above | background | as above |
| Council voice | `council` | member | reviewer | read Canon / project work only | project workspace |
| Proposal / planning | `structured` | Verdell | planning if configured, else conversation | none | scratch |

A launch resolves: route (no fallback; refusal by name) → prompt (identity, project, Canon, Prime/references,
objective and workbench, approved folders, working agreement, autonomy) → grant (capabilities → one Hermes custom
toolset + MCP server tools) → workspace + approved roots → autonomy switches → `AIAgent` via `HermesRun`.
Conversations resume their own Hermes session every turn. A member conversation only ever resumes conversational
executions.

## Capability → Hermes

| Verdell capability | Hermes tools |
|---|---|
| `workspace.read` / `workspace.write` | `read_file`, `search_files` / `write_file`, `patch` |
| `commands` | `terminal`, `process_manage` (incl. background processes) |
| `web.research` | `web_search`, `web_extract` (keyless Keenable by default; Tavily/Exa/Firecrawl keys in Settings) |
| `browser` | `browser_*` (agent-browser + local Chromium; `browser.backend: off`) |
| `vision` | `verdell_look` (native images when the member's model takes them; else the explicit vision route; else "you cannot see") |
| `image.generate` | `image_generate` (needs FAL; shown unavailable otherwise) |
| `code.execute` | `execute_code` |
| `delegate` | `delegate_task` (temporary helpers; never Collective members) |
| `skills`, `memory`, `planning`, `session.recall` | `skills_list`/`skill_view`, `memory`, `todo_list`, `session_search` |
| MCP servers (Settings → Connections) | `mcp-<server>` toolset (e.g. Godot's 21 tools) |
| `artifact.*` (incl. `verdell_artifact_versions`), `schedule`, `work.direct`, `canon.*`, `reference.add` | Verdell plugin tools |
| `godot` | `verdell_godot` |

Availability comes from Hermes's registry (`check_fn`) and is shown in Settings → "What Verdell can do".

## The gate (runtime bridge, inline `pre_tool_call`)

- File tools: path must be in the workspace or an approved folder; reads outside are allowed under Balanced/High;
  writes outside ask (NEEDS YOU → approving adds the folder); credentials and Verdell runtime secrets are refused.
- Terminal: Hermes's `detect_dangerous_command`. Flagged → NEEDS YOU approval (exact command), except inline scripts
  (uninspectable, not destructive) under Balanced/High. Hermes hardline blocks remain.
- Helpers spawned by `delegate_task` are aliased (via `subagent_start`) to the parent execution and gated the same.
- Not a sandbox: shell commands and `execute_code` bodies are not path-confined. For a hard boundary choose the
  container execution environment in Settings (Hermes docker backend via per-task overrides).

## A workbench piece (work service)

One primitive, `WorkService.run_piece` (Workshop "Start with …" / "Try again", `POST …/pieces/<id>/run`, Verdell's
`verdell_work`, the handed-over dispatch). It starts that piece only, as its owner:

- Eligible: `queued`, `blocked` or `needs_user`, and every dependency `complete`. Otherwise refused with a reason
  (409): waiting dependencies by name, "already finished" (ask for a revision instead), "already being retried"
  (a ladder retry is due within 90 s). A running piece returns its execution; concurrent starts start it once.
- `queued → active → complete`. Stopped work (`blocked`/`needs_user`) resumes its own Hermes session when it has one.
- Context: member identity, project block (brief, Chris's words, proposition, aesthetic, palette, Prime Artifacts with
  why, references, Canon, objective and workbench), and the task (piece, expectation, objective, and each finished
  dependency's report plus its standing outputs: text inline up to 4 000 chars each / 12 000 total, images by id to
  look at).
- Provenance of every output: `extra.piece_id`, `extra.objective_id`; `reference_artifact_ids` = the project's Prime
  Artifacts + the dependency outputs it worked from.
- Complete means a persisted result. A run that ends cleanly but files nothing (no registered artifact, no written
  file, no substantial report) is nudged within the retry budget, then shown STOPPED; nothing downstream starts.

## After work finishes (work service)

- Completed: result on the piece, meaningful outputs captured (registered artifacts; else written files; else the
  report when substantial), RECENT outcome, report into the originating conversation, objective completion check
  (NEEDS YOU "confirm"), next ready pieces started if the objective was handed over.
- HANDOFF only goes to a member who has not tried that piece, so a route that fails for everyone ends in STOPPED.
- Failed: `classify_failure` → ladder `RETRY → VARY → HANDOFF → STOPPED` per autonomy. Credentials and broken model
  settings are the only failures that ask Chris; everything else stays internal or appears under STOPPED.
- Interrupted by Chris: piece back to queued, RECENT "Stopped". Guide on stopped work resumes the same session.
- Restart: executions a dead process owned are closed and background work resumes (Balanced/High) or shows STOPPED.
- Helper results and background-process exits arrive on Hermes's completion queue; they steer running work or resume
  finished work (bounded to 3 wakes).

## Schedules

Hermes cron is the scheduler (parse, store, due, run history, catch-up, pause/resume). Verdell stores the meaning
(title, Chris's words, instructions, who, project, conversation) and a Verdell-managed script
(`<hermes>/scripts/verdell_schedule_<id>.py`) as a `no_agent` job. When Hermes fires it, the script calls
`POST /v1/schedules/<id>/fire` (token in `<hermes>/verdell/endpoint.json`, 0600) and Verdell runs the work as a normal
execution. The served app runs Hermes's in-process ticker (30 s). Created and changed in conversation through
`verdell_schedule`; listed with pause/resume/run now/delete in Workshop and Settings.

## Autonomy

Global profile → project override → work override. Guided / Balanced / High / Custom (UI switches map to
`vary_approach`, `handoff`, `confirm_starts`, …; the daily spend cap is enforced against known-priced usage).

## Canon, Prime Artifacts, references

Canon (`proj_canon`): accepted project truth in every member prompt; members propose (NEEDS YOU), Verdell records only
on Chris's instruction. Prime/reference/deliverable are artifact marks; references carry source URL/creator/licence in
provenance. Hermes memory is runtime notes, never Canon.

## New projects: crystallization

A coherent creative seed gets Verdell's read at once and an informed proposal after research — never an interview.
Seed reading runs before the chat turn; a background crystallization run reads constraints, researches the web (Hermes
web tools), searches Google Images in an isolated headless Firefox, looks at the grids with a model that can see,
keeps references with provenance, synthesizes the direction, palette and Prime Artifacts, and proposes a Collective and
first objective. Reroll, reroll with direction and Keep Talking work on it; approval stores all of it in
`proj_creative` and every project prompt carries it. See `docs/CREATIVE_CRYSTALLIZATION.md`.

## Creative production: Godot

**Godot provides game/world implementation.** Verdell adds meaning, not a second job system (`vision.py`,
`godot.py`).

- **Gameplay** is made by a member backed by the **Godot 2D Gameplay Engineer** (`crafts/godot_gameplay/`,
  `verdell_gameplay`, granted only through `coll_member_crafts`): Playability Contract, static project checks, the
  movement envelope, reproducible playtests with telemetry and running-game frames, one-cause tuning, accepted values,
  and a handoff that leads with evidence. See `docs/GODOT_2D_GAMEPLAY_ENGINEER.md`.
- **Versions**: variants and same-kind revisions (edits, resubmissions) of one piece form a family; agents resolve
  "version two" with `verdell_artifact_versions`; file cards and the preview show versions and side-by-side compare;
  Deliverables show the latest take.
- **Seeing** (`verdell_look`): artifacts, workspace files and tool screenshots (`MEDIA:` paths in the Hermes media
  cache). Natively when the member's model takes images (Hermes catalog, or a model Chris declared in
  `PUT /v1/settings/seeing/models`); otherwise through the `vision` route, which never borrows a default and whose
  model is declared vision-capable so it receives the images itself; otherwise the member is told it cannot see.
  Videos are shown as six frames across the clip.
- **Godot**: a Godot project per Verdell project (Workshop → Production, an approved folder). `verdell_godot open`
  starts the editor as the `verdell-godot` user unit; on Hyprland it goes to a headless `VERDELL-STUDIO` output
  (so scenes render and screenshots are real) and focus returns to Chris. The Godot MCP addon is added to a project
  that lacks it. `verdell_godot import` copies an artifact in (never over files Verdell did not place), with the
  frame layout of a packed sheet when it has one. Members build with file tools and the 21 Godot MCP tools, run, screenshot, look, and revise.
- **Reporting**: work Verdell started from a conversation wakes Verdell when it finishes, so it can take the next step
  it promised (bounded per message from Chris); news a run received as it ended is redelivered by resuming it.
## Jev: frequent, bounded semantic judgments

```
CODE                 authority, permissions, irreversible actions, hard gates
HERMES               agent runtime, providers and models, tools, configured routes
VERDELL              projects, Collective, Council, artifacts, review, human attention
JEV                  many cheap, bounded yes/no judgments about meaning        (src/verdell/jev/)
GENERATIVE MODELS    deep reasoning, synthesis, multimodal interpretation, creation
```

**Why it exists.** Verdell used to spend a full Hermes execution, a model boot and a conversation-route call, to decide
whether "keep the machine, change the palette" was an approval, and brittle regexes to decide what a prompt described. Jev answers a *named yes/no question about a state* with a probability, in a fraction of a second for a
fraction of a cent. Code decides what the probability means and what to do.

**How.** `JevService.ask(decision, state, ...)` is the only door. A `Decision` (`jev/decisions.py`) has a stable name and
version, a state renderer and named `noul` questions (the one question type verified against the live endpoint). Call sites
read `result.band(key)`: `yes` (p >= hi), `no` (p <= lo) or `defer`; thresholds are the caller's, overridable in Settings.
`jev/client.py` is the only file that speaks the wire protocol (OpenRouter `POST /api/v1/systemone`), one request, no retry,
no fallback; nothing goes through Hermes. Everything Jev asks and answers is written to the ledger (`jev_*` tables). The
credential is Verdell's own OpenRouter account credential, read from the process environment where `SecretStore` puts it;
Jev has no key store and never opens the secrets file.

**Latency and locks.** A question a caller waits on (`live`, and `advisory` in the foreground) gets `LIVE_TIMEOUT` = 5 s, then
fails to `defer` and the caller's own rule answers. A cold first call was measured above 20 s and warm ones near 0.3 s, so a
cold endpoint costs at most one deferred decision, never a stalled Verdell. A `shadow` question is asked in a small thread
pool off the hot path and may take `BACKGROUND_TIMEOUT` = 30 s; at most 64 are queued, and further ones are declined. Nothing
retries. `WorkService` never holds its lock across a Jev call: the "start this piece?" assessment is made before the lock is
taken, and the launch (which builds the prompt, and may ask Jev to curate it) is made after it is released.

**What it may decide** (each with the deterministic rule or the generative model still behind it):

| Where | Judgment | Default |
|---|---|---|
| Proposal and Concept messages, seed gate | approve / reroll / direction / edit / chat, "is this a project idea" | shadow |
| Worker prompt (`WorkService._project_block`, `_piece_message`) | which non-Canon references, recent work and dependency text a task needs | shadow |
| Crystallization research | would references help; is a grid worth a vision call; which picks are relevant and not duplicates | shadow |
| Running work (`RunWatcher`) | progress, repeating, blocked, needs research, satisfied, escalation | shadow, capped |
| Attention (`AttentionStore.raise_item`) | soft items only (start, Canon proposal, decision): routine or Chris's to answer. Only a Canon proposal can be quieted; a start (raised only when the project's autonomy says to ask first) is assessed and logged, never quieted | shadow |
| Task advice (`advice.advise`, from `WorkService.plan_for`) | task features (vision, long context, reasoning, mechanical, code, web, browser, image, terminal). An operator table maps them to an approved route: a recommendation beside the route that ran. A capability the task needs but the member was not granted is recorded as a gap, never filled | shadow, capped |
| Skills (`advice.shortlist_skills`) | which groups of Hermes skills look relevant to the task; labelled by which the run opened | shadow, capped |
| Collective (`advice.shortlist_members`, the failure ladder's hand-off) | which candidate member suits a failed piece, filed beside who the ladder chose; labelled by how the handed-over run ended | shadow, capped |
| Memory (`memory.review_run`, run end) | for each note a run wrote to the runtime's notes: durable, duplicates, contradicts, supersedes, relevant to the project. Annotation only | shadow, capped |
| Looking (`observation`) | does the recorded reason support each `yes` in a gameplay looking review or sprite frame-0 reading | shadow |
| Rules that miss paraphrase | unfamiliar failure text, hollow reports, sprite-prompt wording, playable-concept need | shadow |
| LAB turn plan (`steering/plan.py`) | `task_tier`: trivial / needs deep reasoning / high risk, only for turns the explicit rules leave open (shadow: it picks which configured route runs). `response_shape` for open questions: short, explain, explore, one step, full report; the model still writes the reply | `task_tier` shadow; `response_shape` **live** |
| Focus (`steering/focus.py`) | `next_action`: which of several tied threads blocks the objective; deterministic priorities are never asked | **live** (tie-break only) |
| Practice Memory gate (`brain/practice.py`) | `practice_worth`: asked only in the rule's borderline band; clear cases and Chris's own words are never asked; never writes a practice | **live** (borderline only) |

**What it may never decide.** Approve producer work or a review (it can only make a `yes` less certain, never a `no` into a
`yes`). Change a route: `RouteResolver` knows nothing of Jev and route recommendation and the run watcher are capped at
`shadow`. Assign work, grant a capability, or choose a skill: task, member and skill advice are capped at `shadow`.
Delete, edit or move a note: `jev/memory.py` is read-only (an architecture test enforces it), compares a note only with
notes the *same member wrote in the same project* that are still in the store (the runtime's store has no per-note
provenance, so nothing else is ever read into a state), never sends the user-profile store, and leaves Canon entirely to its
own rules. Suppress APPROVAL, ACCESS, CREDENTIAL, BUDGET or COMPLETION: those kinds are never sent to Jev at all. Prune Canon
(it may only order it, live). Grant access, record Canon, retry, interrupt, steer or complete a run. Retrieve or widen what a
member may see: it is only offered what the prompt would already hold. Fabricate research: it can only decline to spend
more on a candidate. Any failure, timeout, unreadable answer or opted-out project is `defer`, and the caller's own rule
answers; a failure is never a pass.

**Steering (Slice 10).** Product code asks the fast decision layer through `steering.engine.FastDecisionEngine`; Jev is
one adapter (`steering/jev_provider.py`) and nothing else in `steering/` imports Jev (an architecture test enforces it).
Order for every steering decision: Chris's explicit choice, then explicit rules, then the fast layer (acted on only when
live and not `defer`), then the old default. A LAB turn's plan picks a *configured role route*: `light` → `worker`,
`standard` → `conversation`, `deep` → the optional explicit `reasoning` role. Routes stay configuration (I3); nothing in
`steering/` touches the resolver or route store. A light turn whose proof fails is repaired on the standard route. Each
planned turn writes a `route_outcomes` row (tier, who decided, override, escalation, repairs, proof, kept/undone, tokens,
cost, time), read back only for the same project.

**Modes.** `off` (nothing asked, nothing sent; the default until enabled and a credential exists), `shadow` (asked in the
background and logged beside what the authority did; the answer is not returned), `advisory` (returned, not acted on),
`live` (the caller may act on the band, with its own fallback). A decision that can change execution starts in `shadow`; a
live decision also re-asks its authority on a small `audit_rate` sample so calibration never loses its independent answer.

**Privacy.** Jev is off until an operator enables it and names an OpenRouter account with a credential (`PUT
/v1/settings/jev`; Settings key `jev`). State is redacted (credential shapes and every secret value on the machine) before it
leaves, only for projects that have not opted out (`PUT /v1/projects/{id}/jev`), and images are never sent: Jev reads text a
vision model already wrote. The ledger keeps a hash, a size and a short redacted preview, never the full state.

**Calibration targets.** Strong labels (a person, or a later event): intents (buttons, reversals, audit samples), the seed
gate (reversal), attention (how Chris answered), the run watcher (what the run did next), capabilities (did the run use the
tools), skills (did it open one in the group), members (how the handed-over run ended), memory (a later run removed or
replaced the note), grid inspection (did it keep anything), context curation (did the run fetch what was taken out).
Decisions with only the weak label of agreeing with their authority: pick triage, reading consistency, work report, sprite
prompt, playable-concept need, and the route features other than capabilities. Their reports say so; none should be
promoted from `shadow` on that evidence alone.

**Calibration.** `GET /v1/settings/jev/calibration` reads the ledger: samples per decision, version and *resolved model
snapshot*; agreement with the authority; Brier score; precision and recall at the thresholds in force; false positives and
negatives; cost and latency (provider-reported, counted against the daily spend cap); estimated savings (always labelled
estimates, measured against recorded structured calls); and labels from human actions, review verdicts, reversals,
downstream checks and audit samples. Thresholds never move by themselves: the report says whether they should, and the
operator moves them.

## Running and testing

`scripts/verdell-next` (launcher) or `python -m verdell.cli serve --data-dir … --bind …`.
Tests: `scripts/run_tests.sh architecture unit compat integration application proof`; UI: `cd ui && npx vitest run`.
Never run Hermes's own suite unconstrained (see `docs/HERMES_COMPATIBILITY.md`).
