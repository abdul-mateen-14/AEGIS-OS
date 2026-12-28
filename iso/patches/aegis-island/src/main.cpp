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
// call > aegisId > timer > media > charging > generic, top TWO render
// as the split capsule. Two shell-owned activities make the island real
// from the first second of a session: the welcome (generic, 6 s) and
// charging (published on the AC 0→1 transition, retired 6 s later).
#include <QGuiApplication>
#include <QQmlApplicationEngine>
#include <QQmlContext>
#include <QQuickWindow>
#include <QScreen>
#include <QDBusConnection>
#include <QDBusAbstractAdaptor>
#include <QDBusMetaType>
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
    if (kind == QLatin1String("call")) return 5;
    if (kind == QLatin1String("aegisId")) return 4;
    if (kind == QLatin1String("timer")) return 3;
    if (kind == QLatin1String("media")) return 2;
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
    QDBusConnection bus = QDBusConnection::sessionBus();
    bus.registerObject(QStringLiteral("/org/aegis/Island"), &feed);
    if (!bus.registerService(QStringLiteral("org.aegis.Island")))
        fprintf(stderr, "aegis-island: registerService failed\n");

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
