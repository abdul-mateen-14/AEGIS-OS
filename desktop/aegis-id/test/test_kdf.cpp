// KDF vectors for the Aegis ID card — cross-language proof that the Qt
// implementation derives the same verifier as the browser/portal JS
// (public/lib/aegis-crypto.mjs) and the Android port
// (android-sync/test/AegisCryptoVectors.kt).
#include "../src/kdf.h"

#include <QByteArray>
#include <cstdio>
#include <cstring>

static int failures = 0;

static void expect(const char *name, const QByteArray &got, const QByteArray &want)
{
    const bool ok = got == want;
    if (!ok) ++failures;
    std::printf("%-34s %s\n", name, ok ? "PASS" : "FAIL");
    if (!ok) {
        std::printf("  got : ");
        for (unsigned char c : got) std::printf("%02x", c);
        std::printf("\n  want: ");
        for (unsigned char c : want) std::printf("%02x", c);
        std::printf("\n");
    }
}

static QByteArray hex(const char *h) { return QByteArray::fromHex(QByteArray(h)); }

int main()
{
    const char *kSalt1B64 = "FgH9wQBEiT1IE9+slRIt6Q==";
    const QString kPw = QStringLiteral("correct horse battery staple");

    // android-sync Kotlin vector: masterKey600kHex
    expect("masterKey (Kotlin vector)",
           AegisKdf::masterKey(kPw, QByteArray::fromBase64(kSalt1B64), 600000),
           hex("d5ebbb5adfc344e871370d59a35049a5db936e77b3b340bdd70a5897442a599b"));

    // portal JS vector: verifier for the same password/salt (deriveCredentials)
    expect("verifier (portal JS vector)",
           AegisKdf::verifier(kPw, kSalt1B64, 600000),
           hex("0a1053e9c0fbe308231306e87faa0d71064c38eff1a0e7ace329a7271216771b"));

    // RFC 5869 test case 1 (SHA-256): OKM
    const QByteArray ikm(22, '\x0b');
    const QByteArray salt = hex("000102030405060708090a0b0c");
    const QByteArray info = hex("f0f1f2f3f4f5f6f7f8f9");
    // T(1) — the first 32 bytes of the 42-byte OKM — exercises extract+expand
    const QByteArray t1 = AegisKdf::hkdfSha256(ikm, info);
    expect("hkdf sha256 (RFC 5869 A.1 T1)", t1,
           hex("3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf"));

    if (failures == 0) {
        std::printf("ALL KDF VECTORS PASS\n");
        return 0;
    }
    std::printf("%d VECTOR(S) FAILED\n", failures);
    return 1;
}
