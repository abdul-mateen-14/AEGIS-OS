#include "kdf.h"

#include <QCryptographicHash>
#include <QMessageAuthenticationCode>
#include <QPasswordDigestor>
#include <QTextCodec>

namespace AegisKdf {

QByteArray masterKey(const QString &password, const QByteArray &salt, int iterations)
{
    return QPasswordDigestor::deriveKeyPbkdf2Sha256(QCryptographicHash::Sha256,
                                                    password.toUtf8(), salt,
                                                    iterations, 32);
}

QByteArray hkdfSha256(const QByteArray &ikm, const QByteArray &info)
{
    // extract: PRK = HMAC-SHA256(salt = empty, IKM)
    const QByteArray prk = QMessageAuthenticationCode::hash(ikm, QByteArray(), QCryptographicHash::Sha256);
    // expand: T(1) = HMAC(PRK, info || 0x01) — 32 bytes, single block
    return QMessageAuthenticationCode::hash(info + QByteArray(1, 0x01), prk, QCryptographicHash::Sha256);
}

QByteArray verifier(const QString &password, const QByteArray &saltB64, int iterations)
{
    const QByteArray salt = QByteArray::fromBase64(saltB64);
    const QByteArray master = masterKey(password, salt, iterations);
    const QByteArray authKey = hkdfSha256(master, QByteArrayLiteral("aegis-auth-v1"));
    return QPasswordDigestor::deriveKeyPbkdf2Sha256(QCryptographicHash::Sha256,
                                                    authKey, QByteArrayLiteral("aegis-verifier-v1"),
                                                    100000, 32);
}

} // namespace AegisKdf
