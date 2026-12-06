"""``verdell`` command line (proof controls only in this slice).

    verdell proof run       run Iris → handoff → Milo on simulation routes
    verdell proof steer     send a human direction to Milo's running execution (data plane)
    verdell proof interrupt stop Milo's running execution (control plane)
    verdell proof resume    continue Milo's execution, optionally on another route
    verdell proof review    record a human review decision on an artifact
    verdell proof status    show executions, directions, artifacts (or one artifact's full record)

``steer``, ``interrupt``, ``review`` and ``status`` only touch Verdell's database; they never start a
runtime. ``run`` and ``resume`` host the runtime. Simulation providers are in-process unless ``--live``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .executions import Author, DirectionKind, ExecutionState

DATA_ROOT = Path.home() / ".local/share/verdell"
#: Where data was kept before the folder was renamed; moved once by ``migrate_data_dir``.
OLD_DATA_ROOT = Path.home() / ".local/share/verdell-next"
DEFAULT_DATA_DIR = Path(os.environ.get("VERDELL_DATA_DIR", DATA_ROOT / "proof"))
APP_DATA_DIR = Path(os.environ.get("VERDELL_DATA_DIR", DATA_ROOT / "app"))


def migrate_data_dir(data_dir: Path, *, new_root: Path = DATA_ROOT, old_root: Path = OLD_DATA_ROOT) -> Path | None:
    """Move a default data folder from its old place (``verdell-next``) to its new one (``verdell``), once.

    Only a default folder moves, and only when the old one exists and the new one does not. A link is left at the
    old place so an older build still finds its data. Returns the folder it moved from, or None."""
    data_dir = Path(data_dir)
    if data_dir.parent != new_root:
        return None
    old = old_root / data_dir.name
    if data_dir.exists() or data_dir.is_symlink() or old.is_symlink() or not old.is_dir():
        return None
    new_root.mkdir(parents=True, exist_ok=True)
    old.rename(data_dir)
    old.symlink_to(data_dir, target_is_directory=True)
    print(f"verdell: moved data from {old} to {data_dir} (a link is left at the old place)", file=sys.stderr)
    return old


def _emit(tag: str, payload) -> None:
    print(f"{tag} {json.dumps(payload, default=str)}", flush=True)


def _app(args, *, runtime: bool):
    from .app import VerdellApp
    app = VerdellApp(Path(args.data_dir))
    return app.start_runtime() if runtime else app


def cmd_run(args) -> int:
    from .proof import lantern_moth as lm
    app = _app(args, runtime=True)
    if args.live:
        loaded = lm.load_live_credentials()
        _emit("LIVE_CREDENTIALS", {"loaded_names": loaded, "from_env": True})
        state = lm.seed_live(app)
        _emit("SEEDED", {k: v for k, v in state.items() if k != "routes"} | {
            "routes": {label: route_id for label, route_id in state["routes"].items()},
            "iris_route": lm.live_route_spec("iris"), "milo_route": lm.live_route_spec("milo"),
        })
        iris = lm.run_iris(app, timeout=args.timeout, max_iterations=args.max_iterations)
        _emit("IRIS_DONE", iris)
        if iris["state"] != ExecutionState.COMPLETED.value or not iris["artifact_ids"]:
            return 1
        handoff_id = lm.hand_off_to_milo(app, iris["execution_id"])
        _emit("HANDOFF", {"handoff_id": handoff_id, "rendered": app.handoffs.get(handoff_id).render()})
        running = lm.start_milo(app, handoff_id, max_iterations=args.max_iterations)
        _emit("MILO_STARTED", {"execution_id": running.execution_id, "session_id": running.record.hermes_session_id})
        if args.steer:
            direction = running.steer(args.steer, Author.parse(args.author))
            _emit("STEER_RECORDED", {"direction_id": direction.id, "execution_id": running.execution_id})
        outcome = lm._wait_or_timeout(running, args.timeout)
        _emit("MILO_DONE", {"execution_id": running.execution_id, "state": outcome.state.value if outcome else "timeout",
                            "final_text": outcome.final_text if outcome else "",
                            "usage": outcome.usage if outcome else {}})
        return 0 if outcome and outcome.state is ExecutionState.COMPLETED else 1
    lm.start_simulation(app, lm.SimulationControls(steer_window=args.steer_window, hold_for_interrupt=args.hold_for_interrupt,
                                                   critique_word_delay=args.critique_word_delay))
    state = lm.seed(app)
    _emit("SEEDED", state)
    iris = lm.run_iris(app, timeout=args.timeout)
    _emit("IRIS_DONE", iris)
    if iris["state"] != ExecutionState.COMPLETED.value or not iris["artifact_ids"]:
        return 1
    handoff_id = lm.hand_off_to_milo(app, iris["execution_id"])
    _emit("HANDOFF", {"handoff_id": handoff_id, "rendered": app.handoffs.get(handoff_id).render()})
    running = lm.start_milo(app, handoff_id)
    _emit("MILO_STARTED", {"execution_id": running.execution_id, "session_id": running.record.hermes_session_id})
    outcome = running.wait(args.timeout)
    _emit("MILO_DONE", {"execution_id": running.execution_id, "state": outcome.state.value if outcome else "timeout",
                        "final_text": outcome.final_text if outcome else ""})
    return 0 if outcome else 1


def _target(app, member: str, states):
    from .proof import lantern_moth as lm
    record = lm.latest_execution(app, member, states)
    if record is None:
        print(f"no {member} execution in state {[s.value for s in states]}", file=sys.stderr)
    return record


def cmd_steer(args) -> int:
    app = _app(args, runtime=False)
    record = _target(app, args.member, (ExecutionState.RUNNING, ExecutionState.PENDING,
                                        ExecutionState.INTERRUPTED))
    if record is None:
        return 2
    direction = app.executions.add_direction(record.id, DirectionKind.STEER, Author.parse(args.author), args.text)
    _emit("STEER_RECORDED", {"direction_id": direction.id, "execution_id": record.id, "execution_state": record.state.value})
    return 0


def cmd_interrupt(args) -> int:
    app = _app(args, runtime=False)
    record = _target(app, args.member, (ExecutionState.RUNNING,))
    if record is None:
        return 2
    direction = app.executions.add_direction(record.id, DirectionKind.INTERRUPT, Author.parse(args.author), args.reason)
    _emit("INTERRUPT_RECORDED", {"direction_id": direction.id, "execution_id": record.id})
    return 0


def cmd_resume(args) -> int:
    from .proof import lantern_moth as lm
    app = _app(args, runtime=True)
    state = lm.seed(app)
    if state.get("kind") == "live":
        lm.load_live_credentials()
    else:
        lm.start_simulation(app)
    record = _target(app, args.member, (ExecutionState.INTERRUPTED, ExecutionState.COMPLETED,
                                        ExecutionState.FAILED))
    if record is None:
        return 2
    route_id = app.routes.by_label(args.route).id if args.route else None
    running = app.runner.resume(record.id, message=args.text, author=Author.parse(args.author), route_override=route_id)
    _emit("RESUMED", {"execution_id": record.id, "segment": running.segment_seq, "route": args.route or "default"})
    outcome = running.wait(args.timeout)
    _emit("RESUME_DONE", {"execution_id": record.id, "state": outcome.state.value if outcome else "timeout",
                          "final_text": outcome.final_text if outcome else ""})
    return 0 if outcome and outcome.state is ExecutionState.COMPLETED else 1


def cmd_review(args) -> int:
    from .artifacts.validation import validate
    from .review import Decision, NotAuthorized
    app = _app(args, runtime=False)
    artifact = app.ledger.get(args.artifact_id)
    prov = app.ledger.provenance(artifact.id)
    palette = app.projects.get(artifact.project_id).direction.palette
    evidence = {"deterministic_checks": validate(app.ledger.bytes_of(artifact.id), prov.contract.checks,
                                                 palette=palette).as_dict(),
                "notes": [n.id for n in app.review.notes(artifact.id)]}
    try:
        decision = app.review.decide(artifact_id=artifact.id, decision=Decision(args.decision),
                                     reviewer=Author.parse(args.reviewer), rationale=args.rationale, evidence=evidence)
    except NotAuthorized as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 3
    _emit("REVIEW_RECORDED", {"review_id": decision.id, "artifact_id": artifact.id, "decision": decision.decision.value,
                              "status_now": app.ledger.get(artifact.id).status.value})
    return 0


def cmd_status(args) -> int:
    from .proof import lantern_moth as lm
    app = _app(args, runtime=False)
    payload = app.ledger.export(args.artifact) if args.artifact else lm.status(app)
    print(json.dumps(payload, indent=2, default=str))
    return 0


def cmd_serve(args) -> int:
    import uvicorn

    from .app import VerdellApp
    from .application.http import build_app
    from .secrets import SecretStore

    loaded = SecretStore().load_into()
    if loaded:
        _emit("LIVE_CREDENTIALS", {"loaded_names": loaded})
    data_dir = Path(args.data_dir)
    verdell = VerdellApp(data_dir).start_runtime()
    for project in verdell.projects.list():
        verdell.unreal.resume_watch(project.id)
    host, _, port_text = args.bind.partition(":")
    port = int(port_text or "17650")
    application = build_app(verdell.product, bind=f"{host}:{port}")
    verdell.start_services(f"http://{host}:{port}")
    _emit("SERVE", {"url": f"http://{host}:{port}", "data_dir": str(data_dir),
                    "hermes_home": str(verdell.backend.home)})
    try:
        uvicorn.run(application, host=host, port=port, log_level="info")
    finally:
        verdell.backend.stop_background()
    return 0


def cmd_pack_apply(args) -> int:
    from .app import VerdellApp
    from .packs import apply_pack, install_job

    app = VerdellApp(Path(args.data_dir))
    result = apply_pack(app, Path(args.folder))
    if args.job:
        result["job"] = install_job(app, result["project_id"], Path(args.job))
    print(json.dumps(result, indent=2))
    return 0


def cmd_usage(args) -> int:
    from datetime import datetime

    from .app import VerdellApp

    app = VerdellApp(Path(args.data_dir))
    app.usage.set_caps(job=args.job_share, week=args.week_share)
    view = app.usage.overview()
    print(f"Left of each subscription this week (one job may use {view['job_share_percent']:.0f}%):")
    for row in view["subscriptions"]:
        left = "not read yet" if row["left_percent"] is None else (
            f"{row['left_percent']:.0f}% left, resets {datetime.fromtimestamp(row['resets_at']):%a %d %b %H:%M}")
        print(f"  {row['name']:<22} {left}; Verdell used {row['verdell_percent']:.0f}% of its "
              f"{row['verdell_share_percent']:.0f}% share")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="verdell")
    top = parser.add_subparsers(dest="group", required=True)
    serve = top.add_parser("serve", help="Launch the Verdell application")
    serve.add_argument("--data-dir", default=str(APP_DATA_DIR))
    serve.add_argument("--bind", default="127.0.0.1:17650")
    serve.set_defaults(func=cmd_serve)
    pack = top.add_parser("pack", help="Set a project up from a pack folder").add_subparsers(dest="command",
                                                                                           required=True)
    apply = pack.add_parser("apply", help="apply a pack; applying again adds nothing twice")
    apply.add_argument("folder")
    apply.add_argument("--job", default="", help="also put this job on the workbench, waiting for your go")
    apply.add_argument("--data-dir", default=str(APP_DATA_DIR))
    apply.set_defaults(func=cmd_pack_apply)
    usage = top.add_parser("usage", help="What is left of each subscription this week")
    usage.add_argument("--data-dir", default=str(APP_DATA_DIR))
    usage.add_argument("--job-share", type=float, help="percent of a week one job may use")
    usage.add_argument("--week-share", type=float, help="percent of a week Verdell may use in all")
    usage.set_defaults(func=cmd_usage)
    proof = top.add_parser("proof", help="Lantern Moth architecture proof").add_subparsers(dest="command", required=True)

    def common(p, *, member=True):
        p.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
        if member:
            p.add_argument("--member", default="Milo")
        return p

    run = common(proof.add_parser("run"), member=False)
    run.add_argument("--steer-window", type=float, default=0.0)
    run.add_argument("--hold-for-interrupt", action="store_true")
    run.add_argument("--critique-word-delay", type=float, default=0.25)
    run.add_argument("--timeout", type=float, default=300.0)
    run.add_argument("--max-iterations", type=int, default=12)
    run.add_argument("--live", action="store_true", help="named-provider routes (requires credentials in the environment)")
    run.add_argument("--steer", default="", help="optional human direction applied while Milo is running")
    run.add_argument("--author", default="human:chris")
    run.set_defaults(func=cmd_run)

    steer = common(proof.add_parser("steer"))
    steer.add_argument("text")
    steer.add_argument("--author", default="human:operator")
    steer.set_defaults(func=cmd_steer)

    interrupt = common(proof.add_parser("interrupt"))
    interrupt.add_argument("--reason", default="interrupted by human")
    interrupt.add_argument("--author", default="human:operator")
    interrupt.set_defaults(func=cmd_interrupt)

    resume = common(proof.add_parser("resume"))
    resume.add_argument("text")
    resume.add_argument("--author", default="human:operator")
    resume.add_argument("--route", default="")
    resume.add_argument("--timeout", type=float, default=300.0)
    resume.set_defaults(func=cmd_resume)

    review = common(proof.add_parser("review"), member=False)
    review.add_argument("artifact_id")
    review.add_argument("--decision", required=True, choices=["approve", "revise", "reject", "uncertain"])
    review.add_argument("--reviewer", required=True)
    review.add_argument("--rationale", default="")
    review.set_defaults(func=cmd_review)

    status = common(proof.add_parser("status"), member=False)
    status.add_argument("--artifact", default="")
    status.set_defaults(func=cmd_status)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if getattr(args, "data_dir", None):
        migrate_data_dir(Path(args.data_dir))
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
