# One project, from anywhere

Desktop and phone are two windows into the same Verdell. A project keeps the same things whichever device Chris
uses:

- its conversation;
- its Brain, Canon and Needs You;
- its materials and evidence;
- its members and agents.

This document covers the backend the phone uses: the project surface, how each turn picks a working system, and how
work started from the phone stays off Chris's monitors.

## The project surface (`application/project_surface.py`)

Three calls, for any client. There are no filesystem paths in any response: every text field is scrubbed.

| | |
|---|---|
| `GET /v1/surface/projects` | every project: name, systems, state line, working, how many Needs You (sorted by what needs Chris) |
| `GET /v1/projects/{id}/now` | "what matters right now" (details below) |
| `POST /v1/projects/{id}/say {text, materials, mode?, system?}` | the universal composer |
| `POST /v1/projects/{id}/act {action, target, text, materials}` | every decision on a card |

`now` returns:

- **state**: the Brain's latest state line;
- **settled**: Canon and decisions;
- **threads**;
- **working**: the activity, and for a room, the agents with their roles, states and findings;
- **needs_you**, in plain words;
- **proposal**: a plan waiting for an answer;
- **experiment**: an open Try It;
- **proof**: the latest evidence;
- **events**: the project's one conversation, with material chips, results (proof lines, actions) and evidence
  (captures);
- **next**: one useful next action.

`act` actions:

- on a plan: `approve`, `try`, `discard`, `adjust`;
- on an experiment or a result: `keep`, `keep_anyway`, `set_aside`, `here`, `show`, `put_back`,
  `bring_back_change`, `prove`, `stop`;
- `respond` (Needs You), `fresh_start`, `remember`, `bring_back` (bring what Remember found into this session).

Every call goes to the same services the desktop uses: LAB, the Collective, the Brain, Materials, attention.

### Needs You in plain words

`ProjectSurface.plain` turns an attention item into a project decision: a question, the choices (one marked
primary), and the raw request behind **Details**.

| What the machinery asked | What Chris sees |
|---|---|
| Visible-window approval | "Ivo would like to show this on your desktop screen for a moment. It stays off-screen unless you say yes." — **Allow once** / **Keep it off-screen** |
| Command approval | "X wants to run something consequential: …" |
| Folder access | "Let X change files in “tmp”?" |
| Canon suggestion | "Make this true for the whole project? “…”" |

The gateway inbox carries the same wording, with `href: verdell/project/<id>`. A push notification can open the
right project.

## Each turn picks its working system (`ProjectSurface.route`)

The project is the durable centre. For a project worked in both systems, each turn goes to the system it is for,
checked in this order:

1. An explicit choice: the `system` field, or the words "in LAB" or "in the Collective".
2. Work already under way: a running LAB turn (the words steer it), an open experiment, or a plan waiting for an
   answer.
3. A team asked for ("have Iris and Haiku work it out"). This goes to the Agent Room.
4. A member addressed by name ("Iris, look at this"). The member answers as themselves, with their own grant.
5. The words themselves:
   - a change, an experiment, Show Me, or anything about code, files, tests or the build goes to LAB;
   - direction, taste, story and conversation go to the Collective.

The answer says which system and why. A single-system project always uses its own system.

## Phone work stays off the monitors: origin follows the lineage (`presence.py`)

The mobile gateway stamps every Verdell request it forwards with `X-Verdell-Client: mobile`, replacing anything the
phone sent. Safety follows the lineage of the work, not the project:

- **A request** sets `presence.CLIENT` for its duration.
- **Every launch** gets an origin, with this precedence: the running work that launched it (`presence.ORIGIN`, set
  around every Verdell tool call), else the request, else the turn it belongs to (for steps Verdell takes on its
  own, such as a repair round or a verdict question). The origin lands on the `LaunchPlan` and on the runtime
  `ExecutionBinding`, for the whole segment.
- **LAB**
  - It records the origin on the turn (`context.client`) and wraps each turn launch and room-agent launch in it.
  - A plan approved from the phone, an experiment tried or shown from the phone, and every agent of a room the
    phone started are all phone work.
  - Show Me pressed at the desk on the same experiment is desk work.
- **`verdell.screen`** reads only `binding.origin`, plus background kinds:
  - phone work never opens anything on Chris's monitors and never drives the desktop;
  - a real-screen request raises a Needs You ("Only if you are at the workstation…") and carries on off-screen;
  - Verdell's off-screen display, VERDELL-STUDIO, stays open to all work.

Where Chris last acted on a project (`presence.mark`) is kept for display only. It never changes permissions or
screen behaviour.

## The Collective, the same as LAB

- **Attachments.** The desktop Collective composer uses the shared material components:
  - files become project materials the moment they are dropped, picked or pasted;
  - "From the project…" attaches an existing material;
  - `file_ids` on a message are handed to whoever answers, exactly as in LAB.
  - The message keeps Chris's own words and shows material chips.
- **Member names.** The Collective's conversation view names the member who answered (Iris Vale, Ivo Mercer), as
  LAB does.

## Show Me claims only what it captured

A Show Me that says "Shown" without filing captures in that turn is asked once to capture and file fresh evidence. If
it still files none, it is recorded as not shown ("no captures were filed this time"). An earlier capture is never
presented as current.
