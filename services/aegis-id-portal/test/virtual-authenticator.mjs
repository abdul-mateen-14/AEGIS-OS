// A software WebAuthn authenticator — enough of the protocol (attestation
// 'none', ES256 assertions) to e2e-test the portal's passkey endpoints from
// Node, where no platform authenticator exists. MIT, Aegis-original.
//
// Uses node:crypto webcrypto. Exposes registerCredential/authenticate()
// returning the exact JSON shapes @simplewebauthn expects.

const encoder = new TextEncoder();

function b64u(bytes) {
  return Buffer.from(bytes).toString('base64url');
}

// ── minimal CBOR (uints, negative ints, byte strings, text strings, maps) ──
function head(major, n) {
  const m = major << 5;
  if (n < 24) return Uint8Array.of(m | n);
  if (n < 256) return Uint8Array.of(m | 24, n);
  if (n < 65536) return Uint8Array.of(m | 25, n >> 8, n & 0xff);
  throw new Error('cbor: length too large');
}
function cborUint(v) {
  if (v >= 0) return head(0, v);
  return head(1, -v - 1);
}
function cborBytes(b) {
  return new Uint8Array([...head(2, b.length), ...b]);
}
function cborText(s) {
  const b = encoder.encode(s);
  return new Uint8Array([...head(3, b.length), ...b]);
}
function cborMap(pairs) {
  const out = [...head(5, pairs.length)];
  for (const [k, v] of pairs) {
    if (typeof k === 'number') out.push(...cborUint(k));
    else if (typeof k === 'string') out.push(...cborText(k));
    else throw new Error('cbor: int or string keys only');
    if (v instanceof Uint8Array) out.push(...cborBytes(v));
    else if (v instanceof Map) out.push(...cborMap([...v.entries()]));
    else if (typeof v === 'string') out.push(...cborText(v));
    else if (typeof v === 'number') out.push(...cborUint(v));
    else throw new Error('cbor: unsupported value');
  }
  return new Uint8Array(out);
}

async function sha256(bytes) {
  return new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
}

/** COSE key (ES256) from a P-256 public key. */
async function coseKey(publicKey) {
  const raw = new Uint8Array(await crypto.subtle.exportKey('raw', publicKey));
  // raw = 0x04 || x(32) || y(32)
  const x = raw.slice(1, 33);
  const y = raw.slice(33, 65);
  return cborMap([
    [1, 2],          // kty: EC2
    [3, -7],         // alg: ES256
    [-1, 1],         // crv: P-256
    [-2, x],
    [-3, y],
  ]);
}

// ── signature format: WebAuthn mandates ASN.1 DER for ECDSA assertions,
//    but Node's WebCrypto emits raw P1363 (r||s, 64 bytes) — convert. ──
function rawToDer(sig) {
  const half = sig.length / 2;
  const asInt = (b) => {
    let start = 0;
    while (start < b.length - 1 && b[start] === 0) start++;
    const trimmed = b.slice(start);
    return trimmed[0] & 0x80 ? Uint8Array.of(0x00, ...trimmed) : trimmed;
  };
  const r = asInt(sig.slice(0, half));
  const s = asInt(sig.slice(half));
  const len = r.length + s.length + 4;
  return Uint8Array.of(0x30, len, 0x02, r.length, ...r, 0x02, s.length, ...s);
}

export class VirtualAuthenticator {
  constructor({ rpId, origin } = {}) {
    this.rpId = rpId ?? 'aegis-id.pages.dev';
    this.origin = origin ?? `https://${this.rpId}`;
    this.credentials = new Map(); // credIdB64u -> { keyPair, counter }
  }

  clientData(type, challengeB64u) {
    return encoder.encode(JSON.stringify({ type, challenge: challengeB64u, origin: this.origin, crossOrigin: false }));
  }

  async rpIdHash() {
    return sha256(encoder.encode(this.rpId));
  }

  /** navigator.credentials.create equivalent → JSON for verifyRegistrationResponse */
  async register(challengeB64u) {
    const keyPair = await crypto.subtle.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, true, ['sign', 'verify']);
    const credId = new Uint8Array(await crypto.subtle.digest('SHA-256', encoder.encode(b64u(new Uint8Array(await crypto.subtle.exportKey('raw', keyPair.publicKey))) + Math.random())));
    const clientDataJSON = this.clientData('webauthn.create', challengeB64u);
    const authData = new Uint8Array([
      ...(await this.rpIdHash()),
      0x41, // UP | AT
      0, 0, 0, 0, // signCount
      ...new Uint8Array(16), // AAGUID (zeros)
      (credId.length >> 8) & 0xff, credId.length & 0xff,
      ...credId,
      ...new Uint8Array(await coseKey(keyPair.publicKey)),
    ]);
    const attestationObject = cborMap([
      ['fmt', 'none'],
      ['attStmt', new Map()],
      ['authData', authData],
    ]);
    const id = b64u(credId);
    this.credentials.set(id, { keyPair, counter: 0 });
    return {
      id,
      rawId: new Uint8Array(credId).buffer, // a REAL PublicKeyCredential.rawId is an ArrayBuffer
      type: 'public-key',
      clientExtensionResults: {},
      authenticatorAttachment: 'platform',
      response: {
        clientDataJSON: clientDataJSON.buffer,       // real responses are ArrayBuffers
        attestationObject: attestationObject.buffer,
        transports: ['internal'],
      },
    };
  }

  /** navigator.credentials.get equivalent → JSON for verifyAuthenticationResponse */
  async authenticate(credentialIdB64u, challengeB64u) {
    const cred = this.credentials.get(credentialIdB64u);
    if (!cred) throw new Error('unknown credential for this authenticator');
    const clientDataJSON = this.clientData('webauthn.get', challengeB64u);
    const counter = ++cred.counter;
    const authData = new Uint8Array([...(await this.rpIdHash()), 0x05, (counter >> 24) & 0xff, (counter >> 16) & 0xff, (counter >> 8) & 0xff, counter & 0xff]);
    const toSign = new Uint8Array([...authData, ...new Uint8Array(await sha256(clientDataJSON))]);
    const raw = new Uint8Array(
      await crypto.subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, cred.keyPair.privateKey, toSign),
    );
    const signature = rawToDer(raw);
    return {
      id: credentialIdB64u,
      rawId: new Uint8Array(Buffer.from(credentialIdB64u, 'base64url')).buffer,
      type: 'public-key',
      clientExtensionResults: {},
      authenticatorAttachment: 'platform',
      response: {
        clientDataJSON: clientDataJSON.buffer,       // real responses are ArrayBuffers
        authenticatorData: authData.buffer,
        signature: signature.buffer,
        userHandle: null,
      },
    };
  }
}
