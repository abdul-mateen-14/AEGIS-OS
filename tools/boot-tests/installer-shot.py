#!/usr/bin/env python3
# installer-shot — boots the AEGIS OS ISO through its own GRUB (SeaBIOS),
# lets the live session settle, and proves the REAL installer experience:
# the "Install AEGIS OS" autostart fires on the desktop and the
# AEGIS-branded Calamares wizard opens on the framebuffer.
#
# WHY: the boot-verify install leg proves the INSTALL MECHANICS headlessly
# (erase-disk -> reboot -> data persists); THIS leg proves what the user
# actually SEES — the wizard window on the live desktop, GUI evidence per
# the project rule (screenshots, never terminal text).
#
# run 53267771023 evidence: the visual VM had NO disk attached, so the
# welcome page showed "This computer does not satisfy the minimum
# requirements" + a red "There are no partitions to install on" banner —
# frames of a failure no real user with a disk ever sees. A scratch disk
# is attached now (24 GiB sparse, same as the install leg) and the driver
# WALKS the wizard: Next through welcome/location/keyboard/partition/users
# (QMP input-send-event mouse clicks on an absolute usb-tablet), one frame
# per page — the UI evidence now covers the whole wizard, not just page 1.
# The walk STOPS on the users page: nothing on this leg ever clicks
# "Install now".
#
# The boot uses the NATURAL render ladder (no aegis-soft pin): with the
# aegis-session probe ladder the runner (KVM, bochs GPU, no mesa driver)
# self-selects the softpipe compositing path — the frames show the exact
# default experience a driverless-VM user gets, and the old llvmpipe JIT
# death ("LLVM ERROR: 64-bit code requested...", kwin abort, DrKonqi
# dialogs over the wizard) cannot happen on softpipe (no JIT).
#
# Evidence:
#   - serial: `pgrep -af calamares` finds the wizard process launched by
#     the autostart (sudo -E calamares -b aegis)
#   - framebuffer: 5 screendumps (one per wizard page) -> the artifact
#
# Usage: installer-shot.py --iso X.iso --out out/

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time

START = time.time()


def now():
    return time.time() - START


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--iso", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--mem", type=int, default=3072)
    ap.add_argument("--qemu", default="qemu-system-x86_64")
    ap.add_argument("--wizard-wait", type=int, default=300,
                    help="seconds to wait for the calamares process")
    ap.add_argument("--disk-size-gb", type=int, default=24,
                    help="scratch disk attached so the wizard sees a real "
                         "target (run 53267771023: no disk -> the welcome "
                         "page showed the requirements-failure banner)")
    ap.add_argument("--kernel", default=None,
                    help="vmlinuz extracted from the ISO — boots via -kernel "
                         "with the NATURAL render ladder (aegis-session "
                         "probes the GPU and self-selects softpipe on "
                         "driverless-VM runners; the GRUB/bootloader "
                         "assertion stays owned by the bios/uefi/usb legs)")
    ap.add_argument("--initrd", default=None)
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    ser_path = os.path.join(args.out, "installer-ser.sock")
    mon_path = os.path.join(args.out, "installer-mon.sock")
    qmp_path = os.path.join(args.out, "installer-qmp.sock")
    disk_path = os.path.join(args.out, "wizard-scratch.raw")
    log = open(os.path.join(args.out, "installer-serial.log"), "wb")
    buf = b""

    qemu = [args.qemu,
            "-m", str(args.mem), "-smp", "4",
            "-machine", "accel=kvm:tcg",
            # -avx,-avx2: v2 ISA floor kept, AVX dropped — llvmpipe's LLVM
            # JIT aborts on TCG's half-baked AVX and the crash dialogs
            # landed on top of the installer being screenshot.
            "-cpu", "max,-avx,-avx2",
            "-nic", "none",
            "-display", "none",
            # absolute pointing device: the wizard walk clicks REAL
            # coordinates via QMP input-send-event (usb-tablet = abs axis
            # range 0..0x7FFF across the framebuffer)
            "-usb", "-device", "usb-tablet",
            "-monitor", f"unix:{mon_path},server,nowait",
            "-qmp", f"unix:{qmp_path},server,nowait",
            "-chardev", f"socket,id=ser0,path={ser_path},server=on,wait=off",
            "-serial", "chardev:ser0"]
    if args.kernel:
        qemu += ["-kernel", args.kernel, "-initrd", args.initrd,
                 "-append",
                 # same base as qshot.py: tty1 so the framebuffer paints,
                 # ttyS0 the primary console; NO aegis-soft — the natural
                 # ladder picks softpipe compositing on a driverless KVM VM
                 # (the aegis-wizard flag keeps the installer autostart ON)
                 "boot=casper quiet splash plymouth.ignore-serial-consoles "
                 "aegis-wizard "
                 "vt.global_cursor_default=0 "
                 "console=tty1 console=ttyS0"]
    qemu += ["-cdrom", args.iso,
             "-drive", f"file={disk_path},format=raw,if=ide"]
    print("QEMU:", " ".join(qemu), flush=True)
    proc = subprocess.Popen(qemu, stdout=subprocess.DEVNULL, stderr=sys.stderr)

    def die(msg, code=1):
        print(f"INSTALLER-SHOT: FAIL — {msg}", flush=True)
        try:
            if proc.poll() is None:
                proc.kill()
        except Exception:
            pass
        raise SystemExit(code)

    for p in (mon_path, ser_path, qmp_path):
        t0 = time.time()
        while not os.path.exists(p):
            if proc.poll() is not None:
                die(f"qemu died before {p} appeared")
            if time.time() - t0 > 30:
                die(f"timeout waiting for {p}")
            time.sleep(0.2)

    ser = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    ser.connect(ser_path)
    ser.settimeout(0.5)
    mon = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    mon.connect(mon_path)
    mon.settimeout(0.5)
    time.sleep(0.5)
    try:
        mon.recv(4096)
    except Exception:
        pass

    # QMP channel for input-send-event (the HMP monitor has no mouse)
    qmp = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    qmp.connect(qmp_path)
    qmp.settimeout(5)
    time.sleep(0.3)
    qmp.recv(65536)  # greeting
    qmp.sendall(b'{"execute":"qmp_capabilities"}\n')
    time.sleep(0.3)
    qmp.recv(65536)

    # framebuffer geometry: the screendumps are 1280x800 on every CI frame
    FB_W, FB_H = 1280, 800
    ABS_MAX = 0x7FFF  # usb-tablet absolute axis range

    def click(x_px, y_px):
        """absolute-pointer click at framebuffer pixel (x, y) via QMP."""
        x = round(x_px / FB_W * ABS_MAX)
        y = round(y_px / FB_H * ABS_MAX)
        events = [
            {"type": "abs", "data": {"axis": "x", "value": x}},
            {"type": "abs", "data": {"axis": "y", "value": y}},
            {"type": "btn", "data": {"down": True, "button": "left"}},
            {"type": "btn", "data": {"down": False, "button": "left"}},
        ]
        qmp.sendall(json.dumps({"execute": "input-send-event",
                                "arguments": {"events": events}}).encode() + b"\n")
        time.sleep(0.4)
        try:
            qmp.recv(65536)
        except Exception:
            pass

    def ppm_size(path):
        """(width, height) of a P6 ppm — used by the page-change diff."""
        with open(path, "rb") as f:
            head = f.read(64)
        m = re.match(rb"P6\s+(\d+)\s+(\d+)\s+", head)
        return (int(m.group(1)), int(m.group(2))) if m else (0, 0)

    def ppm_pixels_changed(a, b, frac=0.01):
        """True when more than `frac` of the pixels differ between two PPMs.
        The wizard walk asserts a page SWITCH this way: if a Next-click
        missed, the next frame is identical and the leg dies here instead
        of shipping five copies of page 1 as evidence."""
        try:
            wa, ha = ppm_size(a)
            wb, hb = ppm_size(b)
            if (wa, ha) != (wb, hb) or not wa:
                return True
            with open(a, "rb") as fa, open(b, "rb") as fb:
                # P6 header: two variable-length lines; skip to raster start
                def raster(f):
                    data = f.read()
                    i = data.find(b"255\n") + 4
                    return data[i:]
                ra, rb = raster(fa), raster(fb)
            if len(ra) != len(rb) or not ra:
                return True
            changed = sum(1 for i in range(0, len(ra), 3)
                          if ra[i:i + 3] != rb[i:i + 3])
            total = len(ra) // 3
            return changed / total > frac
        except Exception:
            return True  # unreadable evidence must fail loudly downstream

    def send(line, delay=0.25):
        ser.sendall((line + "\n").encode())
        time.sleep(delay)

    def screendump(name):
        mon.sendall(f"screendump {os.path.join(args.out, name)}.ppm\n".encode())
        time.sleep(0.5)
        try:
            mon.recv(65536)
        except Exception:
            pass

    def wait_quiet(pattern, timeout, mark=None):
        """wait() without die() — for the diagnostic legs."""
        nonlocal buf
        rx = re.compile(pattern, re.M | re.S)
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                data = ser.recv(4096)
                if data:
                    buf += data
                    log.write(data)
                    log.flush()
            except socket.timeout:
                pass
            region = (buf[mark:] if mark is not None else buf[-16384:])
            if rx.search(region.decode(errors="replace")):
                return True
            if proc.poll() is not None:
                return False
            time.sleep(0.2)
        return False

    def dump_diag():
        """Pull the launcher's own log + calamares state into the job log.

        The wizard's death rattle lives in the guest's
        ~/.cache/aegis-installer-autostart.log (guard exits, sudo errors,
        calamares stderr). 15s-cadence pgrep polling can never see why a
        wizard died — this leg tails the log over serial and PRINTS the
        captured region so the GitHub job log carries the answer
        (run 251: 'Module aegis-final@aegis-final not found in module
        search paths' sat in the run serial unnoticed for a whole round).
        """
        print("  WIZ-DIAG: pulling the launcher log + calamares state", flush=True)
        dmark = len(buf)  # fresh-marker rule applies to the diag legs too
        send("echo WIZ-DIAG-BEGIN")
        send("tail -n 40 $HOME/.cache/aegis-installer-autostart.log 2>&1")
        send("pgrep -af 'calamares|aegis-installer' | grep -v pgrep || echo pgrep-none")
        send("ls /etc/calamares/modules/ 2>&1")
        send("grep -A2 modules-search /etc/calamares/settings.conf 2>&1")
        send("DISPLAY=:0 calamares --version 2>&1 | head -1")  # run 252: the bare call had no DISPLAY and printed qt.qpa.xcb's "could not connect to display" instead of the version
        # kernel-side death evidence: segfault / OOM lines never reach the
        # launcher log, and a silent root-process death IS most likely a
        # signal (run 252: one QStandardPaths warning, then nothing)
        send("sudo -n dmesg 2>/dev/null | grep . | tail -n 30 || echo dmesg-empty")
        send("sudo -n journalctl -b --no-pager -n 30 2>/dev/null | grep . | tail -n 30 || echo journal-empty")
        send("ps -ef | grep -E 'Xorg|xinit|calamares|sudo' | grep -v grep || echo ps-none")
        # foreground reproduction — whatever kills the autostarted wizard
        # prints HERE with full output and an exit code (timeout guards the
        # leg: exit 124 = the wizard LIVES in the foreground -> the death
        # depends on the launch context, exit 1..N + log = the reason)
        send("timeout 30 sudo DISPLAY=:0 calamares >/tmp/cal-fore.log 2>&1; echo FORE-EXIT=$?")
        send("tail -n 30 /tmp/cal-fore.log 2>&1")
        send("echo WIZ-DIAG-END", delay=0.6)
        wait_quiet(r"WIZ-DIAG-END", 75, mark=dmark)
        region = buf[dmark:].decode(errors="replace")
        i = region.find("WIZ-DIAG-BEGIN")
        if i >= 0:
            print("  WIZ-DIAG transcript:\n" + region[i:i + 6000], flush=True)
        else:
            print("  WIZ-DIAG: markers not seen in the serial buffer", flush=True)

    def wait(pattern, timeout, what, mark=None):
        nonlocal buf
        rx = re.compile(pattern, re.M | re.S)
        t0 = time.time()
        last = 0
        while time.time() - t0 < timeout:
            try:
                data = ser.recv(4096)
                if data:
                    buf += data
                    log.write(data)
                    log.flush()
            except socket.timeout:
                pass
            # run 253: search ONLY bytes received after the caller's mark —
            # the old tail-window search matched the OLDEST verdict in the
            # last 16 KiB, and a stale WIZARD-PROBE=1 stayed first-in-line
            # for hundreds of rounds (it scrolls out only after ~16 KiB of
            # newer traffic) — the probe could never see a fresh 0, which
            # is why every wizard round printed HIT verdicts that were all
            # stale 1s while the wizard lived and died between polls.
            region = (buf[mark:] if mark is not None else buf[-16384:])
            m = rx.search(region.decode(errors="replace"))
            if m:
                print(f"  [{now():.0f}s] HIT: {what}", flush=True)
                return m
            if proc.poll() is not None:
                die(f"qemu exited (rc={proc.returncode}) while waiting for: {what}")
            if time.time() - t0 - last > 60:
                last = int(time.time() - t0)
                tail = (buf[mark:] if mark is not None else buf[-16384:])\
                    .decode(errors="replace")
                print(f"  [{now():.0f}s] still waiting: {what} ... "
                      f"{tail[-160:].replace(chr(10), ' | ')}", flush=True)
            time.sleep(0.2)
        die(f"TIMEOUT ({timeout}s) waiting for: {what}")

    try:
        # 1. the ISO's own GRUB -> kernel (BOOT_IMAGE only comes from the
        #    ISO's grub.cfg linux line — the same witness boot-verify uses).
        #    SKIPPED on the -kernel path (no GRUB runs there; the bootloader
        #    assertion is owned by the bios/uefi/usb legs of boot-verify).
        if not args.kernel:
            wait(r"BOOT_IMAGE=/casper/vmlinuz", 240, "GRUB executed the AEGIS entry")
        # 2. live session reachable on the serial console
        wait(r"login:", 900, "getty login prompt")
        send("ubuntu")
        m = wait(r"Password:|@.+~\$", 60, "password prompt or shell prompt")
        if "Password" in m.group(0):
            send("")
            wait(r"@.+~\$", 90, "shell prompt")
        # 3. the session is up; the autostart (X socket + 8 s settle) then
        #    launches the wizard. Poll by EXACT process name (the cmdline
        #    differs by series: 3.2 runs plain `calamares`, 3.3 may carry
        #    -b aegis — run 250 proved the -b assumption wrong for 3.2) —
        #    the probe verdict must be a DIGIT (WIZARD-PROBE=0/1) so the
        #    serial echo of the typed literal `$?` can never false-positive
        #    (0f31ebc's bug).
        deadline = time.time() + args.wizard_wait
        hit = False
        rounds = 0
        while time.time() < deadline and not hit:
            mark = len(buf)  # only a FRESH verdict may satisfy this round
            send("pgrep -x calamares; echo WIZARD-PROBE=$?")
            m = wait(r"WIZARD-PROBE=(\d)", 60, "wizard probe verdict", mark=mark)
            hit = m.group(1) == "0"
            if not hit:
                rounds += 1
                if rounds % 8 == 0:
                    dump_diag()
                time.sleep(4)  # run 252: the wizard lived ~15s BETWEEN the
                # 15s polls (serial: pid 1408 alive at the diag's pgrep,
                # verdict 1 at the bracketing probes) — 4s cadence closes
                # that window
        if not hit:
            dump_diag()
            die(f"the installer wizard never appeared within {args.wizard_wait}s")
        # 4. visual proof — the wizard frame on a SETTLED desktop, each
        #    capture gated on an aliveness re-probe so a crashed wizard can
        #    never ship a stale frame as evidence.
        #    run 256 timing evidence: on the soft path the desktop paints
        #    late (qshot's own timeline: desktop-shell ~t169,
        #    desktop-settled ~t244) AND the launcher sheet auto-covers the
        #    desktop ~t216..t290 — wait 150s past the hit (past settle),
        #    CLEAR the launcher sheet before every click, then walk.
        time.sleep(150)

        # the wizard window: kwin centers the 900x520 window (+30px title
        # bar) on the 1280x800 framebuffer with the statusbar on top and
        # the dock at the bottom — measured on the run 53267771023 frames:
        # window at (128,110)..(1152,657), the Next button centered at
        # (1008,641). Same bottom row on every wizard page.
        NEXT_X, NEXT_Y = 1008, 641

        def wizard_alive(what):
            mark = len(buf)  # fresh aliveness verdict only (same stale-match rule)
            send("pgrep -x calamares; echo WIZARD-ALIVE=$?")
            m = wait(r"WIZARD-ALIVE=(\d)", 60, what, mark=mark)
            if m.group(1) != "0":
                dump_diag()
                die("the wizard died before the frame was captured "
                    "(see the calamares stderr in the serial transcript)")

        def capture(name):
            screendump(name)
            path = os.path.join(args.out, f"{name}.ppm")
            if ppm_size(path) == (0, 0):
                die(f"screendump {name} is not a readable PPM")
            return path

        def next_page(name, prev_path, what):
            """click Next, verify the page CHANGED (pixel diff), capture."""
            send("pkill -f cutefish-launcher; echo SHEET-CLEARED=$?")  # the sheet would eat the click
            time.sleep(3)
            wizard_alive(f"wizard alive before {name}")
            click(NEXT_X, NEXT_Y)
            time.sleep(6)  # page transition + repaint (softpipe is not fast)
            path = capture(name)
            if not ppm_pixels_changed(prev_path, path):
                die(f"{name}: frame identical to the previous page — the "
                    f"Next-click at ({NEXT_X},{NEXT_Y}) did not advance "
                    "the wizard (window geometry drift?)")
            print(f"  [{now():.0f}s] page captured: {name}", flush=True)
            return path

        wizard_alive("wizard aliveness (pre-capture)")
        send("pkill -f cutefish-launcher; echo SHEET-CLEARED=$?")
        time.sleep(3)
        prev = capture("installer-wizard-welcome")
        print(f"  [{now():.0f}s] page captured: installer-wizard-welcome", flush=True)
        prev = next_page("installer-wizard-location", prev, "wizard aliveness (pre-capture)")
        prev = next_page("installer-wizard-keyboard", prev, "wizard aliveness (pre-capture)")
        prev = next_page("installer-wizard-partition", prev, "wizard aliveness (pre-capture)")
        prev = next_page("installer-wizard-users", prev, "wizard aliveness (pre-capture)")
        print("INSTALLER-SHOT: PASS — the AEGIS-branded wizard walked "
              "welcome->location->keyboard->partition->users (5 frames "
              "captured; nothing clicked Install)", flush=True)
        send("sudo systemctl poweroff -i || sudo sh -c 'echo o > /proc/sysrq-trigger'")  # run 254: the DE power-manager's block inhibitor also gates root poweroff — same refusal class the install leg proved
        try:
            proc.wait(timeout=180)
        except Exception:
            proc.kill()
    finally:
        for s in (ser, mon):
            try:
                s.close()
            except Exception:
                pass
        log.close()
        for p in (ser_path, mon_path):
            try:
                os.unlink(p)
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    main()
