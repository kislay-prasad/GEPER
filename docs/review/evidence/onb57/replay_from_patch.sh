#!/bin/bash
# Re-creates the DERIVED 0023-level tree of ONB-57 from git and the recorded patch, then checks it against the recorded manifest.
# usage: replay_from_patch.sh PATCH_FILE MANIFEST_FILE OUT_DIR       (OUT_DIR must not exist)
# PATCH_FILE    = recon_vs_35b0c31.patch   (sha256 f737b1fd2894835046e58d5b9aae556a80ec55d15691028507a45ddaafd3ac6a)
# MANIFEST_FILE = MANIFEST_0023_derived.sha256 in this directory (1366 lines, sha256 567b739e9ba3570b3d4f3d0ac306390294db5461129f788a341aa9755ee34190)
set -euo pipefail
PATCH=$(readlink -f "$1"); MANIFEST=$(readlink -f "$2"); OUT=$3
[ ! -e "$OUT" ] || { echo "OUT_DIR exists"; exit 2; }
echo "f737b1fd2894835046e58d5b9aae556a80ec55d15691028507a45ddaafd3ac6a  $PATCH" | sha256sum -c -
mkdir -p "$OUT"
git -C "$(git rev-parse --show-toplevel)" archive 35b0c31 | tar -x -C "$OUT"
# the patch was produced with `diff -ruN ref recon`, so strip one leading component and honour deletions (-N makes them empty-file diffs)
( cd "$OUT" && patch -p1 --remove-empty-files -s < "$PATCH" )
( cd "$OUT" && sha256sum -c --quiet "$MANIFEST" ) && echo "TREE MATCHES MANIFEST"
test "$(cd "$OUT" && find . -type f | wc -l)" = "$(wc -l < "$MANIFEST")" && echo "FILE COUNT MATCHES MANIFEST"
