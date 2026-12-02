#!/usr/bin/env bash
# List, and with --yes delete, the throwaway pin branches of bin/make_branch_pin.sh on origin.
#
#   bin/cleanup_branch_pins.sh [--yes] [branch ...]
#
# Only branches named tmp/e2e-* whose tip commit subject starts with "TMP: pin" are considered,
# so nothing else on origin is ever deleted. Name branches to limit the cleanup to them.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

delete=0
if [ "${1:-}" = "--yes" ]; then delete=1; shift; fi
wanted=("$@")

found=0
while read -r sha ref; do
  branch="${ref#refs/heads/}"
  if [ ${#wanted[@]} -gt 0 ] && [[ ! " ${wanted[*]} " == *" $branch "* ]]; then continue; fi
  git -C "$OBI_ONE_DIR" fetch -q origin "$branch" 2>/dev/null || continue
  subject="$(git -C "$OBI_ONE_DIR" log -1 --format=%s "$sha")"
  [[ "$subject" == "$PIN_SUBJECT_PREFIX"* ]] || { info "skip $branch (tip is not a pin commit: $subject)"; continue; }
  found=$((found + 1))
  if [ "$delete" = 1 ]; then
    git -C "$OBI_ONE_DIR" push -q origin --delete "$branch" && info "deleted $branch"
  else
    info "$branch  $(git -C "$OBI_ONE_DIR" log -1 --format='%cr: %s' "$sha")"
  fi
done < <(git -C "$OBI_ONE_DIR" ls-remote --heads origin 'tmp/e2e-*')

[ "$found" -gt 0 ] || info "No pin branches found."
[ "$delete" = 1 ] || [ "$found" = 0 ] || info "Rerun with --yes to delete them."
