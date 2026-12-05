# The runner: claude, codex and agy

Members work through the command line programs you are signed in to. Verdell starts the unmodified
binary headless for one execution. Hermes is not on this path.

| Piece | File |
|---|---|
| Runtime the app holds; one run = one program | `src/verdell/runtime/cli_backend.py` |
| Grant to tools, start command, event stream per program | `src/verdell/runtime/cli_adapters.py` |
| Verdell's MCP server (stdio shim) | `src/verdell/runtime/mcp_stdio.py` |
| Pre-tool hook (fails closed) | `src/verdell/runtime/gate_hook.py` |
| Loopback door to the running app | `src/verdell/runtime/gateway.py` |

A route uses `api_mode="cli"` with provider `claude-cli`, `codex-cli` or `agy-cli`.

Every execution with a grant is offered `verdell_canon` (read and propose, by grant), `verdell_handbook` and
`verdell_needs_you`, plus the Verdell tools its capabilities name.

## How a grant holds each program

- **claude:** only the granted built-in tools exist; the hook applies Verdell's folder and command rules.
- **agy:** the hook refuses any tool outside the grant and applies the same rules. A tool that finishes without
  the hook having been asked stops the run.
- **codex:** it has no per-tool list. The grant becomes its sandbox (read-only or workspace-write, with the
  granted writable folders and without the temporary folders) and its web switch. So a codex member without
  `commands` can still run read-only shell commands, and codex can read any file on the machine.

## Limits

- A headless run takes no guidance mid-run; a steer is recorded as failed and guidance reaches the next segment.
- Routes with another `api_mode` still use the in-process Hermes adapter, which `VerdellRuntime` extends. Cron,
  skills and image generation still come from it. No member route in the example pack uses it.

## Proof

`scripts/prove_runner.py` runs one real job per program (spends a little of each subscription) and prints what
each run produced.
