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
# Evidence:
#   - serial: `pgrep -af calamares` finds the wizard process launched by
#     the autostart (sudo -E calamares -b aegis)
#   - framebuffer: 3 screendumps (wizard frame + two follow-ups) -> the
#     artifact the user can look at
#
# Usage: installer-shot.py --iso X.iso --out out/

import argparse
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
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    ser_path = os.path.join(args.out, "installer-ser.sock")
    mon_path = os.path.join(args.out, "installer-mon.sock")
    log = open(os.path.join(args.out, "installer-serial.log"), "wb")
    buf = b""

    qemu = [args.qemu,
            "-m", str(args.mem), "-smp", "4",
            "-machine", "accel=kvm:tcg",
            "-cpu", "max",
            "-nic", "none",
            "-display", "none",
            "-monitor", f"unix:{mon_path},server,nowait",
            "-chardev", f"socket,id=ser0,path={ser_path},server=on,wait=off",
            "-serial", "chardev:ser0",
            "-cdrom", args.iso]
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

    for p in (mon_path, ser_path):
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

    def wait_quiet(pattern, timeout):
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
            tail = buf[-16384:].decode(errors="replace")
            if rx.search(tail):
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
        send("echo WIZ-DIAG-BEGIN")
        send("tail -n 40 $HOME/.cache/aegis-installer-autostart.log 2>&1")
        send("pgrep -af 'calamares|aegis-installer' | grep -v pgrep || echo pgrep-none")
        send("ls /etc/calamares/modules/ 2>&1")
        send("grep -A2 modules-search /etc/calamares/settings.conf 2>&1")
        send("calamares --version 2>&1 | head -1")
        send("echo WIZ-DIAG-END", delay=0.6)
        wait_quiet(r"WIZ-DIAG-END", 25)
        tail = buf[-16384:].decode(errors="replace")
        i = tail.find("WIZ-DIAG-BEGIN")
        if i >= 0:
            print("  WIZ-DIAG transcript:\n" + tail[i:i + 2400], flush=True)
        else:
            print("  WIZ-DIAG: markers not seen in the serial buffer", flush=True)

    def wait(pattern, timeout, what):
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
            tail = buf[-16384:].decode(errors="replace")
            m = rx.search(tail)
            if m:
                print(f"  [{now():.0f}s] HIT: {what}", flush=True)
                return m
            if proc.poll() is not None:
                die(f"qemu exited (rc={proc.returncode}) while waiting for: {what}")
            if time.time() - t0 - last > 60:
                last = int(time.time() - t0)
                print(f"  [{now():.0f}s] still waiting: {what} ... "
                      f"{tail[-160:].replace(chr(10), ' | ')}", flush=True)
            time.sleep(0.2)
        die(f"TIMEOUT ({timeout}s) waiting for: {what}")

    try:
        # 1. the ISO's own GRUB -> kernel (BOOT_IMAGE only comes from the
        #    ISO's grub.cfg linux line — the same witness boot-verify uses)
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
            send("pgrep -x calamares; echo WIZARD-PROBE=$?")
            m = wait(r"WIZARD-PROBE=(\d)", 60, "wizard probe verdict")
            hit = m.group(1) == "0"
            if not hit:
                rounds += 1
                if rounds % 4 == 0:
                    dump_diag()
                time.sleep(15)
        if not hit:
            dump_diag()
            die(f"the installer wizard never appeared within {args.wizard_wait}s")
        # 4. visual proof — the wizard frame (and two follow-ups for safety),
        #    each gated on an aliveness re-probe so a crashed wizard can
        #    never ship a stale frame as evidence
        for name, pause in (("installer-wizard-t1", 25),
                            ("installer-wizard-t2", 10),
                            ("installer-wizard-t3", 10)):
            time.sleep(pause)
            send("pgrep -x calamares; echo WIZARD-ALIVE=$?")
            m = wait(r"WIZARD-ALIVE=(\d)", 60, "wizard aliveness re-probe")
            if m.group(1) != "0":
                die("the wizard died before the frame was captured "
                    "(see the calamares stderr in the serial transcript)")
            screendump(name)
        print("INSTALLER-SHOT: PASS — the AEGIS-branded wizard is on the live "
              "desktop (3 frames captured)", flush=True)
        send("sudo systemctl poweroff")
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
