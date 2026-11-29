import { ApiError, errResponse, json } from '../../lib/json.js';
import { requireSession } from '../../lib/session.js';
import { primaryApi, withBackend } from '../../lib/backends.js';

/**
 * GET /api/vault/items?types=password — the account's sync items AS
 * CIPHERTEXT. The portal server holds no vault key (zero-knowledge holds):
 * rows are pulled from the primary backend and passed through untouched;
 * decryption happens in the browser with the key unwrapped client-side
 * from the password. Passkey-only sessions have no KEK and get a 409 —
 * the page shows the unlock form instead.
 */
export async function onRequestGet({ request, env }) {
  try {
    const session = await requireSession(env, request);
    const allowed = ['password', 'autofill'];
    const types = (new URL(request.url).searchParams.get('types') ?? 'password')
      .split(',')
      .map((t) => t.trim())
      .filter((t) => allowed.includes(t));

    const items = [];
    let cursor = 0;
    for (let page = 0; page < 20; page++) {
      const data = await withBackend(env, session, 'primary', (token) =>
        fetch(
          `${primaryApi(env)}/v1/sync/pull?cursor=${cursor}${types.length ? `&types=${types.join(',')}` : ''}`,
          { headers: { Authorization: `Bearer ${token}` } },
        ).then(async (r) => {
          const body = await r.json().catch(() => ({}));
          if (!r.ok) throw new ApiError(r.status, body?.error?.code ?? 'backend_error', body?.error?.message ?? 'Could not read the vault');
          return body;
        }),
      );
      items.push(...(data.items ?? []));
      if (!data.has_more || data.next_cursor == null) break;
      cursor = data.next_cursor;
    }
    return json({ items });
  } catch (e) {
    return errResponse(e);
  }
}
