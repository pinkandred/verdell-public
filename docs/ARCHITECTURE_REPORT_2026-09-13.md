# Verdell on Hermes: architecture report (Hermes v0.21.2)

Date: 2026-09-13 · Status: for review. Nothing in this report has been implemented.
Companion record: `HERMES_COMPATIBILITY_NOTES.md` (issues H-001…H-005, verification log, evidence).

---

## A. Is Hermes v0.21.2 healthy enough to be Verdell's runtime foundation?

**Yes, conditionally.** Evidence:

| Check | Result |
|---|---|
| Update | Fast-forward `26350357` → `939e45c9` (v0.21.2, tag `v2026.9.11`), no conflicts, no local patches carried |
| Core suites (run_agent, agent, providers, hermes_state, state, tools, plugins, conformance) | 84 failures in 20 files, **all** caused by six unpinned-in-venv lazy SDKs |
| Same 20 files after installing the pinned SDKs | **733 passed, 0 failed, 0 skipped** |
| Scripted fake-provider smoke suite (no inference, no GPU, no paid calls) | **42/42 checks, 3 consecutive runs** |

Conditions and caveats:

1. **H-003 (real bug, pre-existing since v0.20.6):** concurrent calls to the same `pre_tool_call`
   hook callback fail closed, and in one run this blocked a legitimate write. Verdell must either run
   hooks inline (`plugins.hook_callback_timeout: 0`, verified) or scope tools structurally (verified).
   The fix is a small, generic upstream patch.
2. **H-004 (behaviour):** calls to ungranted tools can be fuzzy-repaired into a granted tool with
   different semantics. Not a permission bypass; provenance must record the executed tool.
3. **H-005 (contract):** top-level model `delegate_task` is always asynchronous. Results return
   through a completion queue that a headless host must drain itself.
4. **H-001 / H-002:** a test-only memory runaway, and a misleading diagnostic when the Anthropic SDK
   is missing. Documented only.
5. **Not yet verified:**
   - A real-model run.
   - The gateway/CLI/TUI/desktop suites. Verdell does not intend to use those surfaces for the slice.
   - A full-suite run. It needs a memory cap because of H-001.
6. **Plugin compat window closes 2026-09-14.** Old internal import paths (pre-decomposition) stop
   resolving. Verdell code must import only from defining modules and from public seams.

## B. Important changes since the v0.20.6 audit

### B1. Stable (good news for upstream-tracking)

- **`AIAgent.__init__` signature is effectively unchanged.** The only new kwarg is `capabilities`, an
  endpoint-trust map (e.g. OpenAI native compaction), not relevant to Verdell.
- **Plugin hook set is unchanged** (37 hooks). `PluginContext` is additive; the compat contract is now
  written policy: keyword-only additions, signature-inspected callbacks, and ≥2 minor releases before removal.
- **`ContextEngine.select_context()`, `ephemeral_system_prompt`, `skip_context_files`, `skip_memory`
  and `register_task_env_overrides`** all existed before and remain.

### B2. Structural change

- **Facade + siblings decomposition (Sep 2026):** `run_agent.py` lost ~9.4 k lines into
  `agent/turn_*.py`, `agent_init.py` and `conversation_loop.py`; `delegate_tool.py`, `hermes_state.py`,
  `plugins.py` and others were split the same way.
  - Internal import paths are explicitly "not API".
  - **Consequence:** Verdell must couple only to AIAgent kwargs/methods, `SessionDB`, `PluginContext`,
    toolsets and `register_task_env_overrides`. That is exactly the seam set this report uses.

### B3. New runtime capabilities that remove Verdell work

| New in v0.21.x | What it does | Replaces in Verdell |
|---|---|---|
| Durable cross-process **turn lease** (`turn_facade_lease.py`) | One process at a time may run a given session | Verdell-side session exclusivity |
| **Turn liveness watchdog** (`turn_liveness.py`, `agent.turn_liveness.timeout_s` = 600) | Force-aborts silently stalled turns, race-safe against resumed turns | Most of frozen C1 liveness probing *inside* an execution |
| **`InterruptScope`** (`interrupt_scope.py`) | Host-owned cancellation of every agent created under a scope, including ones not yet started | Verdell cancel fan-out plumbing |
| **`turn_author`** on `run_conversation` | Records who authored the user side of a turn | Human-vs-member authorship attribution on execution transcripts |
| **Periodic scheduler** | One timer thread for heartbeats/leases across ~100+ in-process agents | Thread-economy concerns with many members |
| **Session-persistent `execute_code` kernels** | Python state survives across calls | n/a (source of H-001 test bug) |
| **SHA-pinned plugin catalog + compat scanner** | Plugin distribution and update safety | Ad-hoc install of a Verdell plugin |
| state.db reliability campaign; multi-profile isolation hardening | Store robustness | n/a |

### B4. Present in v0.21.2, verified by smoke (some landed during the v0.20.x patch tags)

- Interrupt: `interrupt()` / `hard_interrupt()` / `redirect()` / `steer()`. Steer is persisted as its own user row.
- Delegation: live `list` / `steer` / `stop` of subagents, JSON-schema output validation, per-child
  `delegation.*` provider/model routing, async completion ledger, `interrupt_subagent()`.
- Plugin-facing subagent lifecycle API (`ctx.subagent_lifecycle`): async handles, but parent-turn-bound;
  rejects `working_directory`, `blocked_tools` and per-launch timeout.
- OpenAI-compatible API server `/v1/runs` with steer/stop/approval events (an out-of-process option;
  no per-run toolset control).

### B5. Hermes product semantics that grew and must NOT become Verdell's

Bot Mode (named profile bots with avatars and group chats), `hermes peer` bot-to-bot DMs, Kanban
workers, and cron jobs with memory. They are profile-level (`HERMES_HOME` per bot) and chat-shaped.
Building the Collective on them would expose Hermes product semantics through Verdell and fuse member
identity with a runtime profile. Treat them as unrelated upstream features.

## C. Previously expected Verdell/Hermes adaptation that upstream now makes unnecessary

The frozen Verdell (b3-integration) implements a large runtime of its own. Concept by concept:

| Frozen Verdell mechanism | Hermes v0.21.2 provides | Verdell keeps |
|---|---|---|
| Provider clients, credential mechanism, route plumbing (`routing` commits, `credentials.py`) | `resolve_runtime_provider`, provider plugins, credential pools, `fallback_model`, error classifier, retries | Route **choice** per member/role/project and refusal-by-name (I3). No silent fallback: pass no `fallback_model` |
| Executive dispatch to reasoning/execution providers, "three model paths" (I1/I2) | `AIAgent` per execution | One boundary module that is the *only* Hermes importer (I1 in a new form) |
| Task liveness / wedge detection inside a run (C1, `agent/b4-1`) | turn liveness watchdog, durable lease, `get_activity_summary()`, delegate stale monitor | Liveness **verdict vocabulary** and escalation at the task level; declared external waits (C2) |
| Control-plane interrupt vs data-plane steering (I5) | `interrupt` / `hard_interrupt` / `InterruptScope` (control) vs `steer` / `redirect` / new turn (data) | The rule, and which Verdell events map to which |
| Environment/workspace isolation for file and terminal work (I8, `agent/b4-0`) | `register_task_env_overrides(task_id, {cwd, env_type, docker_image…})`, terminal backends (local/docker/ssh/modal/daytona) | Isolation-unit **verification** and teardown proof (I10) |
| Conversation persistence, resume, transcript search | `SessionDB` (FTS, compaction generations, lineage via `parent_session_id`) | Project ↔ execution ↔ session mapping |
| Context-window management/compaction | `ContextCompressor`, native/micro compaction, overflow recovery | *What* context goes in (Needle resolver) |
| Streaming/event plumbing (`events.py`, NDJSON) | Per-agent callbacks (`stream_delta`, `tool_start/complete`, `event`, `step`, `status`, `thinking`) | Verdell event vocabulary and UI projection |
| Tool registry, MCP client, browser/web | Hermes tools, MCP, browser | Verdell-specific tools only |
| Claude Code / Codex CLI executor backends (frozen `executive/claude_code.py`, `codex.py`) | ACP transports (`acp_command`), Codex app-server runtime | Likely replaceable. Verify in a later slice, not the first |
| Helper subagents inside one member's work | `delegate_task` | Nothing |

**Not replaced (remains Verdell-native):** Collective identity, projects/chapters/objectives, autonomy
policy, the DECIDE→EXPERIMENT→RETRY→VARY/HANDOFF→NEEDS YOU ladder, Council, Canon/Prime/references,
artifact ledger and review, Godot production semantics, GPU resource leasing, and the UI.

## D. Hermes core modifications that appear genuinely unavoidable

**For the first slice: none.** The proposed patch register is empty.

Candidates for later. Each is small and generic, and should go upstream rather than become a permanent patch:

| # | Change | Why | Seam that suffices today | Files | Conflict risk | Upstream? |
|---|---|---|---|---|---|---|
| U-1 | Hook running-set keyed per caller (H-003) | Hook-based policy with timeout protection under concurrency | `hook_callback_timeout: 0` or structural toolsets | `hermes_cli/plugins_dispatch.py` | low | **yes**, generic bug |
| U-2 | Per-agent context-engine instance injection | Needle doing per-request `select_context` for one member while another uses a different engine in the same process | Pre-assembled context via `ephemeral_system_prompt` + task message (sufficient for short, task-scoped executions) | `agent/agent_init.py` | low–medium | plausibly yes |
| U-3 | Public headless drain for async delegation completions | Hosts must reach into `process_registry.completion_queue` | Direct use works; Verdell avoids model-invoked delegation for handoff | `tools/async_delegation.py` | low | yes |

Not needed at all:
- A Collective member field on `AIAgent`.
- A project concept in sessions.
- An artifact concept in tool results.
- A Verdell provider transport.

## E. What can be implemented entirely outside Hermes core

Everything in the slice. Proposed shape:

```
verdell (new Verdell-native Python package, NOT inside the Hermes tree)
├── runtime/hermes_backend.py   ← the ONLY module that imports Hermes (compat boundary)
├── hermes_plugin/              ← Hermes plugin (entry point group `hermes_agent.plugins`)
│     registers Verdell tools (artifact submit/read), optional inline policy hook
├── collective/   members, identity documents, tool grants, default routes
├── projects/     project, objective (minimal)
├── routing/      Route + RouteResolver (member → project → role), fail-by-name, SDK precheck (H-002)
├── context/      ContextResolver (Needle seam) → ExecutionContext → prompt parts
├── executions/   Verdell ExecutionRecord ↔ Hermes session ids, directions, interrupts
├── artifacts/    ArtifactLedger + ArtifactCapture + content store + provenance
├── handoff/      compact Handoff (frozen Verdell `Handoff` semantics)
└── review/       ReviewDecision (Verdell/human authority; producer never judges own work, I11)
```

Hermes seams used (all verified in smoke):

| Need | Seam |
|---|---|
| Execute as member X on route R | `AIAgent(provider, base_url, api_key, model, api_mode, …)` from `resolve_runtime_provider(requested=…, target_model=…)` |
| Identity + scoped context | `ephemeral_system_prompt` (not persisted, re-supplied on resume), `skip_context_files=True`, `skip_memory=True`, `skip_background_review=True` |
| Tool policy | `toolsets.create_custom_toolset("verdell-member-<id>", tools=[…])` → `enabled_toolsets=[…]`; optional inline `pre_tool_call` |
| Workspace | `register_task_env_overrides(task_id, {"cwd": …})` |
| Execution record | `session_db=SessionDB(...)`, `session_id=<verdell-generated>`, `task_id=<verdell execution id>` |
| Events / capture | `tool_start_callback`, `tool_complete_callback`, `stream_delta_callback`, `event_callback`; plugin tool handlers receive `task_id` and `session_id` |
| Human direction | `steer()` (next tool boundary), `redirect()`, `interrupt()`/`hard_interrupt()`, `InterruptScope`, `turn_author=` |
| Resume | `SessionDB.get_messages_as_conversation()` → `run_conversation(conversation_history=…)` |

Storage:
- Verdell keeps its own SQLite (prefixed, versioned tables, frozen I6) for meaning.
- Hermes keeps `state.db` for execution transcripts. They share ids, never tables.

Hermes home:
- One dedicated `HERMES_HOME` for Verdell executions (e.g. `~/.local/share/verdell/hermes`), separate from the user's personal `~/.hermes`.
- Per-member `HERMES_HOME`s are rejected: members are tenants, not runtime profiles (frozen I12).

## F. Smallest implementation plan for the first Verdell proof

### Scenario

1. **Project** "Lantern Moth" with a short brief and one aesthetic direction.
2. **Iris** (concept artist): route A, tools `verdell_artifacts` + `file` write within the project
   workspace. Objective: produce a character concept as an **SVG** plus a short design note.
   SVG is a real visual artifact an LLM can produce with no GPU, and it can be validated deterministically.
3. **ArtifactCapture** records it in the Verdell ledger with provenance:
   member, Verdell execution id, Hermes session id, provider/model/route snapshot, executed tool name
   (H-004), input references, content hash, contract.
4. **Handoff** to **Milo** (production reviewer/refiner): route B, **read-only** tools + `verdell_artifacts`.
   Context = Milo identity + project brief + the handoff (artifact ref, facts, constraints), with no Iris transcript.
5. **Milo** inspects: deterministic contract checks (valid SVG, viewBox, palette, silhouette-layer id)
   plus a critique, then produces a derived revision artifact with `parent = Iris's artifact`.
6. **Verdell review:** acceptance is recorded by the human (or explicit Verdell policy), never by Iris
   or by Milo's say-so. The original stays `proposed` or `superseded` accordingly.
7. **Human direction:** while Milo runs, the human steers ("keep the wings asymmetric") or interrupts.
   A later execution resumes the same Hermes session (or opens a new one linked to the same Verdell
   execution) and completes. Authorship is recorded via `turn_author`.

### Milestones (each ends with passing tests; fake providers by default)

| M | Deliverable | Acceptance |
|---|---|---|
| M0 | Package skeleton outside Hermes tree; Hermes pinned to v0.21.2; dedicated `HERMES_HOME`; Verdell SQLite with versioned migrations | Imports only public seams; static check that only `runtime/hermes_backend.py` imports Hermes |
| M1 | **Compat suite**: promote `evidence/hermes_smoke.py` S1–S7 to pytest + H-003 probe | Green on v0.21.2; becomes the upstream-merge gate |
| M2 | `CollectiveMember`, `Project`, `Route`/`RouteResolver`, member tool grants → custom toolsets | Iris and Milo on different routes concurrently; route refusal by name; SDK precheck |
| M3 | `ContextResolver` v0 (deterministic selection; Needle interface stubbed) and `HermesBackend.run(ExecutionSpec)` | Each member's request contains only its identity + project + objective + selected refs; no foreign transcript |
| M4 | `ArtifactLedger` + `verdell_artifacts` plugin tool (`submit`, `read`) + content store + provenance | Artifact exists outside transcript; provenance complete; executed-tool recorded |
| M5 | `Handoff` + Milo validate/derive + `ReviewDecision` | Parent/child artifact lineage; acceptance only via Verdell review API |
| M6 | Human steer / interrupt / resume from a minimal CLI (`verdell proof run|steer|interrupt|resume`) | Scripted end-to-end acceptance test; then **one** real-model run on routes you choose |

Deliberately excluded from the slice: scheduler, UI, Council, Canon writes, Needle ranking,
Godot, NEEDS YOU and the full ladder. Retry/replan appears only as one explicit Verdell decision
point, distinct from Hermes transport retries.

### Decisions needed before M0

1. Where the Verdell-native package lives (new repo vs directory).
2. Which real routes Iris and Milo use for the single live run (paid API vs local; local means Ollama on the GPU).
3. Whether the artifact type is SVG + design note (recommended) or something else.
4. Whether to open upstream issues/PRs for H-001 and H-003 now or after the slice.
