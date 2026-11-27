#!/bin/bash
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd)"
output="$root/build"
app="$output/Codex Context Viewer.app"
mkdir -p "$output"
staging="$(mktemp -d "$output/.app-build.XXXXXX")"
trap 'rm -rf "$staging"' EXIT
contents="$staging/Contents"
mkdir -p "$contents/MacOS" "$contents/Resources" "$output/ModuleCache"
cp "$root/Info.plist" "$contents/"
cp "$root"/resources/{index.html,dashboard.css,dashboard.js,collector.py,prices.json} "$contents/Resources/"
target="$(uname -m)-apple-macos13.0"
swiftc -O -target "$target" -module-cache-path "$output/ModuleCache" "$root/main.swift" -o "$contents/MacOS/CodexContextViewer"
codesign --force --sign - "$staging" >/dev/null
if [[ -d "$app" ]]; then
  ditto "$staging" "$app"
else
  mv "$staging" "$app"
fi
codesign --verify "$app"
printf '%s\n' "$app"
