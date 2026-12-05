# Project Materials

Project materials are the files a project exchanges, in both directions: what Chris brings (images, video, audio,
PDFs, HTML prototypes, archives, Godot files, 3D models, any safe file), what agents and members make, what Show Me
captures, what image backends produce. A material is a durable project object, not a chat attachment. It has a
project, a real file, provenance, a type detected from its bytes, a role, a state and access. Every working system
(the Collective, LAB), every agent and member, and every client (the desktop UI now, the phone later) sees the same
records.

## One store, not two

A material is an artifact in the existing ledger (`art_artifacts`, `art_provenance`, `art_relations`,
`art_status_events`) whose bytes sit in the content-addressed store (`<data>/content/sha256/…`). `art_materials`
adds what the project needs in order to exchange it:

- a safe name and the original name
- a role and a state
- access
- what detection found (type family, a type the sender got wrong, "this is a program")
- where it came from in project terms (the turn, the device)
- which material it replaces

`art_material_links` records every hand-over:

- attached to a message
- given to an execution
- produced by a turn
- reviewed (with the reviewer's note)
- placed into a workspace (with the path)
- remembered (a Brain memory or a Canon entry points at it)
- refused

Nothing else stores material:

- **Show Me** still captures into its per-turn evidence folder, which is working space. What it files with
  `verdell_artifact_submit` becomes material with role `evidence`, tied to its turn.
- **Collective uploads** (`/library/upload`) go through the material layer, so they are no longer copied into a
  `from-chris` folder.
- **Artifacts that already existed** become materials the first time they are listed. Show Me captures from earlier
  slices were adopted this way, as evidence.

Each material answers these questions:

| Question | Where |
|---|---|
| What is it? | `name`, `media_type`, `family` (detected from its bytes) |
| Which project owns it? | `project_id` (the ledger row) |
| Where is the real file? | the content hash in the content store; clients get `urls`, never a path |
| Who or what made it? | `by` (Chris, Verdell, a member), `origin` (upload, agent, replace) |
| Which turn, task or execution made it? | `made_in.turn_id`, `made_in.execution_id` |
| When? | `created_at` |
| What role does it serve? | `reference`, `source`, `deliverable`, `evidence`, `generated`, `working` (temporary), `asset` |
| Who may have it? | `access`: the project (default), named members, or private (Chris only); optionally one system |
| Is it still current? | `state`: `current`, `accepted` (from review), `superseded` (a newer version exists), `temporary`, `set_aside` |

## Safety

- **Names.** The last path part only. Control and separator characters are removed, as are leading dots and
  reserved device names. The extension is kept and the name is capped at 120 characters, so `../../etc/passwd`
  becomes `passwd`.
- **Types.** Magic bytes decide: PNG, JPEG, GIF, WebP, HEIC and AVIF; MP4, MOV, WebM and AVI; MP3, WAV, OGG, FLAC
  and M4A; PDF; ZIP and the Office formats; gzip, tar and 7z; GLB and FBX; Godot packs and resources; SVG, HTML and
  text. The declared MIME type is only a hint. A disagreement is kept on the material ("sent as text/html, but the
  bytes are image/png"). Native executables and scripts that start with an interpreter line are flagged as programs.
- **Serving.** The content endpoint always sends `X-Content-Type-Options: nosniff`.
  - HTML, SVG, JavaScript and XML are served under `Content-Security-Policy: sandbox; default-src 'none'`, so a
    prototype never runs script in Verdell's origin.
  - Programs and anything that cannot be previewed are sent as downloads only.
- **Never overwritten.** Bytes are content-addressed and written once. A new version is a new material that
  `replaces` the old one; the original is marked superseded, and lineage is kept (`DERIVED_FROM`).
- **Nothing is run, and code enforces that, not just the prompt.** Verdell's inline tool gate
  (`verdell.screen.ScreenGuard`) runs before every runtime tool call in every system:
  - A material's read-only copy (mode 0444, one folder per material) may be read: `cat`, `grep`, `file`, `ffprobe`
    and the like.
  - Refused: running it through an interpreter or shell, `chmod`, `./`, piping it into `sh`, or opening it with
    `xdg-open` or a browser.
  - The agent's browser may not open it (`file://`), nor a `data:text/html` or `javascript:` URL.
  - A workspace copy of an HTML, SVG or script material is recognised by its content hash, whatever it is renamed
    to, and refused the same way.
  - Still open: the project's own pages, Verdell's CSP-sandboxed content URL, and the web.
- **Seeing active content.** `verdell_materials render` is the sandboxed renderer (`materials/render.py`):
  - The one file is served from a throwaway local server under a strict Content-Security-Policy: sandbox,
    `script-src 'none'`, `connect-src 'none'`, no frames, plugins or forms.
  - Headless Chromium runs with a fresh profile, every host name unresolvable, and a timeout, and takes a screenshot.
  - The picture is filed as a `working` material, so Chris opens it by name.
  - Scripts, or network access, only when Chris marks that material trusted: `PATCH /v1/materials/{id}` with
    `{"access": {…, "trust": {"scripts": true}}}`. Agents cannot set trust.
  - A test checks the real pixels: a page whose script turns the background red renders white, and red only once
    Chris has trusted it.
- **Uploads stream to disk.** The raw body, or a multipart file (spooled by the server), is written chunk by chunk
  into `<data>/content/incoming/` and hashed on the way (`ContentStore.writer`). It is moved to its content address
  when complete, and removed if it goes past the limit. It is never held whole in memory. Copies to agents and
  placements are file copies from the store.
- **Temporary stays separate.** Agents' working files stay in their workspace or evidence folder. They become
  material only when filed with `verdell_artifact_submit`.

## Permissions

One gate, `MaterialService.check(binding, id)`, is used by every Verdell tool that hands an agent a material's bytes:
`verdell_materials`, `verdell_look`, `verdell_artifact_read` and `inspect`, and the Godot import. It checks, in
order:

1. **The project.** A material is never readable from another project, even by id. `WorkService._find_artifact`
   also refuses ids from other projects; before this slice it would resolve any id.
2. **The material's own access.**
   - A private material is for Chris only.
   - A members-only material is for the named members (and Verdell).
   - A system-limited material is for that system only.
3. **Anything that writes.** `place` needs `workspace.write` in the current task's grant. Consultations and creative
   members do not have it. It must stay inside the workspace (the copy, in LAB). For a member building within a
   craft, it must also match the craft's file patterns. It never overwrites unless asked, and a replace is
   checkpointed.

Refusals are recorded as links (`refused`, with the reason). Access narrowed after a hand-over applies at the next
launch.

## How material reaches agents

- **From Chris.** A LAB turn's `materials: [ids]`, or a Collective message's `file_ids`, is attached to the message.
  The materials are given to whichever execution answers: Verdell, a member consulted directly, the builder of an
  approved proposal, or room agents (each checked for its own member).
- **In a room.** A look hands the member the Show Me captures, and their read is recorded on each capture as a
  review.
- **Mid-task.** `verdell_materials find` or `bring` gives a read-only copy by name or id, and adds its folder to the
  execution's roots.
- **What `WorkService.plan_for` does.** For every execution, in any system, it adds read-only roots for what the
  execution was handed, and one prompt line per material: name, id, type, role, who it is from, and the path. The
  path is for the agent's tools only; the prompt tells the agent to use names when talking to Chris.

Every system's context also lists the project's materials that matter (`MaterialService.context_block`, through
`ProjectBrain.context_block`): accepted and current references, sources, deliverables, assets, and recent evidence.
The Collective's list leaves out the references, anchors and visual work its own prompt already curates.

## Brain and Remember

- **The Brain keeps pointers, never bytes.** Consolidation sees what happened to materials during the session, with
  ids. A memory about a material names it and lists its id in `materials`; ids from other projects are dropped. The
  memory's `source.materials` is the pointer. Canon suggestions about a material carry the same pointer.
- **Remember finds files as well as words.** Materials are searched by name, note, role and type ("pdf", "render",
  "3d"), and a memory that matches brings back the materials it points to. "Bring it into this session" hands the
  material to whoever answers next, and adds "Chris brought back X" to the recalled lines.

## API (the same for desktop, phone and any other client)

| | |
|---|---|
| `GET /v1/materials/limits` | largest file, roles, states, families, upload forms |
| `GET /v1/projects/{id}/materials?role=&family=&q=&state=&limit=&before=` | newest first; `next` is the cursor |
| `POST /v1/projects/{id}/materials?name=&role=&note=&system=&device=` | raw body, or `multipart/form-data` with a `file` field |
| `GET /v1/materials/{id}?project=` | the card, the memories about it, its versions |
| `PATCH /v1/materials/{id}` | `role`, `state`, `note`, `name`, `access` |
| `POST /v1/materials/{id}/versions` | a new version (the original stays) |
| `GET /v1/materials/{id}/content?download=1&project=` | streamed; `Range` (206), `ETag` (the content hash) with `If-None-Match` (304), inline or attachment |
| `POST /v1/projects/{id}/materials/attach` | send existing materials into the live session |
| `POST /v1/lab/projects/{id}/turns {text, materials}` | a request with materials |
| `POST /v1/product/messages {…, file_ids}` | the same, in the Collective |
| `POST /v1/projects/{id}/remember` → `materials` | `POST …/remember/use {materials}` brings them back |

Responses never contain a filesystem path. `scratchpad/mobile_client.py` from the slice demo is a stand-in phone
client that uses only these endpoints. It uploads a photo and a video by multipart with `device=phone`, reads the
video in ranges, pages the list, sends a material into a request, previews Show Me evidence, downloads what an agent
made, and checks that no response contains a path.

## UI

Normal use happens in the conversation:

- drop files on the conversation, paste an image, or use the paperclip;
- "From the project…" finds an existing material by what it is;
- chips on each message open or download;
- evidence cards are served from the materials API.

For deliberate browsing, a **Materials** drawer in LAB lists everything, with filters (References, Sources, Made,
Evidence, Assets), Attach and Download. The Brain drawer shows the files each memory is about, and Remember shows
files with "Bring it into this session". The components live in `ui/src/components/materials/`, shared by every
system. The Collective's Library cards carry each file's material role and state.

## Not yet

- There are no thumbnails or transcodes yet: an image is its own preview, and a video is served in ranges.
- There is no share link beyond download, no per-member access editor in the UI (the API has it), and no
  deletion: a material is set aside or superseded, never erased.
