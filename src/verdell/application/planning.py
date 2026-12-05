"""Bounded first-objective planning on the conversation route.

One structured Verdell call after project approval. Hermes subagents are not used.
A malformed plan writes nothing; the approved project stays.
"""

from __future__ import annotations

import logging
import re

from ..identity import VERDELL_ID
from ..workbench import WorkPieceDraft
from .proposals import extract_json_object, _clean

log = logging.getLogger("verdell.planning")

PLANNING_MARKER = "FIRST OBJECTIVE PLAN"

_MECHANICAL = re.compile(
    r"\b(call model|save json|generate prompt|run tool|update db|write to (?:the )?database)\b",
    re.I,
)

PLANNING_PROMPT = f"""You are Verdell deciding the first meaningful outcome for an approved project.

{PLANNING_MARKER}

Chris already approved the project direction and Collective. Do not ask whether to create an objective.
Do not execute the work. Do not invent extra Collective members. Do not name providers, models, or tools.

Derive:
1. ONE first objective: the first concrete creative outcome worth accomplishing.
2. Concrete, outcome-based completion criteria for THAT objective. Not percentages. Not "explore enough".
3. A small workbench of 2–6 WORK PIECES: meaningful pieces of the artifact/product being made.
   Assign each piece to an existing Collective member by name. A member may own several pieces.
   Not every member needs a piece. Dependencies only where one output truly requires another.

Work pieces are creative-production work, for example:
- Define the visual identity
- Write the first recovered case file
- Design the intake-form language

Not mechanical internals such as: call model, save JSON, generate prompt, run tool, update DB.

Return ONLY JSON:
{{
  "objective": {{
    "title": string,
    "intent": string,
    "completion_criteria": [string, string]
  }},
  "work_pieces": [
    {{
      "key": string,
      "title": string,
      "description": string,
      "owner": string,
      "artifact_expectation": string,
      "depends_on": [string]
    }}
  ]
}}
"""


class PlanInvalid(ValueError):
    """Structured model output could not become a workbench plan."""


def executive_role(app, project_id: str = "") -> str:
    """Planning and casting use the Executive (planning) route when Chris configured one; otherwise Verdell's
    conversation route. Never a silent substitution: an unusable configured planning route is refused by name."""
    policies = [app.routes.policy("global", "", "planning")]
    if project_id:
        policies.append(app.routes.policy("project", project_id, "planning"))
    return "planning" if any(p is not None and p.route_id for p in policies) else "conversation"


class Planner:
    def __init__(self, app, conversations) -> None:
        self.app = app
        self.conversations = conversations

    def after_approval(self, *, project, proposal, conversation) -> object | None:
        """Best-effort first plan. Never raises; never rolls back the project."""
        try:
            return self.plan_project(
                project=project, proposal=proposal, conversation=conversation,
                source="approval_plan")
        except Exception as exc:
            log.info("first-objective planning failed for %s: %s", project.id, exc)
            try:
                self.app.workbench.record_failure(project.id, str(exc), source="approval_plan")
            except Exception:
                log.exception("could not record planning failure for %s", project.id)
            return None

    def plan_project(self, *, project, proposal=None, conversation=None,
                     source: str = "approval_plan"):
        if not self.app.concepts.production_eligible(project.id):
            raise PlanInvalid("concept direction has not been established")
        if self.app.workbench.current_objective(project.id) is not None:
            return self.app.workbench.current_objective(project.id)
        assignments = self.app.members.list_assignments(project.id)
        if len(assignments) < 1:
            raise PlanInvalid("a project Collective is required before planning")
        messages = self.conversations.messages(conversation.id) if conversation is not None else []
        text, _snapshot = self.app.runner.complete_once(
            scope_key=project.id, system_prompt=PLANNING_PROMPT,
            message=_plan_context(project, proposal, assignments, messages),
            project_id=project.id, role=executive_role(self.app, project.id), timeout=90, max_iterations=1,
        )
        payload = parse_plan(text)
        drafts = bind_owners(payload["work_pieces"], assignments)
        return self.app.workbench.install(
            project_id=project.id, title=payload["title"], intent=payload["intent"],
            criteria=payload["completion_criteria"], pieces=drafts,
            member_ids=frozenset(a.member.id for a in assignments), source=source,
        )


def parse_plan(text: str) -> dict:
    data = extract_json_object(text)
    if not data:
        raise PlanInvalid("structured output was not a JSON object")
    objective = data.get("objective") if isinstance(data.get("objective"), dict) else data
    if not isinstance(objective, dict):
        raise PlanInvalid("plan is missing an objective")
    title = _clean(objective.get("title"), 120)
    intent = _clean(objective.get("intent") or objective.get("outcome") or objective.get("desired_outcome"), 600)
    if not title or not intent:
        raise PlanInvalid("objective is missing a title or desired outcome")
    raw_criteria = objective.get("completion_criteria") or objective.get("done_when") or objective.get("criteria") or []
    if isinstance(raw_criteria, str):
        raw_criteria = [part.strip() for part in re.split(r"[\n;]", raw_criteria) if part.strip()]
    if not isinstance(raw_criteria, list) or len(raw_criteria) < 2:
        raise PlanInvalid("objective needs concrete completion criteria")
    criteria = tuple(_clean(item, 240) for item in raw_criteria if _clean(item, 240))
    raw_pieces = data.get("work_pieces") or data.get("workbench") or data.get("pieces") or []
    if not isinstance(raw_pieces, list):
        raise PlanInvalid("work pieces must be a list")
    pieces = []
    seen = set()
    for index, item in enumerate(raw_pieces):
        if not isinstance(item, dict):
            continue
        key = _clean(item.get("key") or item.get("id") or f"piece-{index+1}", 40)
        title_p = _clean(item.get("title"), 120)
        description = _clean(item.get("description") or item.get("intent"), 600)
        owner = _clean(item.get("owner") or item.get("member") or item.get("owner_name"), 40)
        if not key or not title_p or not description or not owner:
            continue
        if _MECHANICAL.search(title_p) or _MECHANICAL.search(description):
            raise PlanInvalid("work pieces must be creative production, not execution internals")
        fold = key.casefold()
        if fold in seen:
            continue
        seen.add(fold)
        depends = item.get("depends_on") or item.get("dependencies") or []
        if isinstance(depends, str):
            depends = [depends]
        if not isinstance(depends, list):
            depends = []
        pieces.append({
            "key": key,
            "title": title_p,
            "description": description,
            "owner": owner,
            "artifact_expectation": _clean(
                item.get("artifact_expectation") or item.get("output") or item.get("expectation"), 240),
            "depends_on": tuple(_clean(dep, 40) for dep in depends if _clean(dep, 40)),
        })
        if len(pieces) == 6:
            break
    if len(pieces) < 2:
        raise PlanInvalid("a workbench needs at least two work pieces")
    return {
        "title": title,
        "intent": intent,
        "completion_criteria": criteria,
        "work_pieces": tuple(pieces),
    }


def bind_owners(pieces: tuple[dict, ...], assignments) -> tuple[WorkPieceDraft, ...]:
    by_name = {a.member.name.casefold(): a.member for a in assignments}
    by_id = {a.member.id: a.member for a in assignments}
    drafts = []
    for item in pieces:
        owner = item["owner"]
        member = by_id.get(owner) or by_name.get(owner.casefold())
        if member is None or member.id == VERDELL_ID:
            raise PlanInvalid("a work piece must be owned by a project Collective member")
        drafts.append(WorkPieceDraft(
            key=item["key"], title=item["title"], description=item["description"],
            owner_id=member.id, artifact_expectation=item["artifact_expectation"],
            depends_on=tuple(item["depends_on"]),
        ))
    return tuple(drafts)


def _plan_context(project, proposal, assignments, messages) -> str:
    people = []
    for assignment in assignments:
        line = f"- {assignment.member.name} ({assignment.role or assignment.member.role})"
        if assignment.rationale:
            line += f": {assignment.rationale}"
        people.append(line)
    parts = [
        f"Project title: {project.title}",
        f"Brief: {project.brief}",
        f"Direction: {project.direction.statement}",
        "Approved Collective:",
        "\n".join(people) or "- (none)",
    ]
    if proposal is not None:
        parts.append(f"Approved proposal summary: {proposal.summary}")
        parts.append(f"Approved direction: {proposal.direction}")
        if proposal.approach:
            parts.append("Immediate approach: " + "; ".join(proposal.approach))
        creative = getattr(proposal, "creative", None) or {}
        first = creative.get("first_objective") or {}
        if first.get("title"):
            parts.append(f"The first objective Chris approved with the proposal: {first['title']} — "
                         f"{first.get('outcome', '')}\nPlan THIS objective (tighten the wording if needed).")
        if creative.get("production"):
            parts.append("How the work gets made: " + "; ".join(creative["production"]))
        from ..creative.genesis import describe_direction
        direction = describe_direction(creative)
        if direction:
            parts.append("The creative direction (references, Prime Artifacts, aesthetic, palette):\n" + direction)
    transcript = []
    for message in messages:
        who = "Chris" if message.role == "user" else "Verdell"
        transcript.append(f"{who}: {message.content}")
    if transcript:
        parts.append("Conversation:\n" + "\n\n".join(transcript[-12:]))
    return "\n\n".join(parts)
