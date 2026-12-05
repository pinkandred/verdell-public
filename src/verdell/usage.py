"""How much of each subscription Verdell is using, per job, per member and per week.

Each signed-in program reports its own weekly meter (percent used). Verdell reads it around its runs and charges the
rise to the job and the week. The meter is the program's, so use outside Verdell at the same moment is charged too,
and a run too small to move a one-percent meter is charged nothing; token counts are kept exactly beside it.

A job has a share of each subscription, and Verdell as a whole has a share of each week. Reaching either pauses the
job with one Needs You item. Nothing is started or resumed on it until the director says continue.

Each program also has a five-hour meter. When that one is nearly full nobody is asked: the start, the send-back or
the review waits, and goes on by itself once the window resets.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path

from . import attention as att

log = logging.getLogger("verdell.usage")

SUBSCRIPTIONS = {"claude-cli": "Claude", "codex-cli": "ChatGPT (Codex)", "agy-cli": "Gemini (Antigravity)"}
#: Points of one subscription's week (one point is one percent of it).
DEFAULTS = {"job": 10.0, "week": 50.0}
#: Percent of a five-hour window at which nothing new starts on that program until it resets.
FIVE_HOUR_NEAR = 90.0
WAITING = "usage:waiting"
#: A reading older than this cannot say what a run itself used.
FRESH = 30 * 60.0
CODEX_SESSIONS = Path.home() / ".codex" / "sessions"


def codex_meter(session_id: str = "", root: Path | None = None) -> dict:
    """The weekly meter codex wrote into its own session file: this session's, or the newest one's."""
    root = root or CODEX_SESSIONS
    pattern = f"*{session_id}*.jsonl" if session_id else "*.jsonl"
    files = sorted(root.rglob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)[:3] if root.is_dir() else []
    for path in files:
        readings = []
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if '"rate_limits"' not in line:
                continue
            try:
                limits = _find(json.loads(line), "rate_limits")
                week = limits.get("secondary") or {}
                short = limits.get("primary") or {}
                five = {"used": float(short["used_percent"]), "resets_at": float(short.get("resets_at") or 0)} \
                    if "used_percent" in short else {}
                readings.append((float(week["used_percent"]), float(week.get("resets_at") or 0), five))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
        if readings:
            return {"used": readings[-1][0], "first": readings[0][0], "resets_at": readings[-1][1],
                    "as_of": path.stat().st_mtime, **({"five": readings[-1][2]} if readings[-1][2] else {})}
    return {}


def _find(node, key: str):
    if isinstance(node, dict):
        if key in node:
            return node[key]
        for value in node.values():
            found = _find(value, key)
            if found is not None:
                return found
    return None


def claude_meter(event: dict) -> dict:
    """From one ``rate_limit_event`` of claude's stream."""
    windows = (event.get("rate_limit_info") or {}).get("unifiedWindows") or {}

    def window(name: str) -> dict:
        found = windows.get(name) or {}
        if "utilization" not in found:
            return {}
        return {"used": round(float(found["utilization"]) * 100, 2), "resets_at": float(found.get("resetsAt") or 0)}

    week, five = window("seven_day"), window("five_hour")
    if not week:
        return {}
    return {**week, "as_of": time.time(), **({"five": five} if five else {})}


def parse_agy(text: str) -> dict:
    """``agy usage``: tab-separated rows of group, window, percent remaining, reset time."""
    found: dict = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.split("\t")]
        if len(cells) < 4 or not cells[0].startswith("Gemini"):
            continue
        window = "week" if cells[1].startswith("Weekly") else "five" if cells[1].startswith("Five Hour") else ""
        left = re.search(r"([\d.]+)%", cells[2])
        if not window or not left:
            continue
        try:
            resets = datetime.fromisoformat(cells[3].replace("Z", "+00:00")).timestamp()
        except ValueError:
            resets = 0.0
        found[window] = {"used": 100 - float(left.group(1)), "resets_at": resets}
    if "week" not in found:
        return {}
    return {**found["week"], "as_of": time.time(), **({"five": found["five"]} if "five" in found else {})}


def agy_meter() -> dict:
    binary = shutil.which("agy")
    if not binary:
        return {}
    try:
        result = subprocess.run([binary, "usage"], capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return {}
    return parse_agy(result.stdout)


class UsageService:
    def __init__(self, app) -> None:
        self.app = app

    # ── readings ─────────────────────────────────────────────────────────────
    def meter(self, subscription: str) -> dict:
        return dict(self.app.settings.get(f"usage:meter:{subscription}") or {})

    def read(self, subscription: str) -> dict:
        """Ask now, for the programs that can be asked without spending anything."""
        found = codex_meter() if subscription == "codex-cli" else agy_meter() if subscription == "agy-cli" else {}
        if found:
            self.app.settings.put(f"usage:meter:{subscription}", found)
        return found or self.meter(subscription)

    def caps(self) -> dict:
        return {**DEFAULTS, "five": FIVE_HOUR_NEAR, **(self.app.settings.get("usage:caps") or {})}

    def set_caps(self, *, job: float | None = None, week: float | None = None) -> dict:
        changed = {k: float(v) for k, v in (("job", job), ("week", week)) if v is not None and float(v) > 0}
        self.app.settings.put("usage:caps", {**(self.app.settings.get("usage:caps") or {}), **changed})
        return self.caps()

    # ── charging ─────────────────────────────────────────────────────────────
    def job_of(self, execution_id: str) -> tuple[str, str]:
        """``(objective id, member id)`` an execution works for. A review or check names its job itself."""
        record = self.app.executions.get(execution_id)
        if record.piece_id:  # a piece runs under its own contract objective; the job is the piece's
            try:
                return self.app.workbench.get_piece(record.piece_id).objective_id, record.member_id
            except LookupError:
                pass
        named = self.app.settings.get(f"usage:for:{record.project_id}") or ""
        return record.objective_id or named, record.member_id

    def for_job(self, scope_key: str, objective_id: str) -> None:
        """Runs under ``eval:{scope_key}`` (validation, grading, criteria) count against this job."""
        self.app.settings.put(f"usage:for:eval:{scope_key}", objective_id)

    def record(self, execution_id: str, usage: dict) -> None:
        subscription = str(usage.get("provider") or "")
        if subscription not in SUBSCRIPTIONS:
            return
        objective_id, member_id = self.job_of(execution_id)
        before = self.meter(subscription)
        after = dict(usage.get("meter") or {})
        if not after:
            after = codex_meter() if subscription == "codex-cli" else agy_meter() if subscription == "agy-cli" else {}
        points = 0.0
        if after:
            same_week = before and abs(before.get("resets_at", 0) - after.get("resets_at", 0)) < 3600
            if same_week and time.time() - before.get("as_of", 0) < FRESH:
                points = max(0.0, after["used"] - before["used"])
            elif "first" in after:
                points = max(0.0, after["used"] - after["first"])
            kept = (before.get("five") or {}) if "five" not in after else {}
            if kept.get("resets_at", 0) > time.time():
                after["five"] = kept
            self.app.settings.put(f"usage:meter:{subscription}", after)
        tokens = int(usage.get("total_tokens") or 0)
        if objective_id:
            self._add(f"usage:job:{objective_id}", subscription, member_id, points, tokens)
        if after:
            self._add(f"usage:week:{subscription}:{int(after.get('resets_at') or 0) // 3600}", subscription, member_id,
                      points, tokens)

    def _add(self, key: str, subscription: str, member_id: str, points: float, tokens: int) -> None:
        total = self.app.settings.get(key) or {}
        row = total.setdefault(subscription, {"points": 0.0, "tokens": 0, "members": {}})
        member = row["members"].setdefault(member_id, {"points": 0.0, "tokens": 0, "runs": 0})
        row["points"] += points
        row["tokens"] += tokens
        member["points"] += points
        member["tokens"] += tokens
        member["runs"] += 1
        self.app.settings.put(key, total)

    def job(self, objective_id: str) -> dict:
        return dict(self.app.settings.get(f"usage:job:{objective_id}") or {})

    def week(self, subscription: str) -> dict:
        resets = int(self.meter(subscription).get("resets_at") or 0) // 3600
        return dict((self.app.settings.get(f"usage:week:{subscription}:{resets}") or {}).get(subscription) or {})

    # ── pausing ──────────────────────────────────────────────────────────────
    def over(self, objective_id: str, subscription: str) -> str:
        """Why nothing more may start on this job with this subscription; empty when it may."""
        if subscription not in SUBSCRIPTIONS:
            return ""
        caps, name = self.caps(), SUBSCRIPTIONS[subscription]
        extra = self.app.settings.get(f"usage:extra:{objective_id}") or {}
        used = (self.job(objective_id).get(subscription) or {}).get("points", 0.0)
        if used >= caps["job"] + extra.get("job", 0.0):
            return f"This job has used {used:.0f}% of your {name} week; its share is {caps['job']:.0f}%."
        weekly = self.week(subscription).get("points", 0.0)
        if weekly >= caps["week"] + extra.get("week", 0.0):
            return f"Verdell has used {weekly:.0f}% of your {name} week; its share is {caps['week']:.0f}%."
        meter = self.meter(subscription)
        if meter.get("used", 0) >= 99 and meter.get("resets_at", 0) > time.time():
            return f"Your {name} week is used up until it resets."
        return ""

    def hold(self, piece, subscription: str) -> str:
        """Pause a piece whose job reached its share, with one Needs You item for the job."""
        reason = self.over(piece.objective_id, subscription)
        if not reason:
            return ""
        from .workbench import PIECE_NEEDS_YOU
        self.app.workbench.update_piece(piece.id, status=PIECE_NEEDS_YOU, result=f"Paused: {reason}")
        self.app.attention.raise_item(
            kind=att.DECISION, needs_user=True, project_id=piece.project_id, piece_id=piece.id,
            title="Paused: usage share reached",
            detail=f"{reason}\nSay “continue” to give this job one more share, or “stop”.",
            dedupe_key=f"share:{piece.objective_id}", payload={"share": piece.objective_id})
        return reason

    def answered(self, item, response: str) -> str:
        from .workbench import PIECE_ACTIVE, PIECE_BLOCKED, PIECE_NEEDS_YOU, PIECE_QUEUED
        objective_id = item.payload["share"]
        go = (response or "").strip().lower() in ("continue", "yes", "approve", "go")
        self.app.attention.resolve(item.id, response)
        if go:
            caps = self.caps()
            extra = self.app.settings.get(f"usage:extra:{objective_id}") or {}
            self.app.settings.put(f"usage:extra:{objective_id}",
                                  {k: extra.get(k, 0.0) + caps[k] for k in ("job", "week")})
        for piece in self.app.workbench.list_pieces(objective_id):
            if piece.status != PIECE_NEEDS_YOU or not piece.result.startswith("Paused: "):
                continue
            waiting = self.app.settings.get(f"usage:resume:{piece.id}")
            self.app.settings.put(f"usage:resume:{piece.id}", [])
            if not go:
                self.app.workbench.update_piece(piece.id, status=PIECE_BLOCKED)
            elif waiting:  # a review had sent it back: send the fix list now
                member = self.app.members.get(piece.owner_id)
                if self.pause(piece, (self.app.work._subscription(member, piece.project_id),), "resume", *waiting):
                    continue
                self.app.workbench.update_piece(piece.id, status=PIECE_ACTIVE)
                self.app.work.resume(waiting[0], waiting[1], "system:verdell", raw=True)
            else:
                self.app.workbench.update_piece(piece.id, status=PIECE_QUEUED)
                try:
                    self.app.work.run_piece(piece.id, author="human:chris")
                except (LookupError, ValueError) as exc:
                    log.info("not restarting %s: %s", piece.title, exc)
        return "continue" if go else "stopped"

    # ── the five-hour window ─────────────────────────────────────────────────
    def five_hour_wait(self, subscription: str) -> float:
        """When this program's five-hour window resets, if it is nearly full now; otherwise 0."""
        if subscription not in SUBSCRIPTIONS:
            return 0.0
        five = self.read(subscription).get("five") or {}
        if five.get("used", 0) >= self.caps()["five"] and five.get("resets_at", 0) > time.time():
            return float(five["resets_at"])
        return 0.0

    def waiting(self) -> dict:
        return dict(self.app.settings.get(WAITING) or {})

    def pause(self, piece, subscriptions, kind: str, execution_id: str = "", text: str = "") -> str:
        """Hold a ``start``, a send-back (``resume``) or a ``review`` until the window resets. Why, or empty to go on."""
        from .workbench import PIECE_ACTIVE, PIECE_QUEUED
        entries = self.waiting()
        held = entries.get(piece.id)
        if kind == "start" and held and held["kind"] != "start" and held["until"] > time.time():
            return "It is waiting for a usage window to reset."  # never start over what is only waiting
        full = [(self.five_hour_wait(s), s) for s in subscriptions]
        until, subscription = max(full, default=(0.0, ""))
        if not until:
            return ""
        reason = (f"{SUBSCRIPTIONS[subscription]}'s five-hour limit is nearly used up. It goes on by itself after "
                  f"{datetime.fromtimestamp(until):%-I:%M %p}.")
        self.app.settings.put(WAITING, {**entries, piece.id: {"kind": kind, "execution_id": execution_id,
                                                              "text": text, "until": until}})
        self.app.workbench.update_piece(piece.id, status=PIECE_QUEUED if kind == "start" else PIECE_ACTIVE,
                                        result=f"Waiting: {reason}")
        if not held:
            self.app.attention.record_outcome(kind="decision", title=f"Waiting on “{piece.title}”", summary=reason,
                                              project_id=piece.project_id)
        return reason

    def tick(self, now: float | None = None) -> list[str]:
        """Go on with whatever waited for a window that has now reset. Returns the piece ids."""
        from .workbench import PIECE_ACTIVE, PIECE_QUEUED
        now = time.time() if now is None else now
        went = []
        for piece_id, entry in self.waiting().items():
            if entry["until"] > now:
                continue
            self.app.settings.put(WAITING, {k: v for k, v in self.waiting().items() if k != piece_id})
            try:
                piece = self.app.workbench.get_piece(piece_id)
            except LookupError:
                continue
            if piece.status not in (PIECE_ACTIVE, PIECE_QUEUED):
                continue  # finished or stopped while it waited
            went.append(piece_id)
            self.app.work._defer(lambda piece=piece, entry=entry: self._go_on(piece, entry))
        return went

    def _go_on(self, piece, entry: dict) -> None:
        from .workbench import PIECE_ACTIVE
        work, kind = self.app.work, entry["kind"]
        try:
            if kind == "review":
                self.app.review_loop.review(entry["execution_id"], entry["text"])
                return
            if kind == "resume":
                member = self.app.members.get(piece.owner_id)
                if self.pause(piece, (work._subscription(member, piece.project_id),), "resume",
                              entry["execution_id"], entry["text"]):
                    return
                self.app.workbench.update_piece(piece.id, status=PIECE_ACTIVE)
                work.resume(entry["execution_id"], entry["text"], "system:verdell", raw=True)
                return
            work.run_piece(piece.id, author="system:verdell")
        except Exception:
            log.exception("going on with %s after its wait failed", piece.title)

    # ── the one screen ───────────────────────────────────────────────────────
    def overview(self, *, refresh: bool = True) -> dict:
        caps, rows = self.caps(), []
        for subscription, name in SUBSCRIPTIONS.items():
            meter = self.read(subscription) if refresh else self.meter(subscription)
            mine = self.week(subscription)
            current = meter and meter.get("resets_at", 0) > time.time()
            rows.append({
                "subscription": subscription, "name": name,
                "left_percent": round(100 - meter["used"], 1) if current else None,
                "resets_at": meter.get("resets_at") if current else None, "as_of": meter.get("as_of"),
                "verdell_percent": round(mine.get("points", 0.0), 1), "verdell_share_percent": caps["week"],
                "members": [{"name": self.app.work.name_of(m), "percent": round(v["points"], 1), "tokens": v["tokens"]}
                            for m, v in (mine.get("members") or {}).items()]})
        return {"subscriptions": rows, "job_share_percent": caps["job"]}
