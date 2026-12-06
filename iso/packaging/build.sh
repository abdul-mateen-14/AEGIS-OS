#!/usr/bin/env bash
# Build the AEGIS debian packages in DEPENDENCY ORDER, installing each deb
# before the one that builds against it:
#   aegis-toolkit (Skia) → aegis-framework → aegis-files
#   and the standalone aegis-icons, aegis-id, aegis-compositor, aegis-desktop.
#   iso/packaging/build.sh                # everything
#   iso/packaging/build.sh aegis-toolkit  # one
set -euo pipefail
cd "$(dirname "$0")"

# Generic x86-64 (v1) for every deb: the OS must boot on old CPUs too.
# Binaries that inherit the runner's -march=native (Skia Release defaults)
# die at ld.so with "CPU ISA level is lower than required" on any pre-v2
# CPU — exactly what froze the screenshots VM (qemu64). Skia's targeted
# -msse4.1/-mavx opt files still compile per-file and dispatch at runtime,
# so only the global default changes here.
export CFLAGS="-march=x86-64 ${CFLAGS:-}"
export CXXFLAGS="-march=x86-64 ${CXXFLAGS:-}"
export DEB_CFLAGS_APPEND="-march=x86-64"
export DEB_CXXFLAGS_APPEND="-march=x86-64"

COMPONENTS="${@:-aegis-icons aegis-id aegis-toolkit aegis-framework aegis-files aegis-compositor aegis-desktop}"

# desktop/ build order:
#   toolkit -> framework -> apps (filemanager/aegis-files, then terminal,
#   settings, calculator...) + aegis-id + compositor + desktop metapackage.
# Each is an aegis-<name> debian dir here with the rebrand applied at
# package time.

INSTALLED=()

install_dep() {
    local deb="$1"
    dpkg -i "$deb" 2>/dev/null || apt-get install -y "./$deb"
    INSTALLED+=("$deb")
}

for c in $COMPONENTS; do
    echo "── building $c"
    (cd "$c" && dpkg-buildpackage -us -uc -b)
    deb=$(ls "${c}"_*.deb 2>/dev/null | head -1)
    # chain deps: toolkit/framework/files must be installed for the next one
    case "$c" in
        aegis-toolkit|aegis-framework|aegis-files) install_dep "$deb" ;;
    esac
done
echo "── artifacts in iso/packaging/"
