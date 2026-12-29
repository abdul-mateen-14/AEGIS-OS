#!/bin/bash
# build.sh — the JAMMY rebuild of the Skia-toolkit app stack: aegis-icons,
# aegis-toolkit (CutefishToolkit / Skia), aegis-text-editor and
# aegis-system-monitor. The noble-built debs cannot run on jammy (they
# need libicu78 + libstdc++6 >= 14; jammy ships icu70/gcc-12), and the
# ISO consumes jammy-built debs only — same container pattern as
# aegis-island/aegis-id/aegis-roundcorners.
#
# Jammy blockers handled here:
#   * wayland-protocols >= 1.39 (jammy ships 1.25) — built from source
#     (data-only package, no deps beyond meson).
#   * the toolkit's Skia (chrome/m156) builds with clang (jammy clang-14).
# /src = the repo checkout (submodules present), /out = the debs.
set -euxo pipefail
export DEBIAN_FRONTEND=noninteractive

# the ubuntu:22.04 container image does not carry universe in its apt
# sources (qt6-svg-dev / kwin-dev / libjxl-dev / liblzfse-dev live there
# — run 220's aegis-apps-jammy died "Unable to locate package" in ~1 min)
if [ -f /etc/apt/sources.list.d/ubuntu.sources ]; then
  sed -i 's/^Components:.*/Components: main universe restricted multiverse/' /etc/apt/sources.list.d/ubuntu.sources
else
  echo 'deb http://archive.ubuntu.com/ubuntu jammy main restricted universe multiverse' \
    > /etc/apt/sources.list.d/jammy-full.list
fi
apt-get update -qq
apt-get install -y -qq build-essential cmake ninja-build clang pkg-config \
    git python3 file dpkg-dev debhelper \
    qt6-base-dev qt6-base-private-dev qt6-declarative-dev \
    qt6-declarative-private-dev qt6-svg-dev \
    libicu-dev libfontconfig-dev libfreetype-dev libharfbuzz-dev \
    libegl-dev libgles-dev libwayland-dev libxkbcommon-dev libsystemd-dev \
    libpng-dev libjpeg-dev liblcms2-dev libopenjp2-7-dev libabsl-dev \
    liblzfse-dev libzip-dev libwebp-dev libtiff-dev libheif-dev \
    zlib1g-dev libexpat1-dev libarchive-dev liblzma-dev libmtp-dev \
    libssh-dev libsmbclient-dev libudev-dev libbz2-dev libdrm-dev \
    libgbm-dev libfuse3-dev libjxl-dev meson >/dev/null

clang --version | head -1
pkg-config --modversion libjxl || true

# ── wayland-protocols ≥ 1.39 (the toolkit REQUIREDs it; jammy has 1.25)
git clone --quiet --depth 1 https://gitlab.freedesktop.org/wayland/wayland-protocols.git /tmp/wp
meson setup /tmp/wp/build /tmp/wp -Dtests=false >/dev/null
ninja -C /tmp/wp/build install >/dev/null
WPREV=$(pkg-config --modversion wayland-protocols)
echo "wayland-protocols $WPREV (jammy ships 1.25 — this is the fresh build)"

# dpkg-buildpackage writes into the tree (build dirs, the deb lands one
# level above the packaging dir) — /src is mounted read-only, so build
# from a writable copy that keeps the repo layout (debian/rules reaches
# the submodule sources through ../../../desktop/<repo> relative paths).
cp -a /src /work
cd /work

# ── aegis-icons (arch:all data package — the apps Depends on it)
(cd iso/packaging/aegis-icons && dpkg-buildpackage -us -uc -b)
dpkg -i iso/packaging/aegis-icons_*.deb

# ── aegis-toolkit: fetch Skia + compile (the heavy one, clang for C++20)
(cd iso/packaging/aegis-toolkit && CC=clang CXX=clang++ dpkg-buildpackage -us -uc -b)
dpkg -i iso/packaging/aegis-toolkit_*.deb
test -d /usr/lib/*/cmake/CutefishToolkit || test -d /usr/lib/cmake/CutefishToolkit || \
  { echo "CutefishToolkit CMake export MISSING"; exit 1; }

# ── the apps, against the jammy toolkit
(cd iso/packaging/aegis-text-editor && CC=clang CXX=clang++ dpkg-buildpackage -us -uc -b)
(cd iso/packaging/aegis-system-monitor && CC=clang CXX=clang++ dpkg-buildpackage -us -uc -b)

mkdir -p /out
cp -v iso/packaging/aegis-icons_*.deb /out/
cp -v iso/packaging/aegis-toolkit_*.deb /out/
cp -v iso/packaging/aegis-text-editor_*.deb /out/
cp -v iso/packaging/aegis-system-monitor_*.deb /out/
for d in /out/aegis-*.deb; do dpkg-deb -x "$d" /tmp/jammycheck; done
test -x /tmp/jammycheck/usr/bin/aegis-text-editor
test -x /tmp/jammycheck/usr/bin/aegis-system-monitor
echo "JAMMY-APPS-OK (icons + toolkit + text editor + system monitor)"
