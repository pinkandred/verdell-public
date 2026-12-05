# Verdell Home

Home is where Verdell opens. It answers three questions: what needs Chris, what is already moving, and what he
should do next. It is a view over the project state that already exists. It keeps no tasks, executions or project
state of its own, and it calls no model to load.

Code: `src/verdell/home/` (`service.py` for the view and Resume, `intent.py` for the universal input). HTTP:
`application/home_http.py`. UI: `ui/src/components/home/HomeView.tsx`.

## Sections

**Now.** One action.

- Every project's own focus (`steering/focus.py`) proposes its candidates, with the usual deterministic weights:
  - Needs You
  - a LAB plan waiting
  - an experiment waiting
  - a failing proof
  - a blocked or next objective piece
  - threads
- Everything that needs Chris is one class, ordered by what it blocks, just as Needs You is.
- Ties are broken by momentum.
- Only something at the objective-step level or above (weight 60 or more) can be *the* next thing. If nothing
  qualifies, Home says "No single thing is blocking you right now." and offers the likely resume point.
- No deadline or urgency is ever invented.

**Needs You.** Only decisions Verdell cannot make without Chris:

- open attention items that ask for him
- a Collective proposal or concept awaiting his reaction
- a LAB plan waiting for a go-ahead
- a provider fallback that needs his answer (Slice 12)

Items are sorted by what they block: approvals and access first, then plans, then decisions, credentials and
concepts, then Canon, then completion confirmations.

Each item keeps its project, system and answer route. Answering from Home (`POST /v1/home/answer`) calls the same
backend as inside the project, so the item answered is the same record.

**In Motion.** Work that is running, proving, repairing or under review. It also includes an experiment ready to
look at, a provider wait that does not need Chris, and running Collective work. Finished work moves to Recently.

**Projects.** One line each:

- what the project is about (its objective, or its state line)
- what is happening
- whether it needs Chris
- what is next

Momentum (`needs_you` / `active` / `recent` / `quiet`) comes from the project's last meaningful activity and how
many of the last seven days had real work. It only orders projects; it is never shown as a score. In attention mode,
quiet projects collapse to a count.

**Recently.** Time Machine events worth knowing, since the previous visit.

- **Included:** decisions, proven or accepted work, kept or set-aside experiments, restores, practices, objective
  changes, and provider fallbacks that changed who did the work.
- **Excluded:** requests, questions, bookkeeping, access, and retries.
- A new visit starts after 30 minutes away, and shows only what happened since the previous one.

**Resume.** At most three lines:

- the project and what Chris was doing
- the latest thing that worked there
- what is next

The project is where he was last meaningfully active. Waiting questions elsewhere do not count as "where he was".

## Universal input (`POST /v1/home/say`)

Explicit words decide, in this order:

1. **open**
2. **history:** goes to that project's Time Machine, or to the cross-project Recently if no project is named
3. **resume:** "Continue Verdell", "where was I", "continue what I was doing"
4. **next:** "What should I work on?"
5. **remember:** adds a thread to that project's Brain
6. **work:** goes through `ProjectSurface.say`, which chooses LAB or the Collective per turn, addresses members by
   name, and honours a model named in the words

The project comes from its name, from a distinctive first word of its name, or from a member who works on only one
project. If Verdell cannot tell, it asks one short question. Jev's `home_project` decision is asked in shadow only,
for calibration.

## State

One settings entry, `home:state`, holds `seen_at` (the last Home load) and `visit_since` (where the current visit's
Recently window starts).

## Boundaries

Home reads each project's summary facts only. No project's Brain, materials or conversation reaches another
project. Responses are scrubbed of filesystem paths.
