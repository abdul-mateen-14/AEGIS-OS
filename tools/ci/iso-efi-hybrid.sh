#!/bin/bash
# iso-efi-hybrid.sh — rebuild the live-build ISO as a GRUB BIOS+UEFI hybrid.
#
# WHY THIS EXISTS (forensics on the released v1.0.235 image, the one the
# user reported as "not even booting in the vmware"):
#
#   1. The ISO had exactly ONE El Torito boot entry:
#        -b /isolinux/isolinux.bin          (verified with
#        xorriso -report_el_torito as_mkisofs — no -e EFI entry at all)
#      and the tree carried NO /EFI and NO /boot/grub. Any UEFI firmware
#      (VMware "Ubuntu 64-bit" with firmware=efi, ESXi, most 2020+ boards)
#      found no bootable EFI image: "Operating System not found".
#
#   2. binary/isolinux/isolinux.cfg shipped "timeout 0" (SPACE form, live-
#      build's own generated file). tools/ci/bootloader-text.py only
#      rewrote the equals form (timeout=) — so the BIOS path sat forever
#      on the vesamenu with no countdown. (This script ALSO fixes the
#      tree's copy below, belt and braces.)
#
#   3. The CI screenshot job booted the host's -kernel/-initrd, bypassing
#      the ISO's own bootloader entirely — the ISO could be broken while
#      CI stayed green. The boot-verify job now boots the ISO's OWN
#      bootloader (SeaBIOS + OVMF) and drives a real disk install.
#
# WHAT THIS SCRIPT BUILDS (the grub-mkrescue layout, Debian-live/Tails
# style — one shared menu, four boot paths):
#
#   BIOS  CD : El Torito  -> /boot/grub/i386-pc/eltorito.img
#              (grub-mkimage -O i386-pc-eltorito: cdboot.img + core)
#   BIOS  USB: MBR        -> --grub2-mbr boot_hybrid.img, whose block
#              list xorriso patches onto the eltorito image extents
#   UEFI  CD : El Torito  -> -e --interval:appended_partition_2:all::
#              (the appended GPT ESP partition: efi.img, 16 MiB FAT16
#              carrying /EFI/boot/bootx64.efi)
#   UEFI  USB: GPT part 2 -> the same efi.img; firmware mounts the ESP
#              and runs the fallback /EFI/boot/bootx64.efi
#
#   bootx64.efi = grub-mkstandalone -O x86_64-efi with the FULL menu in
#   its memdisk (self-contained — no dependence on the ISO tree at load
#   time); BIOS boots through the shared /boot/grub/grub.cfg in the tree
#   with the full /boot/grub/i386-pc/*.mod set next to it.
#
# Kernel parameters come from the live-build tree itself (the APPEND
# line of binary/isolinux/*.cfg) so this menu can never drift from the
# isolinux one — they share one source of truth.
#
# The output REPLACES the live-build ISO under the SAME file name, so
# every downstream step (sanity, artifact, release volumes, boot jobs)
# stays untouched.
#
# Tool environment: everything (grub-mkimage, grub-mkstandalone,
# mkfs.vfat, mtools) comes from the CHROOT (grub-pc-bin, grub-efi-amd64-
# bin, grub-common, mtools, dosfstools are chroot packages — see
# config/package-lists/), so the runner host needs nothing but xorriso
# (which assembles the ISO from HOST paths and therefore must run on the
# host). In this mode all tool inputs/outputs live inside the chroot at
# /tmp/efiwork and the host reads them through $CHROOT/tmp/efiwork.
# For local development set AEGIS_CHROOT_CMD="" to run the tools from
# the host PATH instead (then AEGIS_GRUB_PC_DIR points at the host's
# /usr/lib/grub/i386-pc equivalent).

set -euo pipefail

LIVE_DIR="${LIVE_DIR:-iso/live}"
TREE="$LIVE_DIR/binary"
CHROOT="$LIVE_DIR/chroot"
LOCAL_MODE=0
if [ "${AEGIS_CHROOT_CMD+x}" = "x" ]; then
    LOCAL_MODE=1   # AEGIS_CHROOT_CMD set (even empty) -> local host-tools mode
fi

GRUB_PC_HOST="${AEGIS_GRUB_PC_DIR:-/usr/lib/grub/i386-pc}"
GRUB_EFI_HOST="${AEGIS_GRUB_EFI_DIR:-/usr/lib/grub/x86_64-efi}"

if [ "$LOCAL_MODE" = 1 ]; then
    WORK="${AEGIS_EFIWORK:-/tmp/efiwork}"
    chpath() { printf '%s' "$1"; }          # host path == tool path
    chroot_cmd() { "$@"; }                  # tools run from host PATH
else
    WORK="$CHROOT/tmp/efiwork"              # host view of the chroot's /tmp
    chpath() { printf '%s' "${1#"$CHROOT"}"; }
    chroot_cmd() { sudo chroot "$CHROOT" "$@"; }
fi

# the live-build outputs (binary/ tree, chroot/) are root-owned: every
# host-side write into them needs sudo when this script runs as the CI
# user. The workflow runs the whole script under sudo anyway (run 241:
# 'mkdir: Permission denied' in the root-owned tree) — SUDO keeps both
# invocation styles working.
SUDO=""
if [ "$LOCAL_MODE" = 0 ] && [ "$(id -u)" != "0" ]; then
    SUDO=sudo
fi

log() { echo "[iso-efi-hybrid] $*"; }
die() { echo "[iso-efi-hybrid] FATAL: $*" >&2; exit 1; }

# ---------------------------------------------------------------- inputs
[ -d "$TREE" ] || die "live-build tree $TREE not found (run after lb build)"
[ -f "$TREE/casper/vmlinuz" ] || die "tree has no /casper/vmlinuz"
[ -f "$TREE/casper/initrd.img" ] || die "tree has no /casper/initrd.img"
[ -f "$TREE/.disk/info" ] || die "tree has no /.disk/info (grub search target)"

if [ "$LOCAL_MODE" = 0 ]; then
    for d in /usr/lib/grub/i386-pc /usr/lib/grub/x86_64-efi; do
        [ -d "$CHROOT$d" ] || die "chroot lacks $d (grub-pc-bin/grub-efi-amd64-bin missing)"
    done
else
    [ -d "$GRUB_PC_HOST" ] || die "host grub dir $GRUB_PC_HOST missing (set AEGIS_GRUB_PC_DIR)"
    [ -d "$GRUB_EFI_HOST" ] || die "host grub dir $GRUB_EFI_HOST missing (set AEGIS_GRUB_EFI_DIR)"
fi

# the live-build ISO — name kept for the output so nothing downstream changes
ISO_OUT="$(ls "$LIVE_DIR"/*.iso 2>/dev/null | head -1 || true)"
[ -n "$ISO_OUT" ] || ISO_OUT="$LIVE_DIR/AEGIS-OS-live-amd64.iso"
if [ -f "$ISO_OUT" ]; then
    log "live-build ISO present: $ISO_OUT ($(du -m "$ISO_OUT" | cut -f1) MiB) — replacing"
fi

# volume id: the AEGIS-branded LB_ISO_VOLUME (sanity asserts it later)
VOLID=$(sed -n 's/^LB_ISO_VOLUME="\(.*\)"/\1/p' "$LIVE_DIR/config/binary" 2>/dev/null || true)
if [ -z "$VOLID" ]; then
    VOLID="AEGIS-OS-live"
fi
log "volume id: $VOLID"

# ---------------------------------------------------------------- params
# Parse the kernel parameters out of the live-build syslinux tree. The
# main label's APPEND line looks like:
#   append initrd=/casper/initrd.img boot=live config boot=casper \
#          components quiet splash vt.global_cursor_default=0
# Drop the initrd token (grub wants its own initrd line) and the live-
# build ubuntu-mode noise (boot=live config) that casper ignores; keep
# everything else verbatim, then add the serial console pair so the CI
# boot-verify driver and field diagnostics see the kernel on COM1.
LIVE_CFG=""
for f in "$TREE"/isolinux/live.cfg "$TREE"/isolinux/isolinux.cfg \
         "$TREE"/isolinux/*.cfg; do
    [ -f "$f" ] || continue
    if grep -qiE '^[[:space:]]*append[[:space:]]' "$f"; then LIVE_CFG="$f"; break; fi
done
PARAMS="boot=casper components quiet splash vt.global_cursor_default=0"
if [ -n "$LIVE_CFG" ]; then
    APPEND=$(grep -iE '^[[:space:]]*append[[:space:]]' "$LIVE_CFG" | head -1 \
        | sed 's/^[[:space:]]*[Aa][Pp][Pp][Ee][Nn][Dd][[:space:]]*//')
    PARAMS=$(printf '%s\n' "$APPEND" | tr ' ' '\n' \
        | grep -v -e '^initrd=' -e '^boot=live$' -e '^config$' -e '^$' \
        | tr '\n' ' ' | sed 's/[[:space:]]*$//')
    log "kernel params from $LIVE_CFG: $PARAMS"
else
    log "no isolinux APPEND found — using known-good params: $PARAMS"
fi
PARAMS="$PARAMS console=tty1 console=ttyS0,115200n8 plymouth.ignore-serial-consoles"

KPATH="/casper/vmlinuz"
IPATH="/casper/initrd.img"

# ---------------------------------------------------------------- menu
# ONE menu text used twice: the tree grub.cfg (BIOS) and the memdisk
# grub.cfg baked into bootx64.efi (UEFI). Timeout 1s: boots immediately
# (the user asked for no visible menu); a real keypress still intercepts.
MENU_CFG="# AEGIS OS boot menu — generated by tools/ci/iso-efi-hybrid.sh
# (shared by the BIOS El Torito path and the UEFI bootx64.efi memdisk)
set default=0
set timeout=1

# locate the AEGIS medium first: on UEFI the firmware hands us the ESP
# as the default root, so the menu MUST re-root onto the iso9660 volume
# that carries /casper (the BIOS core does the same in its early config)
search --no-floppy --file --set=root /.disk/info

# both terminals: firmware VGA for humans, COM1 for the CI boot driver
serial --unit=0 --speed=115200
terminal_input serial console
terminal_output serial console

menuentry \"AEGIS OS\" --class aegis --class os {
        linux $KPATH $PARAMS
        initrd $IPATH
}
menuentry \"AEGIS OS (failsafe)\" --class aegis --class os {
        linux $KPATH $PARAMS nomodeset nosplash noapic noapm nodma nomce nolapic
        initrd $IPATH
}"

# ---------------------------------------------------------------- workdir
rm -rf "$WORK"
$SUDO mkdir -p "$WORK" "$WORK/standalone/boot/grub"
$SUDO mkdir -p "$TREE/boot/grub/i386-pc"

# legacy syslinux path: never let vesamenu wait forever even if this ISO
# is ever rebuilt without grub (the timeout-0 regression insurance)
if [ -f "$TREE/isolinux/isolinux.cfg" ]; then
    $SUDO sed -i -E 's/^([[:space:]]*timeout[[:space:]]+)0([[:space:]]*)$/\11\2/I' \
        "$TREE/isolinux/isolinux.cfg" || true
    grep -E '^timeout' "$TREE/isolinux/isolinux.cfg" | head -1 || true
fi

# ---------------------------------------------------------------- BIOS core
# early.cfg runs inside core.img BEFORE any prefix exists: locate the CD
# by /.disk/info (partition_offset-agnostic), then point the prefix at
# the tree's grub dir so normal.mod loads /boot/grub/grub.cfg and all
# remaining modules from disk.
cat > "$WORK/early.cfg" <<'EOF'
search --no-floppy --file --set=root /.disk/info
set prefix=($root)/boot/grub
EOF
# grub-mkimage -c resolves the early config path in the EXECUTION context
# (the chroot) — copy it in first (CI mode), pass the host path directly
# (local mode).
if [ "$LOCAL_MODE" = 1 ]; then
    EARLY_CFG="$WORK/early.cfg"
    GRUB_PC_DIR="$GRUB_PC_HOST"
    GRUB_EFI_DIR="$GRUB_EFI_HOST"
else
    sudo cp "$WORK/early.cfg" "$CHROOT/tmp/efiwork-early.cfg"
    EARLY_CFG="/tmp/efiwork-early.cfg"
    GRUB_PC_DIR="/usr/lib/grub/i386-pc"
    GRUB_EFI_DIR="/usr/lib/grub/x86_64-efi"
fi

log "building BIOS El Torito core (grub-mkimage -O i386-pc-eltorito)"
chroot_cmd grub-mkimage \
    -O i386-pc-eltorito \
    -d "$GRUB_PC_DIR" \
    -o "$(chpath "$WORK/eltorito.img")" \
    -p '()/boot/grub' \
    -c "$EARLY_CFG" \
    biosdisk iso9660 search search_fs_file search_label normal configfile
test -s "$WORK/eltorito.img" || die "grub-mkimage produced no eltorito.img"
$SUDO cp "$WORK/eltorito.img" "$TREE/boot/grub/i386-pc/eltorito.img"

# the full BIOS module set next to grub.cfg — normal.mod loads the rest
# of the menu's needs (linux, serial, echo, ...) from here at runtime
if [ "$LOCAL_MODE" = 1 ]; then
    cp -a "$GRUB_PC_HOST/." "$TREE/boot/grub/i386-pc/"
else
    sudo cp -a "$CHROOT/usr/lib/grub/i386-pc/." "$TREE/boot/grub/i386-pc/"
fi
test -f "$TREE/boot/grub/i386-pc/normal.mod" || die "i386-pc modules missing in tree"
test -f "$TREE/boot/grub/i386-pc/linux.mod" || die "i386-pc linux.mod missing in tree"

# the shared menu (BIOS path loads it via prefix; UEFI has its own copy)
printf '%s\n' "$MENU_CFG" | $SUDO tee "$TREE/boot/grub/grub.cfg" > /dev/null

# ---------------------------------------------------------------- UEFI
# grub-mkstandalone tars the FILES GIVEN AS ARGUMENTS into the memdisk
# preserving the path as typed — run from the standalone dir with the
# RELATIVE path boot/grub/grub.cfg so the menu lands at
# (memdisk)/boot/grub/grub.cfg where the standalone prefix looks.
log "building UEFI bootx64.efi (grub-mkstandalone, self-contained memdisk)"
printf '%s\n' "$MENU_CFG" > "$WORK/standalone/boot/grub/grub.cfg"
if [ "$LOCAL_MODE" = 1 ]; then
    ( cd "$WORK/standalone" && grub-mkstandalone \
        -O x86_64-efi \
        -d "$GRUB_EFI_DIR" \
        -o "$WORK/bootx64.efi" \
        --modules="part_gpt part_msdos iso9660 search search_fs_file search_label fat linux normal configfile echo test serial terminal all_video font gfxterm" \
        boot/grub/grub.cfg )
else
    sudo rm -rf "$CHROOT/tmp/efiwork-standalone"
    sudo cp -r "$WORK/standalone" "$CHROOT/tmp/efiwork-standalone"
    sudo chroot "$CHROOT" sh -c '
        cd /tmp/efiwork-standalone &&
        grub-mkstandalone -O x86_64-efi -d /usr/lib/grub/x86_64-efi \
            -o /tmp/efiwork/bootx64.efi \
            --modules="part_gpt part_msdos iso9660 search search_fs_file search_label fat linux normal configfile echo test serial terminal all_video font gfxterm" \
            boot/grub/grub.cfg'
fi
test -s "$WORK/bootx64.efi" || die "grub-mkstandalone produced no bootx64.efi"
test "$(head -c 2 "$WORK/bootx64.efi")" = "MZ" || die "bootx64.efi is not a PE image"
grep -aq "AEGIS OS" "$WORK/bootx64.efi" || die "bootx64.efi lost the embedded menu"

# ---------------------------------------------------------------- ESP image
# The mkrescue ESP scheme, sized for OUR standalone: efi.img is an 8 MiB
# FAT16 (mformat, mtools in the chroot — no root, no host deps; the
# bootx64.efi standalone carries the full AEGIS menu in its memdisk, so
# it is ~3.7 MiB and mkrescue's 2880 KiB floppy size does not fit).
# It lands in the ISO tree as /efi.img and xorriso wires the SAME data
# to both the El Torito EFI entry (--efi-boot) and the appended GPT ESP
# partition (-efi-boot-part --efi-boot-image), so UEFI CD boots the El
# Torito entry and UEFI USB boots the GPT ESP. bootx64.efi also stays at
# /EFI/boot/bootx64.efi in the tree (mkrescue keeps the duplicate on the
# ISO 9660 filesystem).
log "building the ESP (efi.img, 8 MiB FAT16, mtools)"
$SUDO mkdir -p "$TREE/EFI/boot"
$SUDO cp "$WORK/bootx64.efi" "$TREE/EFI/boot/bootx64.efi"
$SUDO cp "$WORK/bootx64.efi" "$TREE/EFI/boot/grubx64.efi"
dd if=/dev/zero of="$WORK/efi.img" bs=1M count=8 status=none
chroot_cmd mformat -t 64 -h 8 -s 32 -L 16 -i "$(chpath "$WORK/efi.img")" ::
chroot_cmd mmd -i "$(chpath "$WORK/efi.img")" ::/EFI ::/EFI/boot
# only bootx64.efi rides the ESP (the standard UEFI fallback path); the
# tree copy below is the second copy on the ISO 9660 filesystem. The
# mcopy source must be readable INSIDE the chroot (mtools runs there) —
# use the standalone build's own output at $WORK, not the tree path
# (run 242: 'binary/EFI/boot/bootx64.efi: No such file or directory').
chroot_cmd mcopy -i "$(chpath "$WORK/efi.img")" \
    "$(chpath "$WORK/bootx64.efi")" ::/EFI/boot/bootx64.efi
$SUDO mv "$WORK/efi.img" "$TREE/efi.img"

# ---------------------------------------------------------------- xorriso
# HOST tool (assembles from host paths). This is the grub-mkrescue
# invocation, read straight out of grub 2.12's util/grub-mkrescue.c:
#   --grub2-mbr boot_hybrid.img   GRUB boot code as the MBR (USB/HDD);
#     xorriso patches its block list onto the eltorito image extents
#   --protective-msdos-label      GPT-protective MBR partition
#   -b eltorito.img -no-emul-boot -boot-load-size 4
#   -boot-info-table              fills the boot image's block table at
#     offsets 8-23 (PVD LBA, image LBA, length, checksum) — the exact
#     block grub's cdboot.S reads (bi_pvd/bi_file/bi_length/bi_csum);
#     WITHOUT it cdboot dies with "no boot info" (found the hard way:
#     three local qemu rounds of forensics)
#   --grub2-boot-info            patches the 64-bit image address at
#     byte 2548 (the diskboot kernel_sector for MBR/HDD boot)
#   --efi-boot efi.img -efi-boot-part --efi-boot-image
#     one ESP image wired to BOTH the El Torito EFI entry and the
#     appended GPT ESP partition
# NO -partition_offset: grub's iso9660 reads the PVD at LBA 16, so the
# volume descriptors must stay at the standard positions (mkrescue does
# the same; the offset variant broke the UEFI search in testing).
log "assembling the hybrid ISO with xorriso"
if [ "$LOCAL_MODE" = 1 ]; then
    GRUB_MBR="$GRUB_PC_HOST/boot_hybrid.img"
else
    GRUB_MBR="$CHROOT/usr/lib/grub/i386-pc/boot_hybrid.img"
fi
test -f "$GRUB_MBR" || die "boot_hybrid.img missing at $GRUB_MBR"

xorriso -as mkisofs \
    -r -J -joliet-long -iso-level 3 \
    -V "$VOLID" \
    --grub2-mbr "$GRUB_MBR" \
    --protective-msdos-label \
    -c /boot.catalog \
    -b /boot/grub/i386-pc/eltorito.img \
    -no-emul-boot -boot-load-size 4 \
    -boot-info-table \
    --grub2-boot-info \
    --efi-boot efi.img \
    -efi-boot-part --efi-boot-image \
    --sort-weight 0 / \
    --sort-weight 1 /boot \
    -o "$WORK/out.iso" \
    "$TREE"

mv "$WORK/out.iso" "$ISO_OUT"
log "wrote $ISO_OUT ($(du -m "$ISO_OUT" | cut -f1) MiB)"

# ---------------------------------------------------------------- checks
# 1. two El Torito entries: BIOS (eltorito.img) + EFI (appended ESP)
log "self-check: El Torito inventory"
TORITO=$(xorriso -indev "$ISO_OUT" -report_el_torito as_mkisofs 2>/dev/null)
echo "$TORITO" | grep -q -- '-b.*boot/grub/i386-pc/eltorito.img' \
    || { echo "$TORITO"; die "BIOS El Torito entry missing"; }
echo "$TORITO" | grep -q -- '--efi-boot' \
    || { echo "$TORITO"; die "EFI El Torito entry missing"; }
echo "$TORITO" | grep -q -- '--grub2-mbr' \
    || { echo "$TORITO"; die "GRUB MBR missing"; }
echo "$TORITO" | grep -q -- 'boot-info-table' \
    || { echo "$TORITO"; die "boot-info-table patch missing (cdboot would die with 'no boot info')"; }

# 2. MBR signature + GRUB boot code + protective GPT (the appended ESP)
log "self-check: MBR / system area"
BS=$(dd if="$ISO_OUT" bs=512 count=1 status=none | od -An -tx1 | tr -d ' \n')
test "${BS: -4}" = "55aa" || die "MBR has no 55aa boot signature"
dd if="$ISO_OUT" bs=512 count=1 status=none | grep -qa "GRUB" \
    || die "MBR is not GRUB boot code"
# protective partition (type 0xEE) in MBR slot 1 — the GPT-aware scheme
test "${BS:900:2}" = "ee" || { echo "MBR part1 type: ${BS:892:2}"; die "no protective GPT partition"; }
# GPT header signature at LBA 1 (the ESP lives in GPT entry 2)
test "$(dd if="$ISO_OUT" bs=1 skip=512 count=8 status=none)" = "EFI PART" \
    || die "GPT header missing (appended ESP won't be mounted by UEFI USB)"

# 3. the tree as the firmware sees it: menu present, upstream names gone
log "self-check: ISO tree content"
TMPX=$(mktemp -d)
xorriso -osirrox on -indev "$ISO_OUT" \
    -extract /boot/grub/grub.cfg "$TMPX/grub.cfg" >/dev/null 2>&1
test -f "$TMPX/grub.cfg" || die "ISO carries no /boot/grub/grub.cfg"
grep -q 'menuentry "AEGIS OS"' "$TMPX/grub.cfg" \
    || die "grub.cfg menu entry not AEGIS-branded"
if grep -qiE 'debian|ubuntu' "$TMPX/grub.cfg"; then
    die "grub.cfg leaks upstream boot text"
fi
xorriso -osirrox on -indev "$ISO_OUT" \
    -extract /EFI/boot/bootx64.efi "$TMPX/bootx64.efi" >/dev/null 2>&1
test -f "$TMPX/bootx64.efi" || die "ISO carries no /EFI/boot/bootx64.efi"
test "$(head -c 2 "$TMPX/bootx64.efi")" = "MZ" || die "ISO bootx64.efi not PE"
grep -aq "AEGIS OS" "$TMPX/bootx64.efi" || die "ISO bootx64.efi lost the menu"
xorriso -osirrox on -indev "$ISO_OUT" \
    -extract /boot/grub/i386-pc/eltorito.img "$TMPX/eltorito.img" >/dev/null 2>&1
test -s "$TMPX/eltorito.img" || die "ISO carries no eltorito.img"
rm -rf "$TMPX"

# 4. volume id survived
xorriso -indev "$ISO_OUT" -toc 2>/dev/null | grep -q "$VOLID" \
    || die "volume id lost in the rebuild"

log "OK — hybrid ISO carries: BIOS El Torito (GRUB), UEFI El Torito (ESP),"
log "         GRUB MBR (USB/HDD), GPT ESP (UEFI USB), shared AEGIS menu"
