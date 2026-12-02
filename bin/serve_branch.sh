#!/usr/bin/env bash
# Serve an obi-one checkout so that every task it launches runs a given obi-one commit.
#
#   bin/serve_branch.sh start <launch-sha> [port]   default port 8101
#   bin/serve_branch.sh status [port]
#   bin/serve_branch.sh stop [port]
#
# The service code is the checkout in $OBI_ONE_DIR (default ../obi-one); launched jobs are
# submitted with ref=commit:<launch-sha>, normally the pin commit printed by
# bin/make_branch_pin.sh, whose dependencies/*.txt install that obi-one commit on the worker.
# The service runs detached; its log is $OBI_SCRIPTS_STATE/service-<port>.log, the place to read
# launch-system's reply when a launch fails with "Failed to submit task job".
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

cmd="${1:-}"; shift || true

pidfile() { echo "$STATE_DIR/service-$1.pid"; }
logfile() { echo "$STATE_DIR/service-$1.log"; }
reffile() { echo "$STATE_DIR/service-$1.ref"; }

# The obi-one lines of the commit's dependency files, to show what the worker will install.
pinned_deps() {
  local sha="$1" file
  for file in $(git -C "$OBI_ONE_DIR" ls-tree --name-only "$sha" "$DEPS_DIR/" | grep '\.txt$'); do
    git -C "$OBI_ONE_DIR" show "$sha:$file" | grep -E '^obi-one(\[|=| |@)' | sed "s|^|  $(basename "$file"): |"
  done
}

start() {
  local sha="${1:-}" port="${2:-8101}"
  is_sha "$sha" || die "usage: $0 start <40-hex launch sha> [port]"
  [ -x "$OBI_ONE_PYTHON" ] || die "no python at $OBI_ONE_PYTHON (set OBI_ONE_PYTHON, e.g. to another checkout's .venv/bin/python)"
  [ -f "$OBI_ONE_DIR/app/application.py" ] || die "$OBI_ONE_DIR is not an obi-one checkout (set OBI_ONE_DIR)"
  local holder; holder="$(port_pid "$port")"
  [ -z "$holder" ] || die "port $port is already in use by pid $holder ($0 status $port / $0 stop $port)"

  git -C "$OBI_ONE_DIR" cat-file -e "$sha^{commit}" 2>/dev/null \
    || git -C "$OBI_ONE_DIR" fetch -q origin "$sha" 2>/dev/null \
    || die "commit $sha is not on origin; push it first (bin/make_branch_pin.sh)"
  local deps; deps="$(pinned_deps "$sha")"
  info "Jobs will run commit $sha, whose launch dependencies install:"
  info "$deps"
  grep -q 'git+' <<<"$deps" || info "WARNING: no dependency file of $sha installs obi-one from git; workers will run the released obi-one wheel. Use bin/make_branch_pin.sh to test branch code."
  # The service runs the checkout's code; it should be the commit the pin was made from.
  local head parent; head="$(git -C "$OBI_ONE_DIR" rev-parse HEAD)"
  parent="$(git -C "$OBI_ONE_DIR" rev-parse "$sha^" 2>/dev/null || true)"
  if [ "$head" != "$parent" ] && [ "$head" != "$sha" ]; then
    info "WARNING: $OBI_ONE_DIR is at $(git -C "$OBI_ONE_DIR" log -1 --format='%h (%s)' HEAD) on branch '$(git -C "$OBI_ONE_DIR" branch --show-current)', but the pin $sha was made from ${parent:0:12}. The service will serve different code than the workers run; check out the feature commit there (or set OBI_ONE_DIR)."
  fi
  [ -f "$OBI_ONE_DIR/.env.run-local" ] || info "WARNING: $OBI_ONE_DIR/.env.run-local not found; the service may not start"

  spawn_detached "$(logfile "$port")" "$(pidfile "$port")" bash -c \
    'cd "$0" && set -a && { source .env.run-local 2>/dev/null || true; } && set +a && PYTHONPATH="$0" OBI_ONE_PORT="$1" OBI_ONE_LAUNCH_COMMIT="$2" exec "$3" "$4"' \
    "$OBI_ONE_DIR" "$port" "$sha" "$OBI_ONE_PYTHON" "$SCRIPTS_DIR/bin/serve_obi_one_branch.py"
  printf 'launch_commit=%s\ncode_dir=%s\ncode_head=%s\n' "$sha" "$OBI_ONE_DIR" \
    "$(git -C "$OBI_ONE_DIR" rev-parse HEAD)" >"$(reffile "$port")"

  local pid; pid="$(read_pid "$(pidfile "$port")")"
  for _ in $(seq 1 180); do
    grep -q "Application startup complete" "$(logfile "$port")" 2>/dev/null && break
    pid_alive "$pid" || { tail -30 "$(logfile "$port")" >&2; die "the service exited during startup"; }
    sleep 1
  done
  grep -q "Application startup complete" "$(logfile "$port")" || die "the service did not start within 180 s (log $(logfile "$port"))"
  info "Serving $OBI_ONE_DIR ($(git -C "$OBI_ONE_DIR" rev-parse --short HEAD)) at http://127.0.0.1:$port, launching commit:$sha"
  info "Log: $(logfile "$port")"
}

status() {
  local port="${1:-8101}" pid code
  pid="$(read_pid "$(pidfile "$port")")"
  pid_alive "$pid" || { info "No service started by this script on port $port"; [ -z "$(port_pid "$port")" ] || info "(port $port is used by pid $(port_pid "$port"))"; return 1; }
  code="$(curl -s -m 10 -o /dev/null -w '%{http_code}' "http://127.0.0.1:$port/docs" || true)"
  info "pid $pid, /docs -> $code, log $(logfile "$port")"
  [ -f "$(reffile "$port")" ] && sed 's/^/  /' "$(reffile "$port")" >&2
  [ "$code" = 200 ]
}

stop() {
  local port="${1:-8101}"
  stop_pidfile "$(pidfile "$port")"
  rm -f "$(reffile "$port")"
  [ -z "$(port_pid "$port")" ] && info "Stopped the service on port $port" || info "port $port is still held by pid $(port_pid "$port") (not started by this script)"
}

case "$cmd" in
  start) start "$@" ;;
  status) status "$@" ;;
  stop) stop "$@" ;;
  *) die "usage: $0 start <launch-sha> [port] | status [port] | stop [port]" ;;
esac
