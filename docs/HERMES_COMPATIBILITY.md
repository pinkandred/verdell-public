# Hermes compatibility notes (Verdell)

Running record of facts about the upstream Hermes checkout that matter to Verdell:
known upstream bugs, environment requirements, and verification results. Nothing here
is a Verdell patch; entries that become patches move to the patch register.

Untracked, uncommitted working notes. Not part of upstream Hermes.

## Baseline

| Item | Value |
|---|---|
| Upstream release | v0.23.5, tag `v0.23.5` (released 2026-11-28; updated 2026-12-01) |
| Upstream commit | `a428f5344f777ccafe389c79d5b09384abef1437` (source of truth for the pin: `tests/compat/test_seams.py::test_installed_hermes_checkout_is_at_the_pinned_commit` reads this row and compares it with the installed checkout's `git rev-parse HEAD`) |
| Package version | `0.0.0`: upstream no longer stamps its version in the repository, so `pyproject.toml` pins `hermes-agent==0.0.0` and this table names the release |
| Local branch | `verdell/hermes-stable-base` (fast-forward from `26350357`, no conflicts) |
| Pre-update backup tag | `verdell-backup/pre-update-2026-12-01` → `939e45c9` (v0.21.2); earlier `verdell-backup/pre-update-main-2026-09-13` → `26350357d76e4508c8df9304a3374bdc5a6f6220` |
| Untouched local refs | `main` (old HEAD), `local/preserve-initial-blocked-kanban` (2 local commits on v0.20.0) |
| Remote | `origin` = `https://github.com/NousResearch/hermes-agent`; added standard `refs/heads/main` fetch refspec alongside the pre-existing single-tag refspec |
| Previously audited version | v0.21.2 (`v2026.9.11`, `939e45c9`); before that v0.20.6 (`v2026.8.27`, `5fc308a7`) |
| Verdell core patches applied | none |

## Environment requirements discovered

- **Python 3.14 (v0.23.5 on).** Every core dependency carries `python_version >= '3.14'` and `uv.lock` sets
  `environments = ["python_version >= '3.14'"]`. On 3.11 Hermes installs with none of its dependencies. Verdell now
  requires `>=3.14,<3.15`. Install with the lock as **overrides**, not constraints (the commands are in the README's quick start): as
  constraints the lock is unsatisfiable, because `browser-harness==0.1.13` pins `pillow==12.3.0` while Hermes pins
  13.0.0 and resolves that with its own `override-dependencies`.
- **PyYAML is no longer brought by Hermes** (upstream `284dbaf537`, YAML unified on ruamel). Verdell declares it.

- `pip install -e '.[all,dev]'` does **not** install the provider/backend SDKs below.
  Hermes treats them as lazy dependencies (`tools/lazy_deps.py`); the test suite runs with
  `security.allow_lazy_installs=false`, so their absence shows up as test failures.
  Installed at the Hermes-pinned versions on 2026-09-13:
  `anthropic==0.87.0`, `fal-client==0.13.1`, `daytona==0.155.0`, `hindsight-client==0.6.1`,
  `modal==1.3.4`, `parallel-web==0.4.2`.
- `modal==1.3.4` requires protobuf 6.x. The unlocked editable install had pulled
  protobuf 7.36.0; it was aligned to the `uv.lock` version `protobuf==6.33.5`.
- **Calling `tools.lazy_deps.ensure()` outside the test harness installs packages** when
  lazy installs are allowed (the default). Diagnostic probes must not call it.
  (This is how `fal-client` was first installed, unintentionally.)
- Never run the full suite unconstrained on this 30 GiB workstation: `run_tests_parallel.py`
  defaults to `cpu_count * 2` workers and the known test bug below can consume tens of GB.
  Use a cgroup cap (`systemd-run --user -p MemoryMax=8G -p MemorySwapMax=0`),
  `HERMES_TEST_FILE_RETRIES=0`, and a reduced worker count.

## Known upstream issues

### H-001 — unbounded memory growth in `tests/tools/test_local_env_blocklist.py` (TEST bug)

- **Test:** `TestPythonpathSelectiveStrip::test_execute_code_composition_strips_inherited_hermes_entries`
  (both parametrizations drive the session-kernel spawn path; growth observed from the start of
  the file's execute_code tests).
- **Observed:** 41.7 GB virtual peak (≈19 GB RSS + 22 GB swap) in the full parallel run, which
  exhausted RAM and zram; 6,476 MiB peak when the file ran alone under an 8 GiB cap
  (file still passes: 87 passed, 3 skipped).
- **Mechanism:**
  1. The test's fake `Popen` returns `MagicMock()` with only `stdout.read` / `stderr.read` stubbed.
  2. The session kernel (`tools/code_kernel.py`, new since v0.20.6) reads with `read1()`, not `read()`.
  3. `_stderr_reader`: `while chunk := proc.stderr.read1(4096)` receives an endlessly truthy `MagicMock`.
  4. `_BoundedBuffer.append` caps on `len(keep)`; `len(MagicMock())` is `0`, so the cap never activates
     and every slice mock is retained.
  5. The mock also records every call (`mock_calls`), and the reader is a daemon thread, so growth
     continues for the life of the pytest process, well after the test itself passes.
  6. `_stdout_reader` crashes separately (`TypeError: '<' not supported between 'MagicMock' and 'int'`),
     visible as a `PytestUnhandledThreadExceptionWarning`.
- **Production impact:** none found. Real pipes return `b""` at EOF, which terminates both loops.
- **Scale:** proportional to how long the pytest process lives after the test runs, so heavy
  parallel load (slow workers, swap) turns it from GBs into tens of GBs.
- **Upstream status:** not fixed on `origin/main` as of 2026-09-13 (`ee4452991d`); no commits touch
  `tools/code_kernel.py` or the test file after the release tag.
- **Proposed upstream fix (not applied):** stub `read1` on the fake streams (e.g. `return_value=b""`),
  or give the fake process real `io.BytesIO` streams. Optionally, a defensive `isinstance(chunk, bytes)`
  guard in the kernel readers.
- **Verdell action:** document only. Exclude or cap this file in local full-suite runs.

### H-002 — missing Anthropic SDK reported as missing credentials; silent OpenAI-wire fallback (diagnostic)

- **Where:** `agent/auxiliary_client.py`.
  - `_try_anthropic()` returns `(None, None)` on `ImportError` from `build_anthropic_client`; the caller
    `_route_or_warn` then logs `resolve_provider_client: anthropic requested but no Anthropic credentials found`
    even when `ANTHROPIC_API_KEY` is set.
  - For endpoints that speak Anthropic Messages (Kimi Coding, named custom providers with
    `api_mode: anthropic_messages`), the SDK `ImportError` degrades to an OpenAI-wire client with a
    warning ("falling back to OpenAI-wire (will likely 404)").
- **Impact:** a missing optional dependency looks like a credential or routing misconfiguration;
  auxiliary routing may silently use the wrong wire protocol.
- **Verdell relevance:** Verdell per-member routes must fail loudly and by name (frozen Verdell invariant
  I3: no silent provider fallback). Verdell's route resolver should verify SDK availability for the
  route's API mode before execution rather than rely on this path.
- **Verdell action:** document only; patch nothing unless it affects a Verdell route.

### H-003 — concurrent `pre_tool_call` invocations of the same hook fail CLOSED (runtime bug, relevant to Verdell)

- **Where:** `hermes_cli/plugins_dispatch.py::_run_hook_callback_bounded`. The skip condition
  `running = callback_key in self._hook_running_callbacks` keys on `(hook_name, id(callback))`
  only, process-wide. A second call to the same callback while the first is still executing, from
  *any* agent or thread, returns `_HOOK_SKIPPED`. For `pre_tool_call` (in `_HOOK_TIMEOUT_FAIL_CLOSED_HOOKS`),
  a skip becomes a tool block with the message `pre_tool_call plugin callback timed out or is still running`.
- **Present in v0.20.6:** yes (pre-existing, not a v0.21 regression). Not changed on `origin/main` as of `ee4452991d`.
- **Reproduced:**
  - Deterministic probe (`evidence/hook_race.py`): an allow-everything hook that takes 0.3 s,
    invoked by two threads, blocks one of them. Sequential calls are fine.
  - Full smoke (`evidence/hermes_smoke.py` S1, two concurrent AIAgents): across 4 runs the race hit
    2–3 times. Once it blocked Milo, which the policy would have blocked anyway. Once (run 3) it blocked
    **Iris's legitimate `write_file`**, and the model then claimed success ("Iris wrote the sketch.").
- **Impact for Verdell:** any per-execution tool policy implemented as a `pre_tool_call` plugin hook is
  unreliable when Collective members run concurrently in one process. It fails safe (blocks) but
  produces false refusals and silent work loss.
- **Workarounds verified without core changes:**
  1. `plugins.hook_callback_timeout: 0` runs hooks inline on the calling thread. The race disappears:
     probe shows both allowed; smoke 3/3 runs clean. Cost: no wall-clock protection against a hung
     hook, so Verdell hooks must be fast and non-blocking.
  2. Structural scoping instead of hooks: `toolsets.create_custom_toolset(name, desc, tools=[...])`
     plus `AIAgent(enabled_toolsets=[name])`. The schema advertises only those tools and dispatch
     refuses the rest (smoke S7).
- **Upstreamable fix (not applied):** key the running-set on `(hook_name, id(cb), thread/task identity)`,
  or let a callback declare itself re-entrant, or only skip after an actual timeout.
  Small, generic, and clearly within Hermes's plugin contract.

### H-004 — calls to ungranted tools may be fuzzy-repaired to a *granted* tool with different semantics (behaviour)

- **Where:** `agent/agent_runtime_helpers.py::repair_tool_call` (difflib `get_close_matches`, cutoff 0.7,
  restricted to `agent.valid_tool_names`).
- **Observed (smoke S7):** an execution granted only `read_file` + `search_files` emitted `write_file`
  with a path and content. Hermes executed **`read_file`** with those arguments (the file didn't exist)
  instead of refusing. `terminal` (no close match) was refused with "does not exist".
- **Not a permission bypass:** repair only targets tools already granted. It does, however, change the
  meaning of the call.
- **Impact for Verdell:** provenance and artifact capture must record the tool that actually *executed*
  (Hermes persists it as `messages.tool_name` and passes it to `tool_start`/`tool_complete` callbacks), never the
  model's requested name. Policy evaluation must never assume "requested tool X was refused".

### H-005 — top-level model `delegate_task` is asynchronous; results return via a completion queue (contract)

- Present in both v0.20.6 and v0.21.2 (`AIAgent._dispatch_delegate_task`). The `background` schema
  parameter is ignored for top-level agents. Orchestrator subagents (depth > 0) stay synchronous.
- Returns a handle `{"status": "dispatched", "mode": "background", "delegation_id", ...}`.
- On completion, pushes `{"type": "async_delegation", ...}` onto `tools.process_registry.process_registry.completion_queue`.
  - The event is **batch-shaped even for one task**: the result is in `results[i].summary`.
  - A durable record is written to the delegation ledger (`tools.async_delegation.get_durable_delegation`).
  - `format_process_notification(evt)` renders the host-deliverable text.
- **Headless embedders get no automatic delivery.** CLI/TUI/gateway drain the queue; an in-process host
  (Verdell) must drain, claim and deliver completions itself (the claim/complete API lives in `tools/async_delegation.py`).
- **Cancellation:**
  - `parent.interrupt()` after the parent's turn has ended does **not** stop a background child.
  - `tools.delegate_tool_registry.interrupt_subagent(id)` stops it promptly (0.4 s) and still produces a
    terminal completion event (`status: error`, no summary).
- **Verdell implication:** handoff between Collective members should not ride on model-invoked
  `delegate_task`. It is a Hermes-internal helper mechanism, parent-turn-bound, and its results re-enter as chat.

## Verification log

| Date | Check | Result |
|---|---|---|
| 2026-09-13 | Import + `hermes --version` | OK, `Hermes Agent v0.21.2 (2026.9.11)` |
| 2026-09-13 | Core suites (run_agent, agent, providers, hermes_state, state, tools, plugins, conformance) | 84 failures in 20 files, all traced to the six missing lazy SDKs; H-001 memory event |
| 2026-09-13 | 20 failing files rerun one-by-one under 8 GiB cap, SDKs absent | same 84 failures reproduced, all dependency-caused |
| 2026-09-13 | Same 20 files after installing the six pinned SDKs (8 GiB cap, retries off, 600 s timeout) | **all green: 733 passed, 0 failed, 0 skipped**; max peak 207 MiB |
| 2026-09-13 | Scripted fake-provider smoke suite (`evidence/hermes_smoke.py`), 4 GiB cap, no keys, localhost fakes only | **42/42 checks, 3 consecutive runs** (runs 8–10) with `plugins.hook_callback_timeout: 0`; earlier runs surfaced H-003/H-004/H-005 |
| 2026-09-13 | H-003 deterministic probe (`evidence/hook_race.py`) | default config: one of two concurrent allow-all calls blocked; `hook_callback_timeout: 0`: both allowed |

### Smoke suite coverage (what 42/42 proves)

| Scenario | Proves |
|---|---|
| S1 | Two AIAgents in parallel threads, each on its own provider/base_url/model (requests overlapped in time); per-execution toolsets change the advertised schema; real `write_file` landed in the execution's own workspace via `register_task_env_overrides(task_id, {"cwd"})`; relative path did not escape; a directory plugin's `pre_tool_call` hook blocked a tool for one `task_id` only; a tool outside the toolsets was refused; both transcripts persisted to `SessionDB` with model/provider on the session row |
| S2 | A fresh AIAgent resumed a persisted session from `SessionDB.get_messages_as_conversation`; the request carried prior turns; exactly +2 rows appended (no re-append) |
| S3 | `delegate_task` child ran on the configured `delegation.*` route (different provider/model); leaf child lacks `delegate_task`; async handle, completion event, rendered text, durable ledger record; child session linked by `parent_session_id` |
| S4 | `interrupt()` from another thread stopped a streaming generation in 1.5 s; result `interrupted`; same session resumed with new direction and completed |
| S5 | `steer()` (fired from inside a `pre_tool_call` hook, i.e. mid tool batch) delivered as a user row immediately after the tool result, without stopping the run; persisted |
| S6 | Background child visible in `list_active_subagents()`; parent interrupt after turn end does not stop it; `interrupt_subagent()` stops it in 0.4 s; terminal event still emitted |
| S7 | Runtime custom toolset grants exactly `read_file`/`search_files`; no write executed; H-004 repair observed |

## Findings from the first Verdell slice (2026-09-13, verdell-next)

### F-1 — plugin tools are deferred behind the tool-search bridge by default (configuration)

- `tools/tool_search.py::is_deferrable_tool_name`: every plugin tool (not core, not MCP-exempt) is replaced in the
  model-visible tool array by `tool_search` / `tool_describe` / `tool_call` while `tools.tool_search.enabled` is `auto` (default).
- Observed: Iris's first scripted run saw no `verdell_artifact_submit`; calling it by name returned "does not exist".
- Verdell fix (config only, no core change): the Verdell-managed `HERMES_HOME/config.yaml` sets
  `tools.tool_search.enabled: "off"`. Guarded by `tests/compat/test_runtime_behaviour.py::test_plugin_tool_handler_receives_task_and_session_ids`
  and `tests/compat/test_seams.py::test_compat_config_carries_verdell_managed_settings`.

### F-2 — per-task cwd does not confine Hermes file tools (behaviour)

- `register_task_env_overrides(task_id, {"cwd": ...})` sets where *relative* paths resolve; absolute paths
  (e.g. `/etc/hostname`) are still readable/writable by `read_file` / `write_file` / `search_files`.
- Verdell fix (no core change): the Verdell plugin's inline `pre_tool_call` hook blocks file-tool paths outside the
  project workspace for Verdell executions (`verdell/runtime/bridge.py::Bridge.check_tool_call`). Runs inline
  (`hook_callback_timeout: 0`, H-003). Guarded by `tests/integration/test_m2_members_routes_policies.py`.

## Findings from making Verdell a working product on Hermes (2026-09-14)

All handled in Verdell's managed config or adapter. **No Hermes core change.**

### F-3 — auxiliary side tasks call models outside the chosen route (configuration)

- Hermes starts an auxiliary "session title" call on every new session and post-turn "background review" forks, and
  the auxiliary chain can step onto a paid OpenRouter lane when a key is present.
- For Verdell that is silent model substitution. Managed config sets `auxiliary.free_only: true`,
  `auxiliary.title_generation.enabled: false`, `auxiliary.background_review.enabled: false`.

### F-4 — Browser Use CLI replaces the built-in browser tools whenever `uvx` exists (configuration)

- `browser.backend: ""` (default) selects Browser Use mode if its CLI *or uvx* is runnable, hiding `browser_*` and
  fetching the CLI on first use. Managed config pins `browser.backend: "off"` (agent-browser + local Chromium).

### F-5 — inline scripts are flagged "dangerous" only because they are uninspectable (behaviour)

- `detect_dangerous_command` returns `script execution via -e/-c flag` / `script execution via heredoc` for any
  `python -c` / heredoc. Headless embedders auto-approve dangerous commands unless they gate them.
- Verdell gates every flagged command in its inline hook (NEEDS YOU approval), except these two opaque categories under
  Balanced/High autonomy. Destructive categories always ask. Hardline blocks remain Hermes's.

### F-6 — MCP discovery at process start can report `CancelledError` (behaviour)

- Observed once when a Verdell server restarted with a configured stdio server (`npx @satelliteoflove/godot-mcp`);
  the same server connected in 1.1 s standalone. Hermes then applies its connect cooldown (30 s base).
- Verdell connects MCP servers in a background thread with bounded retries after the cooldown, and Settings offers
  Reconnect. Not reproduced deterministically; not reported upstream.

### F-7 — the Hermes `mcp` client is an optional extra (environment)

- Without `mcp==2.0.0` / `httpx2==2.7.0` every configured MCP server is a silent no-op. Verdell's `pyproject.toml`
  now pins Hermes's own `mcp` extra versions.

### F-8 — seams added to the adapter (all public/defining modules)

`cron.jobs` (create/get/update/pause/resume/remove/trigger/parse_schedule/get_cron_output_dir), `cron.scheduler.tick`,
`cron.scheduler_provider.resolve_cron_scheduler`, `tools.process_registry.process_registry.completion_queue`,
`tools.process_registry_notifications.format_process_notification`, `tools.delegate_tool_registry`
(`list_active_subagents`, `interrupt_subagent`), `tools.approval_detection.detect_dangerous_command`,
`tools.mcp_tool_discovery` (`register_mcp_servers`, `get_mcp_status`), `tools.skills_sync.sync_skills`,
`tools.skills_tool.skills_list`, `tools.registry.registry` (entries, `check_fn`), plugin hook `subagent_start`.
Code executed through `execute_code` calls tools via `model_tools.handle_function_call` with the parent task id, so
Verdell's `pre_tool_call` gate applies to those calls too.

## Findings from creative production on Hermes (2026-09-14)

### F-9 — MCP image results reach the model as `MEDIA:<path>` text (behaviour)

- `tools/mcp_tool_handlers._render_content_blocks` caches image blocks and returns a path tag; the model never sees
  the pixels (e.g. Godot `screenshot_game`). Verdell's `verdell_look` reads those paths from the Hermes media cache
  (`cache/`, `image_cache/`, `browser_screenshots/`) and shows them to the member.

### F-10 — images for a text-mode model are described by auxiliary vision (configuration)

- A user turn with images on a model Hermes does not know to be vision-capable is routed through `vision_analyze`
  with auxiliary auto-detection (observed: it used the main provider; the chain could choose another). Verdell writes
  `providers.<p>.models.<model>.supports_vision: true` into its managed config for models Chris chose for the vision
  role or declared, so those models receive images natively and no other model describes them.

### F-11 — the multimodal tool-result envelope is downgraded for text-only models (behaviour)

- `_tool_result_content_for_active_model` replaces the envelope with `text_summary` when the active model does not
  support vision. Verdell's summary states plainly that the member has not seen the image.

### F-12 — MCP stdio servers are not closed when the host process exits (lifecycle)

- The Godot MCP bridge outlived a stopped Verdell briefly. Verdell now calls
  `tools.mcp_tool_lifecycle.shutdown_mcp_servers()` on shutdown.

### F-13 — a steer that arrives as a run ends is never read (behaviour)

- `AIAgent.steer` accepts text after the last tool boundary; the run completes without it. Verdell records such
  runtime messages and, when the run completes, resumes the work with them. Delivery reconciliation also looks at tool
  rows, where Hermes can fold a steer into a tool result.

### F-14 — seams added for creative production

`agent.image_routing` (`_lookup_supports_vision`, `_supports_vision_override`, `build_native_content_parts`),
`tools.vision_tools` (`_resize_image_for_vision`, `_EMBED_TARGET_BYTES`, `_EMBED_MAX_DIMENSION`,
`_profile_rejects_tool_media`), `tools.registry.ToolRegistry._normalize_handler_result` (envelope pass-through),
`tools.mcp_tool_content._cache_mcp_image_block`, `tools.mcp_tool_lifecycle.shutdown_mcp_servers`. All covered by
`tests/compat/test_seams.py`. Hermes core unchanged.

## Update 2026-12-01: v0.21.2 → v0.23.5

Full test log: `docs/HERMES_UPDATE_v0.23.5.log`. Seam fix: the image embed size now comes from `tools.vision_tools_history_budget.resolve_embed_target_bytes()` (the old `_EMBED_TARGET_BYTES` constant is gone). Hermes now rejects tool arguments the tool schema does not list ("The tool was NOT invoked"); one scripted test sent an unlisted `media_type`.
