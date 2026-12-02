#!/usr/bin/env bash
# Push a throwaway commit that makes cloud workers install a given obi-one commit.
#
#   bin/make_branch_pin.sh <feature-sha> [dependency.txt ...]
#
# Workers install a task's launch_scripts/.../dependencies/<name>.txt, whose obi-one line pins
# the last release. This creates, in a temporary worktree (the checkout in $OBI_ONE_DIR is not
# touched), a commit on top of <feature-sha> that rewrites that line to
# `obi-one[<extras>] @ git+https://github.com/openbraininstitute/obi-one.git@<feature-sha>` in
# the given files (default: every dependencies/*.txt), and pushes it to tmp/e2e-<short-sha>.
# It never touches the feature branch. Prints PIN_COMMIT=<sha> and BRANCH=<name> on stdout;
# pass PIN_COMMIT to bin/serve_branch.sh start. Delete the branch when done testing with
# bin/cleanup_branch_pins.sh --yes <BRANCH>.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

feature="${1:-}"; shift || true
is_sha "$feature" || die "usage: $0 <40-hex feature sha> [dependency.txt ...]"
require_obi_one_checkout
git -C "$OBI_ONE_DIR" cat-file -e "$feature^{commit}" 2>/dev/null \
  || git -C "$OBI_ONE_DIR" fetch -q origin "$feature" 2>/dev/null \
  || die "commit $feature is not on origin; push the feature branch first"

short="${feature:0:8}"
branch="tmp/e2e-$short"
# Reuse a pin of the same commit if one was pushed already.
if existing="$(git -C "$OBI_ONE_DIR" ls-remote --heads origin "$branch" | cut -f1)" && [ -n "$existing" ]; then
  git -C "$OBI_ONE_DIR" fetch -q origin "$branch"
  if [ "$(git -C "$OBI_ONE_DIR" rev-parse "$existing^")" = "$feature" ] \
     && git -C "$OBI_ONE_DIR" log -1 --format=%s "$existing" | grep -q "^$PIN_SUBJECT_PREFIX"; then
    info "Reusing the existing pin $branch"
    info "When done testing, delete it: bin/cleanup_branch_pins.sh --yes $branch"
    echo "PIN_COMMIT=$existing"; echo "BRANCH=$branch"
    exit 0
  fi
  branch="$branch-$(date +%Y%m%d%H%M%S)"
fi

worktree="$(mktemp -d)/obi-one-pin"
cleanup() { git -C "$OBI_ONE_DIR" worktree remove --force "$worktree" 2>/dev/null || true; git -C "$OBI_ONE_DIR" branch -q -D "$branch" 2>/dev/null || true; }
trap cleanup EXIT
git -C "$OBI_ONE_DIR" worktree add -q -b "$branch" "$worktree" "$feature"

cd "$worktree"
if [ $# -gt 0 ]; then
  files=(); for name in "$@"; do files+=("$DEPS_DIR/$(basename "$name")"); done
else
  files=("$DEPS_DIR"/*.txt)
fi
changed=0
for file in "${files[@]}"; do
  [ -f "$file" ] || die "no such dependency file: $file"
  if grep -qE '^obi-one(\[[^]]*\])?([=<>~!].*)?$' "$file"; then
    sed -i.bak -E "s#^obi-one(\[[^]]*\])?([=<>~!].*)?\$#obi-one\1 @ git+$OBI_ONE_REPO_URL@$feature#" "$file"
    rm -f "$file.bak"
    changed=$((changed + 1))
    info "pinned $(basename "$file"): $(grep -E '^obi-one' "$file")"
  fi
done
[ "$changed" -gt 0 ] || die "no obi-one line to pin in ${files[*]}"

git commit -q -am "$PIN_SUBJECT_PREFIX launch deps to obi-one $short for cloud testing (do not merge)"
git push -q origin "$branch" 2>&1 | grep -v '^remote:' >&2 || true
pin="$(git rev-parse HEAD)"
[ "$(git ls-remote --heads origin "$branch" | cut -f1)" = "$pin" ] || die "push of $branch failed"
info "Pushed $branch"
info "When done testing, delete it: bin/cleanup_branch_pins.sh --yes $branch"
echo "PIN_COMMIT=$pin"
echo "BRANCH=$branch"
