#!/usr/bin/env python3
# bootloader-text.py — hide the upstream boot text (the user: "when it
# shows booting from debian and ubuntu also try to hide it beside logo
# splash"). Runs on the RUNNER (not the chroot) right after `lb config`:
# live-build copies its GRUB/isolinux templates from
# /usr/share/live/build/bootloaders during `lb build`, so patching the
# templates rebrands every generated menu:
#   * menu entry text: Debian GNU/Linux / Debian / Ubuntu → AEGIS OS
#   * boot immediately: GRUB set timeout=1, isolinux timeout=1, PROMPT 0
# Tolerant by design: whatever files exist get patched, the count is
# printed, and nothing hard-fails (the ISO volume id assert in the
# sanity step is the hard gate).
import pathlib
import re
import sys

root = pathlib.Path("/usr/share/live/build/bootloaders")
changed = 0
seen = 0
for p in root.rglob("*"):
    if not p.is_file():
        continue
    seen += 1
    try:
        t = p.read_text()
    except Exception:
        continue  # binary (PNG boot images etc.)
    orig = t
    t = t.replace("Debian GNU/Linux", "AEGIS OS")
    t = t.replace("Debian", "AEGIS OS")
    t = t.replace("Ubuntu", "AEGIS OS")
    t = re.sub(r"^set timeout=.*$", "set timeout=1", t, flags=re.M)
    t = re.sub(r"^timeout=.*$", "timeout=1", t, flags=re.M)
    t = re.sub(r"^PROMPT .*$", "PROMPT 0", t, flags=re.M)
    if t != orig:
        p.write_text(t)
        changed += 1
        print("patched", p)
print(f"bootloader templates seen={seen} patched={changed}")
sys.exit(0)
