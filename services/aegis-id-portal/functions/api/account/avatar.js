import { ApiError, errResponse, json, readJson } from '../../lib/json.js';
import { requireSession } from '../../lib/session.js';
import { osIdentity, osPutIdentity, withBackend } from '../../lib/backends.js';

// The avatar UPLOAD system: the picture itself is stored on the portal's own
// D1 (the `avatars` table, keyed by the account's user id) and served at
// /api/avatar/<username> — the account's identity row then carries that URL
// (an https URL inside the 512-char contract of the OS backend), so the
// avatar is LINKED TO THE ACCOUNT everywhere (browser, OS card, portal)
// without the user ever pasting a picture link.
//
// Budget: D1 caps one bound parameter at 100 KB; the client ships a square
// 256 px JPEG that usually lands at 8–15 KB of base64. 80 000 chars of
// base64 (~60 KB binary) is the hard server cap.

const MAX_B64 = 80_000;
const MIMES = new Set(['image/jpeg', 'image/png', 'image/webp']);

const B64_RE = /^[A-Za-z0-9+/]+={0,2}$/;

function avatarOrigin(env, request) {
  const configured = env.APP_ORIGIN ?? '';
  if (configured) return configured.replace(/\/+$/, '');
  return new URL(request.url).origin;
}

function decode(b64) {
  if (typeof b64 !== 'string' || !B64_RE.test(b64)) {
    throw new ApiError(400, 'invalid_request', 'Field "data_b64" must be base64');
  }
  if (b64.length > MAX_B64) {
    throw new ApiError(413, 'payload_too_large', `Avatar is too large: ${b64.length} base64 chars (cap ${MAX_B64})`);
  }
  const bin = atob(b64);
  if (bin.length < 64) throw new ApiError(400, 'invalid_request', 'Avatar is too small to be a picture');
  return bin.length;
}

/** PUT /api/account/avatar — { data_b64, mime }: store + link to the account. */
export async function onRequestPut({ request, env }) {
  try {
    const session = await requireSession(env, request);
    if (!session.os_refresh) {
      throw new ApiError(409, 'no_sync_session', 'Sign in with the password once to manage the OS profile.');
    }
    const body = await readJson(request, 256 * 1024);
    if (!MIMES.has(body.mime)) {
      throw new ApiError(400, 'invalid_request', 'Field "mime" must be image/jpeg, image/png or image/webp');
    }
    const bytes = decode(body.data_b64);

    // the public serving route is keyed by username — read it from the OS identity
    const identity = await withBackend(env, session, 'os', (token) => osIdentity(env, token));
    const username = identity?.username;
    if (!username) {
      throw new ApiError(409, 'no_username', 'This account has no OS username yet; set one via the profile first.');
    }

    const now = Math.floor(Date.now() / 1000);
    await env.IDDB.prepare(
      `INSERT INTO avatars (user_id, username, mime, data_b64, updated_at)
       VALUES (?, ?, ?, ?, ?)
       ON CONFLICT(user_id) DO UPDATE SET
         username = excluded.username,
         mime = excluded.mime,
         data_b64 = excluded.data_b64,
         updated_at = excluded.updated_at`,
    ).bind(session.user_id, username, body.mime, body.data_b64, now).run();

    const url = `${avatarOrigin(env, request)}/api/avatar/${encodeURIComponent(username)}?v=${now}`;
    const updated = await withBackend(env, session, 'os', (token) =>
      osPutIdentity(env, token, { avatar_url: url }));
    return json({
      ok: true,
      avatar_url: url,
      bytes,
      identity: { username: updated.username, avatar_url: updated.avatar_url, display_name: updated.display_name },
    });
  } catch (e) {
    return errResponse(e);
  }
}

/** DELETE /api/account/avatar — drop the stored picture and clear the link. */
export async function onRequestDelete({ request, env }) {
  try {
    const session = await requireSession(env, request);
    if (!session.os_refresh) {
      throw new ApiError(409, 'no_sync_session', 'Sign in with the password once to manage the OS profile.');
    }
    await env.IDDB.prepare('DELETE FROM avatars WHERE user_id = ?').bind(session.user_id).run();
    await withBackend(env, session, 'os', (token) => osPutIdentity(env, token, { avatar_url: null }));
    return json({ ok: true });
  } catch (e) {
    return errResponse(e);
  }
}
