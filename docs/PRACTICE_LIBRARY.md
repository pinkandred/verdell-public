# Practice Library

Project Practice Memory answers *how does this project succeed?* The Practice Library answers *what has Verdell
learned about succeeding at this kind of problem?*

A project stays sovereign: its own practices are authoritative, and a library practice is advice. Code:
`src/verdell/brain/library.py`.

## The record (`app_practice_library`, migration namespace `practice_library` v1)

The library uses its own table, not a `scope` value in `proj_practices`. Every project query filters on
`project_id`, so a global row in the project table would be one missing filter away from appearing in a Brain view,
a history answer or a prompt. The library reuses the Practice shape instead of copying it:

- `title`
- `body`: situation, method, why, applies_when, prerequisites, pitfalls, avoid
- `triggers`
- `strength`: the same facts as a project practice, plus `reused_across_projects`
- `status`: active, superseded or retired
- `pinned`
- `replaces` / `replaced_by`

It adds:

- `families`: task-family labels.
- `applicability`: `works_for` (the task words of successful reuses) and `not_for` (limits learned from failures,
  or from the generalization's "not when").
- `sources`: `{project_id, practice_id, by, at}` for every contributing project practice.
- `evidence`: references (kind, project, execution), never content.

Other tables:

- `app_practice_library_index` (FTS5) for search.
- `app_practice_reuse`: each use in a receiving project and its outcome.

The library never stores files, materials, Canon, conversation or project facts.

## Promotion

| Path | Rule |
|---|---|
| Chris says so ("make this a general technique", "this should apply to other projects too", **Make reusable** in the Brain) | Promotes the project's latest current method, or the practice named in the API call. It skips the evidence bar and overrides an earlier "keep it here", but never the privacy check. "Remember this as a general technique" said at the moment of success carries the wish through the capture of that moment. |
| Automatic | Only when the synthesis flagged the practice as `reusable` (scope `reusable_candidate`), Chris did not keep it local, it has strong evidence (`repeated`, or two of proof / accepted / user-confirmed), and its text names no project. Checked when the practice is written and whenever it gains `repeated`. If uncertain, it stays local. |
| Chris keeps it ("keep this technique inside this project", "don't use this outside this project", **Keep it here**) | `scope = project_only`: never promoted automatically. A library entry that only this practice supports is retired; one with other sources just loses this one. |

Generalization is the one strong-model call (the planning route, `LIBRARY_PROMPT`). The model is told which names
belong to the project (its title, its members, its Canon titles) and writes the principle without them.

Code then rejects the result if it still names any project, member or Canon entry, a path, a colour hex or a pixel
size. Evidence and sources always come from the records, never from the model's answer.

## Duplicates

A new generalization that shares two trigger phrases with a current entry, or most of its words, is the same
technique. It is linked to that entry (another source, more evidence), not added a second time. No record is
destroyed; retirement and supersession are status changes.

## Retrieval

`ProjectBrain.practice_block` hands every system the project's own practices first. A library practice joins only
when all of these hold:

- it matches a trigger phrase outright;
- this project is not one of its sources (a source project has its own version);
- it is not excluded by a `not_for` limit;
- no local practice already covers the same kind of task;
- no local practice's "do not" contradicts it.

At most two library practices join, in their own section:

```
TRANSFERABLE PRACTICES (methods Verdell learned on other work; advice, not this project's knowledge. Adapt the
principle to this task; do not bring in anything specific from elsewhere. …)
```

The prompt never names the project the practice came from. Adapting the practice to the new task is the worker's
job, following that instruction; there is no extra model call. Superseded and retired entries are never used.

## Reuse outcomes

Every use in another project is recorded. When that work ends proven (LAB proof, including after its repair) or
accepted (Collective review):

- **Success:** the entry gains `reused_across_projects` and the task's words in `works_for`, and the technique
  becomes the receiving project's own practice (proven there, linked to the entry). Only then is it local knowledge;
  retrieval alone never makes it so. "Use what we learned about X here" adopts it explicitly.
- **Failure:** recorded as evidence, and the practice is kept. When the failed task has words that no success and
  nothing in the practice share (and there is evidence it works elsewhere), those words become a `not_for` limit,
  such as "evidence suggests it does not apply to work involving rigged, skeleton". Other task families are
  unaffected.

## Asking

"Do we know a good way to …?", "Have we learned anything about …?", "What has Verdell learned about …?" and "Show me
the reusable techniques we learned from this project" are answered without a model, in LAB, the Collective and on
Home. The answer covers this project's practices and the library, with provenance (where each was learned and where
it worked).

## Jev

`practice_transferability` is shadow-only. It is asked once per candidate after the gate has decided, and is recorded
for calibration. It never promotes, writes or changes a practice. Relevance and duplicate detection are
deterministic (trigger phrases and word overlap). `practice_worth` is unchanged.

## History and Home

Time Machine events:

- `practice.promoted` (in the source project)
- `practice.reused` and `practice.narrowed` (in the receiving project)
- `practice.retired`

Retrievals are never logged. Home's Recently shows only `practice.promoted`.

## API

- `GET /v1/practice-library?q=&project_id=&status=`
- `GET /v1/practice-library/{id}`
- `PATCH /v1/practice-library/{id} {pinned, status: active|retired}`
- `POST /v1/brain/practices/{id}/promote`
- `POST /v1/brain/practices/{id}/keep-local`
- `POST /v1/projects/{id}/practices/know {text}`

## UI

Brain → Practices:

- Each method has **Make reusable** or **Keep it here**.
- A quiet **Reusable techniques** section shows what was learned here, with all other reusable techniques behind a
  disclosure. Each entry shows when to use it, what it is not for, where it was learned, and where it worked or did
  not fit, with Pin and Retire.
