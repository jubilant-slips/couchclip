#!/bin/sh
# Cross-build couchclip and package dist/couchclip-<version>.tar.gz.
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

NAME="couchclip-$VERSION"
[ "${PICCAP:-OFF}" = OFF ] || NAME="couchclip-piccap-$VERSION"
PKG="dist/$NAME"
rm -rf "$PKG"
mkdir -p "$PKG"
if [ "${PICCAP:-OFF}" = OFF ]; then
    ENGINE="$PKG/engine"
    mkdir "$ENGINE"
    cp capture/services.json "$ENGINE"/
    cp -r app tools/install-tv.sh tools/tv-report.sh "$PKG"/
    echo "$VERSION" > "$PKG/app/version.txt"
    # The TV only takes a version of three numbers, which a release has.
    if echo "$VERSION" | grep -qxE '[0-9]+\.[0-9]+\.[0-9]+'; then
        sed -i "s/\"version\": \"[^\"]*\"/\"version\": \"$VERSION\"/" "$PKG/app/appinfo.json"
    fi
    rm -rf "$PKG/app/__pycache__"
else
    ENGINE="$PKG"
    cp tools/replay-config.example.json "$PKG"/
fi
cp "$BUILD"/hyperion-webos "$BUILD"/lib*_backend.so "$ENGINE"/
cp tools/couchclip-save.sh tools/ts2mp4.py "$PKG"/
cp -r LICENSE licenses "$PKG"/
cp capture/LICENSE "$PKG/licenses/hyperion-webos.txt"
arm-linux-strip "$ENGINE"/hyperion-webos "$ENGINE"/*.so
tar czf "$PKG.tar.gz" -C dist "$NAME"
(cd dist && sha256sum "$NAME.tar.gz" | tee "$NAME.tar.gz.sha256")
