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
# sources (kwin-dev etc. live there — run 220 died "Unable to locate
# package" in ~1 min). NOTE: qt6-svg-dev and liblzfse-dev do NOT exist
# in jammy at all (checked against the archive indexes, run 221) — and
# nothing here needs them: the toolkit and both apps are Qt-free
# (CutefishToolkit + ICU + PCRE2 only). libjxl-dev also does not exist
# in jammy — libjxl builds from source below (the toolkit REQUIREDs it).
if [ -f /etc/apt/sources.list.d/ubuntu.sources ]; then
  sed -i 's/^Components:.*/Components: main universe restricted multiverse/' /etc/apt/sources.list.d/ubuntu.sources
else
  echo 'deb http://archive.ubuntu.com/ubuntu jammy main restricted universe multiverse' \
    > /etc/apt/sources.list.d/jammy-full.list
fi
# the toolkit uses <format> (libstdc++ 13+) — jammy's gcc-11 lacks it
# (run 228: geometry.cpp:6 'format: No such file or directory') and
# clang-14 cannot capture structured bindings (run 227). gcc-13 from the
# toolchain PPA covers both; Skia's GN sub-build keeps clang.
# NOTE: the container ships NO ca-certificates — the first apt-get update
# runs over the HTTP archive only, we install the certs, and only then
# add the HTTPS PPA (run 229: 'No system certificates available')
apt-get update -qq
apt-get install -y -qq ca-certificates >/dev/null
echo 'deb [trusted=yes] https://ppa.launchpadcontent.net/ubuntu-toolchain-r/test/ubuntu jammy main' \
  > /etc/apt/sources.list.d/toolchain.list
# clang-16 for Skia: with libstdc++-13-dev installed, clang-14 chokes on
# the newer <chrono> headers (run 230: hh_mm_ss consteval under clang-14);
# clang >= 16 parses libstdc++-13 fine (apt.llvm.org, trusted, http)
echo 'deb [trusted=yes] http://apt.llvm.org/jammy/ llvm-toolchain-jammy-16 main' \
  > /etc/apt/sources.list.d/llvm.list
apt-get update -qq
apt-get install -y -qq build-essential cmake ninja-build clang pkg-config clang-16 \
    gcc-13 g++-13 libstdc++-13-dev \
    git python3 file dpkg-dev debhelper \
    qt6-base-dev qt6-base-private-dev qt6-declarative-dev \
    qt6-declarative-private-dev \
    libicu-dev libfontconfig-dev libfreetype-dev libharfbuzz-dev \
    libegl-dev libgles-dev libwayland-dev libxkbcommon-dev libsystemd-dev \
    libpng-dev libjpeg-dev liblcms2-dev libopenjp2-7-dev libabsl-dev \
    libzip-dev libwebp-dev libtiff-dev libheif-dev \
    zlib1g-dev libexpat1-dev libffi-dev libarchive-dev liblzma-dev \
    libmtp-dev libssh-dev libsmbclient-dev libudev-dev libbz2-dev \
    libdrm-dev libgbm-dev libfuse3-dev libbrotli-dev meson >/dev/null

clang --version | head -1

# ── libjxl from source (jammy ships NO libjxl-dev; the toolkit
# REQUIREDs libjxl + libjxl_threads via pkg-config). The toolkit's
# jxl_library.cpp declares the MODERN API (JxlDecoderGetICCProfileSize
# with 3 args, GetColorAsICCProfile with 4 — the format param was
# removed in 0.7): noble's 0.10.2 matches, v0.6.1's headers still carry
# the format param and the extern "C" declarations CONFLICT (run 237:
# 'conflicting declaration of C function ... JxlColorProfileTarget').
# v0.10.2 = the noble-matching release; system brotli, bundled highway.
git clone --quiet --recursive --depth 1 --branch v0.10.2 https://github.com/libjxl/libjxl.git /tmp/jxl
cmake -S /tmp/jxl -B /tmp/jxl/build -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DBUILD_TESTING=OFF -DJPEGXL_ENABLE_BENCHMARK=OFF -DJPEGXL_ENABLE_EXAMPLES=OFF \
    -DJPEGXL_ENABLE_MANPAGES=OFF -DJPEGXL_ENABLE_JNI=OFF -DJPEGXL_ENABLE_SHELL=OFF \
    -DJPEGXL_ENABLE_EMSCRIPTEN=OFF -DJPEGXL_ENABLE_OPENEXR=OFF -DJPEGXL_ENABLE_SKCMS=OFF \
    -DJPEGXL_FORCE_SYSTEM_BROTLI=ON >/dev/null
cmake --build /tmp/jxl/build -j"$(nproc)"
cmake --install /tmp/jxl/build >/dev/null
export PKG_CONFIG_PATH="/usr/local/lib/pkgconfig:/usr/local/lib/x86_64-linux-gnu/pkgconfig:${PKG_CONFIG_PATH:-}"
echo "libjxl $(pkg-config --modversion libjxl) built from source"

# ── libwayland >= 1.23 (jammy ships 1.20; the toolkit REQUIREDs
# wayland-client >= 1.23 — run 224 died at CMakeLists.txt:24)
git clone --quiet --depth 1 --branch 1.23 https://gitlab.freedesktop.org/wayland/wayland.git /tmp/wl
meson setup /tmp/wl/build /tmp/wl -Ddocumentation=false -Ddtd_validation=false >/dev/null
ninja -C /tmp/wl/build install >/dev/null
echo "wayland-client $(pkg-config --modversion wayland-client) (fresh build)"

# ── wayland-protocols ≥ 1.39 (the toolkit REQUIREDs it; jammy has 1.25)
git clone --quiet --depth 1 https://gitlab.freedesktop.org/wayland/wayland-protocols.git /tmp/wp
meson setup /tmp/wp/build /tmp/wp -Dtests=false >/dev/null
ninja -C /tmp/wp/build install >/dev/null
WPREV=$(pkg-config --modversion wayland-protocols)
echo "wayland-protocols $WPREV (jammy ships 1.25 — this is the fresh build)"

# ── dpkg shims: the toolkit's debian/control Build-Depends names
# libjxl-dev + wayland-protocols, and dpkg-checkbuilddeps consults the
# dpkg database — which knows nothing of cmake/meson source installs
# (run 223: "Unmet build dependencies: libjxl-dev wayland-protocols").
# Register both as equivs shims carrying the REAL built versions.
apt-get install -y -qq equivs >/dev/null
mkshim() {
  name=$1; ver=$2
  printf 'Section: libs\nPriority: optional\nPackage: %s\nVersion: %s\nArchitecture: all\nDescription: dpkg shim — %s is installed from source by the apps-jammy build\n' "$name" "$ver" "$name" > "/tmp/$name.ctl"
  (cd /tmp && equivs-build "$name.ctl" >/dev/null && dpkg -i "${name}_${ver}_all.deb" >/dev/null)
}
mkshim libjxl-dev "$(pkg-config --modversion libjxl)"
mkshim wayland-protocols "$WPREV"
dpkg -l | grep -aE "libjxl-dev|wayland-protocols" | awk '{print "shim:", $2, $3}'

# dpkg-buildpackage writes into the tree (build dirs, the deb lands one
# level above the packaging dir) — /src is mounted read-only, so build
# from a writable copy that keeps the repo layout (debian/rules reaches
# the submodule sources through ../../../desktop/<repo> relative paths).
cp -a /src /work
cd /work

# ── shlibdeps overrides for the /usr/local source builds. The wayland
# 1.23 libs installed above live in /usr/local — dpkg-shlibdeps finds no
# dpkg dependency information for them (run 238: 'no dependency
# information found for /usr/local/lib/x86_64-linux-gnu/libwayland-egl.so.1',
# used by libcutefish-toolkit.so.1.0). debian/shlibs.local is the
# package-local override dpkg-shlibdeps reads; map the three wayland
# libs to jammy's archive packages WITHOUT a version constraint —
# libwayland-egl's ABI is frozen (wl_egl_window_* unchanged since 2012),
# jammy's 1.20 satisfies the ELF dependency, and the version-less Depends
# installs on both jammy and noble. /work only: the noble chain links the
# archive libs and keeps the original tree. libjxl needs no entry (the
# toolkit dlopens it — jxl_library.cpp — and never links it).
for d in aegis-toolkit aegis-text-editor aegis-system-monitor; do
  cat > /work/iso/packaging/$d/debian/shlibs.local <<'EOF'
libwayland-client 0 libwayland-client0
libwayland-cursor 0 libwayland-cursor0
libwayland-egl 1 libwayland-egl1
EOF
done

# ── aegis-icons (arch:all data package — the apps Depends on it)
(cd iso/packaging/aegis-icons && dpkg-buildpackage -us -uc -b)
dpkg -i iso/packaging/aegis-icons_*.deb

# ── Skia, fetched deterministically BEFORE dpkg-buildpackage. The
# rules' fetch-skia.sh is --quiet and runs the googlesource
# --filter=blob:none dance (run 225 landed with no BUILD.gn — "Skia is
# missing" at Skia.cmake:7). GitHub mirrors skia and serves fetch-by-SHA,
# so: minimal init + depth-1 fetch of the pinned revision + full
# checkout; the rules' script then sees HEAD == pin and no-ops.
SKIA_REV=ea1e651d7a105f5ca327dfd65d28957957279e2e
if [ ! -f /work/desktop/toolkit/third_party/skia/BUILD.gn ]; then
  rm -rf /work/desktop/toolkit/third_party/skia
  git init -q /work/desktop/toolkit/third_party/skia
  git -C /work/desktop/toolkit/third_party/skia remote add origin \
    https://github.com/google/skia.git
  git -C /work/desktop/toolkit/third_party/skia fetch -q --depth 1 origin "$SKIA_REV"
  git -C /work/desktop/toolkit/third_party/skia checkout -q --detach FETCH_HEAD
fi
# the rules' fetch-skia.sh runs a cone sparse-checkout afterwards; if the
# container's git drops root files (BUILD.gn) from it, restore the tree
test -f /work/desktop/toolkit/third_party/skia/BUILD.gn || {
  git -C /work/desktop/toolkit/third_party/skia sparse-checkout disable
  git -C /work/desktop/toolkit/third_party/skia checkout -q --detach "$SKIA_REV"
}
test -f /work/desktop/toolkit/third_party/skia/BUILD.gn \
  || { echo 'SKIA FETCH FAILED (no BUILD.gn)'; exit 1; }
# GN binary (the rules' script would have fetched it; we neutralize that
# call below, so fetch it here — bin/fetch-gn pulls the prebuilt gn)
[[ -x /work/desktop/toolkit/third_party/skia/bin/gn ]] || \
  (cd /work/desktop/toolkit/third_party/skia && python3 bin/fetch-gn)
test -x /work/desktop/toolkit/third_party/skia/bin/gn || \
  { echo 'GN BINARY MISSING'; exit 1; }
# the rules' fetch-skia.sh cone sparse-checkout DROPS root files on the
# container's git 2.34 (run 226: BUILD.gn present after our fetch, gone
# at cmake) — the fetch above is complete, so neutralize the script call
# in the /work packaging copy only (the noble deb chain keeps the original)
sed -i 's|^\t\$(CURDIR)/../../../desktop/toolkit/scripts/fetch-skia.sh|\ttrue|' \
  /work/iso/packaging/aegis-toolkit/debian/rules
# verify by ABSENCE — the call must be gone. (The old check grepped for a
# replacement recipe line containing a literal TAB; run 234: the tab was
# silently expanded to spaces and the check failed on a correct file.
# No invisible bytes in assertions.)
grep -aq 'fetch-skia\.sh' /work/iso/packaging/aegis-toolkit/debian/rules && \
  { echo 'RULES NEUTRALIZE FAILED (fetch-skia.sh still called)'; exit 1; }
echo "skia pinned at $SKIA_REV, BUILD.gn + gn present"

# clang-16 leads PATH: Skia.cmake's find_program(clang REQUIRED)
# must resolve to 16 (clang-14 + libstdc++-13 headers = consteval
# errors in <chrono>; run 230)
export PATH="/usr/lib/llvm-16/bin:$PATH"
clang --version | head -1

# ── aegis-toolkit: compile Skia + the toolkit (the heavy one, clang for C++20)
# gcc for the toolkit C++ sources: clang-14 rejects 'capture of
# structured bindings' (P1091, clang 16+) — run 227 event_loop.cpp:325.
# Skia's own GN sub-build keeps clang (Skia.cmake find_program clang
# REQUIRED, independent of this env).

# jammy glibc 2.35 predates P_PIDFD (added in 2.36; runs 231/232 — flag
# -D games can't help). run 233: a bare -DP_PIDFD=3 expands to an int and
# C++ refuses the implicit int→enum conversion at waitid(). run 235: a
# -DP_PIDFD=(idtype_t)3 flag dies in the CMake compiler check because
# cmake joins CFLAGS into a command string run by /bin/sh and a bare '('
# is a shell control character ('Syntax error: "(" unexpected'). Flags are
# a dead end — patch the /work copy of process.cpp with a glibc-version
# guarded fallback instead (kernel ABI value 3, inert on noble 2.39).
# /work only: the noble deb chain builds the pristine /src tree.
python3 - <<'PYEOF'
p = '/work/desktop/toolkit/src/base/process.cpp'
s = open(p).read()
if 'AEGIS-JAMMY-PIDFD' not in s:
    guard = '''
// AEGIS-JAMMY-PIDFD: glibc < 2.36 predates P_PIDFD (kernel ABI value 3);
// idtype_t's third enumerator. Version-guarded, inert on noble (2.39+).
#include <features.h>
#if defined(__GLIBC__) && (__GLIBC__ < 2 || (__GLIBC__ == 2 && __GLIBC_MINOR__ < 36))
static constexpr idtype_t P_PIDFD = static_cast<idtype_t>(3);
#endif
'''
    lines = s.split('\n')
    idx = [i for i, l in enumerate(lines) if l.startswith('#include')]
    lines.insert(idx[-1] + 1, guard.rstrip('\n'))
    open(p, 'w').write('\n'.join(lines))
print('pidfd fallback patched into /work process.cpp')
PYEOF
grep -q 'AEGIS-JAMMY-PIDFD' /work/desktop/toolkit/src/base/process.cpp || \
  { echo 'PIDFD PATCH FAILED'; exit 1; }

(cd iso/packaging/aegis-toolkit && CC=gcc-13 CXX=g++-13 \
     CFLAGS='-D_GNU_SOURCE -O2' CXXFLAGS='-D_GNU_SOURCE -O2' \
     dpkg-buildpackage -us -uc -b)
dpkg -i iso/packaging/aegis-toolkit_*.deb
test -d /usr/lib/*/cmake/CutefishToolkit || test -d /usr/lib/cmake/CutefishToolkit || \
  { echo "CutefishToolkit CMake export MISSING"; exit 1; }

# ── the apps, against the jammy toolkit
(cd iso/packaging/aegis-text-editor && CC=gcc-13 CXX=g++-13 \
     CFLAGS='-D_GNU_SOURCE -O2' CXXFLAGS='-D_GNU_SOURCE -O2' \
     dpkg-buildpackage -us -uc -b)
(cd iso/packaging/aegis-system-monitor && CC=gcc-13 CXX=g++-13 \
     CFLAGS='-D_GNU_SOURCE -O2' CXXFLAGS='-D_GNU_SOURCE -O2' \
     dpkg-buildpackage -us -uc -b)

mkdir -p /out
cp -v iso/packaging/aegis-icons_*.deb /out/
cp -v iso/packaging/aegis-toolkit_*.deb /out/
cp -v iso/packaging/aegis-text-editor_*.deb /out/
cp -v iso/packaging/aegis-system-monitor_*.deb /out/
for d in /out/aegis-*.deb; do dpkg-deb -x "$d" /tmp/jammycheck; done
test -x /tmp/jammycheck/usr/bin/aegis-text-editor
test -x /tmp/jammycheck/usr/bin/aegis-system-monitor
echo "JAMMY-APPS-OK (icons + toolkit + text editor + system monitor)"
