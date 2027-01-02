import { json } from '../../lib/json.js';

// GET /api/avatar/<username> — serves the account's uploaded avatar picture.
// Public (the OS backend's public identity endpoint already exposes the URL),
// cacheable: the URL carries ?v=<updated_at>, so every upload bumps the
// bust parameter and the cache can be aggressive.

export async function onRequestGet({ params, env }) {
  const username = String(params.username ?? '');
  if (!/^[a-z0-9_-]{3,24}$/i.test(username)) {
    return json({ error: { code: 'invalid_request', message: 'Bad username' } }, 400);
  }
  const row = await env.IDDB.prepare(
    'SELECT mime, data_b64, updated_at FROM avatars WHERE username = ? ORDER BY updated_at DESC LIMIT 1',
  ).bind(username.toLowerCase()).first();
  if (!row) {
    return json({ error: { code: 'not_found', message: 'No avatar for this account' } }, 404);
  }
  const bin = atob(row.data_b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new Response(bytes, {
    status: 200,
    headers: {
      'Content-Type': row.mime ?? 'image/jpeg',
      'Cache-Control': 'public, max-age=86400',
      ETag: `"a${row.updated_at}"`,
      'X-Content-Type-Options': 'nosniff',
    },
  });
}
