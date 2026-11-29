// WebAuthn wire-format bridge for the Aegis ID portal.
// The server speaks @simplewebauthn's JSON dialect (base64url fields);
// navigator.credentials needs ArrayBuffers and RETURNS buffers that must
// be serialized back. These converters are the whole bridge — pure and
// unit-tested in Node (test/webauthn-wire.test.mjs).

export function b64uToBuf(s) {
  s = String(s).replaceAll('-', '+').replaceAll('_', '/');
  while (s.length % 4) s += '=';
  const bin = atob(s);
  const buf = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) buf[i] = bin.charCodeAt(i);
  return buf.buffer;
}

export function bufToB64u(buf) {
  const bytes = new Uint8Array(buf);
  let bin = '';
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '');
}

/** @simplewebauthn generateAuthenticationOptions JSON → PublicKeyCredentialRequestOptions */
export function toRequestOptions(o) {
  return {
    challenge: b64uToBuf(o.challenge),
    rpId: o.rpId,
    timeout: o.timeout,
    userVerification: o.userVerification,
    allowCredentials: (o.allowCredentials ?? []).map((c) => ({ type: 'public-key', id: b64uToBuf(c.id), transports: c.transports })),
  };
}

/** @simplewebauthn generateRegistrationOptions JSON → PublicKeyCredentialCreationOptions */
export function toCreationOptions(o) {
  return {
    challenge: b64uToBuf(o.challenge),
    rp: o.rp,
    user: { id: b64uToBuf(o.user.id), name: o.user.name, displayName: o.user.displayName },
    pubKeyCredParams: o.pubKeyCredParams,
    timeout: o.timeout,
    attestation: o.attestation,
    excludeCredentials: (o.excludeCredentials ?? []).map((c) => ({ type: 'public-key', id: b64uToBuf(c.id), transports: c.transports })),
    authenticatorSelection: o.authenticatorSelection,
  };
}

/** PublicKeyCredential (create) → the JSON the server's verifyRegistrationResponse expects */
export function serializeCreation(att) {
  return {
    id: att.id,
    rawId: bufToB64u(att.rawId),
    type: att.type,
    clientExtensionResults: att.getClientExtensionResults?.() ?? {},
    authenticatorAttachment: att.authenticatorAttachment,
    response: {
      clientDataJSON: bufToB64u(att.response.clientDataJSON),
      attestationObject: bufToB64u(att.response.attestationObject),
      transports: att.response.getTransports?.() ?? [],
    },
  };
}

/** PublicKeyCredential (get) → the JSON the server's verifyAuthenticationResponse expects */
export function serializeAssertion(ass) {
  return {
    id: ass.id,
    rawId: bufToB64u(ass.rawId),
    type: ass.type,
    clientExtensionResults: ass.getClientExtensionResults?.() ?? {},
    authenticatorAttachment: ass.authenticatorAttachment,
    response: {
      clientDataJSON: bufToB64u(ass.response.clientDataJSON),
      authenticatorData: bufToB64u(ass.response.authenticatorData),
      signature: bufToB64u(ass.response.signature),
      userHandle: ass.response.userHandle ? bufToB64u(ass.response.userHandle) : null,
    },
  };
}
