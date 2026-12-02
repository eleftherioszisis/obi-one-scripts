#!/usr/bin/env bash
# List, and with --yes delete, the throwaway pin branches of bin/make_branch_pin.sh on origin.
#
#   bin/cleanup_branch_pins.sh                     list the pin branches
#   bin/cleanup_branch_pins.sh --yes <branch>...   delete the named ones
#
# Origin is the shared openbraininstitute/obi-one repository: deleting needs explicit branch
# names (ask the user which), and only branches named tmp/e2e-* whose tip commit subject starts
# with "TMP: pin" are ever deleted.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

delete=0
if [ "${1:-}" = "--yes" ]; then delete=1; shift; fi
wanted=("$@")
require_obi_one_checkout
if [ "$delete" = 1 ] && [ ${#wanted[@]} -eq 0 ]; then
  die "--yes needs the names of the branches to delete (run $0 to list them)"
fi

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
    info "$branch  $(git -C "$OBI_ONE_DIR" log -1 --format='%cr by %an: %s' "$sha")"
  fi
done < <(git -C "$OBI_ONE_DIR" ls-remote --heads origin 'tmp/e2e-*')

[ "$found" -gt 0 ] || info "No pin branches found."
[ "$delete" = 1 ] || [ "$found" = 0 ] || info "To delete: $0 --yes <branch>... (ask the user which)"
