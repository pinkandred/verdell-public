"""Indexing what happened before the history index existed, from the records themselves.

Creation times are immutable, so a record's arrival is indexed as exact. A status change older than the index left
only a mutable ``updated_at`` behind: it is indexed as approximate, and only when no exact event exists for it.
Creation events are appended ``once``, so running this again (or a store indexing the same record live) never
duplicates history.
"""

from __future__ import annotations

from . import events as history


def backfill(app, project_id: str, capture_since: float) -> None:
    db = app.db
    materials = getattr(app, "materials", None)
    if materials is not None:
        try:
            materials._adopt_all(project_id)  # every artifact of the project has a material row (and so an event)
        except Exception:
            pass
    with db.transaction() as conn:
        _memories(conn, project_id, capture_since)
        _practices(conn, project_id, capture_since)
        _canon(conn, project_id, capture_since)
        _evidence(conn, project_id)
        _materials(conn, project_id)
        _sessions(conn, project_id)
        _attention(conn, project_id)
        _turns(conn, project_id, capture_since)


def _has(conn, ref_kind: str, ref_id: str, kinds: tuple[str, ...]) -> bool:
    marks = ",".join("?" for _ in kinds)
    return conn.execute(f"SELECT 1 FROM proj_events WHERE ref_kind = ? AND ref_id = ? AND kind IN ({marks}) LIMIT 1",
                        (ref_kind, ref_id, *kinds)).fetchone() is not None


def _memories(conn, project_id, since) -> None:
    import json
    rows = conn.execute("SELECT * FROM proj_brain_memory WHERE project_id = ? ORDER BY created_at",
                        (project_id,)).fetchall()
    for row in rows:
        source = json.loads(row["source_json"] or "{}")
        by = str(source.get("by") or "")
        replaces = row["replaces"]
        kind = "memory.corrected" if replaces and by == "chris" else "memory.replaced" if replaces else "memory.added"
        if _has(conn, "memory", row["id"], ("memory.added", "memory.replaced", "memory.corrected")):
            continue
        label = row["kind"].capitalize()
        verb = {"memory.corrected": "corrected by Chris", "memory.replaced": "updated"}.get(kind, "recorded")
        history.append(conn, project_id=project_id, kind=kind, ref_kind="memory", ref_id=row["id"],
                       at=row["created_at"], actor="human:chris" if by == "chris" else "verdell", supersedes=replaces,
                       weight=history.HEADLINE if replaces or row["kind"] in ("decision", "constraint", "convention")
                       else history.ORDINARY, summary=f"{label} {verb}: {row['text']}",
                       search=f"{row['text']} {row['why']}",
                       refs={"memory_kind": row["kind"], "session_id": source.get("session_id"),
                             "turn_id": source.get("turn_id"), "materials": source.get("materials"), "by": by})
        if row["status"] == "demoted" and row["updated_at"] < since and not _has(
                conn, "memory", row["id"], ("memory.set_aside",)):
            history.append(conn, project_id=project_id, kind="memory.set_aside", ref_kind="memory", ref_id=row["id"],
                           at=row["updated_at"], precision=history.APPROXIMATE, actor="human:chris",
                           summary=f"{label} set aside: {row['text']}", search=row["text"],
                           refs={"memory_kind": row["kind"], "to": "demoted"})


def _practices(conn, project_id, since) -> None:
    import json
    rows = conn.execute("SELECT * FROM proj_practices WHERE project_id = ? ORDER BY created_at",
                        (project_id,)).fetchall()
    for row in rows:
        if _has(conn, "practice", row["id"], ("practice.captured", "practice.improved", "practice.corrected",
                                              "practice.avoid_recorded")):
            continue
        source = json.loads(row["source_json"] or "{}")
        body = json.loads(row["body_json"] or "{}")
        by = str(source.get("by") or "")
        if row["kind"] == "avoid":
            kind, summary = "practice.avoid_recorded", f"Recorded what not to do: {row['title'].removeprefix('Do not: ')}"
        elif row["replaces"]:
            kind = "practice.corrected" if by == "chris" else "practice.improved"
            summary = f"Practice {'corrected by Chris' if by == 'chris' else 'improved'}: {row['title']}"
        else:
            kind, summary = "practice.captured", f"Practice captured: {row['title']}"
        evidence = json.loads(row["evidence_json"] or "[]")
        history.append(conn, project_id=project_id, kind=kind, ref_kind="practice", ref_id=row["id"],
                       at=row["created_at"], supersedes=row["replaces"],
                       weight=history.ORDINARY if row["kind"] == "avoid" else history.HEADLINE,
                       actor="human:chris" if by in ("chris", "explicit", "user_statement") else "verdell",
                       summary=summary, search=" ".join([row["title"], body.get("situation", ""),
                                                        " ".join(json.loads(row["triggers_json"] or "[]"))]),
                       refs={"practice_kind": row["kind"], "by": by, "turn_id": source.get("turn_id"),
                             "session_id": source.get("session_id"), "execution_id": source.get("execution_id"),
                             "checkpoint": source.get("checkpoint"), "materials": source.get("materials"),
                             "evidence": [e.get("ref") for e in evidence if isinstance(e, dict) and e.get("ref")][:8]})
        if row["status"] == "demoted" and row["updated_at"] < since and not _has(
                conn, "practice", row["id"], ("practice.set_aside",)):
            history.append(conn, project_id=project_id, kind="practice.set_aside", ref_kind="practice",
                           ref_id=row["id"], at=row["updated_at"], precision=history.APPROXIMATE, actor="human:chris",
                           summary=f"Practice set aside: {row['title']}", search=row["title"])


def _canon(conn, project_id, since) -> None:
    rows = conn.execute("SELECT * FROM proj_canon WHERE project_id = ? ORDER BY created_at", (project_id,)).fetchall()
    for row in rows:
        if _has(conn, "canon", row["id"], ("canon.accepted", "canon.proposed", "canon.retired", "canon.rejected")):
            continue
        settled = row["updated_at"] - row["created_at"] < 1
        first = row["status"] if settled else "proposed"
        history.append(conn, project_id=project_id, kind=f"canon.{first}", ref_kind="canon", ref_id=row["id"],
                       at=row["created_at"], weight=history.HEADLINE if first == "accepted" else history.ORDINARY,
                       actor=row["decided_by"] or row["proposed_by"],
                       summary=f"Canon {first}: {row['title']}", search=f"{row['title']} {row['content'][:400]}",
                       refs={"category": row["category"], "material": row["source_artifact_id"]})
        if not settled and row["status"] != "proposed" and row["updated_at"] < since:
            # Accepted, retired or rejected some time after it was recorded; only the last update says when.
            history.append(conn, project_id=project_id, kind=f"canon.{row['status']}", ref_kind="canon",
                           ref_id=row["id"], at=row["updated_at"], precision=history.APPROXIMATE,
                           weight=history.HEADLINE, actor=row["decided_by"] or "human:chris",
                           summary=f"Canon {row['status']}: {row['title']}", search=row["title"])


def _evidence(conn, project_id) -> None:
    import json
    from ..evidence import _evidence_event
    rows = conn.execute("SELECT * FROM proj_evidence WHERE project_id = ? ORDER BY created_at", (project_id,)).fetchall()
    for row in rows:
        if conn.execute("SELECT 1 FROM proj_events WHERE ref_kind = 'evidence' AND ref_id = ?", (row["id"],)).fetchone():
            continue
        passed = None if row["passed"] is None else bool(row["passed"])
        _evidence_event(conn, row["id"], project_id, row["system"], row["kind"], row["title"], row["verdict"], passed,
                        json.loads(row["artifact_ids_json"] or "[]"), row["source"], row["created_at"])


def _materials(conn, project_id) -> None:
    import json
    from ..materials.store import _material_added
    rows = conn.execute("SELECT * FROM art_materials WHERE project_id = ? ORDER BY created_at", (project_id,)).fetchall()
    for row in rows:
        if conn.execute("SELECT 1 FROM proj_events WHERE ref_kind = 'material' AND ref_id = ?",
                        (row["artifact_id"],)).fetchone():
            continue
        _material_added(conn, row["artifact_id"], project_id, row["name"], row["role"], row["system"],
                        json.loads(row["source_json"] or "{}"), row["replaces"])
        if row["state"] not in ("current", "") and row["state"] != "superseded":
            history.append(conn, project_id=project_id, kind=f"material.{row['state']}", ref_kind="material",
                           ref_id=row["artifact_id"], at=row["updated_at"], precision=history.APPROXIMATE,
                           summary=f"{row['name']}: {row['state']}", search=row["name"])


def _sessions(conn, project_id) -> None:
    rows = conn.execute("SELECT * FROM proj_sessions WHERE project_id = ? ORDER BY ended_at", (project_id,)).fetchall()
    for row in rows:
        history.append(conn, project_id=project_id, kind="session.archived", ref_kind="session", ref_id=row["id"],
                       at=row["ended_at"], actor="human:chris", system=row["system"],
                       summary=f"Fresh start: “{row['title']}” archived", search=f"{row['title']} {row['summary']}",
                       refs={"conversation_id": row["conversation_id"], "started_at": row["started_at"]}, once=True)


def _attention(conn, project_id) -> None:
    rows = conn.execute("SELECT * FROM app_attention WHERE project_id = ? AND needs_user = 1 ORDER BY created_at",
                        (project_id,)).fetchall()
    for row in rows:
        history.append(conn, project_id=project_id, kind="needs_you.raised", ref_kind="attention", ref_id=row["id"],
                       at=row["created_at"], actor="verdell", summary=f"Needs you: {row['title']}",
                       search=f"{row['title']} {row['detail'][:300]}", refs={"attention_kind": row["kind"]}, once=True)
        if row["status"] != "open" and row["resolved_at"]:
            answer = " ".join((row["response"] or "").split())
            history.append(conn, project_id=project_id, kind="needs_you.resolved", ref_kind="attention",
                           ref_id=row["id"], at=row["resolved_at"], actor="human:chris",
                           summary=f"{row['title']} — {'answered: ' + answer if answer else row['status']}",
                           search=f"{row['title']} {answer}", refs={"response": answer[:200]}, once=True)


def _turns(conn, project_id, since) -> None:
    from ..lab.store import _STATE_EVENTS, _requested, _subject, _turn
    rows = conn.execute("SELECT * FROM proj_lab_turns WHERE project_id = ? ORDER BY created_at",
                        (project_id,)).fetchall()
    for row in rows:
        turn = _turn(row)
        if not _has(conn, "turn", turn.id, ("work.requested",)):
            _requested(conn, turn_id=turn.id, project_id=project_id, conversation_id=turn.conversation_id,
                       mode=turn.mode, text=turn.text, shaped_by=turn.shaped_by, context=turn.context,
                       parent_id=turn.parent_id, at=turn.created_at)
        if turn.state in _STATE_EVENTS and turn.updated_at < since and conn.execute(
                "SELECT COUNT(*) FROM proj_events WHERE ref_kind = 'turn' AND ref_id = ?", (turn.id,)).fetchone()[0] < 2:
            real, copy, weight, verb = _STATE_EVENTS[turn.state]
            in_copy = turn.copy_state == "open" or bool(turn.context.get("in_experiment"))
            history.append(conn, project_id=project_id, kind=copy if in_copy else real, ref_kind="turn",
                           ref_id=turn.id, at=turn.updated_at, precision=history.APPROXIMATE, weight=weight,
                           system="lab", summary=f"{verb}: {_subject(turn)}",
                           search=" ".join([_subject(turn), turn.text,
                                            " ".join(f.get("path", "") for f in turn.changes.get("files", []))]),
                           refs={"turn_id": turn.id, "checkpoint": turn.checkpoint,
                                 "after_checkpoint": turn.changes.get("after_checkpoint"),
                                 "execution_id": turn.execution_id,
                                 "files": [f.get("path", "") for f in turn.changes.get("files", [])][:12]})
