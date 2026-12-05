#!/usr/bin/env bash
# Strip gate (R80): scans every tracked file, path and content, with the private-string patterns the
# commit hooks use (<git common dir>/info/private-strings; not versioned, so no private name is in the repo).
# Prints each match and exits 1; prints nothing and exits 0 when clean. Fails closed: a missing or invalid
# patterns file, or a failed git or grep step, exits 2. Run it before each push.
set -u -o pipefail
cd "$(git rev-parse --show-toplevel)" || exit 2
patterns=$(bash scripts/hooks/_patterns.sh) || exit 2
trap 'rm -f "$patterns"' EXIT

git grep -n -I -i -E -f "$patterns" HEAD -- .
rc=$?
if [ $rc -eq 0 ]; then exit 1; elif [ $rc -ne 1 ]; then exit 2; fi

git ls-tree -r --name-only HEAD | grep -i -E -f "$patterns"
rc=$?
if [ $rc -eq 0 ]; then exit 1; elif [ $rc -ne 1 ]; then exit 2; fi
exit 0
