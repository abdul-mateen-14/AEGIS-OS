// Per-user refresh-token storage for the portal's web device.
//
// Password sign-in paths persist the refresh tokens minted at that moment
// (the verifier only exists client-side), so a later PASSKEY login — which
// has no verifier — can still mint sessions from the stored tokens.
// Rotation: withBackend persists rotated tokens on every call.

export async function saveLinkedTokens(env, userId, email, primaryRefresh, osRefresh) {
  await env.IDDB.prepare(
    'INSERT INTO linked_tokens (user_id, email, primary_refresh, os_refresh, updated_at) VALUES (?, ?, ?, ?, ?) ON CONFLICT(user_id) DO UPDATE SET email = excluded.email, primary_refresh = excluded.primary_refresh, os_refresh = COALESCE(excluded.os_refresh, linked_tokens.os_refresh), updated_at = excluded.updated_at',
  )
    .bind(userId, email, primaryRefresh, osRefresh ?? null, Math.floor(Date.now() / 1000))
    .run();
}
