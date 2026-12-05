"""What LAB knows about a repository, read and changed with plain git and the project's own commands.

Nothing here decides what work means. It reads a folder (stack, branch, what changed), takes checkpoints that never
touch Chris's index, branch or stash, puts a folder back to a checkpoint, and runs proof commands with a time limit.

Checkpoints are commits built through a private index (``GIT_INDEX_FILE``) from the working tree as it is, tracked and
untracked files alike (ignored files excluded), and kept under ``refs/verdell/checkpoints/``. Chris's staging area,
HEAD and branches are never moved.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

CHECKPOINT_REFS = "refs/verdell/checkpoints"
#: Build output and caches, even in a repository whose .gitignore forgot them: never project state, and a snapshot of
#: node_modules would copy thousands of files into the object store.
_CACHE_NAMES = (
    "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".venv", "venv", ".godot",
    ".next", ".turbo", ".cache")
_NEVER_SNAPSHOT = tuple(pattern for name in _CACHE_NAMES
                        for pattern in (f":(exclude,glob)**/{name}/**", f":(exclude,glob)**/{name}"))
#: Environments a Try copy borrows from the real folder instead of rebuilding (they are never project state).
_SHARED_ENVIRONMENTS = ("node_modules", ".venv", "venv")
#: Proof output kept for the result card and the inspect view.
OUTPUT_TAIL = 6000


class RepoError(RuntimeError):
    """A git operation LAB needed did not work (with git's own words)."""


@dataclass(frozen=True, slots=True)
class ProofCommand:
    """One way this project shows that work is done."""

    label: str
    command: str
    timeout: int = 600
    #: ``test`` / ``build`` / ``check``: what kind of evidence it is.
    kind: str = "test"

    def as_dict(self) -> dict:
        return {"label": self.label, "command": self.command, "timeout": self.timeout, "kind": self.kind}

    @classmethod
    def from_dict(cls, data: dict) -> "ProofCommand":
        return cls(label=str(data.get("label") or data.get("command") or "check"), command=str(data["command"]),
                   timeout=int(data.get("timeout") or 600), kind=str(data.get("kind") or "test"))


@dataclass(frozen=True, slots=True)
class ProofResult:
    label: str
    command: str
    passed: bool
    exit_code: int | None
    seconds: float
    output: str
    timed_out: bool = False

    def as_dict(self) -> dict:
        return {"label": self.label, "command": self.command, "passed": self.passed, "exit_code": self.exit_code,
                "seconds": round(self.seconds, 1), "output": self.output, "timed_out": self.timed_out}


@dataclass(frozen=True, slots=True)
class Stack:
    """What the folder is, as far as its files say."""

    languages: tuple[str, ...] = ()
    markers: tuple[str, ...] = ()
    proof: tuple[ProofCommand, ...] = ()
    notes: tuple[str, ...] = field(default=())

    def as_dict(self) -> dict:
        return {"languages": list(self.languages), "markers": list(self.markers),
                "proof": [p.as_dict() for p in self.proof], "notes": list(self.notes)}


# ── reading a folder ─────────────────────────────────────────────────────────
def is_git(path: Path) -> bool:
    try:
        return _git(path, "rev-parse", "--is-inside-work-tree").strip() == "true"
    except RepoError:
        return False


def detect_stack(path: Path) -> Stack:
    """The languages and the proof commands a folder's own files declare. Declared commands only: nothing guessed
    from a language alone runs as proof unless the tool that would run it is configured in the folder."""
    path = Path(path)
    languages: list[str] = []
    markers: list[str] = []
    proof: list[ProofCommand] = []
    notes: list[str] = []

    run_tests = path / "scripts" / "run_tests.sh"
    if run_tests.is_file():
        markers.append("scripts/run_tests.sh")
        proof.append(ProofCommand("Project test runner", "scripts/run_tests.sh", timeout=1800))

    package = path / "package.json"
    if package.is_file():
        markers.append("package.json")
        languages.append("JavaScript/TypeScript")
        try:
            scripts = json.loads(package.read_text(encoding="utf-8")).get("scripts") or {}
        except (OSError, ValueError):
            scripts = {}
        runner = "pnpm" if (path / "pnpm-lock.yaml").exists() else "yarn" if (path / "yarn.lock").exists() else "npm"
        for name, kind in (("typecheck", "check"), ("lint", "check"), ("test", "test"), ("build", "build")):
            script = scripts.get(name)
            if not script or "no test specified" in str(script):
                continue
            # A watch-mode test script never finishes; vitest has a one-shot form.
            if name == "test" and str(script).strip() in ("vitest", "jest --watch"):
                proof.append(ProofCommand("Tests", f"{runner} exec vitest run" if "vitest" in script
                                          else f"{runner} test -- --watchAll=false", kind="test"))
                continue
            proof.append(ProofCommand({"typecheck": "Type check", "lint": "Lint", "test": "Tests",
                                       "build": "Build"}[name], f"{runner} run {name}", kind=kind))

    pyproject = path / "pyproject.toml"
    if pyproject.is_file() or (path / "setup.py").is_file():
        markers.append("pyproject.toml" if pyproject.is_file() else "setup.py")
        languages.append("Python")
        if not run_tests.is_file() and ((path / "tests").is_dir() or (path / "test").is_dir()):
            python = ".venv/bin/python" if (path / ".venv" / "bin" / "python").exists() else "python3"
            proof.append(ProofCommand("Tests", f"{python} -m pytest -q -x", timeout=900))

    if (path / "Cargo.toml").is_file():
        markers.append("Cargo.toml")
        languages.append("Rust")
        proof.append(ProofCommand("Tests", "cargo test --quiet", timeout=1200))
    if (path / "go.mod").is_file():
        markers.append("go.mod")
        languages.append("Go")
        proof.append(ProofCommand("Tests", "go test ./...", timeout=900))
    if (path / "project.godot").is_file():
        markers.append("project.godot")
        languages.append("Godot")
        if shutil.which("godot"):
            # The project loads and its main scene runs without script errors; and its own tests, when it has them.
            proof.append(ProofCommand("Godot runs the game", "out=$(godot --headless --path . --quit-after 90 2>&1); "
                                      "echo \"$out\" | tail -20; ! echo \"$out\" | grep -qE 'SCRIPT ERROR|Parse Error|"
                                      "Failed to load|ERROR: '", timeout=180, kind="check"))
            if (path / "tests" / "run_tests.gd").is_file():
                proof.append(ProofCommand("Godot tests", "godot --headless --path . --script res://tests/run_tests.gd",
                                          timeout=300))
        else:
            notes.append("Godot project, but Godot is not installed here, so LAB cannot run it as proof.")
    makefile = path / "Makefile"
    if makefile.is_file() and not proof:
        markers.append("Makefile")
        try:
            text = makefile.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        if "\ntest:" in "\n" + text:
            proof.append(ProofCommand("Tests", "make test", timeout=900))
    for sub in ("ui", "web", "frontend", "app"):
        # A monorepo's front end usually has its own package with its own checks.
        if (path / sub / "package.json").is_file() and not package.is_file():
            nested = detect_stack(path / sub)
            if nested.proof:
                markers.append(f"{sub}/package.json")
                if "JavaScript/TypeScript" not in languages:
                    languages.append("JavaScript/TypeScript")
                proof.extend(ProofCommand(f"{p.label} ({sub})", f"cd {shlex.quote(sub)} && {p.command}",
                                          p.timeout, p.kind) for p in nested.proof if p.kind != "build")
    if not proof:
        notes.append("No test or build command found. Tell Verdell how this project proves work is done.")
    return Stack(tuple(dict.fromkeys(languages)), tuple(markers), tuple(proof), tuple(notes))


def run_hints(path: Path) -> list[str]:
    """How the project runs, as its own files declare it, for Show Me. Declared commands only."""
    path = Path(path)
    hints = []
    for sub in ("", "ui", "web", "frontend", "app", "client"):
        package = (path / sub / "package.json") if sub else path / "package.json"
        if not package.is_file():
            continue
        try:
            scripts = json.loads(package.read_text(encoding="utf-8")).get("scripts") or {}
        except (OSError, ValueError):
            continue
        where = f"in {sub}/" if sub else "at the top level"
        for name in ("dev", "start", "preview", "serve", "storybook"):
            if scripts.get(name):
                hints.append(f"`npm run {name}` {where} ({scripts[name]})")
    if (path / "project.godot").is_file():
        hints.append("a Godot project (run the main scene)")
    for name in ("manage.py", "app.py", "main.py"):
        if (path / name).is_file():
            hints.append(f"`python {name}` may start it")
    launcher = path / "scripts"
    if launcher.is_dir():
        for script in sorted(launcher.iterdir())[:40]:
            if script.is_file() and os.access(script, os.X_OK) and "test" not in script.name and any(w in script.name for w in ("serve", "start",
                                                                                                    "run", "dev")):
                hints.append(f"`scripts/{script.name}`")
    return hints[:8]


def status(path: Path) -> dict:
    """Branch, uncommitted files and the last few commits. Empty facts for a folder that is not a git repository."""
    path = Path(path)
    if not is_git(path):
        return {"git": False, "branch": "", "dirty": [], "commits": [], "ahead": 0}
    branch = _git(path, "rev-parse", "--abbrev-ref", "HEAD").strip()
    dirty = [line[3:] for line in _git(path, "status", "--porcelain", "--untracked-files=normal").splitlines()
             if len(line) > 3]
    commits = []
    try:
        log = _git(path, "log", "-8", "--format=%h%x1f%s%x1f%ct")
    except RepoError:
        log = ""  # a repository with no commits yet
    for line in log.splitlines():
        parts = line.split("\x1f")
        if len(parts) == 3:
            commits.append({"hash": parts[0], "subject": parts[1], "at": float(parts[2])})
    return {"git": True, "branch": branch, "dirty": dirty, "commits": commits}


def top_level(path: Path, limit: int = 40) -> list[str]:
    """The folder's first level, so a plan can name real places. Hidden and dependency folders are left out."""
    skip = {"node_modules", ".git", ".venv", "venv", "__pycache__", "dist", "build", "target", ".godot"}
    try:
        entries = sorted(Path(path).iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    except OSError:
        return []
    names = [p.name + ("/" if p.is_dir() else "") for p in entries if p.name not in skip and not p.name.startswith(".")]
    return names[:limit]


def files(path: Path, limit: int = 300) -> list[str]:
    """The project's own files (tracked and new, ignored ones excluded), so a plan names real places."""
    path = Path(path)
    if not is_git(path):
        return []
    try:
        listed = _git(path, "ls-files", "--cached", "--others", "--exclude-standard").splitlines()
    except RepoError:
        return []
    return sorted(dict.fromkeys(listed))[:limit]


# ── checkpoints ──────────────────────────────────────────────────────────────
def checkpoint(path: Path, label: str) -> str:
    """Snapshot the working tree as it is now into a commit under ``refs/verdell/checkpoints``. Returns the commit.

    Chris's index, HEAD and stash are untouched: the snapshot is staged into a throwaway index file."""
    path = Path(path)
    tree = _snapshot_tree(path)
    parent = []
    try:
        parent = ["-p", _git(path, "rev-parse", "--verify", "HEAD").strip()]
    except RepoError:
        pass
    env = {"GIT_AUTHOR_NAME": "Verdell", "GIT_AUTHOR_EMAIL": "verdell@localhost",
           "GIT_COMMITTER_NAME": "Verdell", "GIT_COMMITTER_EMAIL": "verdell@localhost"}
    commit = _git(path, "commit-tree", tree, *parent, "-m", f"Verdell checkpoint: {label}", env=env).strip()
    ref = f"{CHECKPOINT_REFS}/{int(time.time() * 1000)}-{commit[:8]}"
    _git(path, "update-ref", ref, commit)
    return commit


def changes_since(path: Path, commit: str) -> dict:
    """What changed in the working tree since a checkpoint: files with added/removed line counts, and the patch."""
    path = Path(path)
    now = _snapshot_tree(path)
    then = _git(path, "rev-parse", f"{commit}^{{tree}}").strip()
    files = []
    for line in _git(path, "diff", "--numstat", "--no-renames", then, now).splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            added, removed, name = parts
            files.append({"path": name, "added": int(added) if added.isdigit() else 0,
                          "removed": int(removed) if removed.isdigit() else 0, "binary": added == "-"})
    diff = _git(path, "diff", "--no-renames", "--no-color", then, now) if files else ""
    return {"files": files, "diff": diff[:200_000], "truncated": len(diff) > 200_000, "tree": now}


def restore(path: Path, commit: str) -> dict:
    """Put the working tree back the way a checkpoint recorded it. The state being replaced is checkpointed first,
    so putting something back can itself be undone. Only files that differ are touched; HEAD, branch and Chris's
    index stay where they are."""
    path = Path(path)
    before = checkpoint(path, "before putting a checkpoint back")
    then = _git(path, "rev-parse", f"{commit}^{{tree}}").strip()
    now = _git(path, "rev-parse", f"{before}^{{tree}}").strip()
    restored, removed = [], []
    for line in _git(path, "diff", "--name-status", "--no-renames", then, now).splitlines():
        status_code, _, name = line.partition("\t")
        if status_code.startswith("A"):
            # Present now, absent at the checkpoint: it was made after, so it goes.
            target = path / name
            if target.is_file() or target.is_symlink():
                target.unlink()
                removed.append(name)
        else:
            restored.append(name)
    if restored:
        with _private_index(path) as env:
            _git(path, "read-tree", commit, env=env)
            _git(path, "checkout-index", "-f", "--", *restored, env=env)
    return {"restored": restored, "removed": removed, "undo_checkpoint": before}


def pin(path: Path, tree: str, label: str, parent: str = "") -> str:
    """Keep a tree the working folder had (e.g. right after a change landed) as a checkpoint, so "the state that
    change produced" stays restorable and is never garbage-collected. Returns the commit."""
    path = Path(path)
    env = {"GIT_AUTHOR_NAME": "Verdell", "GIT_AUTHOR_EMAIL": "verdell@localhost",
           "GIT_COMMITTER_NAME": "Verdell", "GIT_COMMITTER_EMAIL": "verdell@localhost"}
    args = ["commit-tree", tree, *(["-p", parent] if parent else []), "-m", f"Verdell checkpoint: {label}"]
    commit = _git(path, *args, env=env).strip()
    _git(path, "update-ref", f"{CHECKPOINT_REFS}/{int(time.time() * 1000)}-{commit[:8]}", commit)
    return commit


def exists(path: Path, commit: str) -> bool:
    """Whether a checkpoint can still be restored in this repository."""
    if not commit:
        return False
    try:
        _git(Path(path), "cat-file", "-e", f"{commit}^{{commit}}")
        return True
    except RepoError:
        return False


def current_tree(path: Path) -> str:
    """The working folder as it is now, as a tree (nothing is recorded or moved)."""
    return _snapshot_tree(Path(path))


def plan_restore(path: Path, commit: str) -> dict:
    """What putting the folder back to ``commit`` would change, without changing anything: each file restored to its
    content then, or removed because it did not exist then, with line counts."""
    path = Path(path)
    now = _snapshot_tree(path)
    then = _git(path, "rev-parse", f"{commit}^{{tree}}").strip()
    counts = {}
    for line in _git(path, "diff", "--numstat", "--no-renames", then, now).splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            counts[parts[2]] = (int(parts[0]) if parts[0].isdigit() else 0, int(parts[1]) if parts[1].isdigit() else 0)
    files = []
    for line in _git(path, "diff", "--name-status", "--no-renames", then, now).splitlines():
        code, _, name = line.partition("\t")
        # Read from now back to then: a line added since then is removed by the restore.
        added, removed = counts.get(name, (0, 0))
        action = "remove" if code.startswith("A") else "bring back" if code.startswith("D") else "restore"
        files.append({"path": name, "action": action, "lines_removed": added, "lines_restored": removed})
    diff = _git(path, "diff", "--no-renames", "--no-color", now, then) if files else ""
    return {"files": files, "tree": now, "diff": diff[:120_000]}


def latest_checkpoint(path: Path) -> str:
    """The newest checkpoint Verdell took in this repository (its ref names carry the time), or ''."""
    try:
        refs = _git(Path(path), "for-each-ref", "--format=%(refname) %(objectname)", CHECKPOINT_REFS).splitlines()
    except RepoError:
        return ""
    best = max(((int(r.split()[0].rsplit("/", 1)[-1].split("-", 1)[0]), r.split()[1]) for r in refs
                if r.split()[0].rsplit("/", 1)[-1].split("-", 1)[0].isdigit()), default=(0, ""))
    return best[1]


def unrecorded(path: Path, since_commit: str) -> list[str]:
    """Files that differ from ``since_commit`` now: work no checkpoint has seen (Chris's hand edits, for example)."""
    if not since_commit:
        return []
    path = Path(path)
    now = _snapshot_tree(path)
    then = _git(path, "rev-parse", f"{since_commit}^{{tree}}").strip()
    return [n for n in _git(path, "diff", "--name-only", "--no-renames", then, now).splitlines() if n]


# ── isolated copies (Try It) ─────────────────────────────────────────────────
def open_copy(path: Path, base: str, dest: Path) -> Path:
    """An isolated working copy of the project exactly as it was at checkpoint ``base`` — uncommitted work included
    — as a detached git worktree at ``dest``. The real folder, its branch and its index are not touched. Installed
    environments (node_modules, .venv) are linked from the real folder so the copy runs without a reinstall."""
    path, dest = Path(path), Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    _git(path, "worktree", "add", "--detach", "--quiet", str(dest), base)
    for name in _SHARED_ENVIRONMENTS:
        for source in [path / name, *[child / name for child in path.iterdir()
                                      if child.is_dir() and not child.name.startswith(".")]]:
            if source.is_dir() and not source.is_symlink():
                target = dest / source.relative_to(path)
                if not target.exists() and target.parent.is_dir():
                    target.symlink_to(source, target_is_directory=True)
    return dest


def close_copy(path: Path, dest: Path) -> None:
    """Remove an isolated copy. The checkpoint it started from stays, so nothing about it is lost."""
    try:
        _git(Path(path), "worktree", "remove", "--force", str(dest))
    except RepoError:
        import shutil
        shutil.rmtree(dest, ignore_errors=True)
    try:
        _git(Path(path), "worktree", "prune")
    except RepoError:
        pass


def bring_back(path: Path, copy: Path, base: str) -> dict:
    """Apply what changed in an isolated copy (since ``base``) to the real folder. The real folder is checkpointed
    first, so keeping can be undone. If the real folder changed the same lines meanwhile nothing is applied and the
    clashing files are named."""
    path = Path(path)
    now = _snapshot_tree(Path(copy))
    then = _git(path, "rev-parse", f"{base}^{{tree}}").strip()
    patch = _git(path, "diff", "--binary", "--no-renames", "--full-index", then, now)
    if not patch.strip():
        return {"applied": False, "files": [], "conflicts": [], "undo_checkpoint": ""}
    before = checkpoint(path, "before keeping an experiment")
    check = _run_git(path, ["apply", "--check", "--binary", "--whitespace=nowarn", "-"], patch)
    if check.returncode != 0:
        conflicts = sorted({m.group(1).strip() for m in
                            re.finditer(r"^error: (?:patch failed: )?([^:\n]+):", check.stderr, re.M)})
        return {"applied": False, "files": [], "conflicts": conflicts or [check.stderr.strip()[:300]],
                "undo_checkpoint": before}
    applied = _run_git(path, ["apply", "--binary", "--whitespace=nowarn", "-"], patch)
    if applied.returncode != 0:
        raise RepoError(applied.stderr.strip() or "git apply failed")
    files = [line.split("\t")[-1] for line in _git(path, "diff", "--name-only", "--no-renames", then, now).splitlines()]
    return {"applied": True, "files": files, "conflicts": [], "undo_checkpoint": before}


def _run_git(path: Path, args: list[str], stdin: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    return subprocess.run(["git", *args], cwd=str(path), input=stdin, capture_output=True, text=True,
                          errors="replace", env=env, timeout=120)


# ── proof ────────────────────────────────────────────────────────────────────
def run_proof(path: Path, command: ProofCommand) -> ProofResult:
    """Run one proof command in the project folder, in its own process group, bounded by its time limit."""
    started = time.monotonic()
    env = {**os.environ, "CI": "1", "FORCE_COLOR": "0", "NO_COLOR": "1"}
    try:
        proc = subprocess.Popen(["bash", "-lc", command.command], cwd=str(path), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, errors="replace", env=env,
                                start_new_session=True)
    except OSError as exc:
        return ProofResult(command.label, command.command, False, None, 0.0, str(exc))
    try:
        output, _ = proc.communicate(timeout=command.timeout)
        timed_out = False
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        output, _ = proc.communicate()
        timed_out = True
    seconds = time.monotonic() - started
    tail = (output or "")[-OUTPUT_TAIL:]
    passed = proc.returncode == 0 and not timed_out
    return ProofResult(command.label, command.command, passed, proc.returncode, seconds, tail, timed_out)


def _kill_group(proc: subprocess.Popen) -> None:
    import signal
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(5)
    except (ProcessLookupError, subprocess.TimeoutExpired, PermissionError):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


# ── git plumbing ─────────────────────────────────────────────────────────────
def _snapshot_tree(path: Path) -> str:
    with _private_index(path) as env:
        try:
            _git(path, "read-tree", "HEAD", env=env)
        except RepoError:
            pass  # no commits yet: start from an empty index
        _git(path, "add", "-A", "--", ".", *_NEVER_SNAPSHOT, env=env)
        return _git(path, "write-tree", env=env).strip()


class _private_index:
    """A throwaway index file, so staging a snapshot never touches the one Chris uses."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def __enter__(self) -> dict:
        handle, self._file = tempfile.mkstemp(prefix="verdell-index-")
        os.close(handle)
        os.unlink(self._file)
        return {"GIT_INDEX_FILE": self._file}

    def __exit__(self, *exc) -> None:
        for suffix in ("", ".lock"):
            try:
                os.unlink(self._file + suffix)
            except FileNotFoundError:
                pass


def _git(path: Path, *args: str, env: dict | None = None) -> str:
    full_env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C", **(env or {})}
    try:
        proc = subprocess.run(["git", *args], cwd=str(path), capture_output=True, text=True, errors="replace",
                              env=full_env, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RepoError(str(exc)) from exc
    if proc.returncode != 0:
        raise RepoError((proc.stderr or proc.stdout).strip() or f"git {args[0]} failed")
    return proc.stdout
