#!/usr/bin/env bash
set -euo pipefail

repo_url="https://github.com/odoo/odoo.git"
themes_repo_url="https://github.com/odoo/design-themes.git"
root_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
odoo_dir="$root_dir/odoo"
themes_dir="$root_dir/design-themes"

if [[ $# -eq 0 ]]; then
    echo "usage: $0 <version> [version ...]" >&2
    exit 1
fi

fetch_repo() {
    local repo_url="$1"
    local dest="$2"
    local version="$3"
    local name="$4"

    if [[ -e "$dest" ]]; then
        if ! git -C "$dest" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
            echo "error: $dest exists but is not a git checkout" >&2
            exit 1
        fi
        if [[ -n "$(git -C "$dest" status --porcelain)" ]]; then
            echo "error: $dest has uncommitted changes; commit or discard them before updating" >&2
            exit 1
        fi
        echo "Updating $name $version in $dest"
        git -C "$dest" fetch --depth 1 origin "+refs/heads/$version:refs/remotes/origin/$version"
        if git -C "$dest" show-ref --verify --quiet "refs/heads/$version"; then
            git -C "$dest" checkout "$version"
        else
            git -C "$dest" checkout -b "$version" "refs/remotes/origin/$version"
        fi
        git -C "$dest" reset --hard "refs/remotes/origin/$version"
    else
        echo "Cloning $name $version into $dest"
        git clone --depth 1 --single-branch --branch "$version" "$repo_url" "$dest"
    fi

    echo "$name $version ready: $dest ($(git -C "$dest" rev-parse --short HEAD))"
}

mkdir -p "$odoo_dir" "$themes_dir"

for version in "$@"; do
    # just parses numeric recipe arguments, so `18.0` arrives as `18`.
    if [[ "$version" =~ ^[0-9]+$ ]]; then
        version="$version.0"
    fi
    if [[ -z "$version" || "$version" == */* || "$version" == "." || "$version" == ".." || "$version" =~ [[:space:]] ]]; then
        echo "error: invalid Odoo version/branch: '$version'" >&2
        exit 1
    fi

    fetch_repo "$repo_url" "$odoo_dir/$version" "$version" "Odoo"
    fetch_repo "$themes_repo_url" "$themes_dir/$version" "$version" "design-themes"
done
