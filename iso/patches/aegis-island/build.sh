#!/bin/bash
# build.sh — compile aegis-island and pack the deb inside the jammy
# container (the same base the ISO uses; every build dep resolves from
# the stock jammy archive). Mounted /in (this dir) → /out (the deb).
# Mirrors iso/patches/aegis-id/build.sh in spirit but packs manually
# like aegis-roundcorners (no debian/ dir needed for one binary).
set -euxo pipefail
export DEBIAN_FRONTEND=noninteractive

apt-get update -qq
# mesa-common-dev + the GL dev stack: Qt6Gui's WrapOpenGL dependency
# needs the OpenGL headers (OPENGL_INCLUDE_DIR) or find_package(Qt6
# COMPONENTS Quick) FAILS — the aegis-id build hit the same wall and
# carries the same fix (run 52261446805: "Could NOT find WrapOpenGL")
apt-get install -y build-essential cmake libx11-dev libxext-dev \
    mesa-common-dev libgl1-mesa-dev libegl1-mesa-dev libglx-dev \
    qt6-base-dev qt6-declarative-dev >/dev/null
dpkg -l | grep -a "^ii.*qt6" | awk '{print $2, $3}' | head -8

# source asserts — the behavior contract must be in the shipped source:
# the DBus service name (docs/LIVE-ACTIVITY-API.md), the XShape capsule
# mask, and the spring constants (island-core: mass 1 stiffness 420
# damping 28)
grep -q "org.aegis.Island" /in/src/main.cpp
grep -q "XShapeCombineMask" /in/src/main.cpp
grep -q "_NET_WM_WINDOW_TYPE_DOCK" /in/src/main.cpp
grep -q "K = 420, C = 28" /in/src/qml/Island.qml
grep -q "islandRadius" /in/src/qml/Island.qml
# v2 — the visibility + event contract (user feedback 2026-12-28:
# "make it invisible for normal stage — only shows for controls like
# some audio or video is playing, or some notification come"):
# 1. the QML syncs the window's visible state to the feed (idle =
#    UNMAPPED — no idle chrome, no welcome card),
# 2. the C++ stamps an EMPTY bounding shape at attach (fail-invisible:
#    a mask failure can never paint the raw black canvas),
# 3. this process owns org.freedesktop.Notifications (CutefishOS 0.8
#    ships no notification daemon) and watches MPRIS for media.
grep -q "syncVisible" /in/src/qml/Island.qml
grep -q "XShapeCombineRectangles" /in/src/main.cpp
grep -q "org.freedesktop.Notifications" /in/src/main.cpp
grep -q "org.mpris.MediaPlayer2" /in/src/main.cpp
# the a{sv} Metadata demarshal goes through QDBusArgument — .toMap() on a
# container variant yields an empty map and the watcher stays silent
# (run 52348054825)
grep -q "QDBusArgument" /in/src/main.cpp

cmake -S /in -B /build/island -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX=/usr
cmake --build /build/island -j"$(nproc)"

mkdir -p /out/pkg/usr/bin /out/pkg/DEBIAN
install -m 755 /build/island/aegis-island /out/pkg/usr/bin/
# the runner's glibc-dev crt1.o stamps x86-64-v2/v3 ISA notes into every
# C++ executable and ld.so REFUSES them on pre-v2 CPUs (the qemu64 boot
# VM) — strip the note section, same as every other Aegis deb
objcopy --remove-section .note.gnu.property /out/pkg/usr/bin/aegis-island \
    || true

cat > /out/pkg/DEBIAN/control <<'CTL'
Package: aegis-island
Version: 0.8-1
Section: x11
Priority: optional
Architecture: amd64
Depends: libqt6core6, libqt6gui6, libqt6dbus6, libqt6qml6, libqt6quick6,
 libqt6opengl6, libqt6qmlworkerscript6, qt6-qpa-plugins,
 qml6-module-qtqml-workerscript, qml6-module-qtquick,
 qml6-module-qtquick-window, libx11-6, libxext6
Maintainer: AEGIS OS <builder@aegis-os.local>
Description: the Aegis Dynamic Island — live-activity capsule renderer
 The body of the island (docs/DESIGN-TOKENS.md §2.4): one ink capsule
 hanging flush under the statusbar, dead center. INVISIBLE while the
 feed is empty (no idle chrome); maps only for MPRIS media, session
 notifications (this daemon owns org.freedesktop.Notifications),
 charging, and the org.aegis.Island Live Activity API. Geometry table
 and Apple spring (mass 1 · stiffness 420 · damping 28) from
 island-core; the capsule is XShape-masked on a fixed canvas — the
 island look without a compositor.
CTL
dpkg-deb --build /out/pkg /out/aegis-island_0.8-1_amd64.deb
echo "aegis-island deb built: $(ls /out/aegis-island_*.deb)"
