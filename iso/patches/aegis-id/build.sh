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
apt-get install -y \
    build-essential debhelper cmake \
    qt6-base-dev qt6-declarative-dev \
    qt6-quickcontrols2-dev \
    mesa-common-dev libgl1-mesa-dev libegl1-mesa-dev libglx-dev
dpkg -l | grep -a "^ii.*qt6" | awk '{print $2, $3}' | head -8

mkdir -p /build/repo/iso/packaging /build/repo/desktop
cp -r /src /build/repo/iso/packaging/aegis-id
cp -r /appsrc /build/repo/desktop/aegis-id
cd /build/repo/iso/packaging/aegis-id
dpkg-buildpackage -us -uc -b

cp /build/repo/iso/packaging/aegis-id_*.deb /out/
echo "aegis-id deb built: $(ls /out/aegis-id_*.deb)"
