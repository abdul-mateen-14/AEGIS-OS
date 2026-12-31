#!/usr/bin/env python3
# stage-gcc-runtime.py — fix the ISO job's "held broken packages".
#
# Evidence (run 239, job 163347409385, line 9393):
#   aegis-system-monitor : Depends: libstdc++6 (>= 13) but 12.3.0-1ubuntu1~22.04.5 is to be installed
#   aegis-text-editor    : Depends: libstdc++6 (>= 13.1) but 12.3.0-1ubuntu1~22.04.5 is to be installed
#   aegis-toolkit        : Depends: libstdc++6 (>= 13) but 12.3.0-1ubuntu1~22.04.5 is to be installed
#   E: Unable to correct problems, you have held broken packages.
#
# The jammy-built AEGIS app debs (aegis-apps-jammy job) are compiled with
# gcc-13 from the ubuntu-toolchain-r PPA because the toolkit needs
# <format> (libstdc++ 13+; jammy's gcc-11 lacks it and clang-14 chokes on
# the newer headers). The compiled binaries carry a libstdc++6 (>= 13)
# dependency, and jammy's own libstdc++6 is 12.3.0 — apt refuses the
# install inside the live chroot and lb build dies.
#
# The fix stages the PPA's own JAMMY-BUILT runtime debs (libstdc++6 16.x,
# libgcc-s1 16.x, gcc-16-base — the exact dependency triplet) into
# config/packages.chroot/. They are built for jammy (libc6 >= 2.34 is
# satisfied by jammy's 2.35), their filenames already match live-build's
# *_${arch}.deb local-package glob, libstdc++6 is backward compatible
# (every existing jammy binary keeps running), and apt in the chroot
# picks the local 16.x over the archive's 12.3 by version.
#
# No versions are hardcoded: the script parses the PPA's Packages.gz and
# takes the highest version of each package it finds.

import gzip
import os
import subprocess
import sys
import urllib.request

PPA = "https://ppa.launchpadcontent.net/ubuntu-toolchain-r/test/ubuntu"
SUITE = "jammy"
ARCH = "amd64"
# the runtime triplet the toolchain-built binaries need (exact = deps
# between them: libstdc++6 and libgcc-s1 both pin gcc-16-base)
WANTED = ["libstdc++6", "libgcc-s1", "gcc-16-base"]


def fetch(url):
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=180) as r:
        return r.read()


def parse_index(gz_bytes):
    pkgs = {}
    cur = {}
    for line in gzip.decompress(gz_bytes).decode("utf-8", "replace").splitlines():
        if not line.strip():
            if cur.get("Package"):
                pkgs.setdefault(cur["Package"], []).append(cur)
            cur = {}
            continue
        if line.startswith(" ") or line.startswith("\t"):
            if "Description" not in cur:
                pass
            continue
        if ":" in line:
            k, v = line.split(":", 1)
            cur[k] = v.strip()
    if cur.get("Package"):
        pkgs.setdefault(cur["Package"], []).append(cur)
    return pkgs


def deb_version_tuple(v):
    # enough for comparing "16-20260315-1ubuntu1~22~ppa1" style versions
    v = v.split("~")[0]
    return [int(p) if p.isdigit() else 0 for p in v.replace("-", ".").split(".")]


def main():
    out_dir = sys.argv[1] if len(sys.argv) > 1 else "iso/live/config/packages.chroot"
    os.makedirs(out_dir, exist_ok=True)

    print(f"fetching the toolchain PPA index ({SUITE}/{ARCH}) ...")
    index = parse_index(fetch(f"{PPA}/dists/{SUITE}/main/binary-{ARCH}/Packages.gz"))
    print(f"index loaded: {sum(len(v) for v in index.values())} packages")

    staged = []
    for name in WANTED:
        entries = index.get(name, [])
        if not entries:
            print(f"FATAL: {name} not in the PPA index")
            sys.exit(1)
        best = max(entries, key=lambda e: deb_version_tuple(e["Version"]))
        fn = os.path.join(out_dir, os.path.basename(best["Filename"]))
        if not os.path.exists(fn):
            data = fetch(f"{PPA}/{best['Filename']}")
            with open(fn, "wb") as f:
                f.write(data)
        staged.append((name, best, fn))

    print()
    ok = True
    for name, meta, fn in staged:
        ver = subprocess.run(["dpkg-deb", "-f", fn, "Version"],
                             capture_output=True, text=True).stdout.strip()
        arch = subprocess.run(["dpkg-deb", "-f", fn, "Architecture"],
                              capture_output=True, text=True).stdout.strip()
        deps = subprocess.run(["dpkg-deb", "-f", fn, "Depends"],
                              capture_output=True, text=True).stdout.strip()
        print(f"staged {name} {ver} ({os.path.getsize(fn)//1024} KB)")
        print(f"  Depends: {deps}")
        if arch != ARCH:
            print(f"FATAL: wrong architecture {arch}")
            ok = False
        if name == "libstdc++6":
            major = ver.split("-")[0].split(".")[0]
            if int(major) < 13:
                print(f"FATAL: libstdc++6 {ver} is older than 13 — the held-"
                      f"broken-packages problem is NOT fixed")
                ok = False

    if not ok:
        sys.exit(1)
    print()
    print("all runtime debs staged into " + out_dir)


if __name__ == "__main__":
    main()
