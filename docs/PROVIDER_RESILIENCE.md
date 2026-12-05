# Provider resilience

Verdell keeps work moving when a provider or model is temporarily unavailable, without Chris routing it by hand.

Code lives in `src/verdell/resilience/`. LAB applies it per turn (`lab/fallback.py`). The work service applies it
to background pieces, tasks and conversations (`work.py`).

## What kind of failure it was (`failures.py`)

Each failed run is turned into one `ProviderFailure`. It records:

- the class
- the account and model
- the HTTP status
- whether a retry can help
- the recovery time or reset time, when known
- whether it is about auth, quota or capability
- whether only Chris can fix it
- whether a fallback is allowed
- a short summary Verdell builds itself

The raw text is redacted and kept only in `route_failures`. Clients never see it.

| Class | Typical source | Retry | Health state |
|---|---|---|---|
| `rate_limited` | 429, throttling | once, if the wait is ≤ 30 s (honours Retry-After) | rate-limited until Retry-After / 2 min |
| `quota_exhausted` | weekly/5-hour/usage limit, 402, credits | never | until the reset, else 6 h |
| `provider_auth` | 401/403 on a **subscription** account (nothing Chris configured was sent) | never | auth-failed 20 min |
| `auth_expired` | expired OAuth / "run /login" | never | auth-failed; Chris signs in again |
| `credential_invalid` | 401/403 on a key Chris configured | never | auth-failed; Needs You to fix the key |
| `model_unavailable` | 404, unknown/retired model | never | that model only, 1 h |
| `provider_outage` | 5xx, overloaded, incident | once, after a pause | unavailable 10 min |
| `timeout` / `network` | timeouts, DNS, resets | one short retry | degraded (does not block) |
| `malformed_response` | unreadable stream | once | degraded |
| `capability_unsupported`, `context_overflow` | "does not support tools", context too long | never | none; pick a capable route |
| `content_policy`, `cancelled`, `budget`, `unknown` | not the provider's problem | the usual ladder applies | none |

Provider-specific readers exist only where the wording needs one:

- **Codex:** usage limits, and the broken-session 401.
- **Claude Code:** weekly and 5-hour walls, with the `usage limit reached|<epoch>` reset; expired OAuth.
- **OpenRouter:** an upstream 429 versus a 402 on credits.

Hermes' own verdict (`failure_reason`) is used when the text is bare. A 400 bad request counts as the request's
problem, not the provider's.

### The Codex 401 incident

The ChatGPT-authenticated Codex backend answered `401 Incorrect API key provided: sk-svcac…` while no API key was
configured at all. Verdell classifies this as `provider_auth` and says:

> Codex's own sign-in is failing on the provider's side; nothing in your setup needs changing.

It then marks Codex auth-failed for 20 minutes and continues on a configured fallback. It never raises "configure
an API key".

## What to do about it (`planner.py`)

The planner is deterministic. Its inputs are the failure, the preferred route, how that route was chosen, the
quality and capabilities the task needs, the attempts so far, Chris's preferences, and the candidate routes. The
possible actions:

- **retry**: same route, bounded (see the table).
- **fallback**: continue on another route now.
- **ask**: offer the best fallback and wait.
- **wait**: nothing acceptable; the work waits and Verdell says why.
- **stop**: not a provider problem, or the cap is reached; the caller's usual handling applies.

Hard caps: 4 attempts per task (the first run, retries and fallbacks all count), and 2 fallbacks.

### Where candidates come from (`service.py`)

Candidates come from configuration only, in this order:

1. Chris's standing rule for the failing name.
2. The fallback stored on the route's policy (`route_policies.fallback_account` / `fallback_model`).
3. The other configured role routes.

Each candidate goes through the same resolver checks as any launch.

- **Strength** is the tier the route is configured for: `worker` light, `conversation` / `planning` / `reviewer`
  standard, `reasoning` deep. No provider is ranked by name.
- **Cost:** a metered API account counts as meaningfully dearer than a subscription or local model. One tier up on
  the same kind of account does not.
- **Capability facts:** tool calling (with a small list of known non-tool models), vision (declared, or native per
  Hermes), and long context. Extra facts can be declared per account or model.

### Who decides

| How the route was chosen | On failure |
|---|---|
| Automatic | Continue automatically when an equivalent, capable, not-costlier route exists (`mode: auto`) |
| "Use Claude" (named) | Ask first, unless Chris's standing rule covers it |
| "Claude only" / "no fallback" | Never substitute; the work waits (Needs You) |
| A Collective member's own model | Ask: changing it changes who is speaking |

Two more rules hold whatever the route:

- A task that needs a deep route is never silently moved to a weaker one. Chris is asked to choose or wait.
- A small task may use a cheaper configured fallback without asking.

## Preferences (`preferences.py`)

Chris can set these in Settings, in LAB words, or through `PUT /v1/fallback {"text": …}`.

- **mode**: `auto` (default), `ask` or `off`.
- **rules**: "From now on, if Claude is unavailable, just use Codex."
- **never**: "Never fall back to Grok automatically."
- **ask_costlier**: on by default. "Ask me before switching to a more expensive model."
- **allow_openrouter**: whether OpenRouter may be a fallback.

## Provider health (`health.py`)

Health is evidence-based and expires. It is stored in `route_health`, per account, or per model for model-level
failures. A successful run clears it at once. Nothing is probed or polled.

Preflight means Verdell checks health before launching. A route known to be down is not called; the task starts on
the fallback, asks, or waits.

**Recovery:** a turn keeps its fallback until it ends, including its repair runs. A provider that recovers mid-task
is used again from the next task on. Nothing is sticky unless Chris sets a rule.

## Continuity and partial work

In LAB, the fallback takes over **the same turn**, in the same folder or experiment copy, and in a fresh runtime
session. Its message is rebuilt from Verdell's records:

- the request, or the approved plan
- the files already changed, which are kept and must not be redone or reverted
- how far the work got

The launch prompt still carries the Brain, practices, proof rules and materials. Provider session state is never
copied across.

Background work continues in its execution on a new segment and route. That keeps its Hermes transcript, which is
Verdell's own record, not the provider's.

If a reviewer's provider fails, the change stands with that fact stated. Say "review it" to try another reviewer.

## What Chris sees

- One line, or one question, in the thread. With ADHD mode on it is shorter, for example:
  - "Codex is down, so I continued with Claude."
  - "Codex is down. I can continue this with Claude. Continue?"
- Turns wait in `waiting_fallback` (asking) or `waiting_provider`. Chris can answer "continue" / "use X" / "wait" /
  "try again", use the buttons, or answer in Needs You.
- **Needs You** appears only when a person is required: the offer, "only" that model, nothing capable is connected,
  fallback is off, or a credential needs repair.
- **Details** ("How this was done") shows the preferred route, what failed, the fallback, the reason and who chose it.

## Record

- `route_outcomes` gains these columns: `preferred_route`, `failure_class`, `retries`, `fallback_route`,
  `fallback_by`, `fallback_ok`, `approval`. Rows are per project. There is no global ranking of providers.
- **Time Machine** gets `provider.fallback` when work moves, and `provider.unavailable` when it waits on quota, auth
  or an outage. Retries are never recorded there.
- **Jev** gets `fallback_choice`: shadow only, asked only after code has fixed the candidate set, and labelled by
  whether the chosen fallback worked. Fallback never depends on Jev.
