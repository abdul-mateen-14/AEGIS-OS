# Aegis ID — the central identity portal

**https://aegis-id.pages.dev** — the clean web front door for the Aegis
identity: create an account, sign in (password-derived verifier or a
**passkey**), and manage profile, connections, passwords and settings
for Aegis Browser, AEGIS OS and anything else connected. Source:
[`services/aegis-id-portal/`](../services/aegis-id-portal/)
(Cloudflare Pages + Functions on the same account as the sync backends).
The visual language is the Aegis Browser brand (the #070707 abyss,
Montserrat, the Aegis glyph as theme-aware favicons) — per the owner's
design edits, which live in the repo now.

## What it is

One account, usable everywhere, created here:

- **Create account** — the page derives everything client-side with the
  SAME crypto the browser and Android clients use (vendored verbatim,
  vector-tested against the Kotlin suite): password → masterKey
  (PBKDF2-SHA256, 600k) → verifier, vault key wrapped under the KEK.
  The password never leaves the device; the portal forwards the derived
  material to the PRIMARY backend's public register API. The account
  that is created is the SAME account the browser and OS log into.
- **Sign in** — two paths:
  1. email + password → verifier (identical protocol to the clients),
  2. **Passkey** — WebAuthn (@simplewebauthn server + an in-repo wire
     bridge, `public/lib/webauthn-wire.mjs`, that converts the JSON
     dialect to `navigator.credentials` and back — unit-tested in Node;
     the e2e path is proven against the live deployment by a software
     virtual authenticator in `test/virtual-authenticator.mjs`). Sync
     sessions for a passkey login come from `linked_tokens`: the refresh
     tokens persisted at the account's last password sign-in.
  (Google sign-in was REMOVED by owner decision, 2026-11-29 — the OAuth
  endpoints, the google_identities table and all UI references are gone.)
- **Manage** — profile (avatar + display name = OS-owned fields; email +
  username = browser-owned, read-only here), security (passkeys, password
  change with vault-key re-wrap, done client-side), **connections**
  (browser-sync devices, OS-sync devices, portal sessions), and the
  danger zone (full identity deletion).

## Where the data lives

| Thing | Storage |
| --- | --- |
| Accounts, verifiers, wrapped vault keys, browser sync items | primary `aegis-sync` D1 (via its public API only) |
| Avatar / display name, OS sync items | `aegis-sync-os` D1 (via its public API only) |
| Portal sessions, per-user linked refresh tokens, passkeys | `aegis-id-db` (this project's own D1) |

The portal has **no D1 binding to either sync database** — it is just a
client of their public APIs, so the browser backend stays untouched and
the isolation guarantees from [`docs/SYNC-OS.md`](SYNC-OS.md) hold.

## Honest security notes

- **Password accounts stay zero-knowledge**: the verifier exists only on
  the user's devices; the server keeps its SHA-256.
- **Portal sessions** are HttpOnly + Secure cookies, 14 days, stored
  hashed; sync refresh tokens live server-side per user
  (`linked_tokens`) so passkey logins work without the password.
- **Rate limits**: the primary backend throttles by IP, and every portal
  request shares one IP — this bit for real during round W107's smoke
  (5 registrations / 15 min exhausted by back-to-back runs). The browser
  repo should raise `login|ip`/`register|ip` limits as portal traffic
  grows (one-line change there; the portal cannot do it).

## Development / ops

```bash
node --test services/aegis-id-portal/test/crypto.test.mjs \
           services/aegis-id-portal/test/helpers.test.mjs     # parity + helpers
cd services/aegis-id-portal && npm install && npx wrangler@4 pages deploy
node services/aegis-id-portal/test/smoke-live.mjs               # full live flow
```

Deployment is CI-automated (main only) with a read-only live smoke.
Last full live smoke (2026-11-28): **20 pass, 0 fail**, browser DB row
counts identical before/after (register → profile → connections →
password change with vault re-wrap → negatives → deletion → isolation).

## Passwords + login activity (W108)

- **Passwords view** — zero-knowledge by construction: the portal server
  pulls the account's sync items from the primary backend AS CIPHERTEXT
  (`GET /api/vault/items?types=password` → `GET /v1/sync/pull` passthrough)
  and the PAGE decrypts them with the vault key, which only exists in the
  tab's memory after a password sign-in (AES-256-GCM, AAD
  `type|key|version` — same `decryptItem` as every other Aegis client).
  Passkey-only sessions get the unlock form instead (a fresh password
  sign-in re-derives the KEK on-device). Server-side decryption is
  IMPOSSIBLE by design; no plaintext ever crosses the API.
- **Login activity view** — portal sessions (device, created, last seen,
  user agent) plus the browser/OS device lists, with per-session revoke
  (`DELETE /api/sessions/:id`; revoking the current one signs out).
- Topology note: Aegis ID serves **Aegis Browser and AEGIS OS**. CoreX is
  NOT an Aegis ID surface (a CoreX password seen in the browser's password
  manager was just a saved entry from an Aegis ID user).
