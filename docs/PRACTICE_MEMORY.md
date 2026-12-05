# Practice Memory

The Project Brain remembers **what a project knows**: decisions, Canon, constraints, state, threads, proof and
materials. Practice Memory remembers **how the project has learned to succeed**: the method that worked, when it
applies, what not to do and why, and the evidence that proved it.

It is a shared project capability. It lives in the Brain (`src/verdell/brain/practice.py`,
`practice_control.py`), and serves LAB, the Collective, members, Agent Room, craft specialists and the phone through
the same paths.

## Who decides what

| Decision | Made by |
|---|---|
| Is this event worth considering? Does this practice fit this task? | The **controller** (`PracticeController`). Deterministic rules decide in this build. Jev answers "is this a reusable method?" in the shadow (`PRACTICE_WORTH`, shadow-capped) for calibration. The controller is an interface, so a fast decision model can take over a decision once calibration shows it is better. |
| The lesson itself: method, applicability, pitfalls, what not to do, triggers, and add / improve / merge / nothing | A **capable model** through `runner.complete_once(role="planning")`, the project's planning route. It writes nothing when the gate says there is no candidate. |
| Records, evidence, provenance, status, supersession, pins, project boundary, and what an execution may see | **Code** (`PracticeService.apply` and the retrieval filters). Evidence and provenance come from the event, never from the model's words. |

## The record (`proj_practices`, Brain migration 2)

A separate table next to `proj_brain_memory` in the Brain's own migration namespace. A practice is structured,
where a memory is one sentence, and it needs its own search index (`proj_practice_index`, FTS5) and a use log
(`proj_practice_uses`). It uses the Brain's vocabulary: `status` is active, demoted (set aside) or superseded;
`pinned`; `replaces`, plus `replaced_by`.

- `kind`: `method`, or `avoid` (negative knowledge, with `related.replacement` pointing at the method that replaced
  the failed way).
- `title`.
- `body`:
  - situation, method (step by step), why, applies_when, prerequisites;
  - pitfalls[];
  - avoid[] (`do_not`, `because`);
  - proposed_refinements[] (on a pinned practice).
- `triggers`: 2–6 short phrases a future task would contain. The model writes them; the matcher uses them.
- `evidence`: references only. A proof or review evidence id, a session id, a user statement (conversation and
  message ids), or "repeated" (an execution that used the practice and succeeded). Never file contents.
- `strength`: a set of facts, never a score.

  | Fact | Meaning |
  |---|---|
  | `observed` | a session noticed it |
  | `proof_backed` | the project's proof passed |
  | `accepted` | Chris kept or accepted the result |
  | `user_confirmed` | Chris said it worked, or corrected it |
  | `repeated` | used again, and the work succeeded again |

- `source`: provenance, meaning the capture moment plus turn, session, execution, conversation, message ids,
  checkpoint, artifact, material ids, and files. Files are relative to the project, never workstation paths.
- `scope`: `project`; `reusable_candidate`, a technique the synthesis judged portable (it may become a reusable
  technique, see [PRACTICE_LIBRARY.md](PRACTICE_LIBRARY.md)); or `project_only`, which Chris kept in its project.

## Capture

Every moment goes through the same gate, then synthesis, then apply (in the background):

| Moment | Where |
|---|---|
| Proven LAB work reached the real folder (`proof`), or a kept experiment proved itself there (`keep`) | `LabService._verify` → `_practice_moment` |
| Chris accepted an output in the Collective, with the production method behind it (prompt, operation, workflow, engine, sheet layout) | `ProductService.review_artifact` → `_practice_moment` |
| Chris says it worked ("that worked", "that did it", "remember this technique"), in LAB, the Collective or the phone | `practices.hear` from `LabService._send`, `ProductService.say` and the Collective message route |
| Chris asks explicitly | `POST /v1/projects/{id}/practices/remember {text}` |
| Fresh Start or consolidation found a lesson the session proved | consolidation op `practice`, with the session and its evidence as sources |

The gate (`PracticeController.worth`):

- Chris's own statement always passes.
- Otherwise it needs a score of 2 or more, from these signals:
  - a repair after a failed proof: +2
  - a failed earlier approach: +2
  - kept or accepted: +1
  - the work names a method or a lesson: +2
  - a substantial change: +1
  - a production method: +1
- "Changed the button text, tests passed" scores 0, and no model is called.

Deduplication and evolution:

- The model sees the nearest current practices.
- An exact title twin becomes more evidence on the same record.
- `improve` or `merge` creates a new version that carries the old evidence. The old one becomes `superseded`, with
  `replaced_by` set.
- The old version's "do not" records follow it to the new version, or are superseded when the new version says
  them again.
- A pinned practice is never overwritten: the refinement is kept on it as `proposed_refinements`.
- Chris's correction is a new pinned version, and the old wording is kept as history.

## Retrieval

`PracticeService.for_task(project, task, execution_id)` is called from the prompt builders every system already
shares, before the worker starts:

- `ProjectBrain.context_block(task=…, execution_id=…)`, for LAB Verdell turns and Agent Room agents;
- `WorkService._project_block(task, execution_id)`, for Collective Verdell, members consulted directly (LAB or
  Collective), and craft specialists such as the sprite artist.

Matching:

- FTS5 finds candidates.
- The controller scores them:
  - a trigger phrase fully present in the task: strong;
  - most of a longer trigger ("reversible schema migration" in "users schema migration"): half, and needs support from what
    the practice is about;
  - word overlap alone: needs three words.
- "Write a schema migration that adds a phone column" fits a schema-migration practice. "Write a data export script"
  and "Change the settings icon tooltip" do not.
- Only current practices of this project are used. At most three reach a prompt, and a method's own do-not travels
  with it.

Each use is logged. When that work later proves or is accepted, the practice gains `repeated`.

The prompt section is terse:

```
PROVEN PROJECT PRACTICES (how this project has succeeded before, with its evidence. Use them when they fit. They
are not Canon: if what you see now contradicts one, say so rather than follow it.)
- <title>: <method> (Use when: …)
  Do not: … — <because>
  Evidence: accepted by Chris; proof passed; see <material, only if this execution may read it>
  Relevant because: this task matches “schema migration”
```

**Permissions.** A practice's lesson is project knowledge. The files behind it are named only when the execution
may read them (private and members-only materials are left out). The same slice fixed two older places that named
unreadable files to agents: the project-materials list in every prompt, and the Collective's anchor, reference and
recent-work lists.

## Remember, the Brain and the API

- **Remember.** `brain.remember` also returns `practices`. "Remember how we got those schema migrations
  working" finds the technique, with its evidence and materials, not just the old conversation. The phone gets
  this through the project surface.
- **The Brain view.** `practices` (current) and `practice_history`.
- **API:**

  | | |
  |---|---|
  | `GET /v1/projects/{id}/practices` | current practices and history |
  | `GET /v1/brain/practices/{id}` | one practice, with its history and use count |
  | `PATCH /v1/brain/practices/{id} {pinned, status, correction}` | pin, set aside (a method's do-nots go with it) or correct |
  | `POST /v1/projects/{id}/practices/remember` | capture "remember this technique" |

- **UI.** A quiet "Practices" section in the shared Brain view (LAB and the Collective alike):
  - the method first;
  - behind a disclosure: when to use it, why, don'ts, evidence, source material, earlier versions;
  - Pin / Correct / Set aside.

  Remember shows practices, with "Use now".

## Not yet

- The cross-project Practice Library is described in [PRACTICE_LIBRARY.md](PRACTICE_LIBRARY.md).
- Jev only shadows the gate. The matcher is deterministic.
- `repeated` counts successful reuse; it does not weaken a project practice whose reuse failed. Failures are
  logged in `proj_practice_uses`. (A reusable technique does learn from a failed reuse: it narrows where it applies.)
