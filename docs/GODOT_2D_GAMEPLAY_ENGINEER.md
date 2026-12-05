# The Godot 2D Gameplay Engineer

**The job is not valid GDScript. It is a game that plays the way the approved direction says it should.** The Godot
2D Gameplay Engineer is Verdell's second craft specialist: a persistent professional package — role, handbook,
recipes, feel vocabulary, executable checks, instrumentation, reproducible tests, failure library, handoff contract —
that a Collective member works through, whichever model voices them.

The craft canon is the handbook: `src/verdell/crafts/godot_gameplay/handbook.md` (served by the craft's tool). This
document is the design.

## Why it exists

A capable member with Godot access and no gameplay craft can build a room that runs, passes its contract tests and
hands off with "screenshot capture: blocked". Tests like that check that tokens exist in source files
(`"coyote_time"` appears in `player.gd`), not how the game plays. Nobody has measured whether an "uncrossable" gap can
be jumped, how long a fall takes to recover, or what the room looks like while playing.

## Architecture

| Piece | Godot 2D Gameplay Engineer |
|---|---|
| Package | `crafts/godot_gameplay/` |
| Identity + working card + handbook access | `__init__.py` |
| Handbook | `handbook.md` (20 sections) |
| Structured craft data | `library.py` (measures, feel words, mechanics, recipes A–F, failures) |
| Pre-work checks | `project_checks.py` (static), `envelope.py` (what tunables imply) |
| Execution | `playtest.gd` probe + `playtest.py` (run, sequences, analysis, evidence board, video) |
| Judgement record | Playability Contract per run; looking review of the captures; handoff |
| Service + storage | `service.py`, `app_gameplay_work`, `app_gameplay_runs` |
| Tool | `verdell_gameplay` |
| Who gets it | members **backed** by the craft (`coll_member_crafts`) |

What is shared and new:

- `crafts/registry.py` — the specialist registry (id, name, version, role, working card, tool, handbook, how it backs
  members) and `CraftBackings`, the member ← craft assignment store (per project or everywhere).
- `crafts/handbook.py` — handbook section reading, used by every craft.
- `Capability.GAMEPLAY_CRAFT` → `verdell_gameplay`. `effective_policy` adds it only when the member is backed; a stored
  grant cannot carry it.
- `WorkService.craft_block` — the bounded craft context injected into a backed member's prompt: "you are backed by…,
  you stay <name>", plus the working card (< 3.5k chars). The handbook, recipes and checks stay behind the tool.

**Identity stays separate.** A member backed by the craft keeps their own temperament, philosophy and project role.
The craft is what they know how to do well: `Ivo Mercer · 2D platforming director · Godot 2D Gameplay Engineer`.

## The loop, as tools

```
contract   intent → feel words → provisional ranges; only the mechanic's measures; regions that must be visible
inspect    inputs, exported tunables, movement in _process, frame-rate hazards, decorative collision, sprite resources
envelope   jump height, apex time, fall ratio, reach, reach + coyote travel, accel/stop/turn, gap verdict
playtest   real scene, own Godot process, scripted input through the event queue → telemetry every physics frame
           → jumps, latency, run/stop/turn, flicker, falls & recovery, surface safety, state timelines, reset/cancel,
             camera framing vs regions, 30/60/120 Hz drift, gap sweeps → contract evaluation
           render: frames captured on the off-screen studio output → screenshots + evidence board (+ MP4)
compare    two runs: changed tunables, changed metrics, one cause or not
accept     accepted values and why
handoff    evidence first → how to play → contract status → telemetry → accepted values → limits → safe for art →
           implementation last. Refused without rendered running-game evidence (or recorded as blocked, with why).
```

### Executable craft

| Craft rule | Where it is enforced |
|---|---|
| Expected input actions exist and are bound | `project_checks` `input_actions` |
| Movement tunables are exported | `project_checks` `tunables_exposed` |
| Movement in `_physics_process`, velocity changes use delta | `project_checks` `physics_tick`, `frame_rate` |
| Collision is simple, not traced art | `project_checks` `collision_simple`; evidence board overlays collision on a real frame |
| Jump height / apex / reach / reach with coyote | `envelope`; measured by `playtest` (`jumps`) |
| A gated gap cannot be crossed unaided | `gap_sweep` → `gap_crossable_without_route` |
| Destination visible before commitment | `playtest` `regions` → `destination_visible`, `framing` |
| Temporary surfaces never switch on inside / off under the player | probe safety events → `surface_on_inside_player`, `surface_off_under_player` |
| Reset/cancel leave no partial state | `reset_clean`, `cancel_clean` from watched state |
| Frame-rate independence | `fps [30,60,120]` → `framerate_drift` |
| SpriteFrames without blank cells, loops right, pivot applied | `project_checks` `sprite_frame_count`, `sprite_blank_frames`, `sprite_loop`, `sprite_pivot` |
| Running-game screenshots before completion | `handoff` refuses without rendered evidence |

What stays judgement: whether it reads clearly, whether it feels like the intent, whether collision leads the visual
(read from the state timeline against captured frames). Contracts mark these `judge`; handoffs list them under "needs
a human play".

### Tooling added (the smallest Verdell-owned pieces)

- **Playtest probe** (`playtest.gd`): a SceneTree script run as `godot --path <project> --fixed-fps N -s playtest.gd`.
  It changes nothing in the project. Input goes through `Input.parse_input_event` so `is_action_just_pressed` sees a
  press on the tick it lands (`Input.action_press` from a SceneTree script arrives a tick late).
- **Off-screen capture**: the scene renders into a SubViewport at the project's viewport size, in a 320×180 floating
  window on the `VERDELL-STUDIO` headless output, with focus restored. Headless runs record shots as unavailable —
  never faked. (The ravine's own capture script had failed because headless Godot has no viewport texture.)
- **Project path fix**: a project whose workspace contains `project.godot` is that project's Godot project, before the
  shared MCP row (which had `projects: "all"` and pointed every project at Saltmarsh).
- **`hypr.rule_to_workspace(..., floating=True)`** so a playtest window does not re-tile the studio workspace.

The existing Godot MCP bridge (`mcp__godot__*`: scene/node inspection, run, `screenshot_game`, frozen-time stepping,
input, runtime state, exec) remains the way to explore and set up; `playtest` is the way to measure and compare.

## Provenance

`app_gameplay_work`: specialist id and version, backing member, execution, model/provider, Playability Contract,
recipes used, accepted values, status, handoff. `app_gameplay_runs`: label, sequence, config, physics rates, rendered,
the one change tested, tunables at the time, compact metrics, contract evaluation, evidence artifact ids, script
errors. Evidence artifacts carry `extra.craft`, `craft_version` and `evidence` (screenshot, evidence_board, capture,
handoff). Raw telemetry stays on disk under `<data>/gameplay/<work>/<run>/`.

## UI

- Collective: the craft is named under the member's role; "Craft" sits with "Model" on the member card.
- Workshop → **Playable**: per piece of gameplay work, status, the intent, evidence thumbnails first, "N holding · N
  failing · N to judge by playing · N of M test runs captured from the running game", what is not yet holding, and the
  accepted values. No handbook in the UI.
- `PUT /v1/product/members/{member_id}/craft {specialist_id, project_id}`.

## What the craft changes

Given the same task, model and workspace, a member with plain Godot access tends to reason about a room on paper
(arithmetic about jump distances) and hand back a confident review with no running-game evidence. Backed by the craft,
the same member drafts a contract from the intent, sweeps the mechanic in the running game, captures frames, and hands
back evidence a person can look at. The handbook records the failure modes that comparison exposed: sweep timings
rather than one value, measure fall recovery from dropping below the ledge, and keep the painting and the collision in
agreement.

## Closing the visual loop (the second hardening)

Evidence a member captures and nobody judges proves nothing. So looking at the captures is part of the craft, not an
optional courtesy.

`looking` → `visual_verdict` → (`cross_handoff`) → `handoff`:

- **the checklist** adapts to the contract's mechanics (traversal is asked about takeoff, destination, void legibility
  and camera framing; combat about whether the active frames show the attack where its hitbox is; every capture about
  the player reading clearly, the action lane, the surface under the feet, and painted edges against collision);
- **the captures** are the boards and state frames of the rendered runs — a prose description of a scene is not an
  answer, and the tool only accepts artifacts the work actually has;
- **the collision agreement** measures where the picture puts a surface edge against where the collision is (how much
  of each surface top has a visible edge and how far it sits from the line; how much of each void *looks* solid) and
  draws an agreement strip. It is a hint; answering `yes` to `edges_agree` while it disagrees requires saying why;
- **the verdict** records every question as yes/no/uncertain with a reason and the frame it came from, plus `fixed_by`
  for a no. `uncertain` stays uncertain;
- **the gate**: a required no blocks review-readiness. Yours to fix → fix and capture again. Another craft's →
  `cross_handoff` with exact geometry, evidence and owner; the work is handed back as **awaiting craft**, honestly not
  review-ready. A handoff is also refused when the looking review is older than the last capture.
- **stale imports** block the verdict outright: Godot draws imported copies, so art edited on disk is still drawn from
  the old texture. `inspect` reports it, `playtest` reimports before capturing, `visual_verdict` refuses until clean.

## Composable across crafts (the third pass)

Two gaps remained after looking was added; both are closed without widening anything.

**A continuation cannot weaken what the work is checked for.** What a line of work must validate is kept apart from
the contract that last described it (`requirements.py`, `app_gameplay_work.requirements_json`):

```
effective = inherited active + newly introduced - explicitly retired
```

The looking checklist and the measures come from the effective requirements. A continuation that omits a mechanic
changes nothing (the ravine's thin continuation asked 6 of 10 questions; now it asks 10). Ranges an earlier contract
set by hand carry forward too. Retiring is explicit — `retire` + `retire_reason`, recorded with who and from which
contract — and when the work has already been handed back or has accepted values, an autonomy that confirms starts
asks Chris first; until he answers **it stays checked**. Asking for a retired mechanic again brings it back.

**A cross-craft handoff is real work for a real member.** Handoffs target a **stable craft id**, never a person or a
free-text discipline, and Verdell resolves who embodies that craft here:

| | |
|---|---|
| Schema | `source_craft`/`source_craft_version`, `target_craft` (+ name), `issue`, `requested_outcome`, `geometry`, `acceptance`, `evidence`, `blocks_review`, `provenance` (work, member, execution), `signature`, `status`, `piece_id`, `routed_to`, `history`, `resolution`, `final_owner` |
| Lifecycle | `proposed` → `queued` → `active` → `resolved` \| `rejected` \| `misrouted` \| `superseded` |
| Routing | craft id → the project's member backed by it → a Workshop piece they own (title = requested outcome, description = issue + who found it + geometry + evidence, expectation = acceptance criteria) |
| Nobody backed | stays `proposed` with the reason ("nobody in this project is backed by the Environment Gameplay Artist"); routed the moment Chris backs someone, never given to an unrelated member |
| Duplicates | a signature of craft + geometry + the gist of the issue; re-filing returns the open one and makes no second piece |
| Misroutes | `resolve` with `state: misrouted` and a reason, recording the final owner — the routing, the diagnosis and the correction all stay |
| Finishing | the piece completing resolves the handoff |

Crafts Verdell can route to before they are built are **declared** in the registry with stable ids
(`environment_gameplay_artist@0`, `built: false`): a member can be backed by one — it names what they are responsible
for — and it carries no handbook and no tool until the craft exists.

In Workshop the routed handoff is ordinary work: a piece in the Workbench owned by that member, and a line on the
Playable card — *Align the ravine's painted edge with its collision · Environment Gameplay Artist · Mara Quill ·
queued in the Workbench* — with the evidence a click away.

### Does specialisation pay?

Yes, on this task, and not because the model was better — it was the same model. The craft changed what the run *did*:
it ran the game 16 times instead of zero, measured the one thing that decided the answer, and could not finish without
evidence. The generic arm was faster and cheaper and produced a wrong answer with a plausible review attached. The
honest caveat: B also needed roughly three times the wall-clock, left bookkeeping drift the craft had no check for
until this proof, and still left a readability problem for a person to catch.
