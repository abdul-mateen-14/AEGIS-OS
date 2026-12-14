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
    git cmake g++ make \
    debhelper extra-cmake-modules \
    qtbase5-dev qtdeclarative5-dev qtquickcontrols2-5-dev \
    qttools5-dev qttools5-dev-tools libqt5x11extras5-dev \
    libx11-dev libxi-dev libxcursor-dev libxext-dev \
    libfontconfig1-dev libfreetype6-dev libicu-dev libcrypt-dev \
    libkf5networkmanagerqt-dev libkf5config-dev modemmanager-qt-dev \
    libqapt-dev pkg-config

rm -rf /src/settings
git clone --depth 1 https://github.com/cutefishos-ubuntu/settings /src/settings
cd /src/settings

git apply --check /in/0001-aegis-id-page.patch
git apply /in/0001-aegis-id-page.patch

dpkg-buildpackage -b -us -uc -j"$(nproc)"

mkdir -p /out
# dpkg-buildpackage writes the deb to the parent of the source dir
cp /src/cutefish-settings_*.deb /out/
ls -la /out/
