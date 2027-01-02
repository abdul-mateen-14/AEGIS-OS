import { ApiError, errResponse, json, readJson } from '../../lib/json.js';
import { destroyCookie, requireSession } from '../../lib/session.js';
import { deleteOnOs, deleteOnPrimary, loginOs, loginPrimary, withBackend } from '../../lib/backends.js';


/**
 * DELETE /api/account — deletes the WHOLE identity:
 *   primary backend account (browser + everything, via its delete endpoint,
 *   which requires the verifier) + OS data (aegis-sync-os) + portal rows.
 * The client must send the verifier (derived from the password on-device).
 */
export async function onRequestDelete({ request, env }) {
  try {
    const session = await requireSession(env, request);
    const realUserId = session.user_id;

    const body = await readJson(request).catch(() => ({}));
    const verifier = typeof body.verifier_b64 === 'string' && body.verifier_b64 ? body.verifier_b64 : null;
    if (!verifier) throw new ApiError(403, 'verifier_required', 'Confirm with your account password to delete.');

    // Hydrate the session from linked_tokens if this session lacks them.
    for (const col of ['primary_refresh', 'os_refresh']) {
      if (!session[col]) {
        const lt = await env.IDDB.prepare(`SELECT ${col} AS t FROM linked_tokens WHERE user_id = ?`).bind(session.user_id).first();
        if (lt?.t) session[col] = lt.t;
      }
    }

    if (realUserId && verifier) {
      // withBackend mints an ACCESS token from the stored refresh (rotating
      // it) — a raw refresh token as Bearer would be rejected by the backend.
      // If every stored refresh is dead (rotated away elsewhere), the verifier
      // itself is proof of identity: fall back to a fresh backend login.
      try {
        await withBackend(env, session, 'primary', (token) => deleteOnPrimary(env, verifier, token));
      } catch (e) {
        if (!(e instanceof ApiError && e.status === 401)) throw e;
        const fresh = await loginPrimary(env, verifier, session.email);
        await deleteOnPrimary(env, verifier, fresh.access_token);
      }
    }
    if (realUserId && (session.os_refresh || verifier)) {
      await withBackend(env, session, 'os', (token) => deleteOnOs(env, token)).catch(async (e) => {
        if (verifier) {
          const fresh = await loginOs(env, verifier, session.email);
          await deleteOnOs(env, fresh.access_token).catch(() => {});
        }
      });
    }

    // Portal rows: sessions, passkeys, linked tokens — and the stored avatar
    // picture (avatars.user_id is the account's id; the picture is account
    // data, it must not outlive the account).
    await env.IDDB.batch([
      env.IDDB.prepare('DELETE FROM portal_sessions WHERE user_id = ? OR email = ?').bind(realUserId ?? session.user_id, session.email),
      env.IDDB.prepare('DELETE FROM passkeys WHERE user_id = ? OR email = ?').bind(realUserId ?? session.user_id, session.email),
      env.IDDB.prepare('DELETE FROM linked_tokens WHERE user_id = ? OR email = ?').bind(realUserId ?? session.user_id, session.email),
      env.IDDB.prepare('DELETE FROM avatars WHERE user_id = ?').bind(realUserId ?? session.user_id),
    ]);

    return json({ ok: true }, 200, { 'Set-Cookie': destroyCookie() });
  } catch (e) {
    return errResponse(e);
  }
}

