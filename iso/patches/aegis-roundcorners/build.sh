#!/bin/bash
# build.sh — compile aegis-roundcorners and pack a minimal deb inside the
# jammy container (the same base the ISO uses; every build dep resolves
# from the stock jammy archive). Mounted /in (this dir) → /out (the deb).
set -euxo pipefail

apt-get update -qq
apt-get install -y --no-install-recommends gcc libc6-dev libx11-dev \
    libxext-dev >/dev/null

gcc -O2 -Wall -Wextra -o aegis-roundcorners /in/aegis-roundcorners.c \
    -lX11 -lXext

# source assert: the BadWindow error handler must be installed — the
# default Xlib handler EXITS the process on the first destroyed window
# (the Xvfb functional test caught exactly that; ALL PASS x2 with it).
grep -q XSetErrorHandler /in/aegis-roundcorners.c

mkdir -p pkg/usr/bin pkg/DEBIAN
cp aegis-roundcorners pkg/usr/bin/
cat > pkg/DEBIAN/control <<'CTL'
Package: aegis-roundcorners
Version: 0.8-1
Section: x11
Priority: optional
Architecture: amd64
Depends: libc6 (>= 2.34), libx11-6, libxext6
Maintainer: AEGIS OS <builder@aegis-os.local>
Description: rounded-rectangle X11 bounding shapes for every top-level window
 The island look without a compositor: kwin runs KWIN_COMPOSE=NONE on the
 software path, so the shipped kwin4_effect_roundedwindow can never load,
 and softpipe compositing proved unrenderable under TCG emulation. This
 daemon masks each normal top-level window with a rounded-rectangle
 XShape bounding mask (radius 12) — pure X11, no GL, no compositor.
CTL
dpkg-deb --build pkg /out/aegis-roundcorners_0.8-1_amd64.deb
echo "aegis-roundcorners deb built"
