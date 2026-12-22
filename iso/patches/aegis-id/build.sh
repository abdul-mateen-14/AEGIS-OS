#!/bin/bash
# Build the aegis-id deb inside the SAME base the ISO uses (jammy), so its
# Qt6 deps resolve from the stock archive — the noble-built debs from the
# packaging-debs job are deliberately NOT consumed by the ISO job
# (glibc/Qt mismatch). Mirrors iso/patches/cutefish-settings/build.sh.
#
# The packaging's debian/rules builds from ../../../desktop/aegis-id
# (repo-relative), so reproduce that layout inside /build/repo:
#   /src   -> /build/repo/iso/packaging/aegis-id   (deb source)
#   /appsrc-> /build/repo/desktop/aegis-id         (CMake source)
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

apt-get update -qq
apt-get install -y --no-install-recommends \
    build-essential debhelper cmake \
    qt6-base-dev qt6-declarative-dev >/dev/null

mkdir -p /build/repo/iso/packaging /build/repo/desktop
cp -r /src /build/repo/iso/packaging/aegis-id
cp -r /appsrc /build/repo/desktop/aegis-id
cd /build/repo/iso/packaging/aegis-id
dpkg-buildpackage -us -uc -b

cp /build/repo/iso/packaging/aegis-id_*.deb /out/
echo "aegis-id deb built: $(ls /out/aegis-id_*.deb)"
