#!/bin/sh
# Installs the versioned hooks for this clone (all its worktrees): core.hooksPath -> scripts/hooks.
# Creates <git common dir>/info/private-strings only if it is absent, with generic defaults.
# Add your own patterns (one extended regex per line) to that file by hand; it is never committed.
set -eu
root=$(git rev-parse --show-toplevel)
common_dir=$(git rev-parse --git-common-dir)
case "$common_dir" in /*) ;; *) common_dir="$root/$common_dir" ;; esac
chmod +x "$root/scripts/hooks/pre-commit" "$root/scripts/hooks/commit-msg"
git config core.hooksPath scripts/hooks
mkdir -p "$common_dir/info"
file="$common_dir/info/private-strings"
if [ ! -e "$file" ]; then
    # Written in two parts so this script does not match its own default patterns.
    {
        echo "# One extended regex per line. Lines starting with # are ignored."
        printf '%s%s\n' '/Use' 'rs/'
        printf '%s%s\n' '\.scr' 'atch'
    } > "$file"
    echo "created $file with default patterns; add the rest by hand"
else
    echo "kept existing $file"
fi
echo "hooks installed: core.hooksPath = scripts/hooks"
