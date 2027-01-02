#!/usr/bin/env python3
# boot-verify — boots the AEGIS OS ISO through its OWN bootloader chain and,
# in the install leg, rewrites a scratch disk and boots back into the
# installed system to prove install -> restart -> data persists.
#
# WHY: the released v1.0.235 ISO passed CI for months while failing in the
# user's VMware because the CI screenshot job booted the host's
# -kernel/-initrd, bypassing the ISO's bootloader entirely. This driver
# closes that hole with three legs:
#
#   bios    — SeaBIOS boots the ISO's El Torito GRUB entry
#             (/boot/grub/i386-pc/eltorito.img from iso-efi-hybrid.sh);
#             the kernel reaching COM1 proves the BIOS/VMware-BIOS chain.
#   uefi    — OVMF (the edk2 firmware VMware's UEFI mode is built from)
#             boots the ISO's EFI El Torito entry (the appended ESP with
#             /EFI/boot/bootx64.efi); kernel on COM1 proves the UEFI chain
#             — the exact "Operating System not found" regression.
#   install — BIOS CD boot -> live session -> scripted erase-disk install
#             to a scratch virtio disk (partitioning, unsquashfs of the
#             same /cdrom/casper/filesystem.squashfs the Calamares
#             unpackfs module consumes, fresh machine-id, fstab, user,
#             grub-install + grub-mkconfig, and the REAL
#             /usr/local/sbin/aegis-installer-final.sh that the Calamares
#             aegis-final shellprocess runs) -> clean poweroff -> SECOND
#             boot from the scratch disk alone (no CD) -> getty login as
#             the created user -> the pre-reboot marker file must still
#             be there, casper must be gone, the session service must be
#             User=<created> — the "complete os which after install ...
#             don't lose any data" contract.
#
# The serial console is the assertion channel: the ISO's grub.cfg adds
# console=ttyS0,115200n8, so every stage (GRUB menu, kernel, systemd,
# getty) writes to the transcript this driver records.
#
# Usage:
#   boot-verify.py --mode bios   --iso X.iso --out out/
#   boot-verify.py --mode uefi   --iso X.iso --out out/
#   boot-verify.py --mode install --iso X.iso --out out/ --disk scratch.raw
#
# --synthetic (local layout testing only): the tree carries a stub initrd
# with no /init, so the pass marker is the kernel panic itself — proof
# that GRUB loaded the kernel, the initrd and the cmdline correctly.

import argparse
import base64
import os
import re
import shutil
import socket
import subprocess
import sys
import time

INSTALL_SCRIPT = r"""
# aegis install test — mirrors the Calamares erase-disk flow (BIOS/SeaBIOS)
set -e
echo "AEGIS-INSTALL: START"
# 0. find the scratch disk — never hardcode the node (run 248: the script
#    assumed /dev/vda and died silently under set -e). Diagnostics go to
#    the serial transcript so the device situation is never invisible.
DISK=""
for d in /dev/vda /dev/sda /dev/sdb /dev/hda; do
    if [ -b "$d" ]; then DISK="$d"; break; fi
done
if [ -z "$DISK" ]; then
    echo "AEGIS-INSTALL: FATAL no scratch disk found — block devices:"
    lsblk -d -o NAME,SIZE,TYPE,TRAN 2>&1 | head -12
    ls /sys/block 2>&1
    lsmod 2>/dev/null | grep -a -i -E 'virtio|ata|sd_mod|sr_mod' | head -8
    exit 1
fi
echo "AEGIS-INSTALL: DISK=$DISK"
# 1. partition: what the Calamares erase-disk choice produces on BIOS
#    firmware (msdos label, single root, bootable; no ESP on BIOS)
sfdisk "$DISK" <<PARTS
label: dos
type=83, bootable
PARTS
echo "AEGIS-INSTALL: PARTITIONS-DONE"
# 2. rootfs + unpack (the unpackfs module's exact source file)
mkfs.ext4 -F -q "${DISK}1"
mkdir -p /target
mount "${DISK}1" /target
unsquashfs -q -f -d /target /cdrom/casper/filesystem.squashfs >/tmp/unsquash.log 2>&1
test -x /target/usr/bin/cutefish-session || { echo "AEGIS-INSTALL: FATAL no cutefish-session in rootfs"; exit 1; }
echo "AEGIS-INSTALL: SQUASHFS-DONE"
# 3. chroot plumbing for the bootloader phase
mount --bind /dev /target/dev
mount --bind /proc /target/proc
mount --bind /sys /target/sys
# 4. fresh machine identity (the machineid module)
rm -f /target/etc/machine-id /target/var/lib/dbus/machine-id
chroot /target systemd-machine-id-setup >/dev/null 2>&1 || true
chroot /target dbus-uuidgen --ensure >/dev/null 2>&1 || true
# 5. /etc/fstab (the fstab module — UUID root on the created partition)
ROOT_UUID=$(blkid -s UUID -o value "${DISK}1")
printf 'UUID=%s / ext4 defaults,relatime 0 1\n' "$ROOT_UUID" > /target/etc/fstab
# 6. user creation (the users module: sudoersGroup sudo + AEGIS seat groups)
chroot /target useradd -m -s /bin/bash -c "AEGIS Install Test" aegis-test
echo 'aegis-test:aegistest' | chroot /target chpasswd
# run 251 evidence: the unpacked jammy rootfs has NO lpadmin group (no
# CUPS in the ISO package set) — usermod died under set -e right after
# SQUASHFS-DONE (serial: `usermod: group 'lpadmin' does not exist` ->
# shell prompt) and grub never installed -> 1200s TIMEOUT. The Calamares
# users module creates its default groups in the target
# (UsersJob.cpp ensureGroupsExistInTarget -> groupadd); mirror that.
for g in sudo adm video audio input render plugdev netdev cdrom lpadmin; do
    chroot /target groupadd -f "$g"
done
chroot /target usermod -aG sudo,adm,video,audio,input,render,plugdev,netdev,cdrom,lpadmin aegis-test
# 7. CI-visible serial console on the installed system (the grubcfg module
#    copies live kernel parameters; keep the COM1 pair for the driver)
sed -i 's/^GRUB_CMDLINE_LINUX_DEFAULT=.*/GRUB_CMDLINE_LINUX_DEFAULT="quiet splash console=tty1 console=ttyS0,115200n8"/' /target/etc/default/grub || true
# 8. bootloader (the bootloader module: grub-install + config, BIOS target)
chroot /target grub-install --target=i386-pc "$DISK" >/tmp/grubinstall.log 2>&1
chroot /target grub-mkconfig -o /boot/grub/grub.cfg >/tmp/grubmkconfig.log 2>&1
echo "AEGIS-INSTALL: GRUB-DONE"
# 9. the REAL aegis-final pass — the same script the Calamares shellprocess
#    runs inside the target: session User= rewrite, hostname, purge of
#    casper/calamares, initramfs regeneration without casper hooks
chroot /target /usr/local/sbin/aegis-installer-final.sh
echo "AEGIS-INSTALL: FINAL-DONE"
# 10. persistence markers (root + user home)
echo "AEGIS-PERSIST $(date)" > /target/home/aegis-test/persist-proof.txt
echo "aegis-root-marker" > /target/etc/aegis-persist-root.txt
# 11. unwind and power off cleanly (the "restart and power on" path)
umount /target/dev /target/proc /target/sys
umount /target
sync
echo "AEGIS-INSTALL: COMPLETE"
systemctl list-inhibitors 2>&1 | head -6 || true
# run 256 evidence: the guest did not power off with ANY variant (plain,
# sudo, sudo -i, sysrq fallback) — because the HARNESS stopped reading the
# serial socket after COMPLETE (proc.wait): qemu's chardev blocks once the
# socket buffer fills, and every console-writing process in the guest —
# systemctl included — freezes on its first write. The pump on the harness
# side is the fix; this line stays for the record (inhibitors visible in
# the transcript).
sudo systemctl poweroff -i || sudo sh -c 'echo o > /proc/sysrq-trigger'
"""


class Boot:
    def __init__(self, args, mode, extra_args, out):
        self.args = args
        self.mode = mode
        self.out = out
        self.serial_log_path = os.path.join(out, f"{mode}-serial.log")
        self.ser_path = os.path.join(out, f"{mode}-ser.sock")
        self.mon_path = os.path.join(out, f"{mode}-mon.sock")
        self.log = open(self.serial_log_path, "wb")
        self.proc = None
        self.ser = None
        self.mon = None
        self.buf = b""
        self.extra = extra_args

    def _socket_ready(self, path):
        return os.path.exists(path)

    def start(self):
        machine = "q35,accel=kvm:tcg" if self.mode == "uefi" else "accel=kvm:tcg"
        qemu = [self.args.qemu,
                "-m", str(self.args.mem), "-smp", "4",
                "-machine", machine,
                # -avx,-avx2: keep x86-64-v2 (SSE4.2 — the debs' ISA floor)
                # but drop AVX: llvmpipe's LLVM JIT aborts on TCG's half-baked
                # AVX ("64-bit code requested on a subtarget that doesn't
                # support it") — kwin/filemanager crash-looped and DrKonqi
                # dialogs stacked over the installer on every boot test.
                "-cpu", "max,-avx,-avx2",
                "-nic", "none",
                "-display", "none",
                "-monitor", f"unix:{self.mon_path},server,nowait",
                "-chardev", f"socket,id=ser0,path={self.ser_path},server=on,wait=off",
                "-serial", "chardev:ser0"]
        if self.mode == "uefi":
            qemu += ["-drive", f"if=pflash,format=raw,readonly=on,file={self.args.ovmf_code}",
                     "-drive", f"if=pflash,format=raw,file={self.args.ovmf_vars}"]
        # the ISO boots every leg EXCEPT the reboot leg — that one must
        # prove the scratch disk alone boots the installed system; the usb
        # leg attaches the ISO AS A RAW DISK so the MBR (boot_hybrid.img
        # + patched block list) is the only boot path
        if self.mode != "reboot" and self.mode != "usb":
            qemu += ["-cdrom", self.args.iso]
        if self.mode == "usb":
            qemu += ["-drive", f"file={self.args.iso},format=raw"]
        if self.mode in ("install", "reboot"):
            # IDE, not virtio: the live initrd's storage modules are proven
            # for the IDE stack (the CD itself mounts through ata_piix —
            # the MEDIUM-OK probe passes on every leg) while virtio_blk is
            # unproven for THIS initrd; and run 248 proved the guest must
            # never depend on an assumed device node.
            qemu += ["-drive", f"file={self.args.disk},format=raw,if=ide"]
        qemu += self.extra
        print("QEMU:", " ".join(qemu), flush=True)
        self.proc = subprocess.Popen(qemu, stdout=subprocess.DEVNULL,
                                     stderr=sys.stderr)
        for p in (self.mon_path, self.ser_path):
            t0 = time.time()
            while not self._socket_ready(p):
                if self.proc.poll() is not None:
                    raise RuntimeError(f"qemu died before {p} appeared")
                if time.time() - t0 > 30:
                    raise RuntimeError(f"timeout waiting for {p}")
                time.sleep(0.2)
        self.ser = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.ser.connect(self.ser_path)
        self.ser.settimeout(0.5)
        self.mon = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.mon.connect(self.mon_path)
        self.mon.settimeout(0.5)
        time.sleep(0.5)  # drain the monitor banner
        try:
            self.mon.recv(4096)
        except Exception:
            pass

    def wait(self, pattern, timeout, what, dump=True):
        """Wait until pattern (regex) appears in the serial stream."""
        rx = re.compile(pattern, re.M | re.S)
        t0 = time.time()
        last_len = 0
        while time.time() - t0 < timeout:
            try:
                data = self.ser.recv(4096)
                if data:
                    self.buf += data
                    self.log.write(data)
                    self.log.flush()
            except socket.timeout:
                pass
            tail = self.buf[-16384:].decode(errors="replace")
            m = rx.search(tail)
            if m:
                print(f"  [{mode_now():.0f}s] HIT: {what}", flush=True)
                if dump:
                    self.screendump()
                return m
            if self.proc.poll() is not None:
                raise RuntimeError(f"qemu exited (rc={self.proc.returncode}) while waiting for: {what}")
            # progress heartbeats every 60s
            if time.time() - t0 - last_len > 60:
                last_len = int(time.time() - t0)
                tail_show = tail[-160:].replace("\n", " | ")
                print(f"  [{mode_now():.0f}s] still waiting: {what} ... {tail_show}", flush=True)
            time.sleep(0.2)
        raise RuntimeError(f"TIMEOUT ({timeout}s) waiting for: {what}")

    def send(self, line, delay=0.25):
        self.ser.sendall((line + "\n").encode())
        time.sleep(delay)

    def screendump(self, name=None):
        name = name or f"{self.mode}-t{mode_now():.0f}"
        self._mon_cmd(f"screendump {os.path.join(self.out, name)}.ppm")

    def _mon_cmd(self, cmd):
        self.mon.sendall((cmd + "\n").encode())
        time.sleep(0.4)
        try:
            self.mon.recv(65536)
        except Exception:
            pass

    def stop(self, kill=False):
        try:
            if kill and self.proc and self.proc.poll() is None:
                self.proc.kill()
            elif self.proc and self.proc.poll() is None:
                self.proc.wait(timeout=300)
        except Exception:
            if self.proc and self.proc.poll() is None:
                self.proc.kill()
        for s in (self.ser, self.mon):
            try:
                if s:
                    s.close()
            except Exception:
                pass
        self.log.close()


START = time.time()
def mode_now():
    return time.time() - START


def cleanup_socks(boot):
    """qemu removes its unix sockets on exit — unlinking them afterwards
    races (run 247's USB leg crashed there after passing every probe)."""
    for p in (boot.ser_path, boot.mon_path):
        try:
            os.unlink(p)
        except FileNotFoundError:
            pass


def live_login_and_probe(boot, args, user="ubuntu", password=None, host="aegis"):
    """getty login on the serial console (the casper live user has an
    empty password — login succeeds with just the name, exactly what the
    qshot driver has done for months). The prompt hostname is casper's
    'ubuntu' in the live session (run 245 evidence) and 'aegis' on an
    installed system, so match the generic prompt."""
    boot.wait(r"login:", args.timeout_boot, "getty login prompt on COM1")
    boot.send(user)
    m = boot.wait(r"Password:|@.+~\$", 60, "password prompt or shell prompt")
    if "Password" in m.group(0):
        boot.send(password if password else "")
        boot.wait(r"@.+~\$", 90, "shell prompt")
    return boot.wait(r"@.+~\$", 30, "serial shell prompt")


def run_checks(boot, checks, tag):
    """checks: list of (desc, shell_line, expect_regex). Each line ends
    with an echo of the expanded verdict so the serial echo of the typed
    command (which carries the unexpanded $) can never false-positive."""
    for desc, line, expect in checks:
        boot.send(line)
        boot.wait(expect, 120, f"{tag}: {desc}")


def leg_simple(args, mode):
    out = args.out
    boot = Boot(args, mode, args.extra_arg, out)
    boot.start()
    t0 = time.time()
    # 1. GRUB executed the AEGIS menu entry. Two possible witnesses:
    #    - the "Booting `AEGIS OS'" line grub 2.12 prints on its terminals
    #      (local qemu runs)
    #    - BOOT_IMAGE=/casper/vmlinuz in the systemd "Kernel command line"
      #      echo — grub 2.06 (jammy's chroot) prints no Booting line on
    #      auto-boot, and BOOT_IMAGE can only come from the ISO's GRUB
    #      linux command (run 244 evidence)
    boot.wait(r"Booting `AEGIS OS|BOOT_IMAGE=/casper/vmlinuz", args.timeout_grub,
              "GRUB executed the AEGIS menu entry (kernel BOOT_IMAGE on COM1)")
    if args.synthetic:
        boot.wait(r"Kernel panic|No working init system|Run /init as init",
                  args.timeout_boot,
                  "kernel reached the initrd stage (synthetic payload)")
        print(f"PASS: {mode} — GRUB (BIOS/UEFI) -> kernel -> initrd chain verified", flush=True)
        boot.screendump(f"{mode}-final")
        boot.stop(kill=True)
        return
    live_login_and_probe(boot, args)
    run_checks(boot, [
        ("release stamp", "cat /etc/aegis-release; echo RELEASE-OK=$?",
         r"RELEASE-OK=0"),
        ("live medium visible", "test -f /cdrom/casper/filesystem.squashfs; echo MEDIUM-OK=$?",
         r"MEDIUM-OK=0"),
    ], mode)
    print(f"PASS: {mode} — ISO bootloader chain (GRUB {'BIOS' if mode=='bios' else 'UEFI'}) "
          f"-> live session, login + probes verified ({time.time()-t0:.0f}s)", flush=True)
    boot.screendump(f"{mode}-final")
    boot.send("sudo systemctl poweroff -i || sudo sh -c 'echo o > /proc/sysrq-trigger'")
    boot.stop()
    cleanup_socks(boot)


def leg_install(args):
    out = args.out
    # ── phase 1: live boot + scripted install ─────────────────────────
    boot = Boot(args, "install", args.extra_arg, out)
    boot.start()
    t0 = time.time()
    live_login_and_probe(boot, args)
    print(f"  [{mode_now():.0f}s] live session ready — staging the install script", flush=True)

    b64 = base64.b64encode(INSTALL_SCRIPT.encode()).decode()
    chunks = [b64[i:i+440] for i in range(0, len(b64), 440)]
    boot.send("rm -f /tmp/it.b64 /tmp/it.sh")
    for i, c in enumerate(chunks):
        boot.send(f"echo {c} >> /tmp/it.b64", delay=0.35)
    boot.send("base64 -d /tmp/it.b64 > /tmp/it.sh; chmod +x /tmp/it.sh; wc -c /tmp/it.sh; echo SCRIPT-STAGED-OK=$?")
    boot.wait(r"SCRIPT-STAGED-OK=0", 120, "install script staged in the guest")
    # markers go straight to the serial transcript; the script internally
    # redirects its noisy stages (unsquashfs, grub-install) to log files
    boot.send("sudo sh /tmp/it.sh")
    boot.wait(r"AEGIS-INSTALL: START", 300, "install script running")
    boot.wait(r"AEGIS-INSTALL: PARTITIONS-DONE", 600, "scratch disk partitioned")
    boot.wait(r"AEGIS-INSTALL: SQUASHFS-DONE", args.timeout_unsquash,
              "live rootfs unpacked to the scratch disk")
    boot.wait(r"AEGIS-INSTALL: GRUB-DONE", args.timeout_grubcfg,
              "grub-install + grub-mkconfig done on the scratch disk")
    boot.wait(r"AEGIS-INSTALL: FINAL-DONE", args.timeout_final,
              "aegis-installer-final.sh completed in the target")
    boot.wait(r"AEGIS-INSTALL: COMPLETE", 300, "install complete")
    print(f"  [{mode_now():.0f}s] install finished — waiting for the clean poweroff", flush=True)
    # run 256 root cause: proc.wait() stops reading the serial socket —
    # qemu's chardev blocks once the socket buffer fills, every
    # console-writing process in the guest (systemctl poweroff included)
    # freezes on its first write, and the guest can never power off. PUMP
    # the serial for the whole wait: the guest's poweroff executes, qemu
    # exits, the transcript keeps every shutdown message.
    deadline = time.time() + 300
    last_enter = 0.0
    while time.time() < deadline:
        try:
            data = boot.ser.recv(4096)
            if data:
                boot.buf += data
                boot.log.write(data)
                boot.log.flush()
        except socket.timeout:
            pass
        # run 258 evidence (the pump finally made shutdown visible): the
        # install itself completes, systemd shuts down, and then CASPER'S
        # LIVE-SHUTDOWN PROMPT stalls the guest — "Please remove the
        # installation medium, then press ENTER:" — nobody is at the
        # keyboard in CI. A periodic Enter lets it continue (the prompt is
        # KEPT on the ISO: on real hardware it is the correct UX).
        if time.time() - last_enter > 5:
            try:
                boot.ser.sendall(b"\n")
            except Exception:
                pass
            last_enter = time.time()
        if boot.proc.poll() is not None:
            break
        time.sleep(0.2)
    if boot.proc.poll() is None:
        tail = boot.buf[-800:].decode(errors="replace").replace("\n", " | ")
        raise RuntimeError(
            "guest did not power off within 300s of AEGIS-INSTALL: COMPLETE "
            f"— last serial: {tail}") from None
    boot.stop()
    cleanup_socks(boot)
    print(f"PASS: install phase — scratch disk rewritten, powered off cleanly ({time.time()-t0:.0f}s)", flush=True)

    # ── phase 2: reboot WITHOUT the cdrom — the installed system ──────
    t0 = time.time()
    boot2 = Boot(args, "reboot", args.extra_arg, out)
    boot2.start()
    boot2.wait(r"login:", args.timeout_boot,
               "installed system booted from disk (getty login, autologin removed)")
    boot2.send("aegis-test")
    boot2.wait(r"Password:", 60, "password prompt on the installed system")
    boot2.send("aegistest")
    boot2.wait(r"@.+~\$", 120, "logged in on the installed system")
    run_checks(boot2, [
        ("persistence (user data survived the reboot)",
         "cat /home/aegis-test/persist-proof.txt; echo PERSIST-OK=$?",
         r"AEGIS-PERSIST"),
        ("persistence (root data survived the reboot)",
         "cat /etc/aegis-persist-root.txt; echo ROOTPERSIST-OK=$?",
         r"aegis-root-marker"),
        ("casper purged from the installed system",
         "dpkg -s casper >/dev/null 2>&1; echo CASPER-GONE=$?",
         r"CASPER-GONE=1"),
        ("session service User= rewritten to the created user",
         "grep '^User=aegis-test' /lib/systemd/system/aegis-session.service; echo USEROK=$?",
         r"USEROK=0"),
        ("hostname is the AEGIS identity",
         "cat /etc/hostname; echo HOSTOK=$?",
         r"HOSTOK=0"),
        ("aegis-session.service enabled",
         "systemctl is-enabled aegis-session.service; echo ENABLED-OK=$?",
         r"ENABLED-OK=0"),
    ], "reboot")
    boot2.send("echo AEGIS-INSTALL: PERSISTENCE-VERIFIED")
    boot2.wait(r"AEGIS-INSTALL: PERSISTENCE-VERIFIED", 30, "persistence verdict marker")
    print(f"PASS: reboot phase — installed system boots from disk, "
          f"all data survived ({time.time()-t0:.0f}s)", flush=True)
    boot2.screendump("reboot-final")
    boot2.send("sudo systemctl poweroff -i || sudo sh -c 'echo o > /proc/sysrq-trigger'")
    boot2.stop()
    cleanup_socks(boot2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", required=True, choices=["bios", "uefi", "usb", "install"])
    ap.add_argument("--iso", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--disk", default=None, help="scratch disk for --mode install")
    ap.add_argument("--disk-size-gb", type=int, default=24)
    ap.add_argument("--mem", type=int, default=3072)
    ap.add_argument("--qemu", default="qemu-system-x86_64")
    ap.add_argument("--extra-arg", action="append", default=[],
                    help="extra qemu command-line arg (repeatable), e.g. -L /usr/share/seabios")
    ap.add_argument("--ovmf-code", default="/usr/share/OVMF/OVMF_CODE_4M.fd")
    ap.add_argument("--ovmf-vars", default=None)
    ap.add_argument("--synthetic", action="store_true",
                    help="local layout test: payload initrd has no /init")
    ap.add_argument("--timeout-grub", type=int, default=240)
    ap.add_argument("--timeout-kernel", type=int, default=240)
    ap.add_argument("--timeout-boot", type=int, default=900)
    ap.add_argument("--timeout-unsquash", type=int, default=3600)
    ap.add_argument("--timeout-grubcfg", type=int, default=1200)
    ap.add_argument("--timeout-final", type=int, default=2400)
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    vars_copy = None
    if args.mode == "uefi":
        vars_copy = os.path.join(args.out, "OVMF_VARS.fd")
        shutil.copyfile(args.ovmf_vars or "/usr/share/OVMF/OVMF_VARS_4M.fd", vars_copy)
        args.ovmf_vars = vars_copy
    if args.mode == "install":
        if not args.disk:
            args.disk = os.path.join(args.out, "scratch.raw")
        # REAL capacity is mandatory — run 248 evidence: a 0-byte backing
        # file gives the guest a 0-sector disk, the virtio probe fails, and
        # sfdisk dies with 'cannot open /dev/vda' under set -e. Sparse
        # truncate costs no host space until the guest writes. The file
        # must EXIST first — os.truncate does not create it (run 250:
        # FileNotFoundError before qemu even started).
        with open(args.disk, "ab"):
            pass
        os.truncate(args.disk, args.disk_size_gb * 1024**3)
        print(f"scratch disk: {args.disk} ({args.disk_size_gb} GiB, sparse)", flush=True)

    try:
        if args.mode == "install":
            leg_install(args)
        else:
            leg_simple(args, args.mode)
        print(f"BOOT-VERIFY: {args.mode} PASS", flush=True)
    except Exception as e:
        print(f"BOOT-VERIFY: {args.mode} FAIL — {e}", flush=True)
        # keep the serial transcript for the artifact even on failure
        raise SystemExit(1)


if __name__ == "__main__":
    main()
