#!/bin/bash
# QEMU boot test v3 — the FULL aegis power contract on the splash build.
#   phase 1 (boot 1): unit + binaries + polkit rules + polkitd active +
#     plymouth shutdown wiring + suspend/hibernate capability, then
#     `systemctl reboot` AS THE UBUNTU USER — the exact polkit path the
#     desktop power dialogs take.
#   phase 2 (boot 2): if reboot is authorized and clean, the VM cycles and
#     autologin lands again; then `systemctl poweroff` exits QEMU.
# NO -no-reboot: reboot must actually cycle; poweroff (ACPI S5) exits qemu.
set -u
export LD_LIBRARY_PATH=/tmp/qroot/root/usr/lib/x86_64-linux-gnu
QEMU=/tmp/qroot/root/usr/bin/qemu-system-x86_64
ISO="${1:?usage: qemu-boot-test-v3.sh <iso>}"
LOG=/home/z/my-project/download/iso-test/boot-test-v3.log

{
  # ---- phase 1: first boot ----
  sleep 270
  printf 'ubuntu\n'
  sleep 6
  printf '\n'
  sleep 18
  printf 'echo ===V3-SHELL===; uname -r\n'
  sleep 6
  printf 'echo UNIT:; systemctl is-enabled aegis-session 2>&1; systemctl is-active aegis-session 2>&1\n'
  sleep 6
  printf 'echo POLKITD:; systemctl is-active polkit 2>&1; test -f /etc/polkit-1/rules.d/49-aegis-power.rules && echo POLKIT-RULES:present\n'
  sleep 6
  printf 'echo SPLASH:; test -L /etc/alternatives/default.plymouth && readlink /etc/alternatives/default.plymouth; systemctl is-enabled plymouth-reboot plymouth-poweroff 2>&1 | tr "\\n" " "; echo\n'
  sleep 6
  printf 'echo CAN-SUSPEND:; busctl get-property org.freedesktop.login1 /org/freedesktop/login1 org.freedesktop.login1.Manager CanSuspend 2>&1\n'
  sleep 5
  printf 'echo CAN-HIBERNATE:; busctl get-property org.freedesktop.login1 /org/freedesktop/login1 org.freedesktop.login1.Manager CanHibernate 2>&1\n'
  sleep 5
  printf 'echo LOGIND-CONF:; systemctl cat systemd-logind 2>/dev/null | grep -m1 HandlePowerKey || grep -m1 HandlePowerKey /etc/systemd/logind.conf.d/10-aegis-power.conf\n'
  sleep 5
  # THE reboot test: non-root, via polkit, exactly what the dialog calls
  printf 'echo V3-REBOOT-START; systemctl reboot 2>&1; echo REBOOT-CALL-RETURNED:$?\n'
  sleep 90
  # ---- phase 2: second boot after the authorized reboot ----
  printf 'ubuntu\n'
  sleep 6
  printf '\n'
  sleep 18
  printf 'echo ===V3-SECOND-BOOT===; uptime -p 2>&1\n'
  sleep 6
  printf 'echo V3-POWEROFF-START; systemctl poweroff 2>&1; echo POWEROFF-CALL-RETURNED:$?\n'
  sleep 45
} | timeout 820 "$QEMU" -m 2048 -accel tcg \
    -L /tmp/qroot/root/usr/share/qemu \
    -L /tmp/qroot/root/usr/share/seabios \
    -nic none \
    -kernel /tmp/qroot/vmlinuz -initrd /tmp/qroot/initrd.img \
    -append "boot=casper console=ttyS0" -cdrom "$ISO" \
    -nographic > "$LOG" 2>&1
echo "qemu exit=$?" >> "$LOG"
grep -a "V3-SHELL\|UNIT\|POLKITD\|POLKIT-RULES\|SPLASH\|CAN-\|LOGIND-CONF\|REBOOT-START\|SECOND-BOOT\|POWEROFF-START\|qemu exit" "$LOG" | tail -20
