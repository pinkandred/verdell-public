# Unattended and scheduled project work

Chris says what he wants and leaves, for example:

- "Run the tests tonight and tell me if anything broke."
- "When Claude is available again, continue this."
- "Every Friday, summarize what changed."

Verdell acts at the right moment, inside the project, with only the authority those words gave.

Code: `src/verdell/unattended/`:

- `timing.py`: reading times and computing the next occurrence.
- `language.py`: what the words ask for.
- `service.py`: records, the ticker, the runners and the controls.

HTTP: `application/unattended_http.py`.

## The record (`app_unattended`, migration namespace `unattended` v1)

One row per scheduled intent:

- the project, and Chris's words;
- the action: `check`, `summary`, `resume` or `work`;
- the scope: `read`, `continue`, `repair` or `change`;
- the trigger: a time or repeat, and/or a condition;
- the stop condition: `until` passes, or a run count;
- the target: a turn, the open experiment, the provider it waits on;
- a label in Chris's own words, and whether to tell him (`failures` / `always` / `never`);
- state, next time, runs, consecutive failures, the claim lock, and the last result.

`app_unattended_runs` keeps each run's outcome and one-line summary.

No prompt is stored. When an intent fires, the context is rebuilt from the project as it is then, through the same
LAB paths as interactive work: Brain, Canon, the project's practices, reusable techniques, materials, proof and
checkpoints.

Member schedules created by the `verdell_schedule` tool (Hermes cron, `app_schedules`) are unchanged, and they are
not migrated. Reading is unified: `Unattended.everything()` lists both kinds, each exactly once and each with only the
controls its own scheduler supports. It feeds "What do I have scheduled?", `GET /v1/unattended`, Home's Scheduled count
and disclosure, and a project's Scheduled section. The UI sends a Hermes item's pause, resume and delete to
`/v1/schedules`. Project intents
are Verdell's own, because they must also wait on conditions (provider health, a clean branch, a file, a proof),
which a clock cannot see.

## Words

Times are read deterministically. Default dayparts:

| Words | Time |
|---|---|
| morning | 8 AM |
| afternoon | 2 PM |
| evening | 7 PM |
| tonight | 10 PM |
| overnight | 2 AM |
| a weekday on its own | 9 AM |

Explicit times, "in two hours", "every Friday", "every morning" and "every N hours" (never more often than hourly)
are read as said. A time that matters and could mean two things ("at 8") is asked once. Chris's words are kept for
display.

| Words | Action | Scope |
|---|---|---|
| run / check / test / prove … | check (the project's proof) | read: never changes files |
| … and fix simple failures | check, then one LAB change for what failed | repair |
| summarize / recap / what changed | summary (from the Time Machine) | read |
| continue / finish / resume this | resume the unfinished turn | continue |
| work on / implement / build / add … | an ordinary LAB turn (shaped as usual: a plan stops for approval) | change |

Conditions:

- "when Claude is available again / comes back" (provider health)
- "until it passes"
- "when the branch is clean"
- "when X.md exists"
- "after the current work finishes"

Controls:

- "What do I have scheduled?"
- "Stop checking the tests" / "Pause the Friday summary" / "Resume the Friday summary"
- "Why is this waiting?"
- "When will this run again?"
- "What did you do while I was away?"

These work in LAB, the Collective and on Home. Words that sound like later but name no time ("later") are normal
work now, and Jev's `schedule_intent` is asked about them in shadow only.

## Firing

The served app runs a Verdell ticker every 30 seconds. `tick(now)` claims due intents with an atomic state change
(`active` → `running`), so each intent has at most one run at a time. Tests drive it with a fake clock. Unattended
work can be switched off (`PUT /v1/unattended/settings {enabled: false}`).

Conditions are cheap facts, never a model call:

- **Provider health:** the account the work actually waits on. Verdell looks again at the provider's own reset time
  when one is known.
- **Git status**, **file existence**, **a turn's state**.
- **A proof run**, on the requested cadence only.

A condition that is not met is rescheduled quietly; it is not a Time Machine event.

## Stops, caps and missed runs

**Stops.** An intent stops when:

- its condition comes true, or it runs "until it passes" and it passes;
- a one-time run is done, or its run count is used up;
- Chris cancels it;
- the project or its folder is gone;
- a watch reaches two weeks without coming true.

**Caps.** Three consecutive failed runs pause the intent and raise one Needs You item. A check that finds failing
tests is a result, not a failed run. The same failure is reported once, not every morning.

**Missed runs.**

- A one-time intent runs once when Verdell returns.
- A repeating intent runs once and continues from now; missed occurrences are never replayed.
- A summary covers the whole gap.

**Restart.** An interrupted read-only run runs again. An interrupted change is never repeated blind: it waits for
Chris.

## Safety

Scheduled permission is not unlimited permission.

- A check never changes files and never repairs.
- A repair happens only when the words said "fix".
- Changes are ordinary LAB turns: checkpointed first, proven with the project's own proof, repaired at most as LAB
  always does, and reversible.
- A plan that needs approval, an approval or access request, or a provider wait that needs Chris stops the branch
  and asks once (the plan itself is the Needs You item). When Chris decides, the intent follows the turn to the end.
- A mutating run waits while Chris is working in LAB on the project, or while another unattended change holds it.
  Read-only checks may run side by side.
- Provider failures during scheduled work go through Slice 12 resilience. A turn left waiting for a provider becomes
  a provider-health watch that continues that turn when the provider is back. If a fallback already finished the
  work, the intent does not run it again.

## Results

Results are quiet.

- A passing check is one Time Machine line ("Overnight tests passed."), which Home's Recently may show.
- A failure is one Needs You item, with "fix it" (Chris's word then authorizes one LAB change) or "dismiss".
- A Friday summary is one message in the project conversation, built from its own history. If nothing changed,
  nothing is written.

Routine checks never create practices. Scheduled LAB work uses and teaches Practice Memory exactly as interactive work
does.

## Home and history

- **In Motion:** running work, work waiting on a condition, and anything due within a day.
- A **SCHEDULED · N** disclosure lists everything scheduled. Now never promotes a future task.
- "What did you do while I was away?" lists the meaningful unattended results since the last visit, and what needs
  Chris. In attention mode it gives at most three lines.
- **Time Machine events:**
  - `scheduled.created`, `scheduled.ran`, `scheduled.resumed`, `scheduled.blocked`, `scheduled.completed`,
    `scheduled.cancelled`, `scheduled.expired`;
  - never a poll.

## API

- `GET /v1/unattended?project_id=`
- `POST /v1/unattended {project_id, text}`: the same words.
- `GET /v1/unattended/{id}`
- `PATCH /v1/unattended/{id} {action: pause|resume|cancel|run_now}`
- `GET /v1/unattended/away?since=`
- `PUT /v1/unattended/settings {enabled, continue_approved}`
