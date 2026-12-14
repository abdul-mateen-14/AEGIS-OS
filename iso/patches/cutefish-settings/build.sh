#!/bin/bash
# build cutefish-settings 0.8 with the Aegis ID page patched in.
# Runs INSIDE an ubuntu:22.04 (jammy) container — the deb targets the jammy
# base of the live ISO, and the build deps resolve from the stock jammy
# archive (see debian/control: no custom cutefish dev packages needed —
# the settings app links only Qt5 + KF5 network/config + X11).
#   /in  = iso/patches/cutefish-settings (read-only): patch + this script
#   /out = deb output directory
set -ex
export DEBIAN_FRONTEND=noninteractive

apt-get update -qq
apt-get install -y -qq --no-install-recommends \
    build-essential cmake patch \
    debhelper extra-cmake-modules \
    qtbase5-dev qtdeclarative5-dev qtquickcontrols2-5-dev \
    qttools5-dev qttools5-dev-tools libqt5x11extras5-dev \
    libx11-dev libxi-dev libxcursor-dev libxext-dev \
    libfontconfig1-dev libfreetype6-dev libicu-dev libcrypt-dev \
    libkf5networkmanagerqt-dev libkf5config-dev modemmanager-qt-dev \
    libqapt-dev pkg-config

# /src/settings is the shallow clone made on the HOST (git inside this
# container died on TLS: --no-install-recommends leaves no CA bundle)
cd /src/settings

patch -p1 --dry-run < /in/0001-aegis-id-page.patch
patch -p1 < /in/0001-aegis-id-page.patch

# the patch took effect (source-level assert — the compiled binary hides
# these strings inside zlib-compressed rcc data, so the binary itself can
# only be verified from the boot-test frames)
grep -q 'name: "aegisid"' src/qml/SideBar.qml
grep -q 'qml/AegisID/Main.qml' src/resources.qrc
test "$(grep -c 'Aegis ID' src/qml/AegisID/Main.qml)" -gt 0

dpkg-buildpackage -b -us -uc -j"$(nproc)"

mkdir -p /out
# dpkg-buildpackage writes the deb to the parent of the source dir
cp /src/cutefish-settings_*.deb /out/
ls -la /out/
