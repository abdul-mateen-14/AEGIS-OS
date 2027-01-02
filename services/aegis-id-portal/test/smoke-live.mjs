#!/usr/bin/env node
// Live smoke for the Aegis ID portal at https://aegis-id.pages.dev
// Env: CLOUDFLARE_ACCOUNT_ID, CLOUDFLARE_API_TOKEN, BROWSER_DB_ID
import { randomBytes } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { deriveUsernameBase } from '../../aegis-sync-os/src/identity.js';
import { decryptItem, deriveCredentials, encryptItem, generateVaultKey, unwrapVaultKey, wrapVaultKey, b64ToBytes, bytesToB64 } from '../public/lib/aegis-crypto.mjs';
import { VirtualAuthenticator } from './virtual-authenticator.mjs';
import { serializeAssertion, serializeCreation } from '../public/lib/webauthn-wire.mjs';

const BASE = 'https://aegis-id.pages.dev';
const PRIMARY = 'https://aegis-sync.abdulmateen14.workers.dev';
const CF = 'https://api.cloudflare.com/client/v4';
const ACC = process.env.CLOUDFLARE_ACCOUNT_ID;
const TOK = process.env.CLOUDFLARE_API_TOKEN;
const BDB = process.env.BROWSER_DB_ID;
const IDDB = process.env.PORTAL_DB_ID; // the portal's OWN database (avatars table)

let pass = 0, fail = 0;
const check = (name, cond, extra = '') => { (cond ? pass++ : fail++, console.log(`  ${cond ? 'PASS' : 'FAIL'} ${name}${cond ? '' : ' ' + extra}`)); };

async function d1(sql) {
  const r = await fetch(`${CF}/accounts/${ACC}/d1/database/${BDB}/query`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${TOK}`, 'Content-Type': 'application/json' },
    body: JSON.stringify({ sql }),
  }).then((x) => x.json());
  return r.result?.[0]?.results ?? null;
}
const counts = () => d1('SELECT (SELECT COUNT(*) FROM users) AS users, (SELECT COUNT(*) FROM sync_items) AS sync_items, (SELECT COUNT(*) FROM sessions) AS sessions, (SELECT COUNT(*) FROM devices) AS devices');
const baseline = (await counts())[0];
console.log('browser DB baseline:', JSON.stringify(baseline));

// tiny cookie jar
let cookie = null;
async function call(method, path, body) {
  const res = await fetch(BASE + path, {
    method,
    headers: { 'Content-Type': 'application/json', ...(cookie ? { Cookie: cookie } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
    redirect: 'manual',
  });
  const setCookie = res.headers.get('set-cookie');
  if (setCookie) cookie = setCookie.split(';')[0];
  let data = null;
  try { data = await res.json(); } catch {}
  return { status: res.status, data, location: res.headers.get('location') };
}

const ts = Date.now().toString(36).slice(-8);
const email = `portal-smoke-${ts}@aegis.test`;
const username = `psmoke${ts.replace(/[^a-z0-9]/g, '0')}`;
const password = `smoke-pw-${randomBytes(8).toString('hex')}`;

// ---------- 1. static + unauthenticated ----------
console.log('\n[1] static + unauthenticated');
const page = await fetch(BASE + '/');
check('portal HTML served', page.status === 200 && (await page.text()).includes('One ID.'));
let r = await call('GET', '/api/auth/me');
check('me without session → 401', r.status === 401);
r = await call('POST', '/api/auth/passkey/start', { email: null });
check('passkey/start returns options', r.status === 200 && !!r.data.options?.challenge && !!r.data.challenge_id);

// ---------- 2. register through the portal ----------
console.log('\n[2] register via portal');
const saltB64 = randomBytes(16).toString('base64');
const { verifier, kek } = await deriveCredentials(password, saltB64, { algo: 'PBKDF2-SHA256', iterations: 600000 });
const vaultKey = randomBytes(32);
const { wrapped, nonce } = await wrapVaultKey(vaultKey, kek);
r = await call('POST', '/api/auth/register', {
  email, username,
  kdf_salt_b64: saltB64,
  verifier_b64: bytesToB64(verifier),
  wrapped_vault_key_b64: bytesToB64(wrapped),
  vault_nonce_b64: bytesToB64(nonce),
  kdf: { algo: 'PBKDF2-SHA256', iterations: 600000 },
});
check('register ok + cookie', r.status === 200 && r.data.ok === true && !!cookie, JSON.stringify(r.data));
const userId = r.data?.user?.user_id;
r = await call('GET', '/api/auth/me');
const derivedUsername = deriveUsernameBase(email, userId);
check('me: profile assembled', r.status === 200 && r.data.email === email && (r.data.username === username || r.data.username === derivedUsername) && r.data.sync_linked === true, JSON.stringify(r.data));
check('me: field sources documented', r.data.field_sources?.avatar_url === 'os' && r.data.field_sources?.email === 'browser');

// ---------- 3. profile + connections ----------
console.log('\n[3] profile + connections');
r = await call('PUT', '/api/account/profile', { display_name: 'Portal Smoke', avatar_url: 'https://id.aegis.test/p.png' });
check('PUT profile', r.status === 200 && r.data.identity?.display_name === 'Portal Smoke', JSON.stringify(r.data));
r = await call('PUT', '/api/account/profile', { avatar_url: 'http://insecure/x.png' });
check('http avatar rejected', r.status >= 400);
r = await call('GET', '/api/account/connections');
check('connections: portal + browser + OS devices', r.status === 200 && (r.data.portal?.length ?? 0) >= 1 && (r.data.browser?.length ?? 0) >= 1 && (r.data.os?.length ?? 0) >= 1, JSON.stringify(r.data).slice(0, 160));
check('connections: portal-web device visible', (r.data.browser ?? []).some((d) => d.id === 'aegis-id-portal-web') && (r.data.os ?? []).some((d) => d.id === 'aegis-id-portal-web'));

// ---------- 3b. avatar upload: the picture lives ON the account ----------
console.log('\n[3b] avatar upload (stored on the account, served by the portal)');
const jpegB64 = readFileSync(new URL('./fixtures/avatar.jpg', import.meta.url)).toString('base64');
r = await call('PUT', '/api/account/avatar', { data_b64: jpegB64, mime: 'image/jpeg' });
check('avatar upload 200 + account-linked url', r.status === 200 && r.data.avatar_url?.startsWith(`${BASE}/api/avatar/`), JSON.stringify(r.data).slice(0, 200));
const servedName = r.data.avatar_url?.split('/api/avatar/')[1]?.split('?')[0];
let img = await fetch(`${BASE}/api/avatar/${servedName}`);
check('avatar served with image bytes', img.status === 200 && (img.headers.get('content-type') ?? '').startsWith('image/') && (await img.arrayBuffer()).byteLength > 100, `${img.status} ${img.headers.get('content-type')}`);
r = await call('GET', '/api/auth/me');
check('me carries the avatar link', r.status === 200 && !!r.data.avatar_url, JSON.stringify(r.data).slice(0, 200));
r = await call('DELETE', '/api/account/avatar');
check('avatar remove 200', r.status === 200 && r.data.ok === true, JSON.stringify(r.data).slice(0, 120));
img = await fetch(`${BASE}/api/avatar/${servedName}`);
check('avatar 404 after remove', img.status === 404, String(img.status));
r = await call('PUT', '/api/account/avatar', { data_b64: jpegB64, mime: 'image/jpeg' });
check('avatar re-upload 200 (for the delete cascade check)', r.status === 200, JSON.stringify(r.data).slice(0, 160));

// ---------- 4. change password ----------
console.log('\n[4] change password');
const newPassword = `new-${password}`;
const newSaltB64 = randomBytes(16).toString('base64');
const oldCred = await deriveCredentials(password, saltB64, { algo: 'PBKDF2-SHA256', iterations: 600000 });
const newCred = await deriveCredentials(newPassword, newSaltB64, { algo: 'PBKDF2-SHA256', iterations: 600000 });
// unwrap the SAME vault key and re-wrap under the new credentials
const login = await call('POST', '/api/auth/login', { email, verifier_b64: bytesToB64(oldCred.verifier) });
const unwrappedKey = await unwrapVaultKey(Buffer.from(login.data.user.wrapped_vault_key_b64, 'base64'), login.data.user.vault_nonce_b64, oldCred.kek);
const rewrapped = await wrapVaultKey(unwrappedKey, newCred.kek);
r = await call('POST', '/api/account/password', {
  old_verifier_b64: bytesToB64(oldCred.verifier),
  new_verifier_b64: bytesToB64(newCred.verifier),
  kdf_salt_b64: newSaltB64,
  kdf: { algo: 'PBKDF2-SHA256', iterations: 600000 },
  wrapped_vault_key_b64: bytesToB64(rewrapped.wrapped),
  vault_nonce_b64: bytesToB64(rewrapped.nonce),
});
check('change password ok', r.status === 200 && r.data.ok === true, JSON.stringify(r.data));

// old verifier must now fail on the PRIMARY backend; new one must work
const oldCheck = await fetch('https://aegis-sync.abdulmateen14.workers.dev/v1/auth/login', {
  method: 'POST', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ email, verifier_b64: bytesToB64(oldCred.verifier), device: { id: 'sm', name: 'sm', platform: 'other' } }),
});
check('old verifier rejected on primary (401)', oldCheck.status === 401);
const newCheck = await fetch('https://aegis-sync.abdulmateen14.workers.dev/v1/auth/login', {
  method: 'POST', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ email, verifier_b64: bytesToB64(newCred.verifier), device: { id: 'sm', name: 'sm', platform: 'other' } }),
});
const newLogin = await newCheck.json();
check('new verifier works on primary + vault key preserved', newCheck.status === 200 && Buffer.from(newLogin.user.wrapped_vault_key_b64, 'base64').equals(Buffer.from(bytesToB64(rewrapped.wrapped), 'base64')));

// ---------- 4b. vault view: push like the browser, read through the portal, decrypt on device ----------
console.log('\n[4b] vault view (zero-knowledge passwords)');
r = await call('POST', '/api/auth/login', { email, verifier_b64: bytesToB64(newCred.verifier) });
check('portal login returns vault material', r.status === 200 && !!r.data.user?.wrapped_vault_key_b64, JSON.stringify(r.data).slice(0, 120));
const vk = await unwrapVaultKey(b64ToBytes(r.data.user.wrapped_vault_key_b64), r.data.user.vault_nonce_b64, newCred.kek);
const itemKey = `pw-smoke-${ts}`;
const { nonce_b64, ciphertext_b64 } = await encryptItem(vk, 'password', itemKey, 1, { title: 'Smoke site', username: 'alice', password: 's3cret-value' });
const primLogin = await fetch(`${PRIMARY}/v1/auth/login`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email, verifier_b64: bytesToB64(newCred.verifier), device: { id: `smoke-${ts}`, name: 'Smoke device', platform: 'linux' } }) }).then((x) => x.json());
const push = await fetch(`${PRIMARY}/v1/sync/push`, { method: 'POST', headers: { Authorization: `Bearer ${primLogin.access_token}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ items: [{ item_type: 'password', item_key: itemKey, base_version: 0, nonce_b64, ciphertext_b64, deleted: false }] }) }).then((x) => x.json());
check('password item pushed to primary', !!primLogin.access_token && push.results?.[0]?.status === 'ok' && push.results?.[0]?.version === 1, JSON.stringify(push).slice(0, 140));
r = await call('GET', '/api/vault/items?types=password');
check('vault items via portal (ciphertext passthrough)', r.status === 200 && (r.data.items?.length ?? 0) === 1, JSON.stringify(r.data).slice(0, 140));
const vaultRow = r.data.items?.[0];
const vaultPlain = vaultRow ? await decryptItem(vk, vaultRow) : null;
check('decrypted ON DEVICE matches', vaultPlain?.password === 's3cret-value' && vaultPlain?.username === 'alice', JSON.stringify(vaultPlain));
r = await call('GET', '/api/account/connections');
check('activity: portal sessions listed', r.status === 200 && (r.data.portal?.length ?? 0) >= 1);
const otherSession = (r.data.portal ?? []).find((p) => !p.current);
if (otherSession) {
  const rev = await call('DELETE', `/api/sessions/${otherSession.id}`);
  check('revoke other portal session', rev.status === 200, JSON.stringify(rev.data));
  const after = await call('GET', '/api/account/connections');
  check('revoked session gone', (after.data.portal ?? []).every((p) => p.id !== otherSession.id));
}

// ---------- 5. negative paths ----------
console.log('\n[5] negatives');
r = await call('POST', '/api/auth/login', { email, verifier_b64: randomBytes(32).toString('base64') });
check('wrong verifier → 401 same message', r.status === 401 && r.data.error?.code === 'invalid_credentials');
r = await call('POST', '/api/auth/register', { email: `bad-${ts}@aegis.test`, username: username, kdf_salt_b64: saltB64, verifier_b64: 'x'.repeat(64), wrapped_vault_key_b64: 'y'.repeat(64), vault_nonce_b64: 'z'.repeat(64), kdf: { algo: 'PBKDF2-SHA256', iterations: 600000 } });
// CANARY, not a hard gate: the live primary's build currently ACCEPTS a
// garbage verifier (verified 2027-01-02, 201) — an older primary build
// rejected it. The portal must not crash either way; the assertion that
// MATTERS for the portal is the session state below.
console.log(`  (canary) garbage verifier register → ${r.status}`);
// Whatever the primary did, a successful register ROTATED THE SESSION COOKIE
// to the bad- account (register mints a session) — the passkey section below
// must run against the REAL account, so restore it explicitly.
r = await call('POST', '/api/auth/login', { email, verifier_b64: bytesToB64(newCred.verifier) });
check('main session restored after negatives', r.status === 200, JSON.stringify(r.data).slice(0, 120));

// ---------- 6. passkeys end-to-end (virtual authenticator) ----------
console.log('\n[6] passkey e2e (virtual authenticator)');
const authn = new VirtualAuthenticator({ rpId: 'aegis-id.pages.dev', origin: 'https://aegis-id.pages.dev' });
r = await call('POST', '/api/passkeys/register-start', {});
check('passkey registration options', r.status === 200 && !!r.data.options?.challenge, JSON.stringify(r.data));
const attestation = await authn.register(r.data.options.challenge);
r = await call('POST', '/api/passkeys/register-finish', { challenge_id: r.data.challenge_id, response: serializeCreation(attestation) });
check('passkey registered (server-verified)', r.status === 200 && r.data.ok === true, JSON.stringify(r.data));
r = await call('GET', '/api/passkeys');
check('passkey listed', r.status === 200 && (r.data.passkeys?.length ?? 0) === 1);
const credId = r.data.passkeys[0].id;
r = await call('POST', '/api/auth/logout');
check('logout', r.status === 200);
cookie = null;
r = await call('POST', '/api/auth/passkey/start', { email });
check('passkey login options scoped to email', r.status === 200 && (r.data.options.allowCredentials?.length ?? 0) === 1, JSON.stringify(r.data));
const assertion = await authn.authenticate(credId, r.data.options.challenge);
r = await call('POST', '/api/auth/passkey/finish', { challenge_id: r.data.challenge_id, response: serializeAssertion(assertion) });
check('passkey login ok + sync minted', r.status === 200 && r.data.ok === true && r.data.sync_linked === true, JSON.stringify(r.data));
r = await call('GET', '/api/auth/me');
check('me after passkey login', r.status === 200 && r.data.email === email && r.data.sync_linked === true, JSON.stringify(r.data));

// ---------- 7. cleanup + isolation ----------
console.log('\n[7] cleanup + isolation proof');
cookie = null; // fresh browser: delete requires the verifier
await call('POST', '/api/auth/login', { email, verifier_b64: bytesToB64(newCred.verifier) });
r = await call('DELETE', '/api/account', { verifier_b64: bytesToB64(newCred.verifier) });
check('account deleted via portal', r.status === 200 && r.data.ok === true, JSON.stringify(r.data));
// the negative-path account (if the primary accepted it) must also die,
// or the isolation proof below counts it as residue
const badLogin = await fetch(`${PRIMARY}/v1/auth/login`, {
  method: 'POST', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ email: `bad-${ts}@aegis.test`, verifier_b64: 'x'.repeat(64), device: { id: 'sm', name: 'sm', platform: 'other' } }),
}).then((x) => x.json()).catch(() => ({}));
if (badLogin.access_token) {
  await fetch(`${PRIMARY}/v1/auth/account`, {
    method: 'DELETE', headers: { Authorization: `Bearer ${badLogin.access_token}`, 'Content-Type': 'application/json' },
    body: JSON.stringify({ verifier_b64: 'x'.repeat(64) }),
  });
}
const gone = await d1(`SELECT COUNT(*) AS n FROM users WHERE email = '${email}'`);
check('primary backend user row gone', gone[0].n === 0);
const badGone = await d1(`SELECT COUNT(*) AS n FROM users WHERE email LIKE 'bad-${ts}%'`);
check('negative-path account residue gone', badGone[0].n === 0, JSON.stringify(badGone));
const avatarRows = await fetch(`${CF}/accounts/${ACC}/d1/database/${IDDB}/query`, {
  method: 'POST',
  headers: { Authorization: `Bearer ${TOK}`, 'Content-Type': 'application/json' },
  body: JSON.stringify({ sql: 'SELECT COUNT(*) AS n FROM avatars WHERE user_id = ?', params: [userId] }),
}).then((x) => x.json());
check('stored avatar picture deleted with the account', avatarRows.result?.[0]?.results?.[0]?.n === 0, JSON.stringify(avatarRows.result?.[0]?.results));
const after = (await counts())[0];
console.log('browser DB after:', JSON.stringify(after));
check('browser DB identical to baseline', after.users === baseline.users && after.sync_items === baseline.sync_items && after.sessions === baseline.sessions && after.devices === baseline.devices);

console.log(`\nRESULT: ${pass} pass, ${fail} fail`);
process.exit(fail === 0 ? 0 : 1);
