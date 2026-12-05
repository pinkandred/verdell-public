# LAB — software and systems work on a persistent project

**The project is the intelligence; agents are workers.** LAB is Verdell's second working system beside COLLECTIVE. It
shares the daemon, Hermes, routes, the gate, NEEDS YOU and Jev; it has its own surface, and its own records
(`src/verdell/lab/`, `proj_lab*` tables).

## Universal project substrate, specialised working systems

Verdell is meant to become the place for all of Chris's project work. So the parts of LAB that any kind of project needs
are project capabilities, not LAB code:

| Capability | Where | Used by |
|---|---|---|
| Project Brain: memory, sessions, archive, consolidation, Remember | `src/verdell/brain/` (`proj_brain_memory`, `proj_sessions`, `proj_session_archive`) | LAB today; any system can call `ProjectBrain.end_session` and read `prompt_block` |
| Who does the work: automatic routing, choice in words, standing choice | `src/verdell/model_choice.py` | LAB today; anything that launches work |
| Needs You (approvals, access) | `attention.py` (unchanged) | everything |
| Projects, conversations, executions, the gate | unchanged core | everything |

LAB keeps only what is truly technical: git checkpoints, isolated copies, proof commands, folder detection and turn
shaping (`src/verdell/lab/`). A LAB project is an ordinary project with a folder attached (`proj_lab`). Proposals and
evidence use shapes that are not software-specific (title, what will be true, steps, what changes, what is left alone,
proof, risks; verdict plus captures), so COLLECTIVE can adopt them without translation.

## One project, two systems

A project is the durable centre; COLLECTIVE and LAB are ways of working on it (`proj_systems`). A Collective project
opens in LAB by giving it a folder ("Open in LAB": its Godot project or workspace is suggested); a LAB project joins the
Collective with "Open in Collective". Either way it stays one project:

- **One conversation.** Both systems use the project's Verdell conversation, so there is one history. Each system runs
  its own executions (LAB's are marked `lab:exec:<id>`; the Collective never resumes them), so each keeps its own
  prompt, grant and runtime session — its working character — and each hears the other through the shared
  "this session so far" block.
- **One Brain.** Canon (kept in the Collective's Canon, shown everywhere as accepted truth), memory, evidence
  (`proj_evidence`: LAB proof and Show Me, Collective reviews) and Chris's answers to Needs You are in every prompt of
  both systems and in both UIs (LAB's Brain drawer, the Collective's *Project memory*). LAB also carries the approved
  creative direction.
- **One session.** Ending it (Fresh start in either system, or 8 idle hours noticed by either) archives the shared conversation;
  consolidation hears from every system the project is worked in (`ProjectBrain.contribute`).
- **One Needs You.** Answer an item in either system and it is answered in both, and remembered.
- **Model choice in words** works in the Collective too (`WorkService._chosen_route`): "use DeepSeek" for one turn,
  a standing project choice for Verdell (Collective members keep the voices they were cast with).

## What the person sees

- **COLLECTIVE | LAB** switch in the header (`ui/src/components/product/VerdellShell.tsx`). The choice is remembered.
- **Projects** are folders Chris already works in ("Open a project" lists git repositories under `~/Projects`,
  `~/Work`, …). Nothing is copied or moved. No list of old chats.
- **Project Pulse** (no model call, so it is instant): branch and uncommitted files, whether the last change was
  proven, the last session and its summary, what is settled here (decisions, constraints), open threads, NEEDS YOU
  items, and 1–4 suggestions. Once a session starts it shrinks to one sticky line.
- **One composer.** As Chris types, a hint says what sending will do — *Think* (answer, nothing changes), *Do it*
  (checkpoint, change, prove), *Try it* (in an isolated copy) or *Plan first* (a proposal) — with a quiet toggle to choose otherwise.
  Sending while work runs steers it (Hermes steer). While a proposal waits, what he types adjusts it.
- **Proposal card**: title, what will be true, steps, what changes, what is left alone, proof, risks. *Go ahead* /
  *Set aside*, or plain words ("keep parse_line compatible, no new dependencies") which re-plan it.
- **Result card**: files and line counts, each proof command with pass/fail and time, *Put it back* / *Bring it back*,
  *Prove again*, and **How this was done** (model, tools used, the grant, memory used, checkpoint, proof output, the
  diff).
- **Try it** (said in words — "try making the header sticky", "what if we cached this" — the fourth word on the
  toggle, or *Try it first* on a proposal): the work runs in an isolated copy of the folder exactly as it is now,
  uncommitted work included, and is proven there. An experiment bar offers **Keep it · Show me · Set aside**; anything
  else Chris says goes on in the experiment, in the same runtime session. Keep brings the change into the real folder
  (checkpointed first, so it can be put back) and proves it again there. If the real folder changed in the same places
  meanwhile nothing is forced in: the clash is named and "do it here" redoes the work on the real folder. No branches,
  worktrees or merges are ever shown.
- **Show me** ("show me it working", "prove it", or the button on any result): Verdell runs the real thing — serves
  the app and uses it in a browser, calls the API, reproduces the bug — and brings back a verdict line ("Shown: …" /
  "Not shown: …") with the screenshots and captures it filed. It never changes the project's files (checked by the
  checkpoint), must say when it staged anything in the browser, and stops what it started.
- **Who does the work**: automatic by default. "Use Claude for this", "have Grok look", "run it on gpt-5.6-sol" change
  one turn; "from now on use DeepSeek" changes the project until "back to automatic". Words that name a thing to build
  with ("the Gemini API", "the Claude SDK") are not choices. A choice that cannot be honoured says why on the turn and
  automatic routing answers. The Brain drawer's *Who does the work* is the same setting as a picker; *How this was
  done* shows the model and whether Chris chose it.
- **Brain** drawer: what the project knows, by kind; Pin / Correct / Set aside; add a fact; edit proof commands;
  sessions with what each one changed in memory, and *Read this session again*.
- **Remember…**: searches archived sessions with what the conversation is about now; *Use now* brings a passage into
  this session, *Keep in Brain* promotes it with provenance.
- **Fresh start** archives the session (idle sessions are archived automatically after 8 hours).
- **History** (in the Brain; [TIME_MACHINE.md](TIME_MACHINE.md)): "what changed with the jump yesterday?", "why did
  we change the landing?", "what did we try before this?", "what was true last Tuesday?". Answered from the project's
  records, with "How do you know?". "Put the code back to before the landing change" shows exactly what would change,
  and only happens when confirmed; Brain, Canon and practices are never rewound.

## How a turn runs

```
Chris types ──► shape (lab/shaping.py, deterministic; Jev asked in shadow: LAB_TURN_SHAPE)
   think ──► checkpoint ─► Verdell conversation execution, grant without write/code/delegate ─► "answered"
                                                           (files changed anyway ─► "changed_while_thinking")
   act   ──► checkpoint ─► Verdell conversation execution, LAB grant ─► changes_since(checkpoint)
                ─► proof commands run by code ─► pass: "proven"
                                               ─► fail: one repair run with the failing output ─► proven / "unproven"
   try   ──► checkpoint ─► isolated copy (git worktree) ─► execution whose workspace is the copy ─► proof in the copy
                ─► keep: apply to the real folder (checkpointed) ─► proof there ·· set aside: remove the copy
   show  ──► evidence folder granted ─► run the real thing, file captures ─► verdict + captures (checkpoint diff: no edits)
   propose ──► one structured call (facts, file list, Brain, recalled) ─► proposal card
                ─► adjust in words ─► re-plan ·· approve ─► act with the plan as instructions
                ─► planner says trivial ─► act straight away
```

- The execution is an ordinary `conversation` execution of Verdell on the LAB project, so conversation persistence,
  Hermes session resume, steering, the gate, approvals (NEEDS YOU), restart recovery and cost tracking are unchanged.
  `WorkService.plan_for` hands LAB projects to `LabService.shape_launch`, which supplies the LAB prompt and the grant
  for the turn's mode. The project's workspace *is* the repository.
- **Checkpoints** (`lab/repo.py`): a commit of the working tree (tracked and new files, ignored files and caches
  excluded) built through a private `GIT_INDEX_FILE`, kept under `refs/verdell/checkpoints/`. Chris's index, HEAD,
  branch and stash are never touched. *Put it back* first checkpoints the current state, so it is reversible.
- **Proof** is the project's own commands (detected from the folder: `scripts/run_tests.sh`, package scripts, pytest,
  cargo, go, make; editable in the Brain), run by code in their own process group with a time limit. The agent is
  told to verify too, but LAB never takes its word for it.

## Project Brain and memory

- `proj_brain_memory` (universal, `src/verdell/brain/`): kinds `decision, convention, state, thread, constraint, discovery, proof`; status `active`,
  `demoted`, `superseded`; `pinned`; `source` (session, message, or Chris); `replaces`. Nothing is deleted.
- **End of session**: the conversation is re-keyed to `lab-archive:<session>` (so the next message opens a new
  conversation and a new Hermes session), every message is indexed in `proj_session_archive` (SQLite FTS5), and one
  structured call proposes up to 8 operations (add / update / supersede / demote). Code applies them: unknown ids,
  unknown kinds, empty text, duplicates and **pinned** entries are refused. The model is told the final outcome of
  each change (kept / put back), which wins over what the transcript sounds like. Chris's acceptances of work are
  evidence; one becomes a decision only when it settles a lasting direction or constraint (choosing one of two
  approaches does).
- Every LAB prompt carries the active Brain and anything recalled this session; the proposal planner does too.

## Deliberately different from the brief

- **The shaping decision is a rule, not Jev.** A typed message needs an answer in milliseconds and a mistake is cheap
  (Chris can flip it before sending, and a proposal the planner finds trivial runs at once). Jev is asked the same
  question in shadow and every time Chris overrides the rule his choice labels Jev's answer: that is the calibration
  set that will say when Jev should take over.
- **Consolidation is one structured call, validated by code**, not Jev scoring. Jev answers yes/no questions; what
  to remember is generative. Jev's existing `MEMORY_JUDGMENT` pattern could later review each operation in shadow.
- **Think is enforced twice**: no write, code-execution or delegation tools, *and* a checkpoint diff after the run.
  Terminal commands stay available for investigation (tests, grep, git log), so the diff is what makes it honest.
- **No per-project model picker in LAB.** The route is Verdell's conversation route (Settings), shown in *How this
  was done*.

## Agent Room

One agent is the default and stays the default. A team forms only when Chris asks in words, or when a plan he approves
recommends a review (shown on the proposal; "skip the review" drops it):

| Chris says | Team | What happens |
|---|---|---|
| "fix X and have Claude review it", "get it reviewed" | review | The builder works as usual; after its proof a second agent (a different model; the one Chris named if he named one) reviews the diff read-only. Its verdict line is looked for anywhere in its answer; with "Changes needed" the findings go back to the builder once, and the card says whether the builder changed something or judged no change was needed. With no clear verdict nothing is sent back. |
| "get a second opinion on …", "have Claude and Codex both look" | compare | Two investigators on different models answer independently (read-only); Verdell writes one answer: where they agree, where they differ, which reading the evidence supports. |
| "try two approaches to …", "have Claude and DeepSeek each try" | contest | Each agent works in its own isolated copy and is proven there; Chris keeps one ("keep opus's", or *Keep this one*), the other is set aside. More words while both are open go to both. The choice becomes a decision in the Brain. |

- Agents run as their own LAB executions **without a conversation**, so their words stay in the room and the thread
  keeps one voice. Every agent exists before any starts, so none can finish "alone".
- Names that pick the team are not a choice of who builds ("fix it and have Codex review it" builds on the automatic
  route). A builder under review is told a reviewer follows and never to claim one happened.
- **Agent Room** (a quiet link on the turn) shows who took part, on which model, what each reported and changed, and
  lets Chris say something to one agent (it hears it now if working, or picks its work up again).
- Store: `proj_lab_agents`. Code: `src/verdell/lab/team.py` (reading a team from words, choosing distinct models, role
  prompts) and the Agent Room section of `LabService`.

## Collective members in LAB teams

A member joins a room as themselves, not as a model alias: their identity, craft and the project as the Collective
knows it (`WorkService.member_prompt`: Canon, creative direction, Brain), voiced by their own route, plus a short brief
on their part in LAB. The record's `member_id` is the member. **Creative members are read-only in LAB**: they get
only `workspace.read`, `artifact.read/inspect`, `vision`, `canon.read/propose`, `web.research`, `skills` (intersected
with their own grant) — never file writes, terminal, code execution, delegation or production tools, whatever they have
in the Collective. A member's name is matched before any model name.

| Chris says | What happens |
|---|---|
| "Have Iris and Claude work out the redesign together", "Ask Iris to review the direction before Claude implements it" | together: each member reads it → the coding agent answers with technical findings (read-only) → the lead member settles a direction ("Settled direction:" + "Done looks like:") → a proposal marked *settled by … with …*. Approving it records a **decision** (why: "Settled by … with …; approved by Chris"), the coding agent builds, proof runs, **Show Me runs automatically**, and the lead member does a **design check** on the evidence (`verdell_look`) — recorded as evidence and relayed in one voice. |
| "Get the Collective's opinion on this UI, then have LAB build what they settle on" | together, with the project's members whose roles fit (up to two). |
| "Have Iris look at what Codex built" | look: the member reads the latest change and looks at its Show Me captures; Verdell relays their read; kept as evidence. |
| "fix X and have Iris review it" | review, with the member as reviewer (as themselves). |

The planner may name a fitting member for a visible change (`design_review`, shown on the proposal; "skip Iris"
drops it). Show Me has no file-writing tools, and asks once for a verdict line when an answer wanders.

## Talking to one member directly

Chris can talk to a member the way he would to someone in the room: "Iris, what do you think of the header?",
"Godot Engineer, fix the player movement", "Ivo, restyle the title". `team.addressed` matches a leading name (full
name, first name, or, for a member backed by a craft on *this* project, the craft's names: "Godot Engineer",
"Gameplay Engineer"). There is no team and no room: one member answers as themselves, in their own voice (the message
carries `author`), on their own route, in the project's one conversation, with the Brain's context.

**Build permission is decided per task** (`lab/craft_scope.py`), never by role and never stored:

1. the craft backing the member *in this project* must explicitly implement (a `CraftScope`: what it covers, the
   words that place a task inside it, the files it may write, the capabilities it needs), and
2. the task must fall within that craft.

Only then does the member build: in an isolated copy (Try It), with the craft's capabilities only (for the Godot 2D
Gameplay Engineer: read, write, terminal, vision, the gameplay craft tools, Canon read/propose — not Ivo's broader
Collective grant, no delegation, code execution, image generation or browser), told which files the craft owns.
Verdell runs the project's proof independently. Changed files outside the craft's patterns are reported and held
back on *keep it*; "keep it anyway" brings them in. Everything else — a creative member, a craft that does not
implement, a technical member asked about something outside their craft, a craft backing them on another project — is
a read-only consultation (`CONSULT`: workspace/artifact read, inspect, vision, Canon read/propose, web research,
skills), with a one-line note saying why nothing changed. Jev is asked the same in-craft question in the shadow
(`LAB_CRAFT_SCOPE`).

| Chris says | What happens |
|---|---|
| "Iris, what do you think of the header?" | Iris answers as herself, read-only. |
| "Okay, have Haiku make those changes." | an ordinary LAB build on Haiku that heard what Iris said. |
| "Iris and Claude, work it out together." | the existing together room. |
| "Godot Engineer, fix the player movement" | Ivo builds in a copy with the craft's tools; proof runs there. |
| (copy open) "Ask Iris to look at what was built" / "Iris, what about the jump now?" | Iris looks at the copy and its Show Me evidence, read-only; kept as review evidence. |
| (copy open) "Ivo, make coyote time longer" | more work in Ivo's own copy, as Ivo. |
| (copy open) "have Haiku raise the speed" | Haiku's step in the copy, not Ivo's. |
| "Ivo, restyle the title header text" | outside the gameplay craft: Ivo advises, nothing changes. |

The composer says who will answer before Chris sends (`/v1/lab/shape?text=&project=`), and the turn shows the
member, their craft and what they may touch. For Godot projects LAB proposes headless proof: the game runs for 90
frames without script errors, and `tests/run_tests.gd` if present.

## Project materials in LAB

Files move through the shared material layer ([MATERIALS.md](MATERIALS.md)), not a LAB store:

- **In.** Chris drops, pastes, picks or attaches files. The turn carries `materials`, and whoever answers is handed
  read-only copies: Verdell, a member consulted directly, a proposal's builder, or room agents.
- **Out.** What a turn files becomes material tied to that turn. Show Me captures are `evidence`.
- **Looks.** A look hands the member the captures and records their review on each one.
- **Into the project.** `verdell_materials place` puts a material into the copy only with write permission for the
  task, and within a member's craft files.
- **Shaping.** "Inspect / examine / look at …" and "… don't change anything" are read as looks. "Ask Iris to look
  at what was shown", "… the evidence" or "… the screenshot" is a look at the Show Me captures.

## Show Me and Chris's screen

Show Me proves things off-screen by default: a headless browser, headless Godot, the project's own tests and
telemetry, the sandboxed renderer. The inline tool gate (`verdell.screen`) holds any command that would open a
visible window or capture or drive Chris's desktop: Godot or a browser without `--headless`, `--headed`, `xdg-open`,
`grim`, `hyprctl dispatch`, synthetic input, and so on. Read-only lookups (`command -v`, `pgrep`, `hyprctl clients
-j`) and quoted mentions pass.

- **Verdell's off-screen display.** `VERDELL-STUDIO` is Verdell's own headless Hyprland output, the one the Godot
  editor already uses.
  - A windowed game run is allowed without asking: Verdell adds a placement rule (window class and title, silent, no
    focus) that puts the window there.
  - `grim -o VERDELL-STUDIO` may capture it, and only it.
  - A watcher moves any stray window of that work off Chris's monitors and gives focus back.
  - The class rule matters: Godot first maps its window titled just "Godot". Before this fix, a title-only rule
    missed, and an escaping bug in `hypr.rule_to_workspace` made Hyprland reject rules for names with spaces.
- **A real visible window.** When nothing off-screen can prove the point and Chris is at the desk, Verdell asks
  first. The Needs You item "… would open a window on your screen" is the heads-up. Once Chris allows it, the
  execution may open windows, and Verdell notes which window had focus.
- **From a phone, a schedule or background work** (`client: "mobile"` on the turn), a visible window is refused
  outright and the agent is told to capture off-screen.
- **Afterwards.** When Show Me finishes, Verdell closes every process it started in the work's folders and says so
  on the evidence card. When any execution finishes, windowed processes it left behind are closed and focus is
  restored.

## Canon from LAB

LAB may suggest Canon (`verdell_canon propose`; never `record`), and consolidation may suggest up to two entries when
Chris stated or accepted something every future piece of work must stay true to. Suggestions wait under Needs You in
both systems; Chris (or the Collective on his word) accepts them.

## How Try It works underneath

`repo.open_copy`: checkpoint the folder (a commit through a private index), `git worktree add --detach` it under
`<data>/lab/experiments/<turn>`, and link `node_modules` / `.venv` from the real folder so it runs without a reinstall
(links are excluded from every snapshot). The experiment is its own Verdell conversation execution whose workspace is
the copy, so the gate makes the copy writable and the real folder outside the workspace. `repo.bring_back`: diff the
copy against the checkpoint it started from, `git apply --check` onto the real folder (after checkpointing it), then
apply; `repo.close_copy` removes the worktree. The session context LAB gives the Brain says which work was kept, set
aside or is still an open experiment.

## Not in this slice

Multiple agents / Agent Room, proof-rule learning (Show Me recipes are not yet remembered on their own), outcome
learning, Time Machine, natural-language rollback beyond *Put it back*, cross-project bridges, and COLLECTIVE adopting
the Brain, model choice and evidence. Agent Room is the same turn records with more than one execution; outcome
learning reads `proj_lab_turns` (mode, adjustments, repairs, proof, keep / set aside, undo, evidence), which already
records every signal it needs.

## API

`/v1/lab/projects` (GET, POST {folder}) · `POST /v1/lab/turns/{id}/try|keep|set-aside|here|show` ·
`GET|PUT /v1/lab/projects/{id}/model` · project-level Brain: `GET|POST /v1/projects/{id}/brain`,
`PATCH /v1/brain/memory/{id}`, `POST /v1/projects/{id}/remember/use|keep` · `/v1/lab/folders` · `/v1/lab/shape?text=` ·
`/v1/lab/projects/{id}/pulse|thread|brain` · `POST /v1/lab/projects/{id}/turns {text, mode?}` · `…/stop` ·
`…/sessions/close` · `…/remember`, `…/remember/use`, `…/remember/keep` · `PUT …/proof` · `POST …/brain` ·
`/v1/lab/turns/{id}` (GET, with diff) · `POST /v1/lab/turns/{id}/approve|adjust|discard|undo|redo|prove` ·
`POST /v1/lab/sessions/{id}/consolidate`.

Tests: `tests/unit/test_lab_repo.py` (real git), `tests/application/test_lab_api.py` (scripted runtime, real git),
`ui/src/components/lab/LabShell.test.tsx`.
