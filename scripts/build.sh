#!/bin/sh
# Cross-build couchclip. Makes in dist/:
#   io.github.jubilantslips.couchclip_<version>_all.ipk   what Homebrew Channel installs
#   couchclip-<version>.tar.gz                             the same, with install-tv.sh
# and for a release also what Homebrew Channel reads, see ipk.py.
# Run inside docker/Dockerfile, or on a Linux host with the webOS SDK in
# /opt/arm-webos-linux-gnueabi_sdk-buildroot (host gcc is needed for flatcc).
# PICCAP=ON builds only the engine, to run in place of the one inside PicCap.
#   docker build -t couchclip-build docker
#   docker run --rm -v "$PWD:/work" couchclip-build
set -eu
SDK="${WEBOS_SDK:-/opt/arm-webos-linux-gnueabi_sdk-buildroot}"
VERSION="${VERSION:-$(git describe --tags --always 2>/dev/null || echo dev)}"
BUILD="${BUILD_DIR:-build}"
export PATH="$SDK/bin:$PATH"

cmake -S capture -B "$BUILD" -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_TOOLCHAIN_FILE="$SDK/share/buildroot/toolchainfile.cmake" -DPICCAP="${PICCAP:-OFF}" \
    -DCOUCHCLIP_VERSION="$VERSION"
cmake --build "$BUILD" -j"$(nproc)"

python3 -B scripts/check_backends.py "$BUILD"

NAME="couchclip-$VERSION"
[ "${PICCAP:-OFF}" = OFF ] || NAME="couchclip-piccap-$VERSION"
PKG="dist/$NAME"
rm -rf "$PKG"
mkdir -p "$PKG"
if [ "${PICCAP:-OFF}" = OFF ]; then
    ENGINE="$BUILD/engine"
    rm -rf "$ENGINE"
    mkdir "$ENGINE"
else
    ENGINE="$PKG"
    cp tools/couchclip-save.sh tools/ts2mp4.py tools/replay-config.example.json "$PKG"/
fi
cp "$BUILD"/hyperion-webos "$BUILD"/lib*_backend.so "$ENGINE"/
arm-linux-strip "$ENGINE"/hyperion-webos "$ENGINE"/*.so
if [ "${PICCAP:-OFF}" = OFF ]; then
    IPK=$(python3 -B scripts/ipk.py "$ENGINE" "$VERSION" dist)
    cp "dist/$IPK" app/setup.py tools/install-tv.sh tools/tv-report.sh "$PKG"/
fi
cp -r LICENSE licenses "$PKG"/
cp capture/LICENSE "$PKG/licenses/hyperion-webos.txt"
tar czf "$PKG.tar.gz" -C dist "$NAME"
(cd dist && sha256sum "$NAME.tar.gz" | tee "$NAME.tar.gz.sha256")
