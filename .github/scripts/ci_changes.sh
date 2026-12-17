#!/usr/bin/env bash
# Decides which CI jobs a push needs, so the checks only run when something they check changed,
# and how wide the test matrix is.
#
# Writes to $GITHUB_OUTPUT (or stdout when run by hand), with the reason in the log:
#   code=true|false   lint, types, tests and the wheel build
#   os=[...]          JSON list of runners for the test matrix
#   python=[...]      JSON list of Python versions for the test matrix
#
#   code      runs when the push changes src/, tests/ or pyproject.toml, unless the pull request
#             (or, before one is open, the head commit) is titled `docs: ...` / `docs(scope): ...`.
#             A docs change never needs the tests.
#   always    runs on "Run workflow" by hand, when CI itself changes (ci.yml or this script),
#             and whenever the changed files cannot be worked out, so a doubt never skips a check.
#   never     on the release pull request (branch release-please--...) and the release commit on
#             main ("chore(main): release X.Y.Z"): they only change version numbers and
#             CHANGELOG.md, and publish.yml tests the tag again before uploading.
#
# Matrix: full (Ubuntu, macOS, Windows x Python 3.10 to 3.14) on main and when started by hand,
# reduced (Ubuntu x 3.10 and 3.14) on other branches. Windows and macOS run once the change
# reaches main, and publish.yml re-checks the tag before anything is uploaded.
#
# What counts as "the push": on main, the commits since the previous push (before..sha); on any
# other branch, everything the branch adds to main (merge-base..sha). The whole branch, not just
# the latest push, so a later docs-only push cannot skip code changes made earlier.
#
# Inputs (from the workflow): EVENT, REF, SHA, BEFORE, REPO, HEAD_MSG, and GH_TOKEN for the
# pull request lookup.
set -uo pipefail

out() { if [[ -n "${GITHUB_OUTPUT:-}" ]]; then echo "$1" >> "$GITHUB_OUTPUT"; else echo "$1"; fi; }

FULL_OS='["ubuntu-24.04","macos-latest","windows-latest"]'
FULL_PY='["3.10","3.11","3.12","3.13","3.14"]'
if [[ "${REF:-}" == "refs/heads/main" || "${EVENT:-}" == "workflow_dispatch" ]]; then
  echo "Full matrix."
  out "os=$FULL_OS"; out "python=$FULL_PY"
else
  echo "Reduced matrix (branch): Ubuntu only, oldest and newest Python."
  out 'os=["ubuntu-24.04"]'; out 'python=["3.10","3.14"]'
fi

all() { echo "$1"; out code=true; exit 0; }
none() { echo "$1"; out code=false; exit 0; }

[[ "${EVENT:-}" == "workflow_dispatch" ]] && all "Started by hand: running everything."
[[ "${REF:-}" == refs/heads/release-please--* ]] && none "Release pull request: checks skipped."
[[ "$(head -n1 <<<"${HEAD_MSG:-}")" == "chore(main): release"* ]] && none "Release commit: checks skipped."

ZERO=0000000000000000000000000000000000000000
if [[ "${REF:-}" == "refs/heads/main" ]]; then
  BASE="${BEFORE:-}"
  if [[ -z "$BASE" || "$BASE" == "$ZERO" ]] || ! git cat-file -e "$BASE^{commit}" 2>/dev/null; then
    all "No previous commit to compare with on main: running everything."
  fi
else
  BASE=$(git merge-base origin/main "$SHA" 2>/dev/null) || all "No merge base with main: running everything."
fi

FILES=$(git diff --name-only "$BASE" "$SHA" 2>/dev/null) || all "Could not list the changed files: running everything."
echo "Changed since ${BASE:0:7}:"
while IFS= read -r f; do echo "  ${f:-(nothing)}"; done <<<"$FILES"

if grep -qE '^(\.github/workflows/ci\.yml|\.github/scripts/ci_changes\.sh)$' <<<"$FILES"; then
  all "CI itself changed: running everything."
fi

# The title that decides "docs": the branch's open pull request, else the head commit's subject.
# On main a squash merge's subject is the pull request's title, so the head commit is enough.
TITLE=""
if [[ "${REF:-}" != "refs/heads/main" && -n "${REPO:-}" ]]; then
  TITLE=$(gh api "repos/$REPO/commits/$SHA/pulls" --jq '[.[] | select(.state == "open")][0].title // ""' 2>/dev/null || true)
fi
[[ -z "$TITLE" ]] && TITLE=$(head -n1 <<<"${HEAD_MSG:-}")
echo "Title: ${TITLE:-(none)}"

if ! grep -qE '^(src|tests)/|^pyproject\.toml$' <<<"$FILES"; then
  none "code: skipped, no code files changed."
fi
if grep -qE '^docs(\([^)]*\))?!?:' <<<"$TITLE"; then
  none "code: skipped, the title is docs."
fi
all "code: runs, code files changed."
