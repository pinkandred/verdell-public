# Creative crystallization — how a seed becomes a Verdell project

**When Chris gives a coherent creative seed, Verdell makes an informed first proposal instead of interviewing him.**

This recovers old Verdell's project genesis (`verdell-b3-integration`: `echo_core/orchestration/product.py`,
`echo_core/google_images.py`, `echo_core/references.py`, `echo_core/identity/{compose,casting,direction}.py`) on the
Hermes runtime. The Hermes migration had kept only a readiness check and a thin proposal; the front door asked
prerequisite questions (world, combat feel, character, tone) before doing anything.

## The flow

```
Chris: "I want to create a 2D sidescroller game with weighty melee combat and a psychedelic aesthetic"
  │  front door (Crystallizer.front_door, before any Hermes chat turn)
  ├─ seed reading ─────────── kind=seed → Verdell's creative read, at once (≈7 s); at most one question, never blocking
  └─ crystallization run (background, app_crystallizations; UI follows stage/detail/searches; Stop cancels)
       reading       brief constraints (must / avoid, in Chris's terms, carried and revised, never silently dropped)
       researching   open-web research through Hermes web tools (grant: web.research only), when it would sharpen
       searching     Google Images search plan: names the obvious first-page images and may not search them;
                     roles anchor / adjacency / wildcard; reference distance from `strangeness`
       looking       isolated headless Firefox captures each grid → tiles found in pixels → numbered copy shown to a
                     model that can see → ≤3 picks per grid → cut out → reference artifact with provenance
       synthesizing  relationship across the constellation; aesthetic dimension by dimension (only those that apply);
                     palette synthesized from the whole set with a role per colour; 2–4 Prime Artifacts with why
       casting       title, proposition, summary, direction, Collective (role, specialty, personality, philosophy,
                     voice, reason, tension), first objective, approach, how it gets made (images / Godot)
  → proposal card: Approve · Reroll · Reroll with direction… · Keep talking
  → approval creates the project and Collective, then Concept Phase (not production)
       exploring    smallest set of medium-appropriate Concept Artifacts
       presenting   Chris reacts: approve / re-roll with direction / variations / combine / redirect
       established  accepted artifacts become Prime / Canon where appropriate; first-objective planning may begin
```

Measured live on this machine (Claude Code `sonnet` for reasoning, Codex `gpt-5.6-luna` looking): first read 7 s;
full proposal 199 s (4 searches, 4 grids looked at, 9 references, 4 Primes, web research with 5 sources).

## Decisions and why

| Decision | Why |
|---|---|
| Seed reading happens **before** the Hermes chat turn | Otherwise the chat model answers first, and it answered with questions. The read is the reply; the research follows. Hermes continuity is kept by telling Verdell's prompt where the idea stands (`describe_idea_for_verdell`). |
| Research is a recorded background run, not a request | Real research takes minutes. The run persists stage/detail/progress, survives UI reloads, is cancellable, and is marked *interrupted* on restart with a message to Chris. |
| Retrieval, then judgement | A reference must be a numbered result that was actually drawn on a grid a model looked at; a number nobody drew is dropped. Verdell's reading (grounding / interpretation / hypothesis) is kept apart from provenance. |
| Google Images, not archives | Old Verdell tried museum/archive APIs; the references were boring. Google Images gives contemporary visual culture and stranger adjacency. |
| **Headless** isolated Firefox instead of old Verdell's on-screen window | Old Verdell put a window of Chris's own Firefox profile on an off-screen Hyprland output. On Hyprland 0.56 that output only repaints while the pointer is on it — measured: the pointer was trapped on an invisible monitor during research and moved whenever the output was added or removed. `firefox --headless --screenshot` with Verdell's own profile renders the real page in ~2 s with nothing on any screen. |
| Only processes whose command line names Verdell's research profile are ever signalled | Chris's Firefox can never be mistaken for the research browser, whatever it is called. Orphans are reaped at research start and app start. |
| Controlled strangeness is reference *distance* | "Make it stranger" raises a 0–3 level (deterministic floor from the words, plus the model's reading); the plan forbids the obvious clichés, forbids repeating earlier searches and rejected references, and at higher levels requires every search to reach a distant domain with a stated bridge. Not randomness. |
| Prime Artifacts are a judgement, "kept" is Chris's pin | Synthesis names the few references the direction cannot do without. Chris's Keep pins a reference across rerolls. Both persist; they are different things. |
| Reroll ≠ paraphrase | The composer is refused (and retried) if a reroll keeps the title or more than half the Collective; non-kept references are set aside and never re-picked. |
| Direction is resolved against what Chris can see | Keep / remove by the references on the card, what to preserve, strangeness step, then constraints are re-read with the direction (changes marked *from a later instruction*). |
| Non-essential steps degrade, essential ones retry | Constraints, web research and direction resolution fall back; a rate-limited call (HTTP 429 measured on the Claude subscription) waits and retries once; a failed search costs that search, not the proposal. Failures are told to Chris in plain words. |
| Approval carries everything | `proj_creative` (brief, proposition, references with readings, aesthetic, palette, constraints, research, first objective, production), reference/Prime marks, palette in `AestheticDirection`, full member identities, research cut-outs from earlier versions left with the idea. |
| The direction reaches the work | Verdell's and every member's project context render the approved direction (`describe_direction`), with Prime Artifact ids and the instruction to look at them (`verdell_look`) and pass them to image production as style references; the first-objective planner is told to plan the objective Chris approved. |

## Old vs new audit

| # | Old behaviour | Old location | Before this pass | Now |
|---|---|---|---|---|
| 1 | Project-intent interpretation | `product.py:message` (Intent) | readiness after chat | seed reading before the turn; proposal-message classification (approve / reroll / direction / edit / resume / chat) |
| 2 | Crystallization | `product.py:propose` | thin JSON proposal | background run: constraints → research → looking → synthesis → proposal |
| 3 | Visual-reference research | `product.py:constellation` | missing | recovered |
| 4 | Google Images | `google_images.py` | missing | recovered, isolated headless Firefox |
| 5 | General web research | (Executive web tools) | only in chat | Hermes web tools inside the run, cited |
| 6 | Image gathering | `_visual_artifact` | missing | cut-outs recorded as `reference` artifacts |
| 7 | Visual inspection | `_inspect_grid` | missing | numbered grid attached as an image to a route that sees |
| 8 | Numbered grids | `find_tiles`, `badge_arguments` | missing | recovered (header band fixed; light and dark themes) |
| 9 | Reference selection | `VisualPick`, `taken` sets | missing | recovered (undrawn numbers and duplicates dropped) |
| 10 | Provenance | `_visual_artifact.provenance` | url/creator only | query, result number, rectangle, Google's label, unresolved original page, run id |
| 11 | Prime Artifacts | constellation = Primes | marks only | synthesis names 2–4 with why; persisted as marks + creative record |
| 12 | Aesthetic direction | `Aesthetic` | one sentence | 15 dimensions, filled only where they apply |
| 13 | Palette synthesis | `Swatch`, `_synthesize` | missing | from the whole constellation, roles, unrenderable colours refused |
| 14–17 | Shape / texture / motion / camera | `Aesthetic` fields | missing | shape, silhouette, texture, composition, lighting, motion, camera, environment, typography, density, motifs, atmosphere, avoid |
| 18–19 | Strangeness / unusual references | wildcard roles, lateral probes | missing | recovered + distance levels, clichés named and forbidden |
| 20 | Reroll | `propose(previous)` | paraphrase-prone | genuine different take (validated), references set aside |
| 21 | Reroll with direction | `redirect_references` | missing | card + conversation; keep/remove/preserve/strangeness |
| 22 | Project framing | `Proposal.objective` | summary | title, proposition, summary, direction |
| 23–24 | Collective / identities | `compose.py`, `casting.py` | name/role/personality | + specialty, philosophy, voice, reason, tension; stored as identity |
| 25 | First objective | phases | approach steps | first objective + approach + production; planner plans it |
| 26–28 | Browser lifecycle / cleanup / personal protection | `ResearchBrowser.stop` | missing | per-search process, deadline, cancel, orphan reaping, profile-verified signalling |
| 29 | Persistence | `ProductStore` drafts, Canon | proposal row | proposals v2, `app_crystallizations`, `proj_creative`, marks, content store |
| 30 | Constraints | `_read_brief` | missing | recovered |
| — | User references | `contribute` | upload marked Prime | added to the constellation as kept, re-synthesized |
| — | Grid cleanup | `prune_reference_grids` | missing | per-run grid folders pruned after an hour |

## Not recovered, deliberately

- **Old runtime pieces** (Executive dispatch, scheduler, casting sessions, psyche, Library/Canon-as-context): Hermes and
  Verdell's current stores replace them.
- **Pinterest/Midjourney/museum source adapters**: the product direction moved to Google Images; archives produced
  boring references. They can return as sources later without changing the reference model.
- **Phases with hard/soft criteria in the proposal**: the approved first objective is planned by the workbench planner
  after approval, which already owns criteria.
- **Approval writing the direction into Canon**: the direction now has its own store and reaches every prompt
  directly; Canon stays what Chris decides.
- **Following Google's source label to the original page**: still unresolved, and recorded as such.

## Where it lives

`src/verdell/creative/research_browser.py` (looking), `src/verdell/creative/genesis.py` (judgement),
`src/verdell/application/crystallization.py` (flow, runs, approval), `application/proposals.py` (v2),
`projects.py` (`proj_creative`), `work.py` (`_project_block`, `verdell_prompt`), `application/planning.py`,
`ui/src/components/product/ProductShell.tsx` (`ResearchProgress`, `ProposalCard`, `Constellation`).

Tests: `tests/unit/test_research_browser.py`, `tests/integration/test_conversational_project.py`,
`tests/integration/test_first_objective.py`, UI `ProductShell.test.tsx`.
