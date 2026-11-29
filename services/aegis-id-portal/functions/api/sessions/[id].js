import { ApiError, errResponse, json } from '../../lib/json.js';
import { requireSession } from '../../lib/session.js';

/**
 * DELETE /api/sessions/:id — revoke one of YOUR portal sessions (the login
 * activity view). Revoking the current session acts as a hard sign-out.
 */
export async function onRequestDelete({ request, env, params }) {
  try {
    const session = await requireSession(env, request);
    const id = Number.parseInt(params.id, 10);
    if (!Number.isInteger(id)) throw new ApiError(400, 'invalid_request', 'Bad session id');
    const row = await env.IDDB.prepare(
      'SELECT id FROM portal_sessions WHERE id = ? AND (user_id = ? OR email = ?)',
    )
      .bind(id, session.user_id, session.email)
      .first();
    if (!row) throw new ApiError(404, 'not_found', 'No such session');
    await env.IDDB.prepare('DELETE FROM portal_sessions WHERE id = ?').bind(id).run();
    return json({ ok: true });
  } catch (e) {
    return errResponse(e);
  }
}
