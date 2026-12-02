#!/usr/bin/env bash
# Port-forward the staging launch-system to https://127.0.0.1:4444 through the AWS bastion.
#
#   bin/tunnel.sh [start]   start it in the background (no-op if it already answers), with a
#                         keepalive: SSM closes a port-forward that is idle for ~20 minutes
#   bin/tunnel.sh status    exit 0 if launch-system answers through it
#   bin/tunnel.sh stop      stop the tunnel and the keepalive this script started
#
# Needs the AWS profile BastionUserAccess-staging (see README) and the Session Manager plugin.
# An expired SSO session is renewed with `aws sso login` when run from a terminal; otherwise
# (e.g. from an agent) it stops and says to run that command.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

export AWS_PROFILE="${AWS_PROFILE:-BastionUserAccess-staging}"
LOCAL_PORT="${TUNNEL_PORT:-4444}"
REMOTE_HOST="${TUNNEL_REMOTE_HOST:-staging.cell-a.openbraininstitute.org}"
HEALTH_URL="https://127.0.0.1:$LOCAL_PORT/api/launch-system/version"
TUNNEL_PID="$STATE_DIR/tunnel.pid"
KEEPALIVE_PID="$STATE_DIR/tunnel-keepalive.pid"
TUNNEL_LOG="$STATE_DIR/tunnel.log"

healthy() { [ "$(curl -sk -m 10 -o /dev/null -w '%{http_code}' "$HEALTH_URL" || true)" = 200 ]; }

ensure_keepalive() {
  pid_alive "$(read_pid "$KEEPALIVE_PID")" && return
  spawn_detached /dev/null "$KEEPALIVE_PID" bash -c \
    "while :; do curl -sk -m 10 -o /dev/null '$HEALTH_URL' || true; sleep 60; done"
}

start() {
  if healthy; then
    ensure_keepalive
    info "Tunnel up: $HEALTH_URL"
    return
  fi
  local holder
  holder="$(port_pid "$LOCAL_PORT")"
  [ -z "$holder" ] || die "port $LOCAL_PORT is held by pid $holder but launch-system does not answer there; stop it first ($0 stop, or kill $holder)"
  command -v aws >/dev/null 2>&1 || die "the AWS CLI (aws) is not installed; see README.md (AWS access)"
  command -v session-manager-plugin >/dev/null 2>&1 || die "the AWS Session Manager plugin (session-manager-plugin) is not installed; see README.md (AWS access)"

  if ! aws sts get-caller-identity >/dev/null 2>&1; then
    if [ -t 0 ]; then
      aws sso login
    else
      die "AWS SSO session for $AWS_PROFILE expired. Run: aws sso login --profile $AWS_PROFILE (an agent should ask the user to run it, e.g. '! aws sso login --profile $AWS_PROFILE')"
    fi
  fi
  local instance
  instance="$(aws ec2 describe-instances \
    --filters "Name=tag:Name,Values=*Bastion*" "Name=instance-state-name,Values=running" \
    --query 'Reservations[0].Instances[0].InstanceId' --output text)"
  [[ "$instance" == i-* ]] || die "no running bastion instance found ($instance)"

  spawn_detached "$TUNNEL_LOG" "$TUNNEL_PID" aws ssm start-session --target "$instance" \
    --document-name AWS-StartPortForwardingSessionToRemoteHost \
    --parameters "{\"host\":[\"$REMOTE_HOST\"],\"portNumber\":[\"443\"],\"localPortNumber\":[\"$LOCAL_PORT\"]}"
  for _ in $(seq 1 60); do
    healthy && break
    pid_alive "$(read_pid "$TUNNEL_PID")" || { tail -20 "$TUNNEL_LOG" >&2; die "the SSM session exited"; }
    sleep 1
  done
  healthy || { tail -20 "$TUNNEL_LOG" >&2; die "launch-system does not answer at $HEALTH_URL"; }
  ensure_keepalive
  info "Tunnel up: $HEALTH_URL (via $instance; log $TUNNEL_LOG)"
}

status() {
  local tunnel keepalive
  tunnel="$(read_pid "$TUNNEL_PID")"; keepalive="$(read_pid "$KEEPALIVE_PID")"
  pid_alive "$tunnel" && info "tunnel pid $tunnel" || info "tunnel: not started by this script"
  pid_alive "$keepalive" && info "keepalive pid $keepalive" || info "keepalive: not running"
  if healthy; then
    info "launch-system answers at $HEALTH_URL"
  else
    info "launch-system does NOT answer at $HEALTH_URL"
    return 1
  fi
}

stop() {
  stop_pidfile "$KEEPALIVE_PID"
  stop_pidfile "$TUNNEL_PID"
  local holder
  holder="$(port_pid "$LOCAL_PORT")"
  [ -z "$holder" ] && info "Tunnel stopped" || info "port $LOCAL_PORT is still held by pid $holder (not started by this script)"
}

case "${1:-start}" in
  start) start ;;
  status) status ;;
  stop) stop ;;
  *) die "usage: $0 [start|status|stop]" ;;
esac
