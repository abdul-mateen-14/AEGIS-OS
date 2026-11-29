// The WebAuthn wire bridge: base64url <-> ArrayBuffer conversions and
// credential serialization — the exact shapes @simplewebauthn's JSON dialect
// needs. These are the functions the browser runs (public/lib/webauthn-wire.mjs).
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  b64uToBuf,
  bufToB64u,
  toRequestOptions,
  toCreationOptions,
  serializeCreation,
  serializeAssertion,
} from '../public/lib/webauthn-wire.mjs';

test('base64url <-> ArrayBuffer roundtrip (padded, unpadded, -_ alphabet)', () => {
  for (const sample of ['EceuZkIYu0hs2QG-27r-7kWu0uecTNhWPtv-Bv4qFCY', 'AA', 'AAE', '_-8', 'abc123-_']) {
    const buf = b64uToBuf(sample);
    assert.equal(bufToB64u(buf), sample);
  }
});

test('challenge bytes survive conversion', () => {
  const challenge = 'EceuZkIYu0hs2QG-27r-7kWu0uecTNhWPtv-Bv4qFCY';
  const buf = new Uint8Array(b64uToBuf(challenge));
  assert.equal(buf.length, 32);
  assert.equal(Buffer.from(buf).toString('base64url'), challenge);
});

test('unpadded 14-char challenge decodes to 10 bytes and re-encodes identically', () => {
  const challenge = 'AAECAwQFBgcICQ';
  const buf = new Uint8Array(b64uToBuf(challenge));
  assert.equal(buf.length, 10);
  assert.equal(bufToB64u(buf), challenge);
});

test('toRequestOptions: buffers replace base64url strings', () => {
  const opts = toRequestOptions({
    challenge: 'AAECAwQFBgcICQ',
    rpId: 'aegis-id.pages.dev',
    timeout: 60000,
    userVerification: 'preferred',
    allowCredentials: [{ id: 'KQ', transports: ['internal'] }],
  });
  assert.ok(opts.challenge instanceof ArrayBuffer);
  assert.equal(new Uint8Array(opts.challenge).length, 10);
  assert.equal(opts.allowCredentials[0].id instanceof ArrayBuffer, true);
  assert.deepEqual(opts.allowCredentials[0].transports, ['internal']);
  assert.equal(opts.rpId, 'aegis-id.pages.dev');
});

test('toCreationOptions: user.id becomes a buffer, selection passes through', () => {
  const o = toCreationOptions({
    challenge: 'AAECAw',
    rp: { id: 'aegis-id.pages.dev', name: 'Aegis ID' },
    user: { id: 'KQ', name: 'u@t', displayName: 'U' },
    pubKeyCredParams: [{ type: 'public-key', alg: -7 }],
    timeout: 60000,
    attestation: 'none',
    excludeCredentials: [{ id: 'AA' }],
    authenticatorSelection: { residentKey: 'preferred', userVerification: 'preferred' },
  });
  assert.ok(o.user.id instanceof ArrayBuffer);
  assert.deepEqual(o.pubKeyCredParams, [{ type: 'public-key', alg: -7 }]);
  assert.ok(o.excludeCredentials[0].id instanceof ArrayBuffer);
  assert.equal(o.excludeCredentials[0].type, 'public-key', 'descriptor requires type');
  assert.deepEqual(o.authenticatorSelection, { residentKey: 'preferred', userVerification: 'preferred' });
});

test('serializeAssertion roundtrips the buffer fields into base64url', () => {
  const bytes = (s) => new Uint8Array(b64uToBuf(s)).buffer;
  const raw = {
    id: 'KQ',
    rawId: bytes('KQ'),
    type: 'public-key',
    getClientExtensionResults: () => ({}),
    authenticatorAttachment: 'platform',
    response: {
      clientDataJSON: bytes('AAECAwQFBgcICQ=='),
      authenticatorData: bytes('AA'),
      signature: bytes('_-8'),
      userHandle: bytes('AA'),
    },
  };
  const j = serializeAssertion(raw);
  assert.equal(j.response.clientDataJSON, 'AAECAwQFBgcICQ');
  assert.equal(j.response.authenticatorData, 'AA');
  assert.equal(j.response.signature, '_-8');
  assert.equal(j.response.userHandle, 'AA');
  assert.equal(j.id, 'KQ');
  assert.deepEqual(j.clientExtensionResults, {});
});

test('serializeCreation: attestation + transports shape', () => {
  const raw = {
    id: 'KQ',
    rawId: new Uint8Array(b64uToBuf('KQ')).buffer,
    type: 'public-key',
    getClientExtensionResults: () => ({ credProtect: 2 }),
    response: {
      clientDataJSON: new Uint8Array(b64uToBuf('AA')).buffer,
      attestationObject: new Uint8Array(b64uToBuf('AA')).buffer,
      getTransports: () => ['internal', 'hybrid'],
    },
  };
  const j = serializeCreation(raw);
  assert.equal(j.response.transports.join(','), 'internal,hybrid');
  assert.deepEqual(j.clientExtensionResults, { credProtect: 2 });
  assert.equal(j.response.attestationObject, 'AA');
});
