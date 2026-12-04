#!/usr/bin/env bash
# Build a pinned, checksum-verified FreeBayes from the upstream release source tarball.
#
#   scripts/build_freebayes.sh <install-prefix>      # installs <prefix>/bin/freebayes
#
# Supply-chain rules (see docs/FREEBAYES_PIN.md):
#   * the source tarball is fetched from the upstream GitHub release and its sha256 is compared with TWO independent pins: the
#     value below and the one in the bioconda recipe (recorded in docs/FREEBAYES_PIN.md). A mismatch aborts the build.
#   * nothing downloaded is executed; the binary is compiled here from the verified source and run only after it is built.
#   * the build uses freebayes' own vendored vcflib/SeqLib/fastahack/smithwaterman (-Dprefer_system_deps=false). Linking the
#     distro's vcflib 1.0.9 instead produces a binary that aborts (std::vector bounds assertion) as soon as an alternate allele
#     is genotyped, because it does not match the vcflib this FreeBayes version was written against.
#
# System packages needed (Debian/Ubuntu): build-essential meson ninja-build pkg-config zlib1g-dev liblzma-dev libhts-dev
#   libwfa2-dev libsimde-dev   (meson from pip works too)
set -euo pipefail

VERSION="1.3.10"
SRC_SHA256="f828738176b38987d40cd8180d68d77af90163384f4ed9a16bb05cfa2fdb5a71"
URL="https://github.com/freebayes/freebayes/releases/download/v${VERSION}/freebayes-${VERSION}-src.tar.gz"

PREFIX="${1:?usage: build_freebayes.sh <install-prefix>}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

curl -fsSL -o "$WORK/fb-src.tgz" "$URL"
GOT="$(sha256sum "$WORK/fb-src.tgz" | cut -d' ' -f1)"
if [ "$GOT" != "$SRC_SHA256" ]; then
    echo "FATAL: freebayes source checksum mismatch: expected $SRC_SHA256, got $GOT" >&2
    exit 2
fi

mkdir "$WORK/src"
tar -xzf "$WORK/fb-src.tgz" -C "$WORK/src"
cd "$WORK/src/freebayes-${VERSION}"
CXXFLAGS="-I$PWD/contrib" meson setup build --buildtype=release -Dprefer_system_deps=false --prefix="$PREFIX" >/dev/null
ninja -C build
mkdir -p "$PREFIX/bin"
install -m 0755 build/freebayes "$PREFIX/bin/freebayes"

REPORTED="$("$PREFIX/bin/freebayes" --version | tr -d '[:space:]')"
case "$REPORTED" in
    *"v${VERSION}") ;;
    *) echo "FATAL: built binary reports '$REPORTED', expected v${VERSION}" >&2; exit 3 ;;
esac
echo "freebayes v${VERSION} installed at $PREFIX/bin/freebayes"
sha256sum "$PREFIX/bin/freebayes"
