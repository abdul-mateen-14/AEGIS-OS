#!/usr/bin/env python3
"""Package-time patch for the adopted cutefish filemanager (upstream submodule,
cannot be edited there): mountd::Backend is abstract with every virtual either
pure or defined INLINE in the header. GCC emits a class's vtable + typeinfo only
in the TU of its key function, so with no out-of-line definition nothing owns
them and subclass objects fail to link (undefined `typeinfo for Backend` /
`Backend::inlineVirtual`). Fix: move every non-pure virtual out-of-line into a
new mountd/backend.cpp. Idempotent; verified against the pinned submodule.
"""
import re
import sys
from pathlib import Path

FM = Path(__file__).resolve().parents[4] / "desktop" / "apps" / "filemanager"
hdr = FM / "mountd" / "backend.h"
cpp = FM / "mountd" / "backend.cpp"
cmake = FM / "CMakeLists.txt"

CPP = '''#include "backend.h"

// Out-of-line definitions: the class is abstract with every virtual either
// pure or defined inline, so without these no TU owns the vtable/typeinfo and
// subclass objects fail to link (undefined `typeinfo for Backend` /
// `Backend::inlineVirtual`). The bodies mirror the header defaults exactly.
Backend::~Backend() {}

std::string Backend::initialPath() const { return {}; }
bool Backend::readOnly() const { return false; }
int Backend::flush(uint64_t) { return 0; }
int Backend::setMode(const std::string &, mode_t) { return 0; }
int Backend::setTimes(const std::string &, const struct timespec times[]) { return 0; }
int Backend::readLink(const std::string &, std::string *) { return -EINVAL; }
int Backend::makeLink(const std::string &, const std::string &) { return -EPERM; }
'''

# (inline body lines) -> declaration suffix, applied by exact match.
BODIES = [
    ("    virtual ~Backend() = default;", "    virtual ~Backend();"),
    ("""    virtual std::string initialPath() const
    {
        return {};
    }""", "    virtual std::string initialPath() const;"),
    ("""    virtual bool readOnly() const
    {
        return false;
    }""", "    virtual bool readOnly() const;"),
    ("""    virtual int flush(uint64_t handle)
    {
        (void)handle;
        return 0;
    }""", "    virtual int flush(uint64_t handle);"),
    ("""    virtual int setMode(const std::string &path, mode_t mode)
    {
        (void)path;
        (void)mode;
        return 0;
    }""", "    virtual int setMode(const std::string &path, mode_t mode);"),
    ("""    virtual int setTimes(const std::string &path, const struct timespec times[2])
    {
        (void)path;
        (void)times;
        return 0;
    }""", "    virtual int setTimes(const std::string &path, const struct timespec times[2]);"),
    ("""    virtual int readLink(const std::string &path, std::string *target)
    {
        (void)path;
        (void)target;
        return -EINVAL;
    }""", "    virtual int readLink(const std::string &path, std::string *target);"),
    ("""    virtual int makeLink(const std::string &target, const std::string &path)
    {
        (void)target;
        (void)path;
        return -EPERM;
    }""", "    virtual int makeLink(const std::string &target, const std::string &path);"),
]

s = hdr.read_text()
for old, new in BODIES:
    if new in s and old not in s:
        continue  # already patched
    if old not in s:
        sys.exit(f"patch-backend: expected pattern not found in {hdr}: {old.splitlines()[0]}...")
    s = s.replace(old, new, 1)
hdr.write_text(s)

if not cpp.exists() or "Backend::makeLink" not in cpp.read_text():
    cpp.write_text(CPP)

cm = cmake.read_text()
changed = False

# backend.cpp compiles DIRECTLY INTO every executable that links mountd-core:
# as an archived member it kept getting skipped (LTO single-pass archive
# member selection under noble's default -flto=auto dpkg flags — even with
# -Wl,-u forcing the dtor reference, the plugin dropped sibling symbols), so
# its symbols must not depend on archive scanning at all. Object files named
# on the add_executable line land straight on the link command.
if "mountd/backend.cpp" not in cm:
    cm, n = re.subn(
        r"add_executable\(cutefish-mountd mountd/main\.cpp\)",
        "add_executable(cutefish-mountd mountd/main.cpp mountd/backend.cpp)",
        cm, count=1,
    )
    if n != 1:
        sys.exit("patch-backend: cutefish-mountd add_executable anchor not found in CMakeLists.txt")
    changed = True

# Link the mountd targets WITHOUT the LTO plugin: noble's default dpkg CXXFLAGS
# (-flto=auto -ffat-lto-objects) make every .o a fat LTO object, and under the
# plugin the mountd-tests link kept reporting Backend vtable/typeinfo symbols
# undefined even with backend.cpp.o sitting directly on the link line (only
# symbols with direct IR references bound; the vtable-slot ones did not).
# -fno-lto drops the plugin at link time — the fat objects' machine code is
# linked with classic semantics, where a present object satisfies every
# reference. -Wl,-u stays as belt and braces (Itanium-ABI mangled name of
# `Backend::~Backend()`).
if 'target_link_options(mountd-core' not in cm:
    cm, n = re.subn(
        r"(target_include_directories\(mountd-core PUBLIC mountd\)\n)",
        r'\1target_link_options(mountd-core INTERFACE "-fno-lto" "-Wl,-u,_ZN7BackendD1Ev")\n',
        cm, count=1,
    )
    if n != 1:
        sys.exit("patch-backend: mountd-core include-directories anchor not found in CMakeLists.txt")
    changed = True

# BOTH edits compose on the same string — a later write must not clobber an
# earlier one (that exact bug shipped once: on a fresh CI checkout the single
# run left the -u flag but silently dropped backend.cpp).
if changed:
    if "mountd/backend.cpp" not in cm or 'target_link_options(mountd-core' not in cm:
        sys.exit("patch-backend: composed CMakeLists lost an edit — refusing to write")
    cmake.write_text(cm)

# the gtest binary links mountd-core too — same direct-source treatment
tcm_path = cmake.parent / "tests" / "CMakeLists.txt"
if tcm_path.exists():
    tcm = tcm_path.read_text()
    if "mountd/backend.cpp" not in tcm:
        tcm2, n = re.subn(
            r"add_executable\(mountd-tests diskimage_test\.cpp mtpmonitor_test\.cpp remoteurl_test\.cpp\)",
            "add_executable(mountd-tests diskimage_test.cpp mtpmonitor_test.cpp remoteurl_test.cpp ../mountd/backend.cpp)",
            tcm, count=1,
        )
        if n != 1:
            sys.exit("patch-backend: mountd-tests add_executable anchor not found in tests/CMakeLists.txt")
        tcm_path.write_text(tcm2)

print("patch-backend: ok")
