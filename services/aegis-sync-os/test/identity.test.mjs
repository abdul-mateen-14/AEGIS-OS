// OS-owned identity field validation.
import test from 'node:test';
import assert from 'node:assert/strict';
import { buildIdentityUpsert, deriveUsernameBase, normalizeUsername, validateAvatarUrl, validateDisplayName, OS_ITEM_TYPES } from '../src/identity.js';
import { ApiError } from '../src/util.js';

test('username rules match the browser backend exactly', () => {
  assert.equal(normalizeUsername('  Alice_01 '), 'alice_01');
  assert.equal(normalizeUsername('a-b_c'), 'a-b_c');
  for (const bad of ['ab', 'x'.repeat(25), 'Has Space', 'héllo', 'a!b', '']) {
    assert.throws(() => normalizeUsername(bad), ApiError, bad);
  }
});

test('avatar_url accepts https only', () => {
  assert.equal(validateAvatarUrl('https://id.aegis.os/u/x.png'), 'https://id.aegis.os/u/x.png');
  assert.equal(validateAvatarUrl(null), null);
  assert.equal(validateAvatarUrl(''), null);
  assert.equal(validateAvatarUrl(undefined), null);
  for (const bad of ['http://aegis.os/x.png', 'data:image/png;base64,AAAA', 'blob:https://x/y', 'ftp://a/b', 'https://user:pw@a/b', 'not a url']) {
    assert.throws(() => validateAvatarUrl(bad), ApiError, bad);
  }
  assert.throws(() => validateAvatarUrl('https://a/' + 'x'.repeat(600)), ApiError);
});

test('display_name trims, strips control chars, caps at 64', () => {
  assert.equal(validateDisplayName('  Ada  Lovelace '), 'Ada Lovelace');
  assert.equal(validateDisplayName('a\tb\nc'), 'a b c');
  assert.equal(validateDisplayName(''), null);
  assert.throws(() => validateDisplayName('x'.repeat(65)), ApiError);
});

test('OS item types are disjoint from the browser set', () => {
  const browserTypes = ['bookmark', 'tab', 'setting', 'password', 'autofill'];
  for (const t of OS_ITEM_TYPES) {
    assert.ok(t.startsWith('os-'), t);
    assert.ok(!browserTypes.includes(t), t);
  }
});

test('identity upsert: placeholder/bind parity for every field shape', () => {
  for (const [a, d] of [[true, false], [false, true], [true, true]]) {
    const up = buildIdentityUpsert(a, d);
    assert.ok(up, `avatar=${a} display=${d}`);
    const placeholders = (up.sql.match(/\?/g) ?? []).length;
    assert.equal(placeholders, up.bindCount, `bind mismatch for avatar=${a} display=${d}: ${up.sql}`);
    assert.equal(placeholders, 6 + (a ? 1 : 0) + (d ? 1 : 0) + 1);
    assert.ok(up.sql.includes('ON CONFLICT(user_id) DO UPDATE SET'));
  }
  assert.equal(buildIdentityUpsert(false, false), null);
});

test('deriveUsernameBase: stable, sanitized, bounded', () => {
  // deterministic
  assert.equal(deriveUsernameBase('abdulmateen27082006@gmail.com', 'u1'), 'abdulmateen27082006');
  assert.equal(deriveUsernameBase('First.Last+tag@Example.com', 'u1'), 'firstlasttag');
  assert.equal(deriveUsernameBase('ab@x.com', 'e2c6af23-9f22'), deriveUsernameBase('ab@x.com', 'e2c6af23-9f22'));
  // always a valid username
  for (const [email, uid] of [['ab@x.com', 'e2c6af23-9f22-4a11-b1de-9f5cf9cf9cf9'], [null, 'e2c6af23-9f22'], ['a'.repeat(60) + '@x.com', 'u'], ['+++@x.com', 'deadbeef'], ['user.name-1_x@sub.domain.org', 'u']]) {
    const derived = deriveUsernameBase(email, uid);
    assert.match(derived, /^[a-z0-9_-]{3,24}$/, JSON.stringify({ email, derived }));
  }
});
