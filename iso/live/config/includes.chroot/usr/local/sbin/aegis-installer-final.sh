#!/bin/sh
# aegis-installer-final.sh — the Calamares "aegis-final" shellprocess.
# Runs INSIDE the installed target rootfs, after partition/unpackfs/
# machineid/fstab/bootloader/grubcfg have done their standard jobs.
# This is what turns the unpacked live image into a REAL installed
# AEGIS OS (the user: "complete os ... which rewrite the disk so restart
# and power on after sometime don't lose any data").
#
# Steps (each one is asserted — the installer must fail loudly, never
# half-finish):
#   1. rewrite aegis-session.service User=ubuntu -> the created user
#      (the 0.8 desktop has no display manager; the service IS the login)
#   2. defensive chroot plumbing (calamares binds /dev /proc /sys, but
#      the initramfs rebuild below needs them for certain)
#   3. seat groups for the created user (video/input/audio/render, the
#      same set the live session's hook 0100 grants)
#   4. /etc/hostname + /etc/hosts + GRUB_DISTRIBUTOR = AEGIS identity
#   5. remove the live-only plumbing: /etc/calamares, the installer
#      autostart + desktop entry (the wizard must not resurrect)
#   6. purge casper + calamares and regenerate the initramfs WITHOUT the
#      casper hooks — the installed system boots from the fstab UUID,
#      not from a live medium
#   7. final verification: the User= rewrite must have landed

set -e

LOG=/var/log/aegis-installer-final.log
log() { echo "$*" | tee -a "$LOG"; }

log "=== aegis-installer-final: $(date -u +%Y-%m-%dT%H:%M:%SZ)"

# ── 1. the created user (first uid >= 1000; the users module made it)
NEW_USER=$(awk -F: '$3 >= 1000 && $3 < 65534 { print $1; exit }' /etc/passwd)
if [ -z "$NEW_USER" ]; then
    log "FATAL: no created user found in /etc/passwd"
    exit 1
fi
log "created user: $NEW_USER"

# ── 2. the session service logs this user in (no display manager; the
#       service IS the login, exactly like the live session)
if [ -f /lib/systemd/system/aegis-session.service ]; then
    sed -i "s/^User=ubuntu$/User=$NEW_USER/" /lib/systemd/system/aegis-session.service
else
    log "FATAL: aegis-session.service missing"
    exit 1
fi

# ── 3. defensive chroot plumbing for the initramfs rebuild
mountpoint -q /proc || mount -t proc proc /proc 2>/dev/null || true
mountpoint -q /sys  || mount -t sysfs sys /sys 2>/dev/null || true
mountpoint -q /dev  || mount --bind /dev /dev   2>/dev/null || true

# ── 4. seat groups (mirror of hook 0100 for the live user)
for g in video input audio render plugdev; do
    if getent group "$g" >/dev/null 2>&1; then
        usermod -aG "$g" "$NEW_USER" 2>/dev/null || true
    fi
done

# ── 5. AEGIS identity on the installed system
printf 'aegis\n' > /etc/hostname
sed -i '/127\.0\.1\.1/d' /etc/hosts 2>/dev/null || true
printf '127.0.1.1\taegis\n' >> /etc/hosts
if [ -f /etc/default/grub ]; then
    sed -i 's/^GRUB_DISTRIBUTOR=.*/GRUB_DISTRIBUTOR="AEGIS OS"/' /etc/default/grub
fi

# ── 6. the wizard must not resurrect on the installed system
rm -rf /etc/calamares
rm -f /etc/xdg/autostart/aegis-installer.desktop
rm -f /usr/share/applications/aegis-installer.desktop
rm -f /usr/share/icons/hicolor/64x64/apps/aegis-installer.png
if [ -d "/home/$NEW_USER/Desktop" ]; then
    rm -f "/home/$NEW_USER/Desktop/aegis-installer.desktop"
fi

# ── 7. purge the live machinery and rebuild the initramfs without the
#       casper hooks (the installed boot path is fstab UUID root).
#       drkonqi rides along: its "report to KDE" dialogs are wrong
#       branding on AEGIS (hook 0140 purges it from the live rootfs —
#       this is defense in depth for the unpacked target).
DEBIAN_FRONTEND=noninteractive apt-get -y purge casper calamares drkonqi >> "$LOG" 2>&1 || true
if command -v update-initramfs >/dev/null 2>&1; then
    update-initramfs -u -k all >> "$LOG" 2>&1 || {
        log "FATAL: update-initramfs failed (see $LOG)"
        exit 1
    }
fi

# ── 8. final verification — the whole point of the installer
if ! grep -q "^User=$NEW_USER$" /lib/systemd/system/aegis-session.service; then
    log "FATAL: aegis-session.service User= rewrite did not land"
    exit 1
fi
if [ -e /etc/calamares ]; then
    log "FATAL: /etc/calamares still present after cleanup"
    exit 1
fi
if dpkg -s casper >/dev/null 2>&1; then
    log "FATAL: casper still installed on the installed system"
    exit 1
fi

log "=== aegis-installer-final: OK (user=$NEW_USER, casper purged, initramfs rebuilt)"
exit 0
