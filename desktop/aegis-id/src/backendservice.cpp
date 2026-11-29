#include "backendservice.h"
#include "kdf.h"

#include <QDesktopServices>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QJsonObject>
#include <QStandardPaths>
#include <QUrl>

static const char *kDeviceId = "aegis-id-card";

static QJsonObject bodyOf(QNetworkReply *reply)
{
    return QJsonDocument::fromJson(reply->readAll()).object();
}

AegisIdBackend::AegisIdBackend(QObject *parent)
    : QObject(parent)
{
    restoreSession();
}

QByteArray AegisIdBackend::b64(const QByteArray &raw)
{
    return raw.toBase64();
}

QString AegisIdBackend::tokensPath() const
{
    const QString dir = QStandardPaths::writableLocation(QStandardPaths::AppConfigLocation);
    return dir + QStringLiteral("/aegis-id/tokens.json");
}

void AegisIdBackend::setBusy(bool b)
{
    if (m_busy == b) return;
    m_busy = b;
    emit busyChanged();
}

void AegisIdBackend::setError(const QString &e)
{
    m_error = e;
    emit errorChanged();
}

void AegisIdBackend::applyIdentity(const QJsonObject &identity)
{
    m_email = identity.value(QStringLiteral("email")).toString(m_email);
    m_username = identity.value(QStringLiteral("username")).toString();
    m_displayName = identity.value(QStringLiteral("display_name")).toString();
    m_avatarUrl = identity.value(QStringLiteral("avatar_url")).toString();
    if (!m_signedIn) {
        m_signedIn = true;
        emit signedInChanged();
    }
    emit identityChanged();
}

void AegisIdBackend::saveTokens() const
{
    QFileInfo fi(tokensPath());
    QDir().mkpath(fi.absolutePath());
    QFile f(tokensPath());
    if (!f.open(QIODevice::WriteOnly | QIODevice::Truncate)) return;
    QJsonObject o;
    o.insert(QStringLiteral("email"), m_email);
    o.insert(QStringLiteral("access_token"), m_access);
    o.insert(QStringLiteral("refresh_token"), m_refresh);
    f.write(QJsonDocument(o).toJson(QJsonDocument::Compact));
    f.close();
    QFile::setPermissions(tokensPath(), QFileDevice::ReadOwner | QFileDevice::WriteOwner);
}

bool AegisIdBackend::loadTokens()
{
    QFile f(tokensPath());
    if (!f.open(QIODevice::ReadOnly)) return false;
    const QJsonObject o = QJsonDocument::fromJson(f.readAll()).object();
    m_access = o.value(QStringLiteral("access_token")).toString();
    m_refresh = o.value(QStringLiteral("refresh_token")).toString();
    m_email = o.value(QStringLiteral("email")).toString();
    return !m_access.isEmpty() && !m_refresh.isEmpty();
}

void AegisIdBackend::clearTokens()
{
    QFile::remove(tokensPath());
    m_access.clear();
    m_refresh.clear();
}

void AegisIdBackend::post(const QString &path, const QJsonObject &body, std::function<void(QJsonObject)> onOk)
{
    QNetworkRequest req{ QUrl(m_base + path) };
    req.setHeader(QNetworkRequest::ContentTypeHeader, QStringLiteral("application/json"));
    QNetworkReply *reply = m_nam.post(req, QJsonDocument(body).toJson(QJsonDocument::Compact));
    connect(reply, &QNetworkReply::finished, this, [this, reply, onOk] {
        reply->deleteLater();
        onOk(bodyOf(reply));
    });
}

void AegisIdBackend::get(const QString &path, std::function<void(QJsonObject)> onOk, int attempt)
{
    QNetworkRequest req{ QUrl(m_base + path) };
    req.setRawHeader(QByteArrayLiteral("Authorization"), "Bearer " + m_access.toUtf8());
    QNetworkReply *reply = m_nam.get(req);
    connect(reply, &QNetworkReply::finished, this, [this, reply, path, onOk, attempt] {
        reply->deleteLater();
        const int status = reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
        if (status == 401 && attempt == 0 && !m_refresh.isEmpty()) {
            // The OS backend rotates refresh tokens: mint a fresh pair, persist it, retry once.
            post(QStringLiteral("/v1/os/auth/refresh"),
                 { { QStringLiteral("refresh_token"), m_refresh } },
                 [this, path, onOk](QJsonObject data) {
                     m_access = data.value(QStringLiteral("access_token")).toString();
                     m_refresh = data.value(QStringLiteral("refresh_token")).toString();
                     if (m_access.isEmpty()) {
                         clearTokens();
                         m_signedIn = false;
                         emit signedInChanged();
                         return;
                     }
                     saveTokens();
                     get(path, onOk, 1);
                 });
            return;
        }
        onOk(bodyOf(reply));
    });
}

void AegisIdBackend::restoreSession()
{
    if (!loadTokens()) return;
    get(QStringLiteral("/v1/os/identity"), [this](QJsonObject identity) {
        if (!identity.isEmpty() && !identity.contains(QStringLiteral("error")))
            applyIdentity(identity);
    });
}

void AegisIdBackend::signIn(const QString &emailIn, const QString &password)
{
    if (m_busy) return;
    setError(QString());
    setBusy(true);
    const QString mail = emailIn.trimmed().toLower();

    // 1) the account's KDF params (fake salt for unknown emails — no enumeration)
    QNetworkRequest req{ QUrl(m_base + QStringLiteral("/v1/os/auth/kdf-params?email=") + QUrl::toPercentEncoding(mail)) };
    QNetworkReply *reply = m_nam.get(req);
    connect(reply, &QNetworkReply::finished, this, [this, reply, mail, password] {
        reply->deleteLater();
        const QJsonObject kdf = bodyOf(reply);
        const QByteArray saltB64 = kdf.value(QStringLiteral("kdf_salt_b64")).toString().toUtf8();
        const int iterations = kdf.value(QStringLiteral("kdf")).toObject().value(QStringLiteral("iterations")).toInt(600000);
        if (saltB64.isEmpty()) {
            setBusy(false);
            setError(tr("Cannot reach the Aegis sync service."));
            return;
        }
        // 2) derive the verifier ON THIS DEVICE — the password never leaves
        const QByteArray verifier = AegisKdf::verifier(password, saltB64, iterations);
        // 3) sign in on the OS backend
        post(QStringLiteral("/v1/os/auth/login"),
             { { QStringLiteral("email"), mail },
               { QStringLiteral("verifier_b64"), QString::fromUtf8(b64(verifier)) },
               { QStringLiteral("device"),
                 QJsonObject{ { QStringLiteral("id"), QStringLiteral(kDeviceId) },
                              { QStringLiteral("name"), tr("Aegis ID card") },
                              { QStringLiteral("platform"), QStringLiteral("linux") } } } },
             [this, mail, password, saltB64, iterations](QJsonObject data) {
                 if (data.contains(QStringLiteral("error"))) {
                     setBusy(false);
                     setError(tr("Wrong email or password."));
                     return;
                 }
                 m_access = data.value(QStringLiteral("access_token")).toString();
                 m_refresh = data.value(QStringLiteral("refresh_token")).toString();
                 m_email = mail;
                 saveTokens();
                 applyIdentity(data.value(QStringLiteral("identity")).toObject());
                 setBusy(false);
             });
    });
}

void AegisIdBackend::signOut()
{
    if (!m_refresh.isEmpty()) {
        post(QStringLiteral("/v1/os/auth/logout"), { { QStringLiteral("refresh_token"), m_refresh } }, [](QJsonObject) {});
    }
    clearTokens();
    m_signedIn = false;
    m_username.clear();
    m_displayName.clear();
    m_avatarUrl.clear();
    emit signedInChanged();
    emit identityChanged();
}

void AegisIdBackend::openPortal() const
{
    QDesktopServices::openUrl(QUrl(QStringLiteral("https://aegis-id.pages.dev")));
}
