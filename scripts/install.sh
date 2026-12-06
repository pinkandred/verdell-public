#!/usr/bin/env bash
# Install Verdell from a clone of this repository: the pinned Hermes Agent release, the Python environment and the UI.
#
# Safe to run again: each step checks what is already there and only does what is missing or out of date.
# Usage: scripts/install.sh
#
# Environment:
#   VERDELL_HERMES_DIR  where the Hermes Agent checkout lives (default: .deps/hermes-agent in this repository).
#                       An existing checkout is used as it is, but only if it is at the pinned commit.
#   VERDELL_SKIP_UI=1   skip the UI build (the server then answers the API only).
set -euo pipefail

HERMES_REPO="https://github.com/NousResearch/hermes-agent.git"
HERMES_TAG="v0.23.5"
HERMES_COMMIT="a428f5344f777ccafe389c79d5b09384abef1437"
PYTHON_VERSION="3.14"
NODE_MAJOR_MIN=18

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HERMES_DIR="${VERDELL_HERMES_DIR:-$ROOT/.deps/hermes-agent}"
VENV="$ROOT/.venv"
PY="$VENV/bin/python"

step() { printf '\n==> %s\n' "$*"; }
fail() { printf '\nerror: %s\n' "$1" >&2; [ $# -gt 1 ] && printf '%s\n' "${@:2}" >&2; exit 1; }

# ── 1. Requirements ──────────────────────────────────────────────────────────
step "Checking requirements"
case "$(uname -s)" in
  Linux|Darwin) ;;
  *) fail "Verdell runs on Linux or macOS; this is $(uname -s)." ;;
esac
command -v git >/dev/null || fail "git is not installed." "Install git with your package manager, then run this again."
command -v uv >/dev/null || fail "uv is not installed." \
  "Install it from https://docs.astral.sh/uv/ (for example: curl -LsSf https://astral.sh/uv/install.sh | sh)," \
  "then open a new shell and run this again."
if [ "${VERDELL_SKIP_UI:-0}" != "1" ]; then
  command -v node >/dev/null && command -v npm >/dev/null || fail "Node.js and npm are needed to build the UI." \
    "Install Node.js $NODE_MAJOR_MIN or later, or set VERDELL_SKIP_UI=1 to skip the UI."
  node_major="$(node -p 'process.versions.node.split(".")[0]')"
  [ "$node_major" -ge "$NODE_MAJOR_MIN" ] || fail "Node.js $NODE_MAJOR_MIN or later is needed; found $(node --version)."
fi
echo "ok: git, uv$([ "${VERDELL_SKIP_UI:-0}" = "1" ] || echo ", node $(node --version)")"

# ── 2. Hermes Agent, pinned ──────────────────────────────────────────────────
step "Hermes Agent $HERMES_TAG in $HERMES_DIR"
if [ -e "$HERMES_DIR" ] && [ ! -d "$HERMES_DIR/.git" ]; then
  fail "$HERMES_DIR exists but is not a git checkout." "Move it away, or point VERDELL_HERMES_DIR at a Hermes checkout."
fi
if [ ! -d "$HERMES_DIR/.git" ]; then
  mkdir -p "$(dirname "$HERMES_DIR")"
  git -c advice.detachedHead=false clone --quiet --branch "$HERMES_TAG" --depth 1 "$HERMES_REPO" "$HERMES_DIR" \
    || fail "Could not clone $HERMES_REPO." "Check your network connection, then run this again."
fi
have="$(git -C "$HERMES_DIR" rev-parse HEAD)"
if [ "$have" != "$HERMES_COMMIT" ]; then
  fail "$HERMES_DIR is at $have, not the pinned $HERMES_TAG ($HERMES_COMMIT)." \
    "Verdell is tested against that release only. Check it out there (git -C \"$HERMES_DIR\" checkout $HERMES_TAG)," \
    "or remove the folder and run this again to clone it fresh."
fi
echo "ok: $HERMES_TAG ($HERMES_COMMIT)"

# ── 3. Python environment ────────────────────────────────────────────────────
step "Python $PYTHON_VERSION environment in .venv"
if [ -x "$PY" ] && ! "$PY" -c "import sys; sys.exit(sys.version_info[:2] != (3, 14))" 2>/dev/null; then
  fail "$VENV uses $("$PY" --version 2>&1), not Python $PYTHON_VERSION." "Remove .venv and run this again."
fi
if [ ! -x "$PY" ]; then
  uv venv --quiet --python "$PYTHON_VERSION" "$VENV" \
    || fail "uv could not create a Python $PYTHON_VERSION environment." \
            "uv downloads Python when it is missing; check your network connection, then run this again."
fi
# Hermes's lock is applied as overrides, the way its own `uv sync` applies it.
lock="$(mktemp -t verdell-hermes-lock.XXXXXX)"
trap 'rm -f "$lock"' EXIT
(cd "$HERMES_DIR" && uv export --quiet --frozen --no-hashes --no-emit-project --format requirements-txt) \
  | { grep -vE '^\s*(-e|#|$)' || true; } > "$lock"
[ -s "$lock" ] || fail "Could not read Hermes's dependency lock from $HERMES_DIR/uv.lock."
uv pip install --quiet --python "$PY" --overrides "$lock" -e "$HERMES_DIR" -e "$ROOT[dev]" \
  || fail "Installing the Python packages failed (see the uv output above)."
"$PY" -c "import verdell, run_agent" 2>/dev/null || fail "The environment was built but Verdell or Hermes does not import."
echo "ok: $("$PY" --version)"

# ── 4. UI ────────────────────────────────────────────────────────────────────
if [ "${VERDELL_SKIP_UI:-0}" = "1" ]; then
  step "Skipping the UI (VERDELL_SKIP_UI=1)"
else
  step "UI build in ui/dist"
  stamp="$ROOT/ui/node_modules/.verdell-lock-sha"
  want="$(git hash-object "$ROOT/ui/package-lock.json")"
  if [ ! -f "$stamp" ] || [ "$(cat "$stamp")" != "$want" ]; then
    (cd "$ROOT/ui" && npm ci --no-fund --no-audit --loglevel=error) \
      || fail "npm ci failed in ui/ (see the npm output above)."
    echo "$want" > "$stamp"
  fi
  if ! build_log="$(cd "$ROOT/ui" && npm run --silent build 2>&1)"; then
    printf '%s\n' "$build_log" >&2
    fail "The UI build failed (output above)."
  fi
  [ -f "$ROOT/ui/dist/index.html" ] || fail "The UI build finished but ui/dist/index.html is missing."
  echo "ok: ui/dist"
fi

# ── 5. Agent programs ────────────────────────────────────────────────────────
step "Agent routes"
found=""
for program in claude codex agy; do
  command -v "$program" >/dev/null && found="$found $program"
done
if [ -n "$found" ]; then
  echo "ok: command line programs on PATH:$found"
else
  echo "note: none of claude, codex or agy is on PATH. Members can still use API routes through Hermes,"
  echo "      such as Grok (see 'Routes' in the README)."
fi

printf '\nDone. Start Verdell with:\n  .venv/bin/verdell serve\nthen open http://127.0.0.1:17650\n'
