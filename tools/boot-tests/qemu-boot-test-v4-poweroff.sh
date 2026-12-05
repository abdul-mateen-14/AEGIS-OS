#!/bin/bash
# qemu-boot-test-v4-poweroff.sh — one-shot complement to boot-test-v3:
# boot, passwordless login as ubuntu, then `systemctl poweroff` AS THE
# NON-ROOT USER — the polkit path the desktop power dialog takes. The guest
# powers off via ACPI S5 => qemu exits 0. v3 already proved the reboot path
# (call 0 + VM cycle + boot 2 + aegis-session up + AEGIS tty banner).
set -u
export LD_LIBRARY_PATH=/tmp/qroot/root/usr/lib/x86_64-linux-gnu
QEMU=/tmp/qroot/root/usr/bin/qemu-system-x86_64
ISO="${1:?usage: qemu-boot-test-v4-poweroff.sh <iso>}"
LOG=/home/z/my-project/download/iso-test/boot-test-v4-poweroff.log

{
  sleep 265
  printf 'ubuntu\n'
  sleep 6
  printf '\n'
  sleep 18
  printf 'echo ===V4-SHELL===; systemctl poweroff 2>&1; echo POWEROFF-CALL-RETURNED:$?\n'
  # casper.service asks "Please remove the installation medium, then press
  # ENTER:" before the final ACPI poweroff — feed ENTERs until qemu exits
  for i in $(seq 1 16); do
    printf '\n'
    sleep 10
  done
} | timeout 640 "$QEMU" -m 2048 -accel tcg \
    -L /tmp/qroot/root/usr/share/qemu \
    -L /tmp/qroot/root/usr/share/seabios \
    -nic none \
    -kernel /tmp/qroot/vmlinuz -initrd /tmp/qroot/initrd.img \
    -append "boot=casper console=ttyS0" -cdrom "$ISO" \
    -nographic > "$LOG" 2>&1
echo "qemu exit=$?" >> "$LOG"
grep -a "V4-SHELL\|POWEROFF-CALL\|Powering off\|reboot: Power down\|qemu exit" "$LOG" | tail -8
