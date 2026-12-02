#!/bin/bash
# Build the openmediavault-omve plugin package into dist/.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
src="$root/plugin/openmediavault-omve"
version=$(sed -n 's/^Version: //p' "$src/DEBIAN/control")
mkdir -p "$root/dist"
dpkg-deb --root-owner-group -Zxz --build "$src" "$root/dist/openmediavault-omve_${version}_all.deb"
