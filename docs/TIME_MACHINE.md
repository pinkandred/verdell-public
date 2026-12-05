# Project Time Machine

Verdell knows what a project knows now (the Brain, Practice Memory, Canon, materials). The Time Machine adds how it
got there: what changed, why, what was tried before, what was true at an earlier point, and where a material came
from. It can also put code back to an earlier point, safely.

**The law.** History is immutable. The present may adopt an old state. A restore is a new, present-day event. It
changes files only. Brain, Canon, decisions and Practice Memory stay as they are now. Making an old decision current
again is a new decision that Chris makes explicitly.

It is not a chat browser, a Git GUI, an activity log or an audit dashboard.

## Where history comes from

Authoritative records stay where they already live. The history index points at them.

| Record | Where | What it can prove | Kept how |
|---|---|---|---|
| Knowledge (decisions, constraints, state, threads, …) | `proj_brain_memory` | what was known, and which version replaced which (`replaces`) | versioned; status overwritten in place |
| Practices | `proj_practices` | a method, its versions (`replaces`/`replaced_by`), rejected ways (`avoid`), evidence | versioned; status overwritten in place |
| Canon | `proj_canon` | accepted truth | status and wording overwritten in place |
| Evidence (proof, Show Me, reviews) | `proj_evidence` | what was shown or proven, when | immutable |
| Materials | `art_artifacts`, `art_provenance`, `art_materials`, `art_material_links` | who made a file, in which execution and turn, what replaced it | artifacts immutable; links append-only |
| LAB turns, Agent Room | `proj_lab_turns`, `proj_lab_agents` | what Chris asked, the checkpoint before it, files changed, proof, the member's report | state overwritten in place |
| Checkpoints | git refs `refs/verdell/checkpoints/<ms>-<sha>` | the exact folder at a moment | immutable |
| Sessions and archive | `proj_sessions`, `proj_session_archive` (FTS) | what was said, verbatim | immutable once archived |
| Needs You | `app_attention` | what was asked and answered, and when (`created_at`, `resolved_at`) | resolved in place, with both times kept |
| Executions | `exec_executions`, `exec_segments` | who ran the work, and on which model | state overwritten in place |

**The gap.** Every status change above is written over in place. A memory or practice set aside, Canon accepted or
retired, work proven or put back, an experiment kept, the objective changed: each left only a mutable `updated_at`.
Keeping an experiment also overwrote the turn's checkpoint.

## The history index (`src/verdell/history/events.py`)

`proj_events` is append-only. SQLite triggers refuse UPDATE and DELETE. Each row holds:

- project, `at` (the authoritative time), `seq` (the order it was recorded in);
- kind and weight (2 headline, 1 ordinary, 0 detail);
- actor and system;
- the authoritative record (`ref_kind`, `ref_id`) and what it replaced (`supersedes`);
- related ids (turn, execution, session, checkpoint before and after, files, materials);
- a one-line summary with any workstation path reduced to a file name;
- `precision`.

Nothing else is copied. There is no body, file, transcript or proof output. `proj_event_index` (FTS5) makes events
searchable.

**Capture.** Each store appends its event in the same transaction as the write it describes:

- Brain memory: added, replaced, corrected, set aside, brought back, pinned.
- Practices: captured, improved, corrected, what not to do, set aside, superseded, reinforced.
- Canon: proposed, accepted, rejected, retired, edited.
- Evidence: proof, shown, review.
- Materials: added, new version, state changes.
- Needs You: raised, answered.
- Sessions: Fresh Start, consolidation.
- LAB turns: requested, proven or unproven, plan approved, kept, set aside, put back, brought back.
- Agent Room: a member's or model's contribution.
- Focus: the objective.

Time Machine restores record `restore.performed` and `restore.undone`. Helper calls, tool events and routing
telemetry are not history.

**Records older than the index** are indexed once per project (`history/backfill.py`). A creation time is immutable,
so it is exact. A status change from before the index is known only from `updated_at`, so it is marked
`approximate`, and answers say so.

**Code after a change.** When LAB work lands in the real folder, the resulting tree is pinned as a checkpoint
(`after_checkpoint`). That makes "the version that change produced" restorable, and not only "before this change".

## Asking (`src/verdell/history/service.py`)

`TimeMachine.ask(project, question)` reads the question with deterministic rules. It picks the intent and the time
window (`history/when.py`: yesterday, last Tuesday, since this morning, 3 days ago, dates). It takes the subject as the
question's salient words.

| Intent | Answer |
|---|---|
| **what changed** | Events that share at least half the subject's words, told as one line per piece of work (request, result, evidence together). Nothing matches: "Nothing in this project's history mentions X." |
| **why** | The chain in time order: request, problem, decision, implementation, proof, correction. Reasons come only from fields that hold one: a memory's `why`, a practice's `why` and `because`, a request or answer whose own words give a reason. Reasons lead one step back to the problem they name. If none is recorded, an archived session is searched for the rationale; a found passage is cited as a passage, not as chat to browse. Otherwise the answer is "The reason was not recorded." |
| **before** | A practice's version chain (`replaces`), with when each version was current, the evidence each added, and what was rejected and why. Superseded knowledge next. Otherwise experiments set aside and work that was put back. |
| **when** | The first version where the subject was true, what it replaced, and the evidence that came with it. |
| **what was true at T** | A snapshot (below). |
| **material** | Who made it, in which execution and turn, what was asked, the project as it stood then, what it supports, what replaced it. |
| **what did X say** | Agent Room contributions, optionally before an approval. |
| **restore** | See below. |

**Synthesis.** A "why" with at least three records of at least two kinds may be phrased by the planning route. The
model receives only the records, each with its id. Its answer is used only when every id it cites is one it was
given. Otherwise the deterministic answer stands.

**How do you know?** Every answer carries `provenance`: each supporting record (kind, id, label, time, precision),
the checkpoints before and after, the execution, and any archived passage. No chain of thought and no paths.

**Permissions.** Whoever asks, history never grants access. An event about a material the asker may not read is left
out, and materials are removed from the refs of anything else. The project boundary is absolute.

**Attention mode.** Answers are at most two sentences. The three most important events come first; the rest show as
a count. One next step, when there is one.

## Snapshots

`snapshot(project, T)` rebuilds each category separately:

- **Knowledge, practices, Canon.** Current at T means created by then, not replaced by a version created by then, and
  left active by the last status event at or before T. A status known only approximately adds a caveat. Canon keeps
  no versions, so wording edited after T is flagged.
- **Evidence, proof, materials, Needs You open at T.** Rebuilt from their immutable times.
- **Session and objective.** Taken from the session that spans T, and from the objective's history.
- **Code.** The checkpoint after the last recorded change at or before T. It is exact as of that checkpoint; hand
  edits made between it and T were never captured, and the answer says so.

Today's Brain is never shown next to an old checkpoint.

## Putting code back (`src/verdell/history/restore.py`)

"Put the code back to before the landing change", "the version that produced this screenshot", "before Iris
reviewed it", "as it was yesterday".

1. **Resolve** from provenance: the changes whose records match, the checkpoint taken just before (or after), the Show
   Me turn that made a capture. Several fit equally: a Needs You question with the options, never a guess ("the
   second one" answers it, in Needs You or in the composer).
2. **Plan**:
   - every file that would change and how, and the diff;
   - uncommitted files, and work no checkpoint has seen, with the files it would overwrite named;
   - the proof that will run;
   - the knowledge note.

   Nothing changes yet.
3. **Confirm**:
   - refused while work runs;
   - refused if the folder changed since the plan;
   - refused over unseen work unless "restore anyway".

   Then `repo.restore`:
   - checkpoints the current state first;
   - restores only the files that differ;
   - leaves HEAD, branch and index alone.
4. **After.** The project's proof runs and is recorded as evidence of the restore. `restore.performed` is appended.
5. **Undo.** `restore.undone` puts back the checkpoint taken first, and is itself reversible.

## Jev

`history_intent` is capped at shadow. It is asked only when the rule's reading is ambiguous and is recorded for
calibration. Truth, time and order, checkpoint resolution, permissions, restore safety and proof stay with records
and code.

## Surfaces

- **API**: shared by every system.
  - `POST /v1/projects/{id}/history/ask {question, material_id}`
  - `GET /v1/projects/{id}/history` (meaningful timeline, `detail=true` for everything)
  - `GET /v1/projects/{id}/history/at?t=`
  - `GET /v1/history/events/{id}` (the record, provenance, related events, restorable points)
  - `GET /v1/materials/{id}/history`
  - `POST /v1/projects/{id}/history/restore {text | event_id+which, material_id}`
  - `POST /v1/history/restore/{plan}/confirm {accept_risk}`
  - `POST /v1/history/events/{id}/undo`
- **LAB composer**: unmistakable history phrasing only. For example "what changed with …", "why did we …", "what did
  we try before …", "when did …", "what was true …", "what did Iris say …", "put the code back …". These are
  answered from records, with no agent run. "Go ahead" confirms a plan that was just shown. "Why is price() so
  simple?" still goes to whoever reads the code.
- **UI**: a quiet History section in the shared Brain view (LAB and the Collective). It has a question box, answers
  first, and events you can open. "How do you know?" sits behind a disclosure. A restore card shows exactly what
  changes and has an undo.

## Not in this slice

- A Git browser or commit graph.
- An execution or tool-event log.
- Answering history questions in the Collective composer; the Collective uses the Brain view and the API.
- Cross-project history.
- Canon wording versions (Canon is edited in place; edits are flagged).
- Exact status history for records older than the index.
- Calibration labels for `history_intent` beyond agreement with the rule.
