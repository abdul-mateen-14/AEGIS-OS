// aegis-island — the Dynamic Island's renderer for the AEGIS X11 session.
//
// The brain lives in aegis-rs/island-core (the priority stack, the
// geometry table of docs/DESIGN-TOKENS.md §2.4 Table 5b, the spring
// solver mass 1 · stiffness 420 · damping 28); THIS process is the body
// the design doc promised: a layer-shell surface hanging flush from the
// panel's bottom edge, dead center — here realized as an X11 dock-type
// window (kwin's dock layer keeps it above the launcher overlay, proven
// by the cutefish-dock surviving it in every boot frame), because the
// Smithay compositor is round 3+ and the CI software path has no
// compositing at all (KWIN_COMPOSE=NONE).
//
// The shape: the window is a fixed 420×140 canvas; the capsule (the
// morphing geometry) is drawn top-center inside it and the canvas is
// XShape-masked to the capsule every frame — the rest of the canvas is
// clipped by the X server itself, so the island floats over the
// wallpaper with no compositor. The mask applies the island radius
// record r = h/2 capped 32, the same one aegis-roundcorners uses for
// the dock.
//
// The feed: org.aegis.Island on the session bus — PublishActivity /
// EndActivity exactly as docs/LIVE-ACTIVITY-API.md defines, priority
// call > aegisId > notification > media > timer > charging > generic,
// top TWO render as the split capsule. This process is ALSO the
// session's notification daemon (it owns org.freedesktop.Notifications
// — CutefishOS 0.8 ships none): every notify-send on the bus becomes an
// island card, retired on its expire timeout. And a 2 s MPRIS watcher
// makes "some audio or video is playing" show the Now Playing controls
// card without any app having to know the island exists.
//
// VISIBILITY (the user's contract): with nothing on the feed the
// window is UNMAPPED — the QML side syncs `visible` to the stack and
// this side stamps an empty bounding shape on the hidden window, so
// the island cannot paint anything in the normal stage.
#include <QGuiApplication>
#include <QQmlApplicationEngine>
#include <QQmlContext>
#include <QQuickWindow>
#include <QScreen>
#include <QDBusConnection>
#include <QDBusAbstractAdaptor>
#include <QDBusMessage>
#include <QDBusConnectionInterface>
#include <QDBusArgument>
#include <QDBusVariant>
#include <QDBusMetaType>
#include <QDBusReply>
#include <QTimer>
#include <QMap>
#include <QMetaType>
#include <QObject>
#include <QVector>
#include <QVariantList>
#include <QVariantMap>
#include <QDir>
#include <QFile>
#include <QtAlgorithms>
#include <algorithm>
#include <pwd.h>
#include <unistd.h>

#include <X11/Xlib.h>
#include <X11/Xatom.h>
#include <X11/extensions/shape.h>

#include <cstdio>

// ── IslandFeed — the priority stack (island-core Kind::rank ported) ──
struct Activity {
    QString id, kind;
    QVariantMap data;
};

static int kindRank(const QString &kind)
{
    // notifications outrank media (a transient popup must not queue
    // behind a persistent player); the welcome card is gone — with an
    // empty stack the QML keeps the window UNMAPPED (user contract:
    // invisible in the normal stage)
    if (kind == QLatin1String("call")) return 6;
    if (kind == QLatin1String("aegisId")) return 5;
    if (kind == QLatin1String("notification")) return 4;
    if (kind == QLatin1String("media")) return 3;
    if (kind == QLatin1String("timer")) return 2;
    if (kind == QLatin1String("charging")) return 1;
    return 0; // generic — and unknown kinds stay at the generic floor
}

class IslandFeed : public QObject {
    Q_OBJECT
    Q_PROPERTY(QVariantList activities READ activities
               NOTIFY activitiesChanged)
    QVector<Activity> m_stack;

public:
    explicit IslandFeed(QObject *parent = nullptr) : QObject(parent) {}

    // the stack, ranked: the QML renders [0] and [1] (the split capsule)
    QVariantList activities() const
    {
        QVector<Activity> sorted = m_stack;
        // stable: equal ranks keep publish order (generic rows queue in
        // arrival order instead of jumping)
        std::stable_sort(sorted.begin(), sorted.end(),
                         [](const Activity &a, const Activity &b) {
                             return kindRank(a.kind) > kindRank(b.kind);
                         });
        QVariantList out;
        for (const Activity &a : sorted) {
            QVariantMap row;
            row.insert(QStringLiteral("id"), a.id);
            row.insert(QStringLiteral("kind"), a.kind);
            row.insert(QStringLiteral("data"), a.data);
            out.append(row);
        }
        return out;
    }

    Q_INVOKABLE void publish(const QString &id, const QString &kind,
                             const QVariantMap &data)
    {
        for (Activity &a : m_stack) {
            if (a.id == id) { // update in place
                a.kind = kind;
                a.data = data;
                emit activitiesChanged();
                return;
            }
        }
        m_stack.append(Activity{id, kind, data});
        emit activitiesChanged();
        emit activityStarted(id, kind);
    }

    Q_INVOKABLE void end(const QString &id)
    {
        for (int i = 0; i < m_stack.size(); ++i) {
            if (m_stack[i].id == id) {
                const QString kind = m_stack[i].kind;
                m_stack.remove(i);
                emit activitiesChanged();
                emit activityEnded(id, kind);
                return;
            }
        }
    }

signals:
    void activitiesChanged();
    void activityStarted(const QString &id, const QString &kind);
    void activityEnded(const QString &id, const QString &kind);
};

// ── MprisWatcher — "some audio or video is playing" ──────────────────
// A 2 s poll over the session bus: any org.mpris.MediaPlayer2.* service
// whose Player.PlaybackStatus is "Playing" keeps a "media" activity on
// the feed (title + artist from xesam metadata); every player paused,
// stopped, or gone retires it and the island unmapped itself. No media
// center integration needed in players — MPRIS IS the integration.
class MprisWatcher : public QObject {
    Q_OBJECT
    IslandFeed *m_feed;
    bool m_live = false;

    static QVariant playerProp(const QString &service,
                               const QString &prop)
    {
        QDBusMessage m = QDBusMessage::createMethodCall(
            service, QStringLiteral("/org/mpris/MediaPlayer2"),
            QStringLiteral("org.freedesktop.DBus.Properties"),
            QStringLiteral("Get"));
        m << QStringLiteral("org.mpris.MediaPlayer2.Player") << prop;
        QDBusMessage r = QDBusConnection::sessionBus().call(
            m, QDBus::BlockWithGui, 400);
        if (r.type() != QDBusMessage::ReplyMessage || r.arguments().isEmpty())
            return QVariant();
        // Properties.Get wraps the value in a D-Bus variant — unwrap that
        // layer here; a variant whose payload is a CONTAINER surfaces as
        // QVariant(QDBusArgument) one layer down (the caller unwraps it).
        const QVariant v = r.arguments().first();
        return v.userType() == qMetaTypeId<QDBusVariant>()
                   ? v.value<QDBusVariant>().variant()
                   : v;
    }

public:
    explicit MprisWatcher(IslandFeed *feed, QObject *parent = nullptr)
        : QObject(parent), m_feed(feed)
    {
        auto *t = new QTimer(this);
        connect(t, &QTimer::timeout, this, &MprisWatcher::poll);
        t->start(2000);
        QTimer::singleShot(3000, this, &MprisWatcher::poll);
    }

private slots:
    void poll()
    {
        const QStringList names = QDBusConnection::sessionBus().interface()
                                      ->registeredServiceNames();
        QString playingTitle, playingArtist;
        QStringList mprisNames;
        for (const QString &n : names) {
            if (!n.startsWith(QLatin1String("org.mpris.MediaPlayer2.")))
                continue;
            mprisNames.append(n);
            const QVariant st = playerProp(n, QStringLiteral("PlaybackStatus"));
            if (st.isValid())
                fprintf(stderr, "aegis-island: mpris poll %s -> '%s'\n",
                        n.toUtf8().constData(),
                        st.toString().toUtf8().constData());
            else
                fprintf(stderr, "aegis-island: mpris poll %s -> INVALID "
                                "reply (Get failed)\n",
                        n.toUtf8().constData());
            fflush(stderr);
            if (st.toString() != QLatin1String("Playing"))
                continue;
            // Metadata is a{sv}. A D-Bus variant whose payload is a
            // CONTAINER demarshals to QVariant(QDBusArgument) — .toMap()
            // on it yields an EMPTY map, so xesam:title came out null and
            // poll() bailed silently with the island unmapped (run
            // 52348054825: 'Playing' polled, no publish, no trace).
            // Extract the map through QDBusArgument explicitly.
            const QVariant rawMd = playerProp(n, QStringLiteral("Metadata"));
            QVariantMap md;
            if (rawMd.userType() == qMetaTypeId<QDBusArgument>()) {
                QDBusArgument arg = rawMd.value<QDBusArgument>();
                arg >> md;
            } else {
                md = rawMd.toMap();
            }
            playingTitle = md.value(QStringLiteral("xesam:title")).toString();
            // xesam:artist is 'as' inside the variant values — the same
            // QDBusArgument container rule applies to the map entry.
            QStringList artists;
            const QVariant artistV = md.value(QStringLiteral("xesam:artist"));
            if (artistV.userType() == qMetaTypeId<QDBusArgument>()) {
                QDBusArgument argA = artistV.value<QDBusArgument>();
                argA >> artists;
            } else {
                artists = artistV.toStringList();
            }
            playingArtist = artists.join(QStringLiteral(", "));
            // never silent again: a Playing player with unreadable
            // metadata must leave a trace naming the raw demarshal type
            if (playingTitle.isNull())
                fprintf(stderr, "aegis-island: mpris %s is Playing but the "
                                "metadata is unreadable (raw type '%s', "
                                "%d entries)\n",
                        n.toUtf8().constData(), rawMd.typeName(),
                        static_cast<int>(md.size()));
            break;
        }
        if (playingTitle.isNull() && !m_live) return; // nothing, already idle
        fprintf(stderr, "aegis-island: mpris %s title='%s' artist='%s'\n",
                playingTitle.isNull() ? "END" : "PUBLISH",
                playingTitle.toUtf8().constData(),
                playingArtist.toUtf8().constData());
        fflush(stderr);
        if (!playingTitle.isNull()) {
            QVariantMap d;
            d.insert(QStringLiteral("title"), playingTitle);
            d.insert(QStringLiteral("artist"), playingArtist);
            m_feed->publish(QStringLiteral("mpris"),
                            QStringLiteral("media"), d);
            m_live = true;
        } else if (m_live) {
            m_feed->end(QStringLiteral("mpris"));
            m_live = false;
        }
    }
};

// ── NotificationAdaptor — the session's notification daemon ──────────
// CutefishOS 0.8 ships NO org.freedesktop.Notifications owner, so the
// island claims the name and renders every Notify() as an island card
// (generic record: bold summary, dim body), retired on the expire
// timeout — capped 12 s, default 6 s. replaces_id restarts the same
// card's clock instead of stacking a twin.

// ── IslandAdaptor — org.aegis.Island (docs/LIVE-ACTIVITY-API.md) ──
class IslandAdaptor : public QDBusAbstractAdaptor {
    Q_OBJECT
    Q_CLASSINFO("D-Bus Interface", "org.aegis.Island")
    IslandFeed *m_feed;

public:
    explicit IslandAdaptor(IslandFeed *feed)
        : QDBusAbstractAdaptor(feed), m_feed(feed)
    {
        QObject::connect(feed, &IslandFeed::activityStarted, this,
                         &IslandAdaptor::activityStarted);
        QObject::connect(feed, &IslandFeed::activityEnded, this,
                         &IslandAdaptor::activityEnded);
    }

public slots:
    Q_NOREPLY void PublishActivity(const QString &id, const QString &kind,
                                   const QVariantMap &data)
    {
        m_feed->publish(id, kind, data);
    }
    Q_NOREPLY void EndActivity(const QString &id) { m_feed->end(id); }

signals:
    void activityStarted(const QString &id, const QString &kind);
    void activityEnded(const QString &id, const QString &kind);
};

// GetServerInformation() returns the (ssss) tuple of the notifications
// spec: name, vendor, version, SPEC-VERSION — the fourth field is NOT
// optional: libnotify's _notify_get_server_info (notify.c:87 in 0.7.9,
// the jammy version) hard-asserts exactly (ssss) and it calls this from
// notify_notification_show BEFORE the Notify call — a wrong-shaped
// reply aborts show() with "Unexpected reply type" and the Notify call
// never happens (runs 52315911413 + 52323932330 ISLAND-NOTIFY legs).
// Implementation: the OUT-PARAMETER form — QtDBus appends non-const
// reference parameters to the reply after the return value, so a void
// slot with four QString references replies exactly (ssss) with no
// custom-metatype machinery to misbehave under the X11 Bool poison.
class NotificationAdaptor : public QDBusAbstractAdaptor {
    Q_OBJECT
    Q_CLASSINFO("D-Bus Interface", "org.freedesktop.Notifications")
    IslandFeed *m_feed;
    QMap<uint, QTimer *> m_timers;
    uint m_next = 1;

public:
    explicit NotificationAdaptor(IslandFeed *feed)
        : QDBusAbstractAdaptor(feed), m_feed(feed)
    {
    }

public slots:
    uint Notify(const QString &app_name, uint replaces_id,
                const QString &app_icon, const QString &summary,
                const QString &body, const QStringList &actions,
                const QVariantMap &hints, int expire_timeout)
    {
        Q_UNUSED(app_icon);
        Q_UNUSED(actions);
        Q_UNUSED(hints);
        fprintf(stderr, "aegis-island: Notify app='%s' summary='%s' "
                        "replaces=%u expire=%d\n",
                app_name.toUtf8().constData(), summary.toUtf8().constData(),
                replaces_id, expire_timeout);
        fflush(stderr);
        const uint id = replaces_id > 0 ? replaces_id : m_next++;
        QVariantMap d;
        d.insert(QStringLiteral("title"),
                 summary.isEmpty()
                     ? (app_name.isEmpty() ? QStringLiteral("Notification")
                                           : app_name)
                     : summary);
        if (!body.isEmpty())
            d.insert(QStringLiteral("subtitle"), body);
        m_feed->publish(QStringLiteral("notify-") + QString::number(id),
                        QStringLiteral("notification"), d);
        if (QTimer *old = m_timers.take(id)) {
            old->stop();
            old->deleteLater();
        }
        const int ms = expire_timeout > 0 ? qMin(expire_timeout, 12000)
                                          : 6000;
        auto *t = new QTimer(this);
        t->setSingleShot(true);
        connect(t, &QTimer::timeout, this, [this, id] {
            m_feed->end(QStringLiteral("notify-") + QString::number(id));
            if (QTimer *x = m_timers.take(id)) x->deleteLater();
        });
        m_timers.insert(id, t);
        t->start(ms);
        return id;
    }

    Q_NOREPLY void CloseNotification(uint id)
    {
        m_feed->end(QStringLiteral("notify-") + QString::number(id));
        if (QTimer *t = m_timers.take(id)) {
            t->stop();
            t->deleteLater();
        }
    }

    QStringList GetCapabilities() const
    {
        fprintf(stderr, "aegis-island: GetCapabilities called\n");
        fflush(stderr);
        return QStringList() << QStringLiteral("body");
    }

    // the OUT-PARAMETER form: four QString references, void return —
    // QtDBus fills what the message carries (nothing) and appends the
    // rest to the reply: exactly (ssss), no custom metatype needed
    void GetServerInformation(QString &name, QString &vendor,
                              QString &version, QString &specVersion) const
    {
        fprintf(stderr, "aegis-island: GetServerInformation called\n");
        fflush(stderr);
        name = QStringLiteral("aegis-island");
        vendor = QStringLiteral("AEGIS OS");
        version = QStringLiteral("1.0");
        specVersion = QStringLiteral("1.2");
    }
};

// ── ShapeSync — dock type + the per-frame capsule mask ──
class ShapeSync : public QObject {
    Q_OBJECT
    Display *m_dpy = nullptr;
    Window m_win = 0;
    int m_lw = -1, m_lh = -1, m_lx = -1, m_ly = -1, m_lcapw = -1,
        m_lcaph = -1, m_lr = -1;

    static int errorHandler(Display *, XErrorEvent *e)
    {
        // a destroyed window racing a mask apply must never kill the
        // island (the roundcorners lesson)
        if (e->error_code != BadWindow) {
            fprintf(stderr, "aegis-island: X error %d\n", e->error_code);
            fflush(stderr);
        }
        return 0;
    }

public:
    explicit ShapeSync(QObject *parent = nullptr) : QObject(parent) {}
    ~ShapeSync() override { if (m_dpy) XCloseDisplay(m_dpy); }

    // attach AFTER the window is created (winId materializes it): set
    // _NET_WM_WINDOW_TYPE_DOCK so kwin docks the island above every
    // normal window — the launcher overlay included
    Q_INVOKABLE void attach(QQuickWindow *w)
    {
        if (!w) return;
        m_dpy = XOpenDisplay(nullptr);
        if (!m_dpy) {
            fprintf(stderr, "aegis-island: cannot open display for shape\n");
            fflush(stderr);
            return;
        }
        XSetErrorHandler(errorHandler);
        m_win = w->winId();
        Atom t = XInternAtom(m_dpy, "_NET_WM_WINDOW_TYPE", False);
        Atom d = XInternAtom(m_dpy, "_NET_WM_WINDOW_TYPE_DOCK", False);
        XChangeProperty(m_dpy, m_win, t, XA_ATOM, 32, PropModeReplace,
                        (unsigned char *)&d, 1);
        // FAIL-INVISIBLE: the bounding shape starts EMPTY — a zero-sized
        // rectangle set over the (full, unshaped) default. If the QML
        // side never applies the capsule mask, the island renders
        // NOTHING, never the unmasked 420×140 ink canvas the user
        // photographed across the top of the desktop. applyMask()
        // replaces this with the real capsule before the first map.
        XRectangle none;
        none.x = 0;
        none.y = 0;
        none.width = 0;
        none.height = 0;
        XShapeCombineRectangles(m_dpy, m_win, ShapeBounding, 0, 0, &none,
                                1, ShapeSet, YXBanded);
        XSync(m_dpy, False);
    }

    // mask the canvas (cw×ch) down to the capsule rect (cx,cy,capw,caph)
    // with the island radius record. Called every animation frame; a
    // no-op when nothing moved.
    Q_INVOKABLE void mask(int cw, int ch, int cx, int cy, int capw,
                          int caph, int r)
    {
        if (!m_dpy || !m_win || capw <= 0 || caph <= 0) return;
        if (cw == m_lw && ch == m_lh && cx == m_lx && cy == m_ly &&
            capw == m_lcapw && caph == m_lcaph && r == m_lr)
            return;
        m_lw = cw; m_lh = ch; m_lx = cx; m_ly = cy;
        m_lcapw = capw; m_lcaph = caph; m_lr = r;

        if (r > capw / 2) r = capw / 2;
        if (r > caph / 2) r = caph / 2;
        if (r < 1) r = 1;

        XGCValues gcv;
        gcv.graphics_exposures = False;
        Pixmap pm = XCreatePixmap(m_dpy, m_win, (unsigned)cw, (unsigned)ch, 1);
        GC gc = XCreateGC(m_dpy, pm, GCGraphicsExposures, &gcv);
        XSetFunction(m_dpy, gc, GXset);
        XFillRectangle(m_dpy, pm, gc, 0, 0, (unsigned)cw, (unsigned)ch);
        // clear the four corner squares of the CAPSULE, then arc back
        XSetFunction(m_dpy, gc, GXclear);
        XFillRectangle(m_dpy, pm, gc, cx, cy, (unsigned)r, (unsigned)r);
        XFillRectangle(m_dpy, pm, gc, cx + capw - r, cy, (unsigned)r, (unsigned)r);
        XFillRectangle(m_dpy, pm, gc, cx, cy + caph - r, (unsigned)r, (unsigned)r);
        XFillRectangle(m_dpy, pm, gc, cx + capw - r, cy + caph - r,
                       (unsigned)r, (unsigned)r);
        XSetFunction(m_dpy, gc, GXset);
        XFillArc(m_dpy, pm, gc, cx, cy, 2 * r, 2 * r, 90 * 64, 90 * 64);
        XFillArc(m_dpy, pm, gc, cx + capw - 2 * r, cy, 2 * r, 2 * r,
                 0 * 64, 90 * 64);
        XFillArc(m_dpy, pm, gc, cx, cy + caph - 2 * r, 2 * r, 2 * r,
                 180 * 64, 90 * 64);
        XFillArc(m_dpy, pm, gc, cx + capw - 2 * r, cy + caph - 2 * r,
                 2 * r, 2 * r, 270 * 64, 90 * 64);
        // everything OUTSIDE the capsule rect is clipped too (the canvas
        // corners beyond the capsule's morphing reach)
        XSetFunction(m_dpy, gc, GXclear);
        XFillRectangle(m_dpy, pm, gc, 0, 0, (unsigned)cx, (unsigned)ch);
        XFillRectangle(m_dpy, pm, gc, cx + capw, 0,
                       (unsigned)(cw - cx - capw), (unsigned)ch);
        XFillRectangle(m_dpy, pm, gc, cx, cy + caph, (unsigned)capw,
                       (unsigned)(ch - cy - caph));
        XShapeCombineMask(m_dpy, m_win, ShapeBounding, 0, 0, pm, ShapeSet);
        XFreeGC(m_dpy, gc);
        XFreePixmap(m_dpy, pm);
        XFlush(m_dpy);
    }
};

// ── Power — the AC state (sysfs; the CI VM has no battery DBus stack) ──
class Power : public QObject {
    Q_OBJECT
public:
    Q_INVOKABLE bool acOnline() const
    {
        QDir ps(QStringLiteral("/sys/class/power_supply"));
        const QStringList supplies =
            ps.entryList(QDir::Dirs | QDir::NoDotAndDotDot);
        for (const QString &s : supplies) {
            QFile f(ps.filePath(s) + QStringLiteral("/online"));
            if (f.open(QIODevice::ReadOnly)) {
                if (f.readAll().trimmed().toInt() == 1) return true;
            }
        }
        return false;
    }
    Q_INVOKABLE int batteryPercent() const
    {
        QDir ps(QStringLiteral("/sys/class/power_supply"));
        const QStringList supplies =
            ps.entryList(QDir::Dirs | QDir::NoDotAndDotDot);
        for (const QString &s : supplies) {
            QFile f(ps.filePath(s) + QStringLiteral("/capacity"));
            if (f.open(QIODevice::ReadOnly))
                return f.readAll().trimmed().toInt();
        }
        return -1;
    }
};

static QString userName()
{
    struct passwd *pw = getpwuid(getuid());
    return pw ? QString::fromLocal8Bit(pw->pw_name)
              : QStringLiteral("aegis");
}

int main(int argc, char *argv[])
{
    QGuiApplication app(argc, argv);
    app.setOrganizationName(QStringLiteral("Aegis OS"));
    app.setApplicationName(QStringLiteral("aegis-island"));

    IslandFeed feed;
    ShapeSync shape;
    Power power;

    QQmlApplicationEngine engine;
    engine.rootContext()->setContextProperty(
        QStringLiteral("IslandFeed"), &feed);
    engine.rootContext()->setContextProperty(
        QStringLiteral("ShapeSync"), &shape);
    engine.rootContext()->setContextProperty(
        QStringLiteral("Power"), &power);
    engine.rootContext()->setContextProperty(
        QStringLiteral("UserName"), userName());
    engine.load(QUrl(QStringLiteral("qrc:/qml/Island.qml")));
    if (engine.rootObjects().isEmpty())
        return -1;

    // org.aegis.Island — the Live Activity API on the session bus
    auto *adaptor = new IslandAdaptor(&feed);
    Q_UNUSED(adaptor);
    // the session's notification daemon (CutefishOS 0.8 ships none):
    // every notify-send on the bus becomes an island card
    auto *notif = new NotificationAdaptor(&feed);
    Q_UNUSED(notif);
    // the media watcher — the island answers "some audio or video is
    // playing" with the Now Playing controls card, no app changes needed
    auto *mpris = new MprisWatcher(&feed, &app);
    Q_UNUSED(mpris);

    QDBusConnection bus = QDBusConnection::sessionBus();
    bus.registerObject(QStringLiteral("/org/aegis/Island"), &feed);
    bus.registerObject(QStringLiteral("/org/freedesktop/Notifications"),
                       &feed);
    if (!bus.registerService(QStringLiteral("org.aegis.Island")))
        fprintf(stderr, "aegis-island: registerService aegis failed\n");
    if (!bus.registerService(QStringLiteral("org.freedesktop.Notifications")))
        fprintf(stderr,
                "aegis-island: registerService notifications failed "
                "(another daemon owns the name)\n");

    return app.exec();
}

// X11 poisons the moc: Xlib.h #defines Bool int, and the moc-generated
// meta-type tables write QMetaType::Bool — with the macro alive that
// expands to QMetaType::int ("expected unqualified-id before 'int'",
// run 52262421012). The X declarations are fully parsed by now, so
// dropping the macro is safe. Same story as aegis-roundcorners' BadWindow
// handler: the X11 era always ends with a cleanup.
#undef Bool

#include "main.moc"
