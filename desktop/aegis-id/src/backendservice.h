// Aegis ID — the OS-backend connection. Signs the card into aegis-sync-os
// with the same client-side verifier protocol as every other Aegis client
// (the password never leaves the device), stores the session tokens locally
// (0600), and renders the OS-owned identity fields (avatar, display name,
// username). Account management lives at https://aegis-id.pages.dev.
#pragma once

#include <QJsonObject>
#include <QNetworkAccessManager>
#include <QNetworkReply>
#include <QObject>
#include <QString>
#include <functional>

class AegisIdBackend : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool signedIn READ signedIn NOTIFY signedInChanged)
    Q_PROPERTY(bool busy READ busy NOTIFY busyChanged)
    Q_PROPERTY(QString email READ email NOTIFY identityChanged)
    Q_PROPERTY(QString username READ username NOTIFY identityChanged)
    Q_PROPERTY(QString displayName READ displayName NOTIFY identityChanged)
    Q_PROPERTY(QString avatarUrl READ avatarUrl NOTIFY identityChanged)
    Q_PROPERTY(QString error READ error NOTIFY errorChanged)

public:
    explicit AegisIdBackend(QObject *parent = nullptr);

    bool signedIn() const { return m_signedIn; }
    bool busy() const { return m_busy; }
    QString email() const { return m_email; }
    QString username() const { return m_username; }
    QString displayName() const { return m_displayName; }
    QString avatarUrl() const { return m_avatarUrl; }
    QString error() const { return m_error; }

    Q_INVOKABLE void signIn(const QString &email, const QString &password);
    Q_INVOKABLE void signOut();
    Q_INVOKABLE void openPortal() const;

signals:
    void signedInChanged();
    void busyChanged();
    void identityChanged();
    void errorChanged();

private:
    void restoreSession();
    void fetchIdentity();
    bool loadTokens();
    void saveTokens() const;
    void clearTokens(); // mutates the token members — must not be const
    QString tokensPath() const;
    void post(const QString &path, const QJsonObject &body, std::function<void(QJsonObject)> onOk);
    void get(const QString &path, std::function<void(QJsonObject)> onOk, int attempt = 0);
    void setBusy(bool b);
    void setError(const QString &e);
    void applyIdentity(const QJsonObject &identity);
    static QByteArray b64(const QByteArray &raw);

    QNetworkAccessManager m_nam;
    const QString m_base = QStringLiteral("https://aegis-sync-os.abdulmateen14.workers.dev");
    QString m_access, m_refresh;
    QString m_email, m_username, m_displayName, m_avatarUrl, m_error;
    bool m_signedIn = false;
    bool m_busy = false;
};
