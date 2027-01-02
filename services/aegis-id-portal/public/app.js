// Aegis ID portal — front-of-house logic.
// Crypto: the vendored aegis-crypto.mjs (same file the browser client uses),
// so register / sign-in / change-password payloads are byte-compatible with
// every other Aegis client. The password NEVER leaves this device.

import {
  DEFAULT_KDF,
  b64ToBytes,
  bytesToB64,
  deriveCredentials,
  generateVaultKey,
  unwrapVaultKey,
  wrapVaultKey,
} from './lib/aegis-crypto.mjs';
import { decryptItem } from './lib/aegis-crypto.mjs';
import {
  serializeAssertion,
  serializeCreation,
  toCreationOptions,
  toRequestOptions,
} from './lib/webauthn-wire.mjs';

const $ = (id) => document.getElementById(id);
const show = (el) => el.classList.remove('hidden');
const hide = (el) => el.classList.add('hidden');

/* skeleton rows for any list that pulls from the backend */
const skRows = (n, h = 44) => Array.from({ length: n }, () => `<li class="sk" style="height:${h}px"></li>`).join('');

const api = (path, opts = {}) =>
  fetch(path, {
    method: opts.method ?? (opts.body ? 'POST' : 'GET'),
    headers: { 'Content-Type': 'application/json' },
    credentials: 'same-origin',
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  }).then(async (r) => {
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(data?.error?.message ?? `HTTP ${r.status}`), { code: data?.error?.code, status: r.status });
    return data;
  });

function authError(msg) { $('auth-error').textContent = msg; show($('auth-error')); }
function authStatus(msg) { $('auth-status').textContent = msg; show($('auth-status')); }
const clearAuthMsgs = () => { hide($('auth-error')); hide($('auth-status')); };

function avatarStyle(url, letter) {
  const el = $('avatar');
  // the letter is the NO-PICTURE fallback only — with a picture the text node
  // would render ON TOP of the background image ("A" over the user's photo)
  el.textContent = url ? '' : (letter ?? '?');
  el.style.backgroundImage = url ? `url("${url.replace(/"/g, '%22')}")` : 'none';
}

/* ── the vault key lives ONLY in this tab's memory (zero-knowledge):
   derived client-side at password sign-in / unlock, used to decrypt
   the Passwords view client-side. Passkey-only sessions never have it. */
let vaultKey = null;

/* dashboard tabs */
const DASH_TABS = ['overview', 'passwords', 'activity'];
function showPane(name) {
  for (const t of DASH_TABS) {
    $(`dtab-${t}`).classList.toggle('active', t === name);
    $(`pane-${t}`).classList.toggle('hidden', t !== name);
  }
  if (name === 'passwords') loadPasswords();
  if (name === 'activity') loadActivity();
}
DASH_TABS.forEach((t) => $(`dtab-${t}`).addEventListener('click', () => showPane(t)));

/* ── view switching ─────────────────────────────── */

function showAuth() {
  hide($('view-boot')); show($('view-auth')); hide($('view-dash'));
  // always land on the SIGN-IN tab — after logout the register tab must not linger
  $('tab-in').classList.add('active'); $('tab-up').classList.remove('active');
  show($('form-in')); hide($('form-up')); clearAuthMsgs();
}
function showDash() { hide($('view-auth')); hide($('view-boot')); show($('view-dash')); refreshMe(); }

/* ── boot ───────────────────────────────────────── */

(async function boot() {
  const me = await api('/api/auth/me').catch(() => null);
  if (me && !me.error) {
    showDash();
  } else {
    showAuth();
  }
})();

/* ── tabs ───────────────────────────────────────── */

$('tab-in').addEventListener('click', () => {
  $('tab-in').classList.add('active'); $('tab-up').classList.remove('active');
  show($('form-in')); hide($('form-up')); clearAuthMsgs();
});
$('tab-up').addEventListener('click', () => {
  $('tab-up').classList.add('active'); $('tab-in').classList.remove('active');
  show($('form-up')); hide($('form-in')); clearAuthMsgs();
});

/* ── sign in (password → verifier) ──────────────── */

$('form-in').addEventListener('submit', async (e) => {
  e.preventDefault(); clearAuthMsgs();
  authStatus('Deriving keys on this device…');
  try {
    const email = $('in-email').value.trim().toLowerCase();
    const kdf = await api(`/api/auth/kdf-params?email=${encodeURIComponent(email)}`).catch(() => ({ kdf: DEFAULT_KDF }));
    const salt = kdf.kdf_salt_b64;
    if (!salt) throw new Error('Cannot look up this account right now.');
    const password = $('in-pass').value;
    const { verifier, kek } = await deriveCredentials(password, salt, kdf.kdf ?? DEFAULT_KDF);
    hide($('auth-status'));
    const r = await api('/api/auth/login', { body: { email, verifier_b64: bytesToB64(verifier) } });
    if (r.ok) {
      // unwrap the vault key on this device (memory only)
      vaultKey = r.user?.wrapped_vault_key_b64
        ? await unwrapVaultKey(b64ToBytes(r.user.wrapped_vault_key_b64), r.user.vault_nonce_b64, kek).catch(() => null)
        : null;
      showDash();
    }
  } catch (err) {
    hide($('auth-status'));
    authError(err.message);
  }
});

/* ── create account ─────────────────────────────── */

$('form-up').addEventListener('submit', async (e) => {
  e.preventDefault(); clearAuthMsgs();
  const btn = $('up-submit'); btn.disabled = true;
  authStatus('Generating your vault key on this device…');
  try {
    const email = $('up-email').value.trim().toLowerCase();
    const username = $('up-username').value.trim().toLowerCase();
    const password = $('up-pass').value;
    const saltB64 = bytesToB64(crypto.getRandomValues(new Uint8Array(16)));
    const { verifier, kek } = await deriveCredentials(password, saltB64, DEFAULT_KDF);
    const freshVaultKey = generateVaultKey();
    const { wrapped, nonce } = await wrapVaultKey(freshVaultKey, kek);
    hide($('auth-status'));
    authStatus('Creating your Aegis ID…');
    const r = await api('/api/auth/register', {
      body: {
        email,
        username,
        kdf_salt_b64: saltB64,
        verifier_b64: bytesToB64(verifier),
        wrapped_vault_key_b64: bytesToB64(wrapped),
        vault_nonce_b64: bytesToB64(nonce),
        kdf: DEFAULT_KDF,
      },
    });
    if (r.ok) {
      vaultKey = freshVaultKey; // the new vault key is already in this tab's memory
      showDash();
    }
  } catch (err) {
    hide($('auth-status'));
    authError(err.message);
  } finally {
    btn.disabled = false;
  }
});

/* ── passkey sign-in ────────────────────────────── */

$('passkey-btn').addEventListener('click', async () => {
  clearAuthMsgs();
  try {
    const email = $('in-email').value.trim().toLowerCase() || undefined;
    const { options, challenge_id } = await api('/api/auth/passkey/start', { body: { email: email || null } });
    const assertion = await navigator.credentials.get({ publicKey: toRequestOptions(options) });
    const r = await api('/api/auth/passkey/finish', { body: { challenge_id, response: serializeAssertion(assertion) } });
    if (r.ok) showDash();
  } catch (err) {
    authError(err.name === 'NotAllowedError' ? 'Passkey cancelled or not available.' : err.message);
  }
});

/* ── dashboard ──────────────────────────────────── */

async function refreshMe() {
  // every refresh re-shimmers the header until /api/auth/me answers —
  // the stale "?"/"…" glyphs are gone
  const av = $('avatar');
  av.classList.add('sk', 'sk-avatar');
  av.textContent = '';
  av.style.backgroundImage = 'none';
  $('who-box').setAttribute('aria-busy', 'true');
  $('who-name').innerHTML = '<span class="sk sk-line" style="width:min(220px, 58vw)"></span>';
  $('who-email').innerHTML = '<span class="sk sk-line sk-sub" style="width:min(260px, 68vw)"></span>';
  $('who-flags').innerHTML = '';
  try {
    const me = await api('/api/auth/me');
    if (!me || me.error) return showAuth();
    renderMe(me);
    refreshProfile();
    refreshPasskeys();
    refreshConnections();
  } catch {
    showAuth();
  }
}

function renderMe(me) {
  $('avatar').classList.remove('sk', 'sk-avatar');
  $('who-box').setAttribute('aria-busy', 'false');
  const letter = (me.display_name || me.username || me.email || '?').trim()[0]?.toUpperCase() ?? '?';
  avatarStyle(me.avatar_url, letter);
  $('who-name').textContent = me.display_name || me.username || me.email;
  $('who-email').textContent = me.email;
  const flags = [
    me.has_password !== false ? ['password account', 'ok'] : null,
    me.sync_linked ? ['sync connected', 'ok'] : ['connect: sign in with password once'],
  ].filter(Boolean);
  $('who-flags').innerHTML = flags.map(([t, c]) => `<span class="flag ${c ?? ''}">${t}</span>`).join('');
}

async function refreshProfile() {
  const p = await api('/api/account/profile').catch(() => ({}));
  if (p.identity) {
    $('pf-display').value = p.identity.display_name ?? '';
    renderAvatarPreview(p.identity.avatar_url);
    $('public-line').textContent = p.public_profile
      ? `Public profile @${p.public_profile.username}: avatar ${p.public_profile.avatar_url ? 'set' : 'unset'} (source: ${p.public_profile.source})`
      : '';
  }
}

/* ── avatar upload (stored on the account, never a picture link) ──
   The picker accepts a click (file dialog) or a drag-and-drop, square-crops
   and downsizes the picture ON THIS DEVICE to a 256 px JPEG that fits the
   D1 budget, then POST /api/account/avatar stores the bytes against the
   account and links the identity's avatar_url to /api/avatar/<username>. */

function renderAvatarPreview(url) {
  const el = $('avatar-preview');
  el.style.backgroundImage = url ? `url("${url.replace(/"/g, '%22')}")` : 'none';
  el.classList.toggle('filled', Boolean(url));
  $('avatar-remove').classList.toggle('hidden', !url);
}

const AVATAR_MAX_B64 = 80000; // must match the server cap in account/avatar.js

async function fileToSquareJpeg(file) {
  const square = 256;
  let width, height, draw;
  if ('createImageBitmap' in window) {
    const bmp = await createImageBitmap(file, { imageOrientation: 'from-image' });
    width = bmp.width; height = bmp.height;
    draw = (ctx, sx, sy, side, out) => ctx.drawImage(bmp, sx, sy, side, side, 0, 0, out, out);
  } else {
    const url = URL.createObjectURL(file);
    const img = await new Promise((res, rej) => {
      const el = new Image();
      el.onload = () => res(el); el.onerror = rej; el.src = url;
    });
    width = img.naturalWidth; height = img.naturalHeight;
    draw = (ctx, sx, sy, side, out) => ctx.drawImage(img, sx, sy, side, side, 0, 0, out, out);
    URL.revokeObjectURL(url);
  }
  const side = Math.min(width, height);
  if (!side) throw new Error('That file has no pixels — try another picture.');
  const sx = (width - side) / 2, sy = (height - side) / 2;
  const out = Math.min(square, Math.max(64, side));
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = out;
  const ctx = canvas.getContext('2d');
  draw(ctx, sx, sy, side, out);
  // step the quality down until the base64 fits the budget (usually 8–15 KB)
  for (let q = 0.85; q >= 0.45; q -= 0.1) {
    const blob = await new Promise((res) => canvas.toBlob(res, 'image/jpeg', q));
    if (!blob) continue;
    const b64 = bytesToB64(new Uint8Array(await blob.arrayBuffer()));
    if (b64.length <= AVATAR_MAX_B64 || q - 0.1 < 0.45) return { data_b64: b64, mime: 'image/jpeg' };
  }
  throw new Error('Could not encode that picture.');
}

async function uploadAvatar(file) {
  if (!file) return;
  if (!/^image\/(jpeg|png|webp)$/.test(file.type)) {
    alert('That file is not a JPG, PNG or WebP picture.');
    return;
  }
  const note = $('avatar-note');
  note.textContent = 'Processing…';
  try {
    const payload = await fileToSquareJpeg(file);
    note.textContent = 'Uploading…';
    const r = await api('/api/account/avatar', { method: 'PUT', body: payload });
    if (r.ok) {
      renderAvatarPreview(r.avatar_url);
      note.textContent = 'Uploaded — linked to your account.';
      refreshMe();
    }
  } catch (err) {
    note.textContent = 'JPG, PNG or WebP — square-cropped on this device';
    alert(err.message);
  }
}

$('avatar-browse').addEventListener('click', () => $('avatar-file').click());
$('avatar-picker').addEventListener('click', (e) => {
  if (e.target.closest('button')) return; // the buttons drive themselves
  $('avatar-file').click();
});
$('avatar-picker').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('avatar-file').click(); }
});
$('avatar-file').addEventListener('change', () => {
  uploadAvatar($('avatar-file').files[0]);
  $('avatar-file').value = ''; // allow re-choosing the same file
});
for (const type of ['dragenter', 'dragover']) {
  $('avatar-picker').addEventListener(type, (e) => { e.preventDefault(); $('avatar-picker').classList.add('drag'); });
}
for (const type of ['dragleave', 'drop']) {
  $('avatar-picker').addEventListener(type, (e) => { e.preventDefault(); $('avatar-picker').classList.remove('drag'); });
}
$('avatar-picker').addEventListener('drop', (e) => {
  uploadAvatar(e.dataTransfer?.files?.[0]);
});
$('avatar-remove').addEventListener('click', async () => {
  try {
    await api('/api/account/avatar', { method: 'DELETE' });
    renderAvatarPreview(null);
    $('avatar-note').textContent = 'JPG, PNG or WebP — square-cropped on this device';
    refreshMe();
  } catch (err) { alert(err.message); }
});

$('form-profile').addEventListener('submit', async (e) => {
  e.preventDefault();
  const btn = e.target.querySelector('button[type="submit"]');
  btn.disabled = true; btn.textContent = 'Saving…';
  try {
    // display name only — the avatar rides its own upload endpoint
    const r = await api('/api/account/profile', { method: 'PUT', body: { display_name: $('pf-display').value } });
    if (r.ok) refreshMe();
  } catch (err) { alert(err.message); }
  finally { btn.disabled = false; btn.textContent = 'Save profile'; }
});

/* passkeys */

async function refreshPasskeys() {
  $('pk-count').innerHTML = '<span class="sk sk-line sk-sub" style="width:110px"></span>';
  $('pk-list').innerHTML = skRows(2);
  const list = await api('/api/passkeys').catch(() => ({ passkeys: [] }));
  $('pk-count').textContent = `${list.passkeys.length} registered`;
  $('pk-list').innerHTML = list.passkeys
    .map((p) => `<li><span>${p.device ?? p.id.slice(0, 10)}… <span class="dim">· ${new Date(p.created_at * 1000).toLocaleDateString()}</span></span>
      <button class="btn ghost small" data-del-pk="${p.id}">Remove</button></li>`)
    .join('');
  $('pk-list').querySelectorAll('[data-del-pk]').forEach((b) =>
    b.addEventListener('click', async () => {
      await api(`/api/passkeys?id=${encodeURIComponent(b.dataset.delPk)}`, { method: 'DELETE' });
      refreshPasskeys();
    }));
}

$('pk-add').addEventListener('click', async () => {
  try {
    const { options, challenge_id } = await api('/api/passkeys/register-start', { method: 'POST' });
    const attestation = await navigator.credentials.create({ publicKey: toCreationOptions(options) });
    const r = await api('/api/passkeys/register-finish', { method: 'POST', body: { challenge_id, response: serializeCreation(attestation) } });
    if (r.ok) refreshPasskeys();
  } catch (err) { alert(err.name === 'NotAllowedError' ? 'Passkey cancelled.' : err.message); }
});

/* password change */

$('pw-toggle').addEventListener('click', () => $('form-pw').classList.toggle('hidden'));

$('form-pw').addEventListener('submit', async (e) => {
  e.preventDefault();
  try {
    const oldPw = $('pw-old').value;
    const newPw = $('pw-new').value;
    const kdf = await api(`/api/auth/kdf-params?email=${encodeURIComponent($('who-email').textContent)}`).catch(() => ({ kdf: DEFAULT_KDF }));
    const oldCred = await deriveCredentials(oldPw, kdf.kdf_salt_b64, kdf.kdf ?? DEFAULT_KDF);
    const newSaltB64 = bytesToB64(crypto.getRandomValues(new Uint8Array(16)));
    const newCred = await deriveCredentials(newPw, newSaltB64, DEFAULT_KDF);
    // Sign in with the OLD verifier to receive the wrapped vault key, unwrap
    // it on this device, and re-wrap it under the NEW credentials — so every
    // other device can still decrypt the synced data with the new password.
    const me = await api('/api/auth/me');
    const login = await api('/api/auth/login', { body: { email: me.email, verifier_b64: bytesToB64(oldCred.verifier) } });
    vaultKey = await unwrapVaultKey(b64ToBytes(login.user.wrapped_vault_key_b64), login.user.vault_nonce_b64, oldCred.kek); // same key, re-held (it gets re-wrapped under the new KEK below)
    const rewrapped = await wrapVaultKey(vaultKey, newCred.kek);
    const r = await api('/api/account/password', {
      body: {
        old_verifier_b64: bytesToB64(oldCred.verifier),
        new_verifier_b64: bytesToB64(newCred.verifier),
        kdf_salt_b64: newSaltB64,
        kdf: DEFAULT_KDF,
        wrapped_vault_key_b64: bytesToB64(rewrapped.wrapped),
        vault_nonce_b64: bytesToB64(rewrapped.nonce),
      },
    });
    if (r.ok) {
      $('form-pw').classList.add('hidden');
      refreshMe();
      alert('Password updated. Other devices must sign in again.');
    }
  } catch (err) { alert(err.message); }
});

/* connections */

async function refreshConnections() {
  $('conn-wrap').innerHTML = ['Browser sync', 'AEGIS OS sync', 'Portal (web)']
    .map((t) => `<div class="tgroup"><h4>${t}</h4><ul>${skRows(2, 30)}</ul></div>`)
    .join('');
  const c = await api('/api/account/connections').catch(() => null);
  if (!c) return;
  const group = (title, items, fmt) => `
    <div class="tgroup"><h4>${title}</h4><ul>
      ${items.length ? items.map(fmt).join('') : '<li class="dim">None yet</li>'}
    </ul></div>`;
  $('conn-wrap').innerHTML = [
    group('Browser sync', c.browser ?? [], (d) => `<li><span>${d.name}</span><span class="dim">${d.platform}${d.current ? ' <span class="cur">this</span>' : ''}</span></li>`),
    group('AEGIS OS sync', c.os ?? [], (d) => `<li><span>${d.name}</span><span class="dim">${d.platform}${d.current ? ' <span class="cur">this</span>' : ''}</span></li>`),
    group('Portal (web)', c.portal ?? [], (d) => `<li><span>${new Date(d.created_at * 1000).toLocaleDateString()}</span><span class="dim">${d.current ? '<span class="cur">this session</span>' : ''}</span></li>`),
  ].join('');
}

/* logout + delete */

$('logout').addEventListener('click', async () => {
  await api('/api/auth/logout', { method: 'POST' });
  showAuth();
});

$('del-toggle').addEventListener('click', () => $('form-del').classList.toggle('hidden'));

$('form-del').addEventListener('submit', async (e) => {
  e.preventDefault();
  if (!confirm('Delete your Aegis ID and ALL synced data? This cannot be undone.')) return;
  try {
    const body = {};
    if ($('del-pass').value) {
      const kdf = await api(`/api/auth/kdf-params?email=${encodeURIComponent($('who-email').textContent)}`).catch(() => ({ kdf: DEFAULT_KDF }));
      const { verifier } = await deriveCredentials($('del-pass').value, kdf.kdf_salt_b64, kdf.kdf ?? DEFAULT_KDF);
      body.verifier_b64 = bytesToB64(verifier);
    }
    const r = await api('/api/account', { method: 'DELETE', body });
    if (r.ok) showAuth();
  } catch (err) { alert(err.message); }
});

/* ── passwords view (client-side decryption) ────── */

function fmtTime(sec) {
  return sec ? new Date(sec * 1000).toLocaleString() : '';
}

async function loadPasswords() {
  const msg = $('vault-msg');
  const list = $('pw-items');
  $('pw-count').textContent = '';
  if (!vaultKey) {
    list.innerHTML = '';
    $('form-unlock').classList.remove('hidden');
    msg.textContent = 'Locked — enter your Aegis ID password to decrypt on this device.';
    msg.classList.remove('hidden');
    return;
  }
  $('form-unlock').classList.add('hidden');
  msg.classList.add('hidden');
  // fetch + per-item decryption can take a moment: shimmer while it works
  list.innerHTML = skRows(3);
  let data;
  try {
    data = await api('/api/vault/items?types=password');
  } catch (err) {
    list.innerHTML = '';
    msg.textContent = err.status === 409
      ? 'No browser sync session yet — sign in with your password once to connect.'
      : `Could not load the vault: ${err.message}`;
    msg.classList.remove('hidden');
    return;
  }
  list.innerHTML = '';
  const rows = (data.items ?? []).filter((r) => !r.deleted);
  let shown = 0;
  for (const row of rows) {
    let plain = null;
    try { plain = await decryptItem(vaultKey, row); } catch { /* wrong key or foreign item */ }
    const li = document.createElement('li');
    li.className = 'pw-item';
    if (!plain || typeof plain !== 'object') {
      li.innerHTML = `<span><b>${escapeHtml(row.item_key)}</b> <span class="dim">· encrypted for another device/key</span></span>`;
    } else {
      shown += 1;
      const title = plain.title || plain.url || plain.host || row.item_key;
      const meta = [plain.url || plain.host, plain.username, plain.login].filter(Boolean).map(escapeHtml);
      const secretFields = Object.entries(plain).filter(([k]) => /pass|secret|token|otp/i.test(k));
      const secretHtml = secretFields.map(([k, v]) => `
        <div class="pw-secret"><span class="dim">${escapeHtml(k)}:</span>
          <code data-masked="${escapeHtml(String(v ?? ''))}">••••••••••••</code>
          <button class="btn ghost tiny" data-reveal>reveal</button>
          <button class="btn ghost tiny" data-copy="${escapeHtml(k)}">copy</button>
        </div>`).join('');
      li.innerHTML = `<div class="pw-head"><b>${escapeHtml(String(title))}</b>
          <span class="dim small">· ${fmtTime(row.updated_at)}</span></div>
        ${meta.length ? `<div class="dim small">${meta.join(' · ')}</div>` : ''}
        ${secretHtml}`;
      li.querySelectorAll('[data-reveal]').forEach((b) =>
        b.addEventListener('click', () => {
          const code = li.querySelector('code[data-masked]');
          if (code.dataset.shown === '1') {
            code.textContent = '••••••••••••'; code.dataset.shown = '0'; b.textContent = 'reveal';
          } else {
            code.textContent = code.dataset.masked; code.dataset.shown = '1'; b.textContent = 'hide';
          }
        }));
      li.querySelectorAll('[data-copy]').forEach((b) =>
        b.addEventListener('click', async () => {
          const k = b.dataset.copy;
          const v = secretFields.find(([sk]) => sk === k)?.[1] ?? '';
          await navigator.clipboard.writeText(String(v ?? '')).catch(() => {});
          b.textContent = 'copied';
          setTimeout(() => { b.textContent = 'copy'; }, 1200);
        }));
    }
    list.appendChild(li);
  }
  $('pw-count').textContent = rows.length ? `${shown} of ${rows.length} items decrypted on this device` : 'No passwords synced yet — save one in Aegis Browser and it appears here encrypted.';
}

function escapeHtml(str) {
  return String(str).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');
}

/* unlock: a fresh password sign-in just to re-derive the KEK client-side */
$('form-unlock').addEventListener('submit', async (e) => {
  e.preventDefault();
  const msg = $('vault-msg');
  const btn = e.target.querySelector('button[type="submit"]');
  btn.disabled = true; btn.textContent = 'Unlocking…'; // KDF derivation + round trip
  try {
    const email = $('who-email').textContent.trim();
    const kdf = await api(`/api/auth/kdf-params?email=${encodeURIComponent(email)}`).catch(() => ({ kdf: DEFAULT_KDF }));
    const { verifier, kek } = await deriveCredentials($('unlock-pass').value, kdf.kdf_salt_b64, kdf.kdf ?? DEFAULT_KDF);
    const r = await api('/api/auth/login', { body: { email, verifier_b64: bytesToB64(verifier) } });
    if (!r.ok) throw new Error(r.error?.message ?? 'Wrong password.');
    vaultKey = r.user?.wrapped_vault_key_b64
      ? await unwrapVaultKey(b64ToBytes(r.user.wrapped_vault_key_b64), r.user.vault_nonce_b64, kek).catch(() => null)
      : null;
    loadPasswords();
  } catch (err) {
    msg.textContent = err.message;
    msg.classList.remove('hidden');
  } finally {
    btn.disabled = false; btn.textContent = 'Unlock';
  }
});

/* ── login activity view ────────────────────────── */

async function loadActivity() {
  const sessions = $('act-sessions');
  const browser = $('act-browser');
  const os = $('act-os');
  sessions.innerHTML = skRows(2);
  browser.innerHTML = skRows(2);
  os.innerHTML = skRows(2);
  const conn = await api('/api/account/connections').catch(() => null);
  if (!conn) {
    sessions.innerHTML = '<li class="dim">Could not load activity.</li>';
    browser.innerHTML = '<li class="dim">—</li>';
    os.innerHTML = '<li class="dim">—</li>';
    return;
  }
  const currentId = conn.portal?.find((p) => p.current)?.id;
  sessions.innerHTML = (conn.portal ?? []).map((p) => `
    <li><span><b>${p.current ? 'This session' : `Session #${p.id}`}</b>
      <span class="dim small">· ${fmtTime(p.created_at)} → last seen ${fmtTime(p.last_seen_at)}</span>
      ${p.user_agent ? `<div class="dim small">${escapeHtml(String(p.user_agent).slice(0, 90))}</div>` : ''}</span>
      <button class="btn ghost small" data-revoke="${p.id}">${p.current ? 'Sign out' : 'Revoke'}</button></li>`).join('');
  sessions.querySelectorAll('[data-revoke]').forEach((b) =>
    b.addEventListener('click', async () => {
      await api(`/api/sessions/${b.dataset.revoke}`, { method: 'DELETE' }).catch(() => {});
      if (String(currentId) === b.dataset.revoke) { location.reload(); return; }
      loadActivity();
    }));
  browser.innerHTML = (conn.browser ?? []).length
    ? conn.browser.map((d) => `<li><span><b>${escapeHtml(d.name ?? d.id)}</b> <span class="dim small">· ${escapeHtml(d.platform ?? '')} · seen ${fmtTime(d.last_seen_at)}</span></span>${d.current ? '<span class="cur">current</span>' : ''}</li>`).join('')
    : '<li class="dim">No browser devices connected yet.</li>';
  os.innerHTML = (conn.os ?? []).length
    ? conn.os.map((d) => `<li><span><b>${escapeHtml(d.name ?? d.id)}</b> <span class="dim small">· ${escapeHtml(d.platform ?? '')} · seen ${fmtTime(d.last_seen_at)}</span></span>${d.current ? '<span class="cur">current</span>' : ''}</li>`).join('')
    : '<li class="dim">No OS devices connected yet.</li>';
}
