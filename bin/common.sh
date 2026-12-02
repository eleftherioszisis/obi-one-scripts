# Shared settings and helpers for the bin/ scripts. Source it; do not run it.
#
#   OBI_ONE_DIR        obi-one checkout to serve (default: ../obi-one next to this repo)
#   OBI_ONE_PYTHON     interpreter (default: $OBI_ONE_DIR/.venv/bin/python)
#   OBI_SCRIPTS_STATE  pid files and logs of the long-running processes (default /tmp/obi-one-scripts)

SCRIPTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OBI_ONE_DIR="${OBI_ONE_DIR:-$SCRIPTS_DIR/../obi-one}"
OBI_ONE_DIR="$(cd "$OBI_ONE_DIR" 2>/dev/null && pwd || echo "$OBI_ONE_DIR")"
OBI_ONE_PYTHON="${OBI_ONE_PYTHON:-$OBI_ONE_DIR/.venv/bin/python}"
# Absolute, as serve_branch.sh runs it from inside OBI_ONE_DIR (keep the venv's symlink as is).
case "$OBI_ONE_PYTHON" in
  /*) ;;
  *) if python_dir="$(cd "$(dirname "$OBI_ONE_PYTHON")" 2>/dev/null && pwd)"; then
       OBI_ONE_PYTHON="$python_dir/$(basename "$OBI_ONE_PYTHON")"
     fi ;;
esac
STATE_DIR="${OBI_SCRIPTS_STATE:-/tmp/obi-one-scripts}"
OBI_ONE_REPO_URL="https://github.com/openbraininstitute/obi-one.git"
DEPS_DIR="launch_scripts/launch_task_for_single_config_asset/dependencies"
PIN_SUBJECT_PREFIX="TMP: pin"
mkdir -p "$STATE_DIR"

die() { echo "ERROR: $*" >&2; exit 1; }
info() { echo "$*" >&2; }

# The pid listening on a local TCP port, if any (empty, and success, when nothing listens).
port_pid() {
  if command -v lsof >/dev/null 2>&1; then
    { lsof -nP -iTCP:"$1" -sTCP:LISTEN -t 2>/dev/null || true; } | head -1
  else
    { ss -ltnpH "sport = :$1" 2>/dev/null || true; } | grep -oE 'pid=[0-9]+' | head -1 | cut -d= -f2 || true
  fi
}

pid_alive() { [ -n "${1:-}" ] && kill -0 "$1" 2>/dev/null; }

read_pid() { [ -f "$1" ] && cat "$1" || true; }

# Run a command detached from this shell (it survives the caller exiting) with its output in
# a log file; the pid is written to a pid file. With setsid the pid is also its process group.
spawn_detached() {
  local log="$1" pidfile="$2"; shift 2
  if command -v setsid >/dev/null 2>&1; then
    setsid nohup "$@" >"$log" 2>&1 </dev/null &
  else
    nohup "$@" >"$log" 2>&1 </dev/null &
  fi
  echo $! >"$pidfile"
}

# Stop what spawn_detached started: its process group when it has one, else the process and its
# children. Only pids from our own pid files are touched; nothing is matched by name.
stop_pidfile() {
  local pidfile="$1" pid
  pid="$(read_pid "$pidfile")"
  if pid_alive "$pid"; then
    if [ "$(ps -o pgid= -p "$pid" | tr -d ' ')" = "$pid" ]; then
      kill -- "-$pid" 2>/dev/null || true
    else
      pkill -P "$pid" 2>/dev/null || true
      kill "$pid" 2>/dev/null || true
    fi
    for _ in $(seq 1 20); do pid_alive "$pid" || break; sleep 0.5; done
    pid_alive "$pid" && kill -9 "$pid" 2>/dev/null || true
  fi
  rm -f "$pidfile"
}

# Fail with the fix when OBI_ONE_DIR is not a git checkout of obi-one.
require_obi_one_checkout() {
  git -C "$OBI_ONE_DIR" rev-parse --git-dir >/dev/null 2>&1 && [ -f "$OBI_ONE_DIR/app/application.py" ] \
    || die "$OBI_ONE_DIR is not an obi-one checkout; set OBI_ONE_DIR to one (default: ../obi-one next to this repository)"
}

is_sha() { [[ "$1" =~ ^[0-9a-f]{40}$ ]]; }
