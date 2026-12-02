#!/usr/bin/env bash
# List, and with --yes delete, the throwaway pin branches of bin/make_branch_pin.sh on origin.
#
#   bin/cleanup_branch_pins.sh                     list the pin branches
#   bin/cleanup_branch_pins.sh --yes <branch>...   delete the named ones
#
# Origin is the shared openbraininstitute/obi-one repository. Delete the pins of a test when done
# testing; deleting needs explicit branch names, and only branches named tmp/e2e-* whose tip
# commit subject starts with "TMP: pin" are ever deleted (with their local copy, if any).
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
    git -C "$OBI_ONE_DIR" push -q origin --delete "$branch" 2>&1 | grep -v '^remote:' >&2 || true
    [ -z "$(git -C "$OBI_ONE_DIR" ls-remote --heads origin "$branch")" ] || die "could not delete $branch on origin"
    info "deleted $branch"
    # A local copy (e.g. from a pin made by hand) goes too, if it is a pin commit as well.
    if local_sha="$(git -C "$OBI_ONE_DIR" rev-parse -q --verify "refs/heads/$branch")" \
       && git -C "$OBI_ONE_DIR" log -1 --format=%s "$local_sha" | grep -q "^$PIN_SUBJECT_PREFIX"; then
      git -C "$OBI_ONE_DIR" branch -q -D "$branch" && info "deleted the local branch $branch"
    fi
  else
    info "$branch  $(git -C "$OBI_ONE_DIR" log -1 --format='%cr by %an: %s' "$sha")"
  fi
done < <(git -C "$OBI_ONE_DIR" ls-remote --heads origin 'tmp/e2e-*')

[ "$found" -gt 0 ] || info "No pin branches found."
[ "$delete" = 1 ] || [ "$found" = 0 ] || info "To delete the pins of your test: $0 --yes <branch>..."
