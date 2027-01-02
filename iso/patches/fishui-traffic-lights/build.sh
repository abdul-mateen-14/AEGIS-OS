#!/bin/bash
# build.sh — rebuild fishui 0.8 inside the jammy container with the macOS
# traffic-light window buttons (the old Aegis look: 12 px dots, 8 px gaps).
#
# Every 0.8 QML app (filemanager, settings, terminal, calculator, screenshot,
# videoplayer) draws its window buttons from fishui's Window.qml + the eight
# qrc-embedded images/light|dark/{close,minimize,maximize,restore}.svg —
# compiled INTO libfishui.so, so a rebuild is the only honest route (the
# December kwin-decoration rebuild alone decorates nothing: every cutefish
# 0.8 window is client-decorated by fishui).
#
# /src = the pre-patched tree (SVGs swapped + Window.qml patched by
# patch-window.sh in the CI step), /out = the deb. Version 0.8aegis1
# supersedes the repo's 0.8 (dpkg compares 0.8aegis1 > 0.8).
set -euxo pipefail
export DEBIAN_FRONTEND=noninteractive

# the ubuntu:22.04 container image does not carry universe (ECM and the
# qtquickcontrols2 dev package live there — the kwin-plugins build hit this
# in run 220's aegis-apps-jammy)
if [ -f /etc/apt/sources.list.d/ubuntu.sources ]; then
  sed -i 's/^Components:.*/Components: main universe restricted multiverse/' /etc/apt/sources.list.d/ubuntu.sources
else
  echo 'deb http://archive.ubuntu.com/ubuntu jammy main restricted universe multiverse' \
    > /etc/apt/sources.list.d/jammy-full.list
fi
apt-get update -qq
apt-get install -y -qq cmake debhelper extra-cmake-modules libxcb1-dev \
    libxcb-shape0-dev libxcb-icccm4-dev libkf5windowsystem-dev \
    libqt5x11extras5-dev qtbase5-dev qtbase5-private-dev qtdeclarative5-dev \
    qtquickcontrols2-5-dev qttools5-dev qttools5-dev-tools >/dev/null

# ── source asserts: the tree must ALREADY be the traffic-light tree ──────
# (SVGs carry the macOS hues, Window.qml carries the patched geometry)
grep -q "FF5F57" /src/src/images/light/close.svg
grep -q "FEBC2E" /src/src/images/light/minimize.svg
grep -q "28C840" /src/src/images/light/maximize.svg
grep -q "FF5F57" /src/src/images/dark/close.svg
for f in close minimize maximize restore; do
  test -f /src/src/images/light/${f}.svg
  test -f /src/src/images/dark/${f}.svg
done
grep -q "property int buttonSize: 20" /src/src/controls/Window.qml
grep -q "spacing: 0" /src/src/controls/Window.qml

# dpkg-buildpackage writes into the tree — /src may be read-only, so build
# from a writable copy (same pattern as the kwin-plugins rebuild).
cp -a /src /work
cd /work
QT_SELECT=5 dpkg-buildpackage -us -uc -b
cp -v /fishui_*.deb /out/
dpkg-deb -I /out/fishui_*.deb | grep -E "Package|Version" | head -3

# ── post-build assert: the .so must carry the traffic-light SVG bytes, and
# the loose Window.qml (the file the apps actually load, per the qmldir)
# must carry the patched geometry. The qrc'd QML inside the .so is
# rcc-compressed (>4 KB) and cannot be grepped — the loose file is the
# honest proof of the geometry; the SVGs are tiny and stored verbatim.
dpkg-deb -x /out/fishui_*.deb /tmp/fishui-check
LOOSE=/tmp/fishui-check/usr/lib/x86_64-linux-gnu/qt5/qml/FishUI/Window.qml
test -f "$LOOSE" || { echo 'FATAL: the deb ships no loose qt5/qml/FishUI/Window.qml'; exit 1; }
grep -q "property int buttonSize: 20" "$LOOSE" || { echo 'FATAL: loose Window.qml is not the traffic-light geometry'; exit 1; }
! grep -q "property int buttonSize: 31" "$LOOSE"
MAIN=$(find /tmp/fishui-check -path '*x86_64-linux-gnu/libFishUI.so' | head -1)
test -n "$MAIN" || { echo 'FATAL: no usr/lib/<triplet>/libFishUI.so in the deb'; exit 1; }
echo "checking $MAIN"
for hue in FF5F57 FEBC2E 28C840; do
  grep -qa "$hue" "$MAIN" || { echo "FATAL: $hue missing from $MAIN"; exit 1; }
done
echo "fishui traffic-light deb built and verified"
