// OS-owned identity field validation.
//
// Field ownership across the two backends:
//   email      — browser-owned (source of truth), reused read-only
//   username   — browser-owned (source of truth), reused read-only
//   avatar_url — OS-owned    (lives in OS identities, browser DB untouched)
//   display_name — OS-owned  (lives in OS identities, browser DB untouched)
//
// The username rules match the browser backend exactly, so one account id
// renders and resolves the same way on both sides.

import { ApiError } from './util.js';

export const OS_ITEM_TYPES = ['os-setting', 'os-profile', 'os-notes', 'os-keyring', 'os-island'];
export const VALID_PLATFORMS = ['android', 'windows', 'linux', 'macos', 'other'];

/** Validates + normalizes a username; same rules as the browser backend. */
export function normalizeUsername(raw) {
  const username = String(raw ?? '').trim().toLowerCase();
  if (!/^[a-z0-9_-]{3,24}$/.test(username)) {
    throw new ApiError(400, 'invalid_request', 'Field "username" must be 3-24 chars: a-z 0-9 _ -');
  }
  return username;
}

/**
 * Deterministic fallback username derived from the account email.
 *
 * WHY: the primary backend's users.username is nullable (and its register
 * endpoint currently drops the field entirely), yet the whole OS identity
 * surface is keyed on username — /api/avatar/<username> on the portal, the
 * public /v1/os/identity/:username route, the Aegis ID card. A NULL username
 * made the avatar upload permanently 409 for every newer account.
 *
 * Derived from the email local-part so the value is STABLE across logins;
 * invalid characters are stripped, short/empty local-parts are padded from
 * the user id, and the caller resolves collisions with a user-id suffix
 * (usernameFor in index.js). An explicit browser username ALWAYS wins.
 */
export function deriveUsernameBase(email, userId) {
  const local = String(email ?? '').split('@')[0].toLowerCase().replace(/[^a-z0-9_-]/g, '');
  const idChars = String(userId ?? '').toLowerCase().replace(/[^a-z0-9]/g, '');
  let base = local;
  if (base.length < 3) base = `${base}user${idChars.slice(0, 8)}`;
  if (base.length < 3) base = `user${idChars.slice(0, 12)}`;
  if (base.length > 24) base = base.slice(0, 24).replace(/[_-]+$/, '');
  if (base.length < 3) base = `user${idChars.slice(0, 12)}`.slice(0, 24);
  return base;
}

/**
 * The identities upsert used by PUT /v1/os/identity. INSERT backfills a
 * missing row; the ON CONFLICT branch updates ONLY the fields present in
 * the request body (+ updated_at), so field-absent = keep, field-null =
 * clear. Returned as (sql, bindCount) and UNIT-TESTED for placeholder
 * parity — D1 rejects a bind-count mismatch with a bare runtime error,
 * which shipped as "Internal server error" on every identity write.
 */
export function buildIdentityUpsert(hasAvatar, hasDisplay) {
  if (!hasAvatar && !hasDisplay) return null;
  const sets = [];
  if (hasAvatar) sets.push('avatar_url = ?');
  if (hasDisplay) sets.push('display_name = ?');
  sets.push('updated_at = ?');
  return {
    sql: `INSERT INTO identities (user_id, email, username, avatar_url, display_name, updated_at)
          VALUES (?, ?, ?, ?, ?, ?)
          ON CONFLICT(user_id) DO UPDATE SET ${sets.join(', ')}`,
    bindCount: 6 + sets.length,
  };
}

/**
 * Validates an OS avatar URL. OS-owned field: https only, no data:/blob:
 * URIs, bounded length — it is rendered by Aegis ID and the browser UI.
 */
export function validateAvatarUrl(raw) {
  if (raw === null || raw === undefined || raw === '') return null;
  if (typeof raw !== 'string') {
    throw new ApiError(400, 'invalid_request', 'Field "avatar_url" must be a string or null');
  }
  const url = raw.trim();
  if (url.length > 512) {
    throw new ApiError(400, 'invalid_request', 'Field "avatar_url" must be at most 512 chars');
  }
  if (!/^https:\/\//i.test(url)) {
    throw new ApiError(400, 'invalid_request', 'Field "avatar_url" must be an https:// URL (or null to clear)');
  }
  let parsed;
  try {
    parsed = new URL(url);
  } catch {
    throw new ApiError(400, 'invalid_request', 'Field "avatar_url" is not a valid URL');
  }
  if (parsed.username || parsed.password || parsed.protocol !== 'https:') {
    throw new ApiError(400, 'invalid_request', 'Field "avatar_url" must be a plain https:// URL');
  }
  return url;
}

/**
 * Validates a display name (OS-owned): trims, drops control characters,
 * caps at 64 chars. Empty string clears the field.
 */
export function validateDisplayName(raw) {
  if (raw === null || raw === undefined || raw === '') return null;
  if (typeof raw !== 'string') {
    throw new ApiError(400, 'invalid_request', 'Field "display_name" must be a string or null');
  }
  // eslint-disable-next-line no-control-regex
  const cleaned = raw.replace(/[\u0000-\u001f\u007f]/g, ' ').trim().replace(/\s+/g, ' ');
  if (cleaned.length === 0) return null;
  if (cleaned.length > 64) {
    throw new ApiError(400, 'invalid_request', 'Field "display_name" must be at most 64 chars');
  }
  return cleaned;
}
