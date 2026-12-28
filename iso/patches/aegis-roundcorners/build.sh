#!/bin/bash
# build.sh — compile aegis-roundcorners, FUNCTION-TEST it against Xvfb
# (selftest.c — the six-window contract from the live desktop) and pack
# the deb inside the jammy container (the same base the ISO uses; every
# build dep resolves from the stock jammy archive). Mounted /in (this
# dir) → /out (the deb). A selftest FAIL fails the build: the v2→v3
# history is exactly a classifier that passed compile but never fired on
# the live dock — the contract must be enforced where the binary is
# born, not discovered a boot test later.
set -euxo pipefail

apt-get update -qq
apt-get install -y --no-install-recommends gcc libc6-dev libx11-dev \
    libxext-dev xvfb >/dev/null

gcc -O2 -Wall -Wextra -o aegis-roundcorners /in/aegis-roundcorners.c \
    -lX11 -lXext
gcc -O2 -Wall -Wextra -o selftest /in/selftest.c \
    -lX11 -lXext

# source asserts: the BadWindow error handler must be installed — the
# default Xlib handler EXITS the process on the first destroyed window
# (the Xvfb functional test caught exactly that; ALL PASS x2 with it) —
# and v3 must classify by WM_CLASS (the atom path alone never rounded
# the live dock: run 52265105085).
grep -q XSetErrorHandler /in/aegis-roundcorners.c
grep -q 'class_matches(w, "cutefish-dock")' /in/aegis-roundcorners.c
grep -q 'class_matches(w, "cutefish-statusbar")' /in/aegis-roundcorners.c
grep -q '_NET_CLIENT_LIST' /in/aegis-roundcorners.c
# v5: the dock rounds at the WINDOWS 11 proportion (fixed 10px), NOT the
# island capsule r = h/2 cap 32 — user feedback: "dock corners are too
# much curved, fix it like the new windows corners". The selftest pins
# the radius by shape area, so a revert fails the deb build here.
grep -q DOCK_RADIUS_WIN /in/aegis-roundcorners.c

# the functional contract, on a headless X server in this container
export DISPLAY=:97
Xvfb :97 -screen 0 1280x800x24 >/dev/null 2>&1 &
XVFB_PID=$!
sleep 1
./aegis-roundcorners >/tmp/rc.log 2>&1 &
RC_PID=$!
sleep 0.5
set +e
./selftest
SELFTEST_RC=$?
set -e
kill $RC_PID $XVFB_PID 2>/dev/null || true
wait $RC_PID $XVFB_PID 2>/dev/null || true
if [ "$SELFTEST_RC" -ne 0 ]; then
    echo "aegis-roundcorners SELFTEST FAILED (rc=$SELFTEST_RC) — daemon log:"
    cat /tmp/rc.log || true
    exit 1
fi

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
 XShape bounding mask (radius 12), capsules the cutefish dock through
 the root walk AND the _NET_CLIENT_LIST walk (the dock paints radius 0
 without compositing and carries no setMask), and leaves the island's
 self-shaped canvas alone — pure X11, no GL, no compositor.
CTL
dpkg-deb --build pkg /out/aegis-roundcorners_0.8-1_amd64.deb
echo "aegis-roundcorners deb built"
