#!/bin/bash
# build.sh — rebuild cutefish-kwin-plugins inside the jammy container with
# the macOS traffic-light button images. The decoration's button SVGs are
# compiled into the plugin .so via resources.qrc, so swapping the icons
# means a rebuild — no source fork: the upstream cutefishos-ubuntu tree is
# cloned, ONLY the eight *_normal.svg files are replaced, and the package
# version gets an +aegis1 suffix so it always supersedes the stock deb.
# The upstream repo is pre-patched by the workflow step; this script only
# builds and exports the deb. /src = patched tree, /out = the deb.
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
apt-get install -y -qq cmake debhelper extra-cmake-modules kwin-dev \
    libxcb-util-dev libxcb-util0-dev libkf5windowsystem-dev \
    libkf5globalaccel-dev libkf5config-dev libkdecorations2-dev \
    libkf5coreaddons-dev libqt5opengl5-dev libqt5x11extras5-dev \
    qtbase5-dev qtbase5-private-dev qtdeclarative5-dev \
    qtquickcontrols2-5-dev qttools5-dev qttools5-dev-tools >/dev/null

# source asserts — the traffic lights must be the images in the tree
grep -q "FF5F57" /src/plugins/decoration/images/light/close_normal.svg
grep -q "FEBC2E" /src/plugins/decoration/images/light/minimize_normal.svg
grep -q "28C840" /src/plugins/decoration/images/light/maximize_normal.svg
grep -q "FF5F57" /src/plugins/decoration/images/dark/close_normal.svg
for f in close minimize maximize restore; do
  test -f /src/plugins/decoration/images/light/${f}_normal.svg
  test -f /src/plugins/decoration/images/dark/${f}_normal.svg
done

# dpkg-buildpackage writes into the tree (the deb lands one level above
# /src) — /src is mounted read-only, so build from a writable copy.
cp -a /src /work
cd /work
QT_SELECT=5 dpkg-buildpackage -us -uc -b
cp -v /cutefish-kwin-plugins_*.deb /out/
dpkg-deb -I /out/cutefish-kwin-plugins_*.deb | grep -E "Package|Version|Depends" | head -3
echo "kwin-plugins traffic-light deb built"
