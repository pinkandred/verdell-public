"""LAB's repository layer and turn shaping, against real git in a temporary folder."""

from __future__ import annotations

import json
import subprocess

import pytest

from verdell.lab import repo
from verdell.lab.shaping import ACT, PROPOSE, SHOW, THINK, TRY, shape


def _git(path, *args):
    return subprocess.run(["git", *args], cwd=path, check=True, capture_output=True, text=True).stdout


@pytest.fixture()
def project(tmp_path):
    path = tmp_path / "app"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "t@example.com")
    _git(path, "config", "user.name", "T")
    (path / "a.py").write_text("x = 1\n")
    (path / ".gitignore").write_text("secret.log\n")
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", "first")
    return path


def test_checkpoint_never_touches_the_index_head_or_branch(project):
    (project / "a.py").write_text("x = 2\n")
    _git(project, "add", "a.py")  # Chris staged something
    (project / "new.py").write_text("y = 1\n")
    head, index = _git(project, "rev-parse", "HEAD"), _git(project, "diff", "--cached", "--name-only")
    commit = repo.checkpoint(project, "test")
    assert _git(project, "rev-parse", "HEAD") == head
    assert _git(project, "diff", "--cached", "--name-only") == index
    assert _git(project, "rev-parse", "--abbrev-ref", "HEAD").strip() == "main"
    assert "refs/verdell/checkpoints/" in _git(project, "for-each-ref", "--format=%(refname)")
    # The snapshot holds the working tree, untracked files included.
    assert _git(project, "show", f"{commit}:new.py") == "y = 1\n"
    assert _git(project, "show", f"{commit}:a.py") == "x = 2\n"


def test_changes_since_and_restore_round_trip(project):
    (project / "secret.log").write_text("ignored\n")
    before = repo.checkpoint(project, "before")
    (project / "a.py").write_text("x = 3\n")
    (project / "b.py").write_text("made later\n")
    changes = repo.changes_since(project, before)
    assert {f["path"] for f in changes["files"]} == {"a.py", "b.py"}
    assert "+x = 3" in changes["diff"]

    result = repo.restore(project, before)
    assert (project / "a.py").read_text() == "x = 1\n"
    assert not (project / "b.py").exists()
    assert (project / "secret.log").read_text() == "ignored\n"  # ignored files are not Verdell's to touch
    assert set(result["restored"]) == {"a.py"} and result["removed"] == ["b.py"]

    # Putting it back is itself reversible.
    repo.restore(project, result["undo_checkpoint"])
    assert (project / "a.py").read_text() == "x = 3\n"
    assert (project / "b.py").read_text() == "made later\n"


def test_restore_recreates_deleted_files(project):
    before = repo.checkpoint(project, "before")
    (project / "a.py").unlink()
    repo.restore(project, before)
    assert (project / "a.py").read_text() == "x = 1\n"


def test_checkpoint_in_a_repository_with_no_commits(tmp_path):
    _git(tmp_path, "init", "-q")
    (tmp_path / "f.txt").write_text("hi\n")
    commit = repo.checkpoint(tmp_path, "empty")
    (tmp_path / "f.txt").write_text("changed\n")
    assert repo.changes_since(tmp_path, commit)["files"][0]["path"] == "f.txt"


def test_proof_runs_with_a_time_limit(project):
    passed = repo.run_proof(project, repo.ProofCommand("ok", "echo fine"))
    assert passed.passed and "fine" in passed.output
    failed = repo.run_proof(project, repo.ProofCommand("bad", "echo broken >&2; exit 3"))
    assert not failed.passed and failed.exit_code == 3 and "broken" in failed.output
    slow = repo.run_proof(project, repo.ProofCommand("slow", "sleep 30", timeout=1))
    assert slow.timed_out and not slow.passed and slow.seconds < 10


def test_detect_stack_reads_declared_commands(tmp_path):
    (tmp_path / "package.json").write_text(json.dumps({"scripts": {"test": "vitest", "build": "vite build",
                                                                   "typecheck": "tsc --noEmit"}}))
    stack = repo.detect_stack(tmp_path)
    commands = [p.command for p in stack.proof]
    assert "npm exec vitest run" in commands  # never the watch mode
    assert "npm run typecheck" in commands and "npm run build" in commands
    empty = tmp_path / "empty"
    empty.mkdir()
    assert repo.detect_stack(empty).notes  # says it has no proof instead of guessing


def test_status_of_a_folder_that_is_not_a_repository(tmp_path):
    assert repo.status(tmp_path)["git"] is False


@pytest.mark.parametrize("text,mode", [
    ("why does the login test fail on CI?", THINK),
    ("How is the proof system wired?", THINK),
    ("explain the routing layer", THINK),
    ("fix the typo in README", ACT),
    ("can you rename get_user to fetch_user?", ACT),
    ("bump the version to 0.2", ACT),
    ("implement OAuth login with refresh tokens", PROPOSE),
    ("Refactor the storage layer so every store shares one migration helper", PROPOSE),
    ("add a dark mode toggle that persists across the whole app", PROPOSE),
    ("just do it: change the button colour to green", ACT),
    ("show me the new header working", SHOW),
    ("prove it", SHOW),
    ("does it actually work?", SHOW),
    ("show me how the gate works", THINK),
    ("try making the header sticky", TRY),
    ("what if we cached the tide table?", TRY),
    ("Can you try a dark mode toggle?", TRY),
    ("try to fix the flaky test", ACT),
    ("try again", ACT),
])
def test_shaping(text, mode):
    assert shape(text).mode == mode


def test_caches_are_never_part_of_a_checkpoint(project):
    before = repo.checkpoint(project, "before")
    (project / "__pycache__").mkdir()
    (project / "__pycache__" / "a.cpython-313.pyc").write_bytes(b"x")
    (project / "node_modules" / "left-pad").mkdir(parents=True)
    (project / "node_modules" / "left-pad" / "index.js").write_text("module.exports = 1\n")
    assert repo.changes_since(project, before)["files"] == []


def test_an_isolated_copy_shares_installed_environments_and_brings_back_only_real_changes(project, tmp_path):
    (project / "node_modules" / "left-pad").mkdir(parents=True)
    (project / ".venv" / "bin").mkdir(parents=True)
    (project / "draft.py").write_text("uncommitted\n")
    base = repo.checkpoint(project, "base")
    copy = repo.open_copy(project, base, tmp_path / "copy")
    assert (copy / "draft.py").read_text() == "uncommitted\n"
    assert (copy / "node_modules").is_symlink() and (copy / ".venv").is_symlink()
    (copy / "a.py").write_text("x = 42\n")
    kept = repo.bring_back(project, copy, base)
    assert kept["applied"] and kept["files"] == ["a.py"]  # the linked environments are not changes
    assert (project / "a.py").read_text() == "x = 42\n" and not (project / "node_modules").is_symlink()
    repo.close_copy(project, copy)
    assert not copy.exists()
    assert len([l for l in _git(project, "worktree", "list").splitlines() if l.strip()]) == 1


def test_bringing_back_refuses_to_overwrite_what_changed_meanwhile(project, tmp_path):
    base = repo.checkpoint(project, "base")
    copy = repo.open_copy(project, base, tmp_path / "copy")
    (copy / "a.py").write_text("x = 2\n")
    (project / "a.py").write_text("x = 3\n")
    result = repo.bring_back(project, copy, base)
    assert not result["applied"] and result["conflicts"] == ["a.py"]
    assert (project / "a.py").read_text() == "x = 3\n"


def test_run_hints_come_from_the_projects_own_files(tmp_path):
    (tmp_path / "ui").mkdir()
    (tmp_path / "ui" / "package.json").write_text(json.dumps({"scripts": {"dev": "vite", "test": "vitest"}}))
    (tmp_path / "scripts").mkdir()
    for name in ("serve", "run_tests.sh"):
        script = tmp_path / "scripts" / name
        script.write_text("#!/bin/sh\n")
        script.chmod(0o755)
    hints = repo.run_hints(tmp_path)
    assert "`npm run dev` in ui/ (vite)" in hints and "`scripts/serve`" in hints
    assert not any("run_tests" in h for h in hints)


def test_how_chris_talks_to_members_and_teams():
    from types import SimpleNamespace as N
    from verdell.lab.team import LOOK, TOGETHER, addressed, read
    members = [N(id="m_iris", name="Iris Vale", role="concept artist"), N(id="m_ivo", name="Ivo Mercer", role="dir")]
    names = {"iris vale": "m_iris", "iris": "m_iris", "ivo mercer": "m_ivo", "ivo": "m_ivo", "godot engineer": "m_ivo"}
    assert addressed("Iris, what do you think of the header?", names) == ("m_iris", "what do you think of the header?")
    assert addressed("Godot Engineer, fix the player movement.", names) == ("m_ivo", "fix the player movement.")
    assert addressed("ok, the Godot Engineer: tighten the jump", names) == ("m_ivo", "tighten the jump")
    assert addressed("ask Iris what she thinks of the title", names) == ("m_iris", "what she thinks of the title")
    assert addressed("Okay, have Haiku make those changes.", names) is None
    assert addressed("fix the header, then run the tests", names) is None
    assert read("Iris and Claude, work it out together.", "propose", members).kind == TOGETHER
    assert read("Ask Iris to look at what was built.", "propose", members).kind == LOOK
    assert read("Iris, what do you think of the header?", "think", members) is None
