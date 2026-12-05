# Shared by the hooks. Prints the path of a clean copy of the private-strings file
# (no blank or comment lines). Exits 1 (fail closed) when the file is missing, empty,
# or holds a pattern that grep cannot compile.
common_dir=$(git rev-parse --git-common-dir) || exit 1
src="$common_dir/info/private-strings"
if [ ! -s "$src" ]; then
    echo "hook: $src is missing or empty; run scripts/install-hooks.sh (commit refused)" >&2
    exit 1
fi
clean=$(mktemp "${TMPDIR:-/tmp}/private-strings.XXXXXX") || exit 1
grep -v -e '^[[:space:]]*$' -e '^[[:space:]]*#' "$src" > "$clean"
if [ ! -s "$clean" ]; then
    echo "hook: $src has no patterns (commit refused)" >&2
    rm -f "$clean"
    exit 1
fi
# grep exits 2 on a pattern it cannot compile: refuse, never read that as "no match".
grep -q -i -E -f "$clean" /dev/null
if [ $? -eq 2 ]; then
    echo "hook: $src holds an invalid pattern (commit refused)" >&2
    rm -f "$clean"
    exit 1
fi
echo "$clean"
