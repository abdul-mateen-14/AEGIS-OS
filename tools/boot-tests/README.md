# Boot tests — live verification of the Aegis power contract

These drivers boot the built ISO in QEMU (TCG, serial console) and prove the
power system end-to-end as a REAL NON-ROOT USER — the same polkit path the
desktop power dialogs take. CI asserts the static wiring; these scripts prove
the runtime behavior.

## Status (image 33a40ad)

| Path | Evidence | Verdict |
| --- | --- | --- |
| passwordless live login | `ubuntu@ubuntu` shell, zero `Password:` prompts | PASS |
| reboot via polkit (ubuntu user) | `REBOOT-CALL-RETURNED:0` + VM cycle + boot 2 (aegis-session up, fresh bootid) | PASS |
| poweroff via polkit (ubuntu user) | `POWEROFF-CALL-RETURNED:0` + `reboot: Power down` + `qemu exit=0` | PASS |
| AEGIS tty banner | `AEGIS OS ubuntu ttyS0` on the serial console | PASS |
| splash | quiet boot; plymouthd restarts on the way down (CI asserts poweroff/reboot/halt target.wants) | asserted |

## Requirements

1. A QEMU+xorriso toolchain unpacked at `/tmp/qroot` (no root needed):

   ```sh
   mkdir -p /tmp/qroot && cd /tmp/qroot
   apt-get download xorriso libisoburn1t64 libisofs6t64 libburn4t64 libjte2 \
     qemu-system-x86 qemu-system-common qemu-system-data seabios \
     libaio1t64 libcapstone5 libfdt1 libfuse3-4 libibverbs1 libpmem1 \
     librdmacm1t64 libslirp0 liburing2 libvdeplug2t64 libdaxctl1 libndctl6 \
     libnl-3-200 libnl-route-3-200 libkmod2
   for f in *.deb; do dpkg-deb -x "$f" root/; done
   export LD_LIBRARY_PATH=/tmp/qroot/root/usr/lib/x86_64-linux-gnu
   ```

2. Kernel and initrd extracted from the ISO (the drivers use
   `-kernel/-initrd` to pin the serial console on the casper boot):

   ```sh
   xorriso -osirrox on -indev AEGIS-OS-live-amd64.iso \
     -extract /casper/vmlinuz /tmp/qroot/vmlinuz
   xorriso -osirrox on -indev AEGIS-OS-live-amd64.iso \
     -extract /casper/initrd.img /tmp/qroot/initrd.img
   ```

## Run

```sh
tools/boot-tests/qemu-boot-test-v3.sh AEGIS-OS-live-amd64.iso          # two-phase: probes + reboot cycle
tools/boot-tests/qemu-boot-test-v4-poweroff.sh AEGIS-OS-live-amd64.iso # one-shot: poweroff exits qemu
```

Logs land in `download/iso-test/` (outside the repo) by default. Verdicts to
grep: `REBOOT-CALL-RETURNED:0`, `POWEROFF-CALL-RETURNED:0`,
`reboot: Power down`, `qemu exit=0`.

## Timing notes (TCG is slow and jittery)

- Boot to the serial login prompt takes ~250-280 s wall; the drivers wait
  ~265 s before typing `ubuntu` + ENTER (casper applies a blank password hash).
- v3 phase 2 races the second boot's getty; if the poweroff leg misses, use
  v4 for the poweroff contract — it exists precisely because of that race.
- v4 feeds ENTERs during shutdown because casper.service prints
  `Please remove the installation medium, then press ENTER:` before the final
  ACPI poweroff; without it qemu sits at the prompt until the timeout.
