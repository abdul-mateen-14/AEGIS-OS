// Aegis ID — client-side key derivation. Byte-exact with the browser and
// portal clients (aegis-crypto.mjs) and the Android port; the vectors in
// test/test_kdf.cpp come from android-sync/test/AegisCryptoVectors.kt and
// the portal's JS suite, so one password derives one verifier everywhere.
//
//   password + kdf_salt --PBKDF2-SHA256 x600k--> masterKey (32B)
//   masterKey --HKDF-SHA256 info="aegis-auth-v1"--> authKey
//   authKey  --PBKDF2-SHA256 "aegis-verifier-v1" x100k--> verifier
#pragma once

#include <QByteArray>
#include <QString> // the header takes const QString& — keep it self-contained

namespace AegisKdf {

/// PBKDF2-SHA256(utf8(password), salt, iterations) -> 32 bytes.
QByteArray masterKey(const QString &password, const QByteArray &salt, int iterations);

/// HKDF-SHA256 (RFC 5869) extract+expand to 32 bytes.
QByteArray hkdfSha256(const QByteArray &ikm, const QByteArray &info);

/// The login verifier: masterKey -> authKey -> verifier. 32 bytes.
QByteArray verifier(const QString &password, const QByteArray &saltB64, int iterations);

} // namespace AegisKdf
