#!/usr/bin/env python3
"""qshot.py — boot the AEGIS OS ISO in QEMU and photograph it.

Boots with a framebuffer (virtio-vga) headless, polls the serial console for
milestones (getty login prompt, shell), and takes `screendump` captures from
the QEMU human monitor at fixed times PLUS adaptively around each milestone.
PPMs are converted to PNGs; a serial transcript lands alongside them.

Usage: qshot.py --iso ISO --kernel VMLINUZ --initrd INITRD --out DIR \
                [--serial /tmp/qser] [--monitor /tmp/qmon] [--budget 540]
"""
import argparse
import os
import re
import socket
import subprocess
import sys
import threading
import time

PNG = "/usr/bin/convert"  # imagemagick (present on GitHub runners)


def convert_ppm(ppm, png):
    """PPM -> PNG via imagemagick, falling back to Pillow."""
    if os.path.exists(PNG):
        r = subprocess.run([PNG, ppm, png], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return r.returncode == 0
    try:
        from PIL import Image
        Image.open(ppm).save(png)
        return True
    except Exception as e:
        print("convert failed:", e, flush=True)
        return False


def mon_read(s, timeout, min_prompts):
    """Raw recv until the monitor shows min_prompts '(qemu)' prompts."""
    buf = b""
    end = time.time() + timeout
    while time.time() < end:
        try:
            d = s.recv(4096)
        except socket.timeout:
            if buf.count(b"(qemu)") >= min_prompts:
                break
            continue
        if not d:
            break
        buf += d
        if buf.count(b"(qemu)") >= min_prompts:
            break
    return buf


def screendump(mpath, ppm_path):
    """Issue 'screendump' over the human monitor via a raw socket."""
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(0.5)
    s.connect(mpath)
    mon_read(s, 6, 1)  # drain banner + first prompt
    s.sendall(b"screendump %s\n" % ppm_path.encode())
    mon_read(s, 6, 2)  # read echo + completion prompt
    s.close()
    return os.path.exists(ppm_path) and os.path.getsize(ppm_path) > 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--qemu", default="/usr/bin/qemu-system-x86_64")
    ap.add_argument("--iso", default=None)
    ap.add_argument("--kernel", default=None)
    ap.add_argument("--initrd", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--serial", default="/tmp/qser")
    ap.add_argument("--monitor", default="/tmp/qmon")
    ap.add_argument("--budget", type=int, default=540)
    ap.add_argument("--mem", default="3072")
    ap.add_argument("--libdir", action="append", default=[],
                    help="extra -L BIOS/resource dir (repeatable, e.g. unpacked deb trees)")
    ap.add_argument("--vga", default="virtio-vga",
                    help="framebuffer device; falls back to plain VGA if unsupported")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    accel = "kvm:tcg"
    if not os.path.exists("/dev/kvm"):
        print("no /dev/kvm — TCG only, slower boot", flush=True)
        accel = "tcg"

    # probe the framebuffer device (5s cap); qemu exits rc!=0 immediately on
    # an unknown device, while a VALID device keeps running -> TimeoutExpired
    # means the device is fine
    vga_dev = args.vga
    if args.qemu != "/usr/bin/qemu-system-x86_64" or args.libdir:
        probe = [args.qemu]
        for d in args.libdir:
            probe += ["-L", d]
        probe += ["-device", vga_dev, "-display", "none", "-nic", "none",
                  "-serial", "none", "-monitor", "none", "-S"]
        try:
            pr = subprocess.run(probe, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=5)
            if pr.returncode != 0:
                print(f"{vga_dev} unavailable — falling back to VGA", flush=True)
                vga_dev = "VGA"
        except subprocess.TimeoutExpired:
            pass  # device accepted; qemu kept running as expected

    qemu_cmd = [args.qemu]
    for d in args.libdir:
        qemu_cmd += ["-L", d]
    qemu_cmd += [
        "-m", args.mem, "-smp", "4",
        "-machine", f"accel={accel}",
        # -cpu max: expose every ISA the accelerator supports (SSE4.2/POPCNT
        # under TCG). Without it the guest defaults to qemu64 (x86-64-v1)
        # and cutefish-session dies at ld.so with "CPU ISA level is lower than
        # required" (the debs carry v2+ ISA notes) — the frozen-console bug.
        # -avx,-avx2 keeps that v2 floor but drops AVX: llvmpipe's LLVM JIT
        # aborts on TCG's half-baked AVX ("64-bit code requested on a
        # subtarget that doesn't support it") — kwin/filemanager
        # crash-looped and DrKonqi dialogs stacked over the installer.
        "-cpu", "max,-avx,-avx2",
        "-nic", "none",
        "-device", vga_dev,
        "-display", "none",
        "-monitor", f"unix:{args.monitor},server,nowait",
        "-chardev", f"socket,id=ser0,path={args.serial},server=on,wait=off",
        "-serial", "chardev:ser0",
    ]
    if args.kernel:
        qemu_cmd += ["-kernel", args.kernel]
    if args.initrd:
        qemu_cmd += ["-initrd", args.initrd]
    if args.kernel:
        qemu_cmd += [
            "-append",
            # tty1 LAST-but-one: kernel text + getty banner paint the
            # framebuffer even if plymouth can't render on virtio-gpu;
            # ttyS0 stays the primary /dev/console (login driver)
            # plymouth.debug came off: the theme parses again (`fun` fix,
            # 82240c3) and the trace scrolling over tty1 after the daemon
            # quit was the "terminal text on boot" the release frames showed.
            # aegis-soft pins the CI boot to the software render path —
            # this VM is TCG (/dev/kvm absent, llvmpipe's LLVM JIT dies),
            # so the GL ladder would black the shell; real machines get
            # the GL path (kwin OpenGL compositing, rounded glass dock).
            # Rounding on THIS path comes from aegis-roundcorners (XShape
            # bounding masks, no compositor needed): softpipe compositing
            # was tried in runs 51944969039/51948564392 and the session
            # survived but the screen NEVER painted under TCG — so the
            # aegis-soft (KWIN_COMPOSE=NONE) base stays.
            "boot=casper quiet splash plymouth.ignore-serial-consoles "
            "aegis-soft "
            "vt.global_cursor_default=0 "
            "console=tty1 console=ttyS0",
        ]
    if args.iso:
        qemu_cmd += ["-cdrom", args.iso]
    print("QEMU:", " ".join(qemu_cmd), flush=True)
    qemu = subprocess.Popen(qemu_cmd, stdout=subprocess.DEVNULL, stderr=sys.stderr)

    # wait for both sockets; bail out cleanly if qemu dies first
    for path in (args.monitor, args.serial):
        waited = 0.0
        while not os.path.exists(path):
            if qemu.poll() is not None:
                print(f"qemu died before {path} appeared (rc={qemu.returncode})", flush=True)
                return 1
            time.sleep(0.2)
            waited += 0.2
            if waited > 30:
                print(f"socket never appeared: {path}", flush=True)
                qemu.terminate()
                return 1

    def connect_retry(path, attempts=30):
        for _ in range(attempts):
            if qemu.poll() is not None:
                break
            try:
                s = socket.socket(socket.AF_UNIX)
                s.connect(path)
                return s
            except (ConnectionRefusedError, FileNotFoundError):
                time.sleep(0.5)
        print(f"could not connect to {path}; qemu rc={qemu.returncode}", flush=True)
        return None

    ser_log_path = os.path.join(args.out, "serial-console.log")
    ser_log = open(ser_log_path, "wb", buffering=0)
    state = {"login": False, "shell": False, "plyd": False}
    adaptive = []  # (at_time, reason)
    diag_queue = []  # (at_time, shell_command) — in-band session diagnostics

    def poll_serial(sock):
        buf = b""
        sock.settimeout(0.5)
        t0 = time.time()
        while True:
            try:
                data = sock.recv(4096)
                if not data:
                    break
                buf += data
                ser_log.write(data)
                tail = buf[-4096:].decode(errors="replace")
                now = time.time() - t0
                if not state["plyd"] and "PLYMOUTH-STARTED" in tail:
                    # The init-top echoes this marker to the serial console
                    # right before starting plymouthd, so the splash frames
                    # anchor to the DAEMON, not to the wall clock — TCG boot
                    # speed varies by 2x and fixed t35/42/49 frames fell
                    # before the daemon in slow runs. Frames go to the FRONT
                    # of the adaptive list so they consume before the login
                    # legs, and one late frame keeps the trace readable.
                    state["plyd"] = True
                    print(f"[t={now:.0f}s] plymouthd starting (initrd marker)", flush=True)
                    splash = [(now + 6, "gui", "boot-splash"),
                              (now + 14, "gui", "boot-splash-late"),
                              (now + 24, "gui", "boot-splash-late2"),
                              (now + 36, "gui", "boot-splash-late3"),
                              (now + 52, "gui", "boot-splash-late4")]
                    adaptive[0:0] = splash
                if not state["login"] and "login:" in tail:
                    state["login"] = True
                    print(f"[t={now:.0f}s] getty login prompt — logging in", flush=True)
                    sock.sendall(b"ubuntu\n")
                    # In-band diagnostics: the serial shell answers AFTER the
                    # GUI session has had time to start (or fail). Everything
                    # printed lands in the serial transcript inside the
                    # screenshots artifact — no extra CI cycle to debug.
                    diag_queue.extend([
                        (now + 2, "echo ===SPLASH-STATE===; pgrep -af plymouthd; test -f /run/plymouth/pid && echo pid-file=yes || echo pid-file=no; ls -la /run/plymouthd-*-debug.log 2>/dev/null || echo no-debug-files; echo SPLASH-STATE-DONE"),
                        (now + 8, "systemctl status aegis-session --no-pager -l | head -40; echo DIAG1-DONE"),
                        (now + 22, "echo ===DIAG-XORG===; tail -40 /home/ubuntu/.local/share/xorg/Xorg.0.log 2>/dev/null || tail -40 /var/log/Xorg.0.log 2>/dev/null || echo no-xorg-log; echo DIAG2-DONE"),
                        (now + 36, "echo ===DIAG-SESSION-JOURNAL===; journalctl -b --no-pager 2>/dev/null | grep -aiE 'aegis|xorg|xinit|compositor|dbus-run|cutefish' | tail -50; echo DIAG3-DONE"),
                        (now + 50, "echo ===DIAG-BINS===; ls -la /usr/bin/cutefish-* /usr/bin/aegis-* 2>&1 | head -25; ls /usr/share/wayland-sessions/ 2>&1; echo DIAG4-DONE"),
                        (now + 64, "echo ===DIAG-ENV===; cat /usr/bin/cutefish-wayland-session; for p in $(pgrep -f 'cutefish-session|aegis-compositor|Xorg'); do echo \"--- pid $p $(cat /proc/$p/comm 2>/dev/null)\"; tr '\\0' '\\n' < /proc/$p/environ 2>/dev/null | grep -E '^(DISPLAY|WAYLAND_DISPLAY|WAYLAND_SOCKET|XAUTHORITY|XDG_RUNTIME_DIR)='; done; echo DIAG5-DONE"),
                        (now + 78, "echo ===DIAG-FM===; pgrep -af 'aegis-files|cutefish-filemanager'; for p in $(pgrep -f 'aegis-files|cutefish-filemanager'); do echo \"-- pid $p comm=$(cat /proc/$p/comm 2>/dev/null) state=$(awk '/^State/{print $2}' /proc/$p/status 2>/dev/null) wchan=$(cat /proc/$p/wchan 2>/dev/null)\"; tr '\\0' '\\n' < /proc/$p/environ 2>/dev/null | grep -E '^(QT_QUICK_BACKEND|LIBGL_ALWAYS_SOFTWARE|WAYLAND_DISPLAY|DISPLAY|DBUS_SESSION_BUS_ADDRESS)='; echo \"-- fds: $(ls -la /proc/$p/fd 2>/dev/null | grep -c socket) sockets\"; done; ls -la /run/user/1000/bus 2>&1; DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus dbus-send --session --dest=org.freedesktop.DBus --type=method_call --print-reply /org/freedesktop/DBus org.freedesktop.DBus.GetNameOwner string:org.cutefish.DisplayConfig1 2>&1 | tail -3; DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus dbus-send --session --dest=org.freedesktop.DBus --type=method_call --print-reply /org/freedesktop/DBus org.freedesktop.DBus.GetNameOwner string:org.cutefish.FileManager 2>&1 | tail -3; journalctl -b --no-pager 2>/dev/null | grep -aiE 'filemanager|toolkit|skia|fishui|qml|No desktop' | tail -25; echo DIAG6-DONE"),
                        (now + 92, "echo ===DIAG-LDD===; ldd /usr/bin/aegis-files 2>&1 | grep -iE 'not found|toolkit|skia|fishui|qt' | head -12; ls /usr/share/aegis-files/ /usr/share/cutefish-filemanager/ 2>&1 | head -10; echo DIAG7-DONE"),
                        (now + 106, "echo ===DIAG-JTAIL===; journalctl -b --no-pager 2>/dev/null | tail -60; echo DIAG8-DONE"),
                        (now + 120, "echo ===DIAG-ICONS===; ls -la /home/ubuntu/Desktop /etc/skel/Desktop 2>&1; cat /home/ubuntu/.config/user-dirs.dirs 2>&1; ls /usr/share/icons/ 2>&1; head -5 /etc/skel/.config/kdeglobals 2>&1; dpkg -l cutefish-settings 2>&1 | tail -1; journalctl -b --no-pager 2>/dev/null | grep -aiE 'desktop|icon theme|foldermodel' | grep -av 'icon=' | tail -20; echo DIAG9-DONE"),
                        (now + 128, "echo ===THEME-DIAG===; echo '--- icon themes:'; ls /usr/share/icons/hicolor/index.theme /usr/share/icons/Crule/index.theme 2>&1; ls /usr/share/icons/Crule/scalable/apps/ /usr/share/icons/Crule/64x64/apps/ 2>/dev/null | grep -a aegis-id; echo '-- Cutefish alias:'; readlink /usr/share/icons/Cutefish 2>&1; echo '-- services.conf:'; cat /home/ubuntu/.config/cutefish/services.conf 2>&1; echo '-- wallpapers:'; ls -la /usr/share/backgrounds/cutefishos/ 2>&1 | head -6; cmp -s /usr/share/backgrounds/cutefishos/default.jpg /usr/share/backgrounds/aegis-aurora-ink.jpg && echo 'default.jpg == aurora-ink OVERWRITE OK' || echo 'default.jpg still stock!'; echo '-- daemon foreground (with display):'; SPID=$(pgrep -f cutefish-dock | head -1); for e in DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR QT_QUICK_BACKEND; do V=$(tr '\\0' '\\n' < /proc/$SPID/environ 2>/dev/null | grep \"^$e=\" | head -1); export \"$V\"; done; nohup /usr/bin/cutefish-settings-daemon > /tmp/sd.log 2>&1 & sleep 4; echo '-- daemon stderr:'; head -12 /tmp/sd.log; echo '-- bus names:'; dbus-send --session --print-reply --dest=org.freedesktop.DBus / org.freedesktop.DBus.ListNames 2>&1 | grep -a cutefish | head -8; echo '-- Theme via com.cutefish.Settings /Theme:'; dbus-send --session --print-reply --dest=com.cutefish.Settings /Theme org.freedesktop.DBus.Properties.Get string:org.cutefish.Theme string:IconTheme 2>&1 | tail -2; dbus-send --session --print-reply --dest=com.cutefish.Settings /Theme org.freedesktop.DBus.Properties.Get string:org.cutefish.Theme string:Wallpaper 2>&1 | tail -2; echo '--- initrd modules:'; cat /etc/initramfs-tools/modules 2>/dev/null | grep -av '^#' | head -6; lsinitramfs /boot/initrd.img-$(uname -r) 2>/dev/null | grep -aiE 'virtio_gpu|simpledrm|hooks/' | head -8; echo THEME-DIAG-DONE"),
                        (now + 134, "echo ===DIAG-DOCK===; pgrep -af cutefish-dock; for p in $(pgrep -f cutefish-dock); do echo \"-- dock pid $p\"; tr '\\0' '\\n' < /proc/$p/environ 2>/dev/null | grep -E '^(DISPLAY|XAUTHORITY|QT_QUICK_BACKEND|DBUS_SESSION_BUS_ADDRESS)='; done; echo '--- /etc conf:'; cat /etc/cutefish-dock-list.conf 2>&1; echo '--- user conf:'; cat /home/ubuntu/.config/cutefish-dock-list.conf 2>/dev/null || echo none; echo '--- theme.conf:'; cat /home/ubuntu/.config/cutefishos/theme.conf 2>/dev/null || echo none; echo '--- icon engine:'; dpkg -l libqt5svg5 2>&1 | tail -1; ls /usr/lib/*/qt5/plugins/iconengines/ 2>&1; ls /usr/share/icons/ 2>&1; DA=$(tr '\\0' '\\n' < /proc/$(pgrep -f cutefish-dock | head -1)/environ 2>/dev/null | grep ^DBUS_SESSION_BUS_ADDRESS= | cut -d= -f2-); DBUS_SESSION_BUS_ADDRESS=\"$DA\" dbus-send --session --print-reply --dest=org.cutefish.Theme /Theme org.freedesktop.DBus.Properties.Get string:org.cutefish.Theme string:iconTheme 2>&1 | tail -3; echo DIAG10-DONE"),
                        (now + 190, "echo ===LAUNCH-AEGISID===; SPID=$(pgrep -f cutefish-dock | head -1); echo dock-pid=$SPID; if [ -n \"$SPID\" ]; then for e in DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR QT_QUICK_BACKEND LIBGL_ALWAYS_SOFTWARE GALLIUM_DRIVER; do V=$(tr '\\0' '\\n' < /proc/$SPID/environ 2>/dev/null | grep \"^$e=\" | head -1); export \"$V\"; done; fi; env | grep -E '^(DISPLAY|XAUTHORITY|DBUS_SESSION_BUS_ADDRESS)='; echo '-- missing libs:'; ldd /usr/bin/aegis-id 2>&1 | grep -a 'not found' || echo none; echo '-- qml modules:'; ls /usr/lib/*/qt6/qml/QtQuick/ 2>&1 | head -10; echo '-- platforms:'; ls /usr/lib/*/qt6/plugins/platforms/ 2>&1 | head -4; timeout 10 aegis-id > /tmp/aegisid.log 2>&1; echo \"aegis-id exit=$? (124=alive until timeout, good)\"; head -c 900 /tmp/aegisid.log 2>/dev/null; echo; echo '-- platforms full:'; ls /usr/lib/*/qt6/plugins/platforms/ 2>&1; nohup aegis-id > /tmp/aegisid2.log 2>&1 & sleep 5; echo \"relaunched, alive?\"; pgrep -af aegis-id || echo DEAD; echo '-- wm state above via xprop (kwin scripting DBus did not export the script object: UnknownObject in 53832b8, though loadScript returned id 1) — write _NET_WM_STATE_ABOVE on the card window, the same EWMH operation wmctrl does; kwin watches the property change:'; command -v xprop wmctrl xwininfo; APID=$(pgrep -n aegis-id); echo \"card-pid=$APID\"; echo '-- raise by pid (the WM_CLASS string matched nothing in 5dfb825); dump every client first:'; for id in $(xprop -root -notype _NET_CLIENT_LIST 2>/dev/null | grep -o '0x[0-9a-f]*'); do P=$(xprop -id $id -notype _NET_WM_PID 2>/dev/null | grep -o '[0-9][0-9]*'); C=$(xprop -id $id -notype WM_CLASS 2>/dev/null); echo \"win $id pid=$P $C\"; case \"$P:$C\" in \"$APID:\"*|*aegis*|*Aegis*|*AEGIS*) xprop -id $id -f _NET_WM_STATE 32a -set _NET_WM_STATE _NET_WM_STATE_ABOVE && echo \"ABOVE-SET $id pid=$P\";; esac; done; sleep 2; echo '-- stacking order after the raise:'; xprop -root -notype _NET_CLIENT_LIST_STACKING 2>/dev/null | head -1; echo RAISE-DONE; echo '-- log2:'; head -c 600 /tmp/aegisid2.log 2>/dev/null; echo; echo LAUNCH1-DONE"),
                        # +198 — open the patched cutefish-settings on its
                        # Aegis ID page (the dock conf's -m aegisid entry
                        # target): the settings window is the second corner/
                        # titlebar verification surface, and the page itself
                        # is the veto-#8 Aegis-ID-in-Settings evidence. The
                        # +340 "settings-aegisid-late" frame catches it (the
                        # card keeps keepAbove, so it frames the settings
                        # window).
                        (now + 198, "echo ===LAUNCH-SETTINGS===; SPID=$(pgrep -f cutefish-dock | head -1); for e in DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR; do V=$(tr '\\0' '\\n' < /proc/$SPID/environ 2>/dev/null | grep \"^$e=\" | head -1); export \"$V\" 2>/dev/null; done; nohup cutefish-settings -m aegisid > /tmp/settings.log 2>&1 & sleep 4; echo 'settings alive?'; pgrep -af cutefish-settings; echo '-- log:'; head -c 500 /tmp/settings.log 2>/dev/null; echo; echo LAUNCH-SETTINGS-DONE"),
                        # +212 — probe only, no pkill: killing the focused
                        # window is what summons the launcher overlay as a
                        # fallback (no pkill existed in the 5fae290 era and
                        # no overlay appeared; every overlay since followed
                        # a pkill), and the session re-spawns the overlay
                        # within seconds of each kill anyway (7fa3e47).
                        (now + 212, "echo ===CARD-STAGE===; pgrep -af 'cutefish-launcher|aegis-files|aegis-id|aegis-island'; SPID=$(pgrep -f cutefish-dock | head -1); for e in DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR; do V=$(tr '\\0' '\\n' < /proc/$SPID/environ 2>/dev/null | grep \"^$e=\" | head -1); export \"$V\" 2>/dev/null; done; echo '-- clients:'; for id in $(xprop -root -notype _NET_CLIENT_LIST 2>/dev/null | grep -o '0x[0-9a-f]*'); do echo \"win $id pid=$(xprop -id $id -notype _NET_WM_PID 2>/dev/null | grep -o '[0-9][0-9]*') $(xprop -id $id -notype WM_CLASS 2>/dev/null)\"; done; echo '-- tree (aegis/cutefish windows, with geometry):'; xwininfo -root -tree 2>/dev/null | grep -aiE 'aegis|cutefish' | head -14; echo CARD-STAGE-DONE"),
                        # +240 — the Dynamic Island, exercised live: the
                        # renderer process, its log, the org.aegis.Island
                        # name on the session bus, the island window's own
                        # XShape mask (the roundcorners daemon hands this
                        # window off — WM_CLASS aegis-island), and a FULL
                        # morph round-trip: publish a timer activity over
                        # the Live Activity API, let the spring settle,
                        # record the window geometry mid-morph, end it.
                        # This is the evidence that the island is REAL on
                        # the desktop (not just idle chrome).
                        # The props dict is a{sv}: each VALUE is a GVariant,
                        # so gdbus needs <'...'> wrapping — run 52280312186
                        # used bare '...' and gdbus answered "can not parse
                        # as value of type 'v'" without publishing anything.
                        (now + 240, "echo ===ISLAND-RUN===; pgrep -af aegis-island; head -c 400 /home/ubuntu/.cache/aegis-island.log 2>/dev/null; SPID=$(pgrep -f cutefish-dock | head -1); for e in DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR QT_QUICK_BACKEND; do V=$(tr '\\0' '\\n' < /proc/$SPID/environ 2>/dev/null | grep \"^$e=\" | head -1); export \"$V\" 2>/dev/null; done; echo '-- service on the bus:'; busctl --user list 2>/dev/null | grep -a aegis || echo 'org.aegis.Island NOT on the bus'; echo '-- map state BEFORE publish (expect NOT in client list: idle = invisible):'; for id in $(xprop -root -notype _NET_CLIENT_LIST 2>/dev/null | grep -o '0x[0-9a-f]*'); do C=$(xprop -id $id -notype WM_CLASS 2>/dev/null); case \"$C\" in *aegis-island*) echo \"island ALREADY MAPPED pre-publish (BUG): $id\";; esac; done; echo 'island absent pre-publish (CORRECT)'; echo '-- live morph: publish a timer activity'; gdbus call --session --dest org.aegis.Island --object-path /org/aegis/Island --method org.aegis.Island.PublishActivity demo.timer timer \"{'label':<'Boot test'>,'remaining':<'4:56'>}\" 2>&1; sleep 2.5; IWID=$(for id in $(xprop -root -notype _NET_CLIENT_LIST 2>/dev/null | grep -o '0x[0-9a-f]*'); do C=$(xprop -id $id -notype WM_CLASS 2>/dev/null); case \"$C\" in *aegis-island*) echo $id;; esac; done | head -1); echo island-window=${IWID:-ABSENT}; echo '-- geometry mid-activity (timer 200x56, MAPPED):'; if [ -n \"$IWID\" ]; then xwininfo -id $IWID -stats 2>/dev/null | grep -aE 'Map State|Absolute upper-left X|Width:|Height:' | head -4; xwininfo -id $IWID -shape 2>/dev/null | grep -aE 'rectangles' | head -2; else echo 'island did NOT map on publish (BUG)'; fi; gdbus call --session --dest org.aegis.Island --object-path /org/aegis/Island --method org.aegis.Island.EndActivity demo.timer 2>&1; echo ISLAND-RUN-DONE"),
                        # +246 — the VISIBILITY CONTRACT, serial-proven: after
                        # EndActivity the feed is empty, so the island must be
                        # UNMAPPED (the user: "make it invisible for normal
                        # stage"). With the fail-invisible empty shape stamped
                        # at attach, a hidden island can never paint anything.
                        (now + 246, "echo ===ISLAND-HIDDEN===; pgrep -af aegis-island || echo 'island process DEAD (BUG)'; SPID=$(pgrep -f cutefish-dock | head -1); for e in DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR; do V=$(tr '\\0' '\\n' < /proc/$SPID/environ 2>/dev/null | grep \"^$e=\" | head -1); export \"$V\" 2>/dev/null; done; IWID=$(for id in $(xprop -root -notype _NET_CLIENT_LIST 2>/dev/null | grep -o '0x[0-9a-f]*'); do C=$(xprop -id $id -notype WM_CLASS 2>/dev/null); case \"$C\" in *aegis-island*) echo $id;; esac; done | head -1); echo island-window=${IWID:-ABSENT}; if [ -n \"$IWID\" ]; then xwininfo -id $IWID -stats 2>/dev/null | grep -a 'Map State'; else echo 'island NOT in client list = UNMAPPED = invisible in normal stage (CORRECT)'; fi; echo ISLAND-HIDDEN-DONE"),
                        # +252 — the NOTIFICATION path, exercised live: the
                        # island daemon OWNS org.freedesktop.Notifications
                        # (CutefishOS 0.8 ships no notification daemon), so
                        # notify-send must raise the island card on camera.
                        (now + 252, "echo ===ISLAND-NOTIFY===; SPID=$(pgrep -f cutefish-dock | head -1); for e in DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR; do V=$(tr '\\0' '\\n' < /proc/$SPID/environ 2>/dev/null | grep \"^$e=\" | head -1); export \"$V\" 2>/dev/null; done; echo '-- notification daemon owner (expect aegis-island):'; busctl --user list 2>/dev/null | grep -a Notifications || echo 'NO Notifications owner (BUG)'; notify-send -a aegis-id 'System update' 'AEGIS OS 1.0.99 is available — open System update to install.'; echo \"notify-send rc=$?\"; sleep 2.5; echo '-- island adaptor trace (kmsg/journal):'; (sudo -n dmesg 2>/dev/null; journalctl -k --no-pager 2>/dev/null; tail -c 300 /home/ubuntu/.cache/aegis-island.log 2>/dev/null) | grep -a 'aegis-island' | tail -c 700; echo; IWID=$(for id in $(xprop -root -notype _NET_CLIENT_LIST 2>/dev/null | grep -o '0x[0-9a-f]*'); do C=$(xprop -id $id -notype WM_CLASS 2>/dev/null); case \"$C\" in *aegis-island*) echo $id;; esac; done | head -1); echo island-window=${IWID:-ABSENT}; if [ -n \"$IWID\" ]; then xwininfo -id $IWID -stats 2>/dev/null | grep -aE 'Map State|Width:|Height:' | head -3; else echo 'island did NOT map on notify (BUG)'; fi; echo ISLAND-NOTIFY-DONE"),
                        # +258 — the MEDIA path, exercised live: aegis-fake-player
                        # (python3-dbus) publishes org.mpris.MediaPlayer2.AegisTest
                        # with PlaybackStatus=Playing; the island's 2 s watcher
                        # must raise the 356x96 Now Playing card within ~7 s.
                        (now + 258, "echo ===ISLAND-MEDIA===; SPID=$(pgrep -f cutefish-dock | head -1); for e in DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR; do V=$(tr '\\0' '\\n' < /proc/$SPID/environ 2>/dev/null | grep \"^$e=\" | head -1); export \"$V\" 2>/dev/null; done; nohup timeout 20 aegis-fake-player 'boot-test media leg' >/tmp/fakeplayer.log 2>&1 & sleep 6; echo '-- MPRIS players on the bus:'; busctl --user list 2>/dev/null | grep -a MediaPlayer2 || echo 'no MPRIS player (BUG: fake player died?)'; echo '-- fake player log (full, 900B):'; head -c 900 /tmp/fakeplayer.log 2>/dev/null; echo '-- island watcher trace (kmsg/journal):'; (sudo -n dmesg 2>/dev/null; journalctl -k --no-pager 2>/dev/null; tail -c 400 /home/ubuntu/.cache/aegis-island.log 2>/dev/null) | grep -a 'aegis-island' | tail -c 900; echo; IWID=$(for id in $(xprop -root -notype _NET_CLIENT_LIST 2>/dev/null | grep -o '0x[0-9a-f]*'); do C=$(xprop -id $id -notype WM_CLASS 2>/dev/null); case \"$C\" in *aegis-island*) echo $id;; esac; done | head -1); echo island-window=${IWID:-ABSENT}; if [ -n \"$IWID\" ]; then xwininfo -id $IWID -stats 2>/dev/null | grep -aE 'Map State|Width:|Height:' | head -3; else echo 'island did NOT map on media (BUG)'; fi; echo ISLAND-MEDIA-DONE"),
                        # +268 — retire the fake player: the watcher must end
                        # the media activity within one 2 s poll and the
                        # island must unmap again (invisible, back to normal).
                        (now + 268, "echo ===ISLAND-MEDIA-END===; pkill -f aegis-fake-player; sleep 3.5; SPID=$(pgrep -f cutefish-dock | head -1); for e in DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR; do V=$(tr '\\0' '\\n' < /proc/$SPID/environ 2>/dev/null | grep \"^$e=\" | head -1); export \"$V\" 2>/dev/null; done; IWID=$(for id in $(xprop -root -notype _NET_CLIENT_LIST 2>/dev/null | grep -o '0x[0-9a-f]*'); do C=$(xprop -id $id -notype WM_CLASS 2>/dev/null); case \"$C\" in *aegis-island*) echo $id;; esac; done | head -1); echo island-window=${IWID:-ABSENT}; if [ -n \"$IWID\" ]; then echo 'island STILL MAPPED after player gone (BUG)'; xwininfo -id $IWID -stats 2>/dev/null | grep -a 'Map State'; else echo 'island unmapped after media ended (CORRECT)'; fi; echo ISLAND-MEDIA-END-DONE"),
                        # +272 — the FILE MANAGER, launched on camera: the
                        # file manager binary IS cutefish-filemanager (the
                        # desktop's file view is the same binary; the
                        # rebuilt aegis-files deb does not install a
                        # /usr/bin/aegis-files entry on the live ISO —
                        # run 52315911413: "No such file or directory").
                        (now + 272, "echo ===LAUNCH-FILES===; SPID=$(pgrep -f cutefish-dock | head -1); for e in DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR QT_QUICK_BACKEND; do V=$(tr '\\0' '\\n' < /proc/$SPID/environ 2>/dev/null | grep \"^$e=\" | head -1); export \"$V\" 2>/dev/null; done; nohup cutefish-filemanager >/tmp/fm.log 2>&1 & sleep 4.5; pgrep -af cutefish-filemanager || echo 'file manager DEAD'; echo '-- log:'; head -c 400 /tmp/fm.log 2>/dev/null; echo; echo LAUNCH-FILES-DONE"),
                        # +278 — the UPDATE CHANNEL: the version stamp in
                        # /etc/aegis-release, the channel check against
                        # releases/latest (offline VM -> exit 2, recorded),
                        # and the System update app opened on camera.
                        (now + 278, "echo ===UPDATE-CHECK===; echo '-- version stamp:'; cat /etc/aegis-release 2>/dev/null || echo 'NO STAMP (BUG)'; echo '-- channel check:'; /usr/local/bin/aegis-update-check; echo \"update-check rc=$? (2 = offline VM, expected; 0/1 = channel reachable)\"; SPID=$(pgrep -f cutefish-dock | head -1); for e in DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR; do V=$(tr '\\0' '\\n' < /proc/$SPID/environ 2>/dev/null | grep \"^$e=\" | head -1); export \"$V\" 2>/dev/null; done; nohup cutefish-updator >/tmp/upd.log 2>&1 & sleep 4.5; pgrep -af cutefish-updator || echo 'updator DEAD'; echo '-- log:'; head -c 300 /tmp/upd.log 2>/dev/null; echo; echo UPDATE-CHECK-DONE"),
                        (now + 205, "echo ===FREEZE-DIAG===; date; echo '--- procs:'; pgrep -af 'Xorg|cutefish|kwin' | head -16; echo '--- kwin:'; dpkg -l kwin-x11 2>&1 | tail -1; ls -la /usr/bin/kwin_x11 2>&1; journalctl -b --no-pager 2>/dev/null | grep -aiE 'kwin' | tail -8; echo '--- load:'; cat /proc/loadavg; echo FREEZE-DONE"),
                        # +352 — round-7: launch-calc
                        (now + 352, "echo ===LAUNCH-CALC===; SPID=$(pgrep -f cutefish-dock | head -1); for e in DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR QT_QUICK_BACKEND; do V=$(tr '\\0' '\\n' < /proc/$SPID/environ 2>/dev/null | grep \"^$e=\" | head -1); export \"$V\" 2>/dev/null; done; nohup cutefish-calculator >/tmp/calc.log 2>&1 & sleep 4.5; pgrep -af cutefish-calculator || echo 'calculator DEAD (BUG)'; echo '-- log:'; head -c 400 /tmp/calc.log 2>/dev/null; echo; echo LAUNCH-CALC-DONE"),
                        # +358 — round-7: launch-editor
                        (now + 358, "echo ===LAUNCH-EDITOR===; SPID=$(pgrep -f cutefish-dock | head -1); for e in DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR QT_QUICK_BACKEND; do V=$(tr '\\0' '\\n' < /proc/$SPID/environ 2>/dev/null | grep \"^$e=\" | head -1); export \"$V\" 2>/dev/null; done; BIN=$(command -v aegis-text-editor || command -v cutefish-text-editor || command -v texteditor || true); if [ -z \"$BIN\" ]; then echo 'text editor NOT SHIPPED yet (apps-jammy pending \u2014 INFO, not a failure)'; else nohup \"$BIN\" >/tmp/ed.log 2>&1 & sleep 4.5; pgrep -af \"$(basename $BIN)\" || echo 'text editor DEAD (BUG)'; echo '-- log:'; head -c 400 /tmp/ed.log 2>/dev/null; echo; fi; echo LAUNCH-EDITOR-DONE"),
                        # +364 — round-7: launch-monitor
                        (now + 364, "echo ===LAUNCH-MONITOR===; SPID=$(pgrep -f cutefish-dock | head -1); for e in DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR QT_QUICK_BACKEND; do V=$(tr '\\0' '\\n' < /proc/$SPID/environ 2>/dev/null | grep \"^$e=\" | head -1); export \"$V\" 2>/dev/null; done; BIN=$(command -v aegis-system-monitor || command -v cutefish-system-monitor || true); if [ -z \"$BIN\" ]; then echo 'system monitor NOT SHIPPED yet (apps-jammy pending \u2014 INFO, not a failure)'; else nohup \"$BIN\" >/tmp/mon.log 2>&1 & sleep 4.5; pgrep -af \"$(basename $BIN)\" || echo 'system monitor DEAD (BUG)'; echo '-- log:'; head -c 400 /tmp/mon.log 2>/dev/null; echo; fi; echo LAUNCH-MONITOR-DONE"),
                        # +371 — round-7: launch-browser
                        (now + 371, "echo ===LAUNCH-BROWSER===; SPID=$(pgrep -f cutefish-dock | head -1); for e in DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR QT_QUICK_BACKEND; do V=$(tr '\\0' '\\n' < /proc/$SPID/environ 2>/dev/null | grep \"^$e=\" | head -1); export \"$V\" 2>/dev/null; done; test -x /usr/bin/aegis-browser-stable || echo 'aegis-browser-stable MISSING (BUG \u2014 the browser deb must be baked in)'; echo '-- version:'; timeout 25 aegis-browser-stable --version 2>&1 | head -2; nohup timeout 70 aegis-browser-stable --no-sandbox --disable-gpu >/tmp/browser.log 2>&1 & sleep 28; pgrep -af aegis-browser | head -2 || echo 'browser process gone (INFO \u2014 Chromium under TCG may be slow)'; echo '-- browser windows:'; for id in $(xprop -root -notype _NET_CLIENT_LIST 2>/dev/null | grep -o '0x[0-9a-f]*'); do C=$(xprop -id $id -notype WM_CLASS 2>/dev/null); case \"$C\" in *browser*|*aegis*) echo \"win $id $C\";; esac; done; echo '-- log tail:'; tail -c 500 /tmp/browser.log 2>/dev/null; echo; pkill -f aegis-browser-stable 2>/dev/null; echo LAUNCH-BROWSER-DONE"),
                        # +381 — round-7: users-leg
                        (now + 381, "echo ===USERS-LEG===; echo '-- Accounts service (the users-management backend):'; busctl --system status org.freedesktop.Accounts --no-pager 2>&1 | head -3; echo '-- live user:'; getent passwd ubuntu | cut -d: -f1,3,6; echo '-- Accounts round-trip (create, verify, delete \u2014 root bypasses polkit):'; sudo -n dbus-send --system --print-reply --dest=org.freedesktop.Accounts /org/freedesktop/Accounts org.freedesktop.Accounts.CreateUser string:aegis-test string:\"AEGIS Boot Test\" int32:1 2>&1 | tail -2; if getent passwd aegis-test >/dev/null; then echo 'aegis-test created (users management WORKS)'; U=$(getent passwd aegis-test | cut -d: -f3); sudo -n dbus-send --system --print-reply --dest=org.freedesktop.Accounts /org/freedesktop/Accounts/User$U org.freedesktop.Accounts.User.Delete 2>&1 | tail -1; getent passwd aegis-test >/dev/null && echo 'aegis-test STILL THERE (BUG)' || echo 'aegis-test deleted (CORRECT)'; else echo 'CreateUser FAILED (polkit or Accounts problem \u2014 BUG)'; fi; echo '-- accounts page shipped (compiled into the settings binary):'; dpkg -L cutefish-settings 2>/dev/null | grep -c accounts; SPID=$(pgrep -f cutefish-dock | head -1); for e in DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR; do V=$(tr '\\0' '\\n' < /proc/$SPID/environ 2>/dev/null | grep \"^$e=\" | head -1); export \"$V\" 2>/dev/null; done; pkill -f 'cutefish-settings -m' 2>/dev/null; sleep 1; nohup cutefish-settings -m accounts >/tmp/users.log 2>&1 & sleep 4.5; pgrep -af 'cutefish-settings -m' || echo 'settings users page DEAD (BUG)'; echo '-- log:'; head -c 300 /tmp/users.log 2>/dev/null; echo; echo USERS-LEG-DONE"),
                        # +389 — round-7: the traffic-lights decoration.
                        # run 235's frames show BREEZE glyph buttons, not the
                        # cutefish decoration's SVG circles — the rebuilt
                        # 0.8aegis1 plugin either fails to dlopen (missing
                        # runtime dep) or kwin never reads library= from
                        # /etc/xdg/kwinrc. This leg is the diagnostic:
                        # installed .so, unresolved deps, effective kwinrc,
                        # kwin journal, and the RUNNING decoration from
                        # supportInformation.
                        (now + 389, "echo ===DECORATION-DIAG===; echo '-- plugin files:'; ls -la /usr/lib/x86_64-linux-gnu/qt5/plugins/org.kde.kdecoration2/ 2>&1; echo '-- ldd unresolved:'; ldd /usr/lib/x86_64-linux-gnu/qt5/plugins/org.kde.kdecoration2/libcutefishdecoration.so 2>/dev/null | grep 'not found' || echo 'all deps resolved'; echo '-- kwinrc library= keys:'; grep -a -r -B1 -A4 'kdecoration2' /etc/xdg/kwinrc /home/ubuntu/.config/kwinrc 2>/dev/null; echo '-- kwin journal (decoration):'; journalctl -b --no-pager 2>/dev/null | grep -aiE 'decoration' | tail -6; SPID=$(pgrep -f cutefish-dock | head -1); for e in DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR; do V=$(tr '\\0' '\\n' < /proc/$SPID/environ 2>/dev/null | grep \"^$e=\" | head -1); export \"$V\" 2>/dev/null; done; echo '-- RUNNING decoration (supportInformation):'; dbus-send --session --print-reply --dest=org.kde.KWin /KWin org.kde.KWin.supportInformation 2>&1 | grep -aiA2 'decoration' | head -10; echo DECORATION-DIAG-DONE"),
                        (now + 220, "echo ===SETTINGS-CHECK===; pgrep -af cutefish-settings; echo '--- settings log:'; head -c 800 /tmp/settings.log 2>/dev/null; echo SETTINGS-CHECK-DONE"),
                        # +255 — second window table: if the card's first
                        # paint (llvmpipe) lands after the +212 table, this
                        # one catches it mapped, plus the stacking order.
                        (now + 255, "echo ===WINDOW-TABLE2===; SPID=$(pgrep -f cutefish-dock | head -1); for e in DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR; do V=$(tr '\\0' '\\n' < /proc/$SPID/environ 2>/dev/null | grep \"^$e=\" | head -1); export \"$V\" 2>/dev/null; done; pgrep -af aegis-id; for id in $(xprop -root -notype _NET_CLIENT_LIST 2>/dev/null | grep -o '0x[0-9a-f]*'); do echo \"win $id pid=$(xprop -id $id -notype _NET_WM_PID 2>/dev/null | grep -o '[0-9][0-9]*') $(xprop -id $id -notype WM_CLASS 2>/dev/null)\"; done; xprop -root -notype _NET_CLIENT_LIST_STACKING 2>/dev/null | head -1; echo TABLE2-DONE"),
                        # +285 — icon diagnostics: which aegis-id icons are
                        # installed, which theme the session says is active,
                        # and the icon bytes the card window actually set.
                        # The user photographed the dock showing the OLD
                        # chroot hicolor icon (white squircle, hairline
                        # dark mark) instead of the brand-blue badge.
                        (now + 285, "echo ===ICON-DIAG===; find /usr/share/icons -name 'aegis-id*' | sort; echo '-- theme config:'; grep -a -i icontheme /etc/skel/.config/kdeglobals /root/.config/kdeglobals /home/ubuntu/.config/kdeglobals 2>/dev/null; grep -a -i icontheme /etc/skel/.config/cutefish/appearance.conf /home/ubuntu/.config/cutefish/appearance.conf 2>/dev/null; echo '-- window icon:'; SPID=$(pgrep -f cutefish-dock | head -1); for e in DISPLAY XAUTHORITY; do V=$(tr '\\0' '\\n' < /proc/$SPID/environ 2>/dev/null | grep \"^$e=\" | head -1); export \"$V\" 2>/dev/null; done; WID=$(for id in $(xprop -root -notype _NET_CLIENT_LIST 2>/dev/null | grep -o '0x[0-9a-f]*'); do P=$(xprop -id $id -notype _NET_WM_PID 2>/dev/null | grep -o '[0-9][0-9]*'); [ \"$P\" = \"$(pgrep -n aegis-id)\" ] && echo $id; done | head -1); echo card-window=$WID; xprop -id $WID -notype _NET_WM_ICON 2>/dev/null | head -c 100; echo; echo ICON-DIAG-DONE"),
                        # +300 — island diagnostics, v2: the d1b6a5c round
                        # only grepped config files and saw nothing; this
                        # round probes the RUNTIME truth: the darkmode
                        # watcher's log, the live isDarkMode property,
                        # kwin's loadedEffects list (the roundedwindow
                        # effect cannot run under KWIN_COMPOSE=NONE —
                        # no compositing, no effects), and kwin's journal.
                        # The session bus comes from the dock process env
                        # (dbus-run-session's abstract socket) — the
                        # 4298e7f/574025d probes hardcoded
                        # /run/user/1000/bus, which the private bus does
                        # not use, and the nested eval construct hung the
                        # serial shell in '> ' continuation — both fixed:
                        # plain per-var export, no eval, no subshell.
                        (now + 300, "echo ===ISLAND-DIAG===; echo '-- darkmode log:'; cat /home/ubuntu/.cache/aegis-darkmode.log 2>/dev/null; echo '-- settings-daemon:'; pgrep -af settings-daemon; SPID=$(pgrep -f cutefish-dock | head -1); for e in DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR; do V=$(tr '\\0' '\\n' < /proc/$SPID/environ 2>/dev/null | grep \"^$e=\" | head -1); export \"$V\" 2>/dev/null; done; echo \"bus=$DBUS_SESSION_BUS_ADDRESS\"; echo '-- isDarkMode:'; busctl --user get-property com.cutefish.Settings /Theme com.cutefish.Theme isDarkMode 2>&1; echo '-- appearance.conf:'; grep -a . /home/ubuntu/.config/cutefish/appearance.conf 2>/dev/null; echo '-- effects dir:'; ls /usr/lib/x86_64-linux-gnu/qt5/plugins/kwin/effects/plugins/ 2>&1; echo '-- kwinrc Plugins:'; sed -n '/\\[Plugins\\]/,/\\[Effect-Blur/p' /home/ubuntu/.config/kwinrc 2>/dev/null | head -10; echo '-- loaded effects:'; dbus-send --session --print-reply --dest=org.kde.KWin /Effects org.kde.KWin.Effects.loadedEffects 2>&1 | tr '\\n' ' ' | head -c 800; echo; echo '-- load roundedwindow:'; dbus-send --session --print-reply --dest=org.kde.KWin /Effects org.kde.KWin.Effects.loadEffect string:kwin4_effect_roundedwindow 2>&1 | tail -2; echo '-- kwin journal:'; journalctl -b --no-pager 2>/dev/null | grep -ai kwin | tail -6; echo ISLAND-DIAG-DONE"),
                        # +306 — the XShape daemon: alive? how many windows
                        # shaped? Its log is the run's corner-rounding
                        # evidence trail (aegis-soft: kwin composites NONE,
                        # the roundedwindow effect cannot load, so the
                        # daemon is the ONLY rounding mechanism). Run
                        # 52280312186's probe sliced `head -2 | tail -1`
                        # which landed on the "Window id" header — useless.
                        # The real signal: the per-rectangle count of the
                        # bounding shape (a shaped window reports a
                        # rectangle count and geometry lines; an unshaped
                        # one reports 0 rectangles) + the dock window's
                        # OWN bounding extents, by class, plus the
                        # daemon's journald "shaped N of M" trail.
                        (now + 306, "echo ===ROUND-DIAG===; pgrep -af aegis-roundcorners; echo '-- daemon log (journald tail):'; journalctl -b --no-pager 2>/dev/null | grep -a 'aegis-roundcorners' | tail -4; echo '-- shaped sample:'; SPID=$(pgrep -f cutefish-dock | head -1); for e in DISPLAY XAUTHORITY; do V=$(tr '\\0' '\\n' < /proc/$SPID/environ 2>/dev/null | grep \"^$e=\" | head -1); export \"$V\" 2>/dev/null; done; xdpyinfo -ext XSHAPE 2>/dev/null | tail -1; DWID=$(for id in $(xprop -root -notype _NET_CLIENT_LIST 2>/dev/null | grep -o '0x[0-9a-f]*'); do C=$(xprop -id $id -notype WM_CLASS 2>/dev/null); case \"$C\" in *cutefish-dock*) echo $id;; esac; done | head -1); echo dock-window=$DWID; echo '-- dock bounding shape:'; xwininfo -id $DWID -shape 2>/dev/null | grep -aE 'rectangles|Rectangle'; for id in $(xprop -root -notype _NET_CLIENT_LIST 2>/dev/null | grep -o '0x[0-9a-f]*' | head -6); do C=$(xprop -id $id -notype WM_CLASS 2>/dev/null | grep -o '\"[^\"]*\"' | head -1); R=$(xwininfo -id $id -shape 2>/dev/null | grep -acE '^Rectangle|[1-9][0-9]* rectangles'); echo \"win $id class=$C shape-rects=$R\"; done; echo ROUND-DIAG-DONE"),
                        # +365 → +420 — the power path, exercised for real: the live
                        # user calls systemd's poweroff target through polkit.
                        # A grant powers the VM down mid-command (the serial
                        # log then carries the whole "Stopping session… /
                        # Powering off / reboot: Power down" sequence and the
                        # main loop sees qemu exit); a denial prints RC and
                        # the run continues with the evidence on record.
                        (now + 420, "echo ===POWER-OFF===; date; timeout 120 systemctl poweroff; echo POWEROFF-RC=$?; echo POWER-DONE"),
                        # +372 → +427 — the unit has FAILED by now (the shutdown
                        # sequence takes ~30s), the VM is still alive: pull
                        # plymouth-poweroff's status + journal so the serial
                        # carries WHY the shutdown splash never starts.
                        (now + 427, "echo ===POWEROFF-UNIT===; systemctl status plymouth-poweroff.service --no-pager -l 2>&1 | head -25; journalctl -u plymouth-poweroff.service -b --no-pager 2>&1 | tail -25; ls -la /run/plymouth/ 2>&1; echo POWEROFF-UNIT-DONE"),
                        # +212 (moved next to the launch leg — the serial
                        # legs run in LIST ORDER, not time order, so an
                        # entry placed after the +372 poweroff leg only
                        # fired during shutdown, as happened in run
                        # 51340395714). Clear the stage for the card frame:
                        # close the launcher overlay and the re-spawned
                        # file manager while the card (mapped at +196)
                        # stays topmost.
                    ])
                    adaptive.append((now + 3, "debug", "login-prompt"))
                    adaptive.append((now + 20, "debug", "xorg-up"))
                    adaptive.append((now + 60, "gui", "session-start"))
                    adaptive.append((now + 110, "gui", "desktop-shell"))
                    # +170 caught the fullscreen launcher overlay in two
                    # runs (t216/t218) — it self-closes shortly after; +185
                    # is still before the settings launch at +190, so the
                    # frame shows the plain desktop (wallpaper + dock).
                    adaptive.append((now + 185, "gui", "desktop-settled"))
                    # The card maps at real ~t196 and the launcher overlay
                    # opens itself around ~t216 — a 20s window in which the
                    # card, as the newest window, is topmost and nothing
                    # needs to be killed (killing is what summons the
                    # overlay as a fallback). Frames drift ~+85-90s behind
                    # nominal (0db53b5: +165 → t249), so nominal +125 lands
                    # at ~t210, inside the window.
                    adaptive.append((now + 125, "gui", "aegisid-card"))
                    # Backup: same shot later; after the overlay closes the
                    # file manager refocuses on top, but keep it for stack
                    # evidence.
                    adaptive.append((now + 165, "gui", "aegisid-card"))
                    # After the +190 leg the card carries kwin keepAbove
                    # (set over DBus inside the leg, real ~t272), so the
                    # launcher overlay can no longer cover it. This shot
                    # lands ~t294 (0db53b5 evidence) = after the raise.
                    adaptive.append((now + 230, "gui", "aegisid-card-top"))
                    # The +240 ISLAND-RUN leg publishes a timer activity
                    # over org.aegis.Island (nominal +240, the publish
                    # lands ~+240.2 and lives until ~+242.5); a frame
                    # 1.5 s in catches the morphed capsule (idle 104x32 →
                    # timer 200x56 r28) — the island rendering a LIVE
                    # activity on camera, not just idle chrome. If the
                    # race misses, the leg's xwininfo -shape dump is the
                    # serial evidence.
                    adaptive.append((now + 241, "gui", "island-timer"))
                    # The VISIBILITY-CONTRACT frames (v2 island):
                    # +249 — after the ISLAND-RUN leg ended the timer
                    # activity, the island must be GONE from the frame
                    # (idle = invisible; the old island showed a permanent
                    # mark pill here — and in the user's VM, an unmasked
                    # 420x140 black canvas).
                    adaptive.append((now + 249, "gui", "island-hidden"))
                    # +254 — the notify-send leg raises the notification
                    # card; the frame should show the ink capsule with the
                    # update-available message under the statusbar.
                    adaptive.append((now + 254, "gui", "island-notification"))
                    # +261 — the fake MPRIS player is Playing; the frame
                    # should show the 356x96 Now Playing card.
                    adaptive.append((now + 261, "gui", "island-media"))
                    # +276 — the rebuilt file manager opened on camera.
                    adaptive.append((now + 276, "gui", "filemanager"))
                    # +282 — the System update app window on camera.
                    adaptive.append((now + 282, "gui", "update-app"))
                    adaptive.append((now + 356, "gui", "calculator"))
                    adaptive.append((now + 362, "gui", "texteditor"))
                    adaptive.append((now + 368, "gui", "monitor"))
                    # +397 — Chromium under TCG needs ~20-30 s to map its first window;
                    # the leg at +371 pkills at ~+399, so this frame races
                    # just ahead of the kill (run 235's +377 frame fired 6 s
                    # after launch and showed the desktop only).
                    adaptive.append((now + 397, "gui", "browser"))
                    adaptive.append((now + 386, "gui", "users-page"))
                    # +392 \u2014 the calculator window is still open from +352;
                    # this frame is the traffic-lights visual: the title bar
                    # buttons must be the red/yellow/green circles (run 235
                    # showed breeze glyphs instead \u2014 DECORATION-DIAG at +389
                    # explains why).
                    adaptive.append((now + 392, "gui", "decoration"))
                    # 5dfb825's +230 frame (t295) showed a clean desktop: the
                    # card process was alive (pid 1965, log2 empty = X ok) but
                    # no window was visible — either its first paint (llvmpipe)
                    # had not mapped yet or it hid behind the overlay. Two late
                    # shots cover both: the overlay self-closes ~t220-270, and
                    # a slow first paint maps well before real t345.
                    adaptive.append((now + 265, "gui", "aegisid-card-top-late1"))
                    adaptive.append((now + 300, "gui", "aegisid-card-top-late2"))
                    # Under kwin the Qt client paints its page slowly
                    # (software QML on XRender) — the +280 frame still caught
                    # a gray body because the +220 leg used to pkill the
                    # instance at exactly that moment. The launcher instance
                    # now stays alive and paints undisturbed: give the late
                    # frame until +340 and desktop-live +350.
                    adaptive.append((now + 340, "gui", "settings-aegisid-late"))
                    # Late capture: Qt clients on llvmpipe take tens of seconds
                    # to their first frame; this is where the filemanager
                    # window should finally be visible.
                    adaptive.append((now + 350, "gui", "desktop-live"))
                    # The power leg fires at +365; the shutdown daemon's
                    # --debug trace lands on tty1 seconds later. Two frames:
                    # +375 catches the unit-FAILED moment and the daemon's
                    # first trace lines, +393 keeps them readable before the
                    # VM is gone (last run's +452 frame was already stale).
                    adaptive.append((now + 432, "debug", "shutdown-console"))
                    adaptive.append((now + 393, "debug", "shutdown-console-late"))
                if not state["shell"] and "V5-SHELL" in tail:
                    state["shell"] = True
                    print(f"[t={now:.0f}s] shell confirmed", flush=True)
                if b"reboot: Power down" in data or "reboot: Power down" in tail[-40:]:
                    print(f"[t={now:.0f}s] guest powered off", flush=True)
                    break
            except socket.timeout:
                continue
            except OSError:
                break

    sser = connect_retry(args.serial)
    if sser is None:
        if qemu.poll() is None:
            qemu.terminate()
            qemu.wait(10)
        return 1
    th = threading.Thread(target=poll_serial, args=(sser,), daemon=True)
    th.start()

    # Debug frames go to debug/ (boot console, X start) so the user-facing
    # artifact top level carries ONLY the desktop story; run 235e2c4-era
    # artifacts mixed both and the release zip looked like a boot log.
    fixed = [
        (12, "debug", "early-boot"),
        # the plymouth splash window: plymouthd paints from the initramfs
        # until plymouth-quit. Boot speed under TCG jitters both ways —
        # 50614803049 finished the boot at t67 (frames too early), 91f2d8e's
        # plymouth-quit ran at t48 (frames too late). t35/42/48 sit inside
        # the observed window (daemon alive ~t30-t48); the SPLASH-TRACE diag
        # leg carries the ground truth regardless of frame timing.
        (35, "gui", "boot-splash"),
        (42, "gui", "boot-splash-late"),
        (48, "gui", "boot-splash-late2"),
        (52, "debug", "boot-console"),
    ]
    taken = []
    gui_n = 0
    debug_n = 0
    t0 = time.time()
    next_fixed = 0
    next_adaptive = 0
    next_diag = 0
    end = t0 + args.budget
    n = 0
    while time.time() < end and qemu.poll() is None:
        now = time.time() - t0
        due = None
        if next_fixed < len(fixed) and now >= fixed[next_fixed][0]:
            due = fixed[next_fixed]
            next_fixed += 1
        elif next_adaptive < len(adaptive) and now >= adaptive[next_adaptive][0]:
            due = adaptive[next_adaptive]
            next_adaptive += 1
        if due:
            kind, label = due[1], due[2]
            ppm = f"/tmp/shot-{n:02d}.ppm"
            ok = False
            try:
                ok = screendump(args.monitor, ppm)
            except OSError as e:
                print("monitor error:", e, flush=True)
            n += 1
            if ok:
                if kind == "gui":
                    gui_n += 1
                    rel = f"{gui_n:02d}-{label}-t{int(now)}s.png"
                else:
                    debug_n += 1
                    rel = f"debug/{debug_n:02d}-{label}-t{int(now)}s.png"
                os.makedirs(os.path.dirname(os.path.join(args.out, rel)), exist_ok=True)
                png = os.path.join(args.out, rel)
                if convert_ppm(ppm, png):
                    if os.path.exists(png):
                        taken.append(png)
                        print("shot:", png, os.path.getsize(png), "bytes", flush=True)
            else:
                print(f"screendump failed at {due}", flush=True)
        # fire due diagnostics into the serial shell (answers -> serial log)
        while next_diag < len(diag_queue) and now >= diag_queue[next_diag][0]:
            cmd = diag_queue[next_diag][1]
            next_diag += 1
            print(f"[t={now:.0f}s] diag: {cmd[:60]}...", flush=True)
            try:
                sser.sendall(cmd.encode() + b"\n")
            except OSError as e:
                print("diag send failed:", e, flush=True)
        time.sleep(1)

    if qemu.poll() is None:
        qemu.terminate()
        try:
            qemu.wait(5)
        except subprocess.TimeoutExpired:
            qemu.kill()
            qemu.wait(5)
    print(f"qemu exit={qemu.returncode}; screenshots={len(taken)}", flush=True)

    # final consolidated dump list
    for png in taken:
        print(png, flush=True)
    ser_log.close()

    # session-death tripwire: this script is capture-only and returned 0 for
    # any qemu that ran — run 49099593586 had Xorg die with 'no screens
    # found' and STILL went green (console text passed as "screenshots").
    # A dead session must fail the job.
    try:
        text = open(ser_log_path, "r", errors="replace").read()
    except OSError:
        text = ""
    if re.search(r"aegis-session\.service.*Failed|Failed to start AEGIS session|xinit: server error", text):
        print("SESSION FAILED: aegis-session died on the serial log", flush=True)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
