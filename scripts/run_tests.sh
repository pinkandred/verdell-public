#!/usr/bin/env bash
# Bounded, sequential test runner for this workstation.
#
# Each group runs alone, in its own process and its own cgroup (memory cap, swap disabled,
# wall-clock timeout), with a throwaway HOME so neither ~/.hermes nor real credentials are visible.
# Groups never run concurrently. Usage: scripts/run_tests.sh [group ...]
set -uo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
PY="$ROOT/.venv/bin/python"
MEM="${VERDELL_TEST_MEMORY:-4G}"
TIMEOUT="${VERDELL_TEST_TIMEOUT:-900}"
LOGDIR="${VERDELL_TEST_LOGDIR:-$ROOT/.test-logs}"
if [ $# -gt 0 ]; then SUITES=("$@"); else SUITES=(architecture unit compat integration proof application); fi
mkdir -p "$LOGDIR"
overall=0
for suite in "${SUITES[@]}"; do
  home=$(mktemp -d -t verdell-test-home-XXXX)
  log="$LOGDIR/$suite.log"
  : > "$log"
  start=$(date +%s)
  systemd-run --user --wait --collect --quiet \
    -p MemoryMax="$MEM" -p MemorySwapMax=0 -p RuntimeMaxSec=$((TIMEOUT + 60)) \
    -p WorkingDirectory="$ROOT" -p StandardOutput=append:"$log" -p StandardError=inherit \
    -E PATH="$ROOT/.venv/bin:/usr/bin:/bin" -E HOME="$home" -E TZ=UTC -E LANG=C.UTF-8 \
    -E PYTHONUTF8=1 -E PYTHONHASHSEED=0 -E VERDELL_DISABLE_DISCOVERY=1 \
    /usr/bin/timeout -k 20 "$TIMEOUT" "$PY" -m pytest "tests/$suite" -q -rfEx -p no:cacheprovider
  rc=$?
  echo "[$suite] exit=$rc in $(( $(date +%s) - start ))s — $(grep -E '^[0-9]+ (passed|failed)|passed|failed|error' "$log" | tail -1)"
  rm -rf "$home"
  [ $rc -ne 0 ] && overall=1
done
exit $overall
