# Aegis OS

> Private. Secure. Beautiful. Fast.

**The hybrid system.** The UI layer is the cutefishos desktop — adopted
wholesale as pinned submodules (compositor, fishui, qt-plugins, core
services, apps) — rebranded Aegis, with the user's squircle icon theme as
the default icon set and exactly the Aegis default apps shipped. Rust
stays where it is better: the Dynamic Island (Aegis-original), the
Smithay compositor lab, Store plumbing. (CoreX — with its password
manager — is the Aegis BROWSER and syncs through the browser's own
backend, not an OS app.) The previous Qt/QML system
(100 rounds) is quarantined under [`old/`](old/).

- The Aegis ID card is LIVE-wired: it signs into the OS sync backend with
  the same on-device verifier protocol, renders the OS-owned identity and
  links to [aegis-id.pages.dev](https://aegis-id.pages.dev) for account
  management (passkeys, connections, settings).
- Architecture and why: [`docs/MIGRATION.md`](docs/MIGRATION.md).
- The app manifest — what ships, what is removed:
  [`desktop/DEFAULT-APPS.md`](desktop/DEFAULT-APPS.md).
- Provenance and licenses: [`docs/NOTICE.md`](docs/NOTICE.md).
- Preserved designs: [`branding/`](branding/) — icons, wallpapers, logos,
  sddm theme; the island's contract:
  [`docs/DESIGN-TOKENS.md`](docs/DESIGN-TOKENS.md),
  [`docs/LIVE-ACTIVITY-API.md`](docs/LIVE-ACTIVITY-API.md).

## What exists today (W105)

| Piece | State |
| --- | --- |
| `desktop/` | the adopted cutefish C++ stack — 14 pinned submodules, never fork-patched; rebrand applied at package time |
| `desktop/aegis-id/` | the Aegis-original identity module: avatar, device name, OS version, privacy contract |
| `services/aegis-sync-os/` | the OS sync backend (Cloudflare Worker + D1, LIVE): OS-owned data, identity reused read-only from the browser's primary `aegis-sync` — [docs/SYNC-OS.md](docs/SYNC-OS.md) |
| `services/aegis-id-portal/` | **[aegis-id.pages.dev](https://aegis-id.pages.dev)** — the central identity portal (Pages + Functions, LIVE): create account, Google + passkey + password sign-in, connections/passwords/settings for browser + OS — [docs/IDENTITY-PORTAL.md](docs/IDENTITY-PORTAL.md) |
| `branding/` + `aegis-icons` package | the user's squircle icon theme as the DEFAULT (fallback: cutefish icons → hicolor) |
| `aegis-rs/island-core` | the island's brain in Rust — priority stack, geometry records, spring solver; 10 unit tests |
| `aegis-rs/compositor` | the Smithay compositor (research track) — compiles, tests green |
| `iso/packaging/` | per-component debian dirs + `build.sh`; `aegis-compositor`, `aegis-icons`, `aegis-desktop` |
| `iso/plymouth/aegis-logo/` | boot splash — abyss background, Aegis mark |
| `old/` | the complete previous OS, read-only, until the new system's boot matrix |

## The rounds

Full map in [`docs/MIGRATION.md`](docs/MIGRATION.md). Next up: per-app
packaging (aegis-files sets the cmake+rebrand pattern) → the compositor
session boots headless in CI with a screenshot → Music/Store on
fishui → the ISO assembles with the DEFAULT-APPS exclusions → boot matrix.

## Desktop reality check (2026-12-10)

The v0.6.103 screenshots show a compositor-drawn facade, not a working
desktop. What the boot-test journal proves about the real state:

- every `cutefish-*` binary in the ISO except the core daemons is a
  symlink to an Aegis replacement (`cutefish-compositor → aegis-compositor`,
  `cutefish-filemanager → aegis-files`);
- the ported `cutefish-session` logs the verdict itself: "Cannot reach
  the compositor control socket …" → "Starting cutefish-filemanager
  without a privileged connection; **there will be no desktop**";
- the real filemanager connects to the compositor and is never seen
  again — no xdg toplevel, no buffer, nothing. Run bda6ff1 adds the
  probes: compositor xdg-shell lifecycle logs (`RUST_LOG=debug` injected
  into the session script), filemanager pid/state forensics + journal
  grep, `ldd` + data-dir inventory, unfiltered journal tail;
- the interactive shell does not exist yet: no dock/launcher submodules,
  no layer-shell in the compositor — the wallpaper+dock frame is painted
  by the compositor itself as textures.

Road to a real desktop, in order: (1) find out why the filemanager never
renders, fix it until a real window is visible in the desktop-live frame;
(2) zwlr-layer-shell in `aegis-compositor`; (3) `island-core` becomes the
dock binary and the painted facade drops to fallback.

## CI

`Rust CI` runs on every push: `cargo test --workspace` + clippy (strict)
over `aegis-rs/`, and a structure check over `iso/` + the 11 `desktop/`
submodules.

## Attribution

The desktop UI is [cutefishos](https://github.com/cutefishos) (BSD-3/MIT,
© Reion Wong) adopted as upstream code — submodule provenance in
[`desktop/README.md`](desktop/README.md), license rows in
[`docs/NOTICE.md`](docs/NOTICE.md). The compositor lab is built on
[Smithay](https://github.com/Smithay/smithay) (MIT); the boot splash
derives from the cutefish-logo plymouth theme (GPL-2.0+).
