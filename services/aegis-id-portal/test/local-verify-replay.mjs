#!/usr/bin/env node
// Local reproduction of the passkey verify chain with the virtual
// authenticator + the SAME @simplewebauthn calls the portal makes.
import { verifyRegistrationResponse, verifyAuthenticationResponse } from '@simplewebauthn/server';
import { VirtualAuthenticator } from '/home/z/my-project/work/AEGIS-OS/services/aegis-id-portal/test/virtual-authenticator.mjs';
import { serializeAssertion, serializeCreation } from '../public/lib/webauthn-wire.mjs';

const RP = 'aegis-id.pages.dev';
const ORIGIN = 'https://aegis-id.pages.dev';
const authn = new VirtualAuthenticator({ rpId: RP, origin: ORIGIN });

// 1) registration
const regChallenge = 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA';
const attestation = await authn.register(regChallenge);
const reg = await verifyRegistrationResponse({
  response: serializeCreation(attestation),
  expectedChallenge: regChallenge,
  expectedOrigin: ORIGIN,
  expectedRPID: RP,
  requireUserVerification: false,
});
console.log('registration verified:', reg.verified);
const cred = reg.registrationInfo.credential;
console.log('credential id:', cred.id.slice(0, 16) + '…', 'key bytes:', cred.publicKey.byteLength ?? cred.publicKey.length);

// the server stores base64(STANDARD) of the key and decodes with atob — mirror that:
const stored = Buffer.from(cred.publicKey).toString('base64');
const decoded = Uint8Array.from(atob(stored), (c) => c.charCodeAt(0));
console.log('stored/decoded key equal:', Buffer.from(cred.publicKey).equals(Buffer.from(decoded)));

// 2) authentication
const loginChallenge = 'BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB';
const assertion = await authn.authenticate(cred.id, loginChallenge);
try {
  const result = await verifyAuthenticationResponse({
    response: serializeAssertion(assertion),
    expectedChallenge: loginChallenge,
    expectedOrigin: ORIGIN,
    expectedRPID: RP,
    credential: {
      id: cred.id,
      publicKey: decoded,
      counter: 0,
      transports: ['internal'],
    },
    requireUserVerification: false,
  });
  console.log('authentication verified:', result.verified, 'counter:', result.authenticationInfo.newCounter);
} catch (e) {
  console.log('VERIFY CRASH:', e.message);
  console.log(e.stack.split('\n').slice(1, 5).join('\n'));
}
