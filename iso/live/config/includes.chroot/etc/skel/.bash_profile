# The autologin shell launches the AEGIS session on tty1 only — the
# compositor owns the DRM outputs, so it must run from the seat's console.
if [ "$(tty)" = "/dev/tty1" ] && [ -z "${UNDER_AEGIS:-}" ]; then
	export UNDER_AEGIS=1
	exec /usr/local/bin/aegis-session
fi
