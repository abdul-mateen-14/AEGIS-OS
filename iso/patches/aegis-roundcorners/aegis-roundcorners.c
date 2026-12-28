/* aegis-roundcorners — rounded-rectangle X11 bounding shapes for every
 * normal top-level window, so the desktop reads as the rounded island
 * WITHOUT a compositor. The CI boot test runs the software path
 * (aegis-soft → KWIN_COMPOSE=NONE): kwin never composites, the shipped
 * kwin4_effect_roundedwindow can never load (softpipe compositing was
 * tried in runs 51944969039/51948564392 — kwin survives but paints
 * nothing under TCG), and every window came up square-cornered — the
 * user asked exactly this: "why there corners are not curved lik
 * squaroid". The XShape extension needs no GL: the daemon masks each
 * window with a rounded-rectangle pixmap (full rect, corners cleared,
 * quarter-circle arcs back in) every time a window maps or resizes.
 *
 * v2 — the DOCK joins the island language (the user: "make the dock
 * corners curved too"). Floating dock windows (the cutefish dock pill,
 * 520x55 bottom-center) are capsule-masked with radius h/2 capped 32 —
 * the SAME record the island geometry table uses (r = h/2, cap 32) —
 * while the statusbar (a dock-type window spanning the full width at
 * the top edge) stays square and flush. Docks are identified by the
 * type atom: _NET_WM_WINDOW_TYPE_DOCK + NOT touching the top edge +
 * narrower than 85% of the screen. Without a compositor the dock's
 * ARGB corners render black; the XShape mask clips them away and the
 * wallpaper shows through instead.
 *
 * v2 also LEAVES ALONE windows whose shape another client already
 * drives every frame: aegis-island masks its own canvas to the live
 * capsule geometry 60x/second, and a 400 ms poll re-rounding the whole
 * canvas would undo that between frames. WM_CLASS "aegis-island" gets
 * verdict 3: never shaped, never unshaped.
 *
 * v3 — the DOCK FINALLY ROUNDS ON THE LIVE DESKTOP. Run 52280312186
 * (e2e03b9) proved the v3 class-descent path dead in the field TOO: the
 * daemon shaped 1-of-N every pass but the dock pill stayed square. The
 * dock binary itself (cutefish-dock 0.8, strings) paints
 * "radius: root.compositing && style === 0 ? windowRadius : 0" — the
 * dock draws its OWN rounded background ONLY under a compositor and
 * ships NO setMask call at all — so without compositing the pill is
 * painted square and only an XShape bounding mask can curve it. Why the
 * root walk never reached it: kwin MANAGES the dock (it sits in
 * _NET_CLIENT_LIST — run 52280312186 CARD-STAGE client table), and the
 * frame the root walk sees carries no class the one-level descent can
 * match (kwin may nest the client deeper than one level). v4 adds a
 * SECOND walk over _NET_CLIENT_LIST — the client window itself always
 * carries WM_CLASS "cutefish-dock" — and capsules THAT window (the one
 * that owns the painted pixels) EVERY pass: a client that re-masks
 * itself (Qt setMask on resize, or kwin shape propagation) is
 * re-capsuled within one 400 ms poll. The root walk keeps the v3 class
 * verdicts for unmanaged windows and one-level frames.
 *
 * The type-atom path stays as the fallback for docks of other desktops.
 *
 * Skipped: InputOnly windows, windows below 64px in either dimension,
 * and _NET_WM_WINDOW_TYPE DESKTOP/MENU/TOOLTIP/SPLASH/POPUP_MENU/
 * COMBO/DND/NOTIFICATION (the full-screen desktop view, panels and
 * transient popups stay square by design). The launcher overlay and
 * normal windows ARE shaped — their corners open onto the wallpaper
 * behind them, which is the island look. On GL hardware the kwin
 * roundedwindow effect runs as well; applying both masks is harmless.
 *
 * Logs a one-line summary every pass to stderr → journald.
 */
#include <X11/Xlib.h>
#include <X11/Xatom.h>
#include <X11/Xutil.h>
#include <X11/extensions/shape.h>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define RADIUS 12
/* the dock corner radius, WINDOWS 11 PROPORTION (v5, user feedback
 * 2026-12-28: "dock corners are too much curved — fix it like the new
 * windows corners"). The island capsule record (r = h/2 capped 32) is
 * the Dynamic Island's own identity and stays there; the DOCK is a
 * taskbar and Windows 11 rounds its 48px taskbar with r = 8 — the same
 * 1:6 proportion on the cutefish dock's 55px height gives r ≈ 9-10.
 * A fixed 10px reads as the subtle Win11 rounding, not a pill. */
#define DOCK_RADIUS_WIN 10
#define POLL_USEC 400000 /* 400ms */

static Display *dpy;

/* best-effort daemon: BadWindow from a just-destroyed window (the prune
 * pass and the shape pass both race window teardown) must never kill the
 * process — log and continue */
static int error_handler(Display *d, XErrorEvent *e)
{
    (void)d;
    if (e->error_code != BadWindow) {
        fprintf(stderr, "aegis-roundcorners: X error %d request %d\n",
                e->error_code, e->request_code);
        fflush(stderr);
    }
    return 0;
}

static Atom a_net_wm_window_type;
static Atom a_net_client_list;
static Atom at_desktop, at_dock, at_menu, at_tooltip, at_splash,
    at_popup_menu, at_combo, at_dnd, at_notification;

/* last-shaped geometry, linear table (top-level count is small) */
struct shaped {
    Window w;
    int wd, ht;
    int verdict; /* 0 shape · 1 skip · 2 dock-capsule · 3 leave alone */
};
#define SKIPPED(s) ((s)->verdict == 1)
static struct shaped *tab;
static size_t tab_len, tab_cap;

static struct shaped *tab_find(Window w)
{
    for (size_t i = 0; i < tab_len; i++)
        if (tab[i].w == w) return &tab[i];
    return NULL;
}

/* classify a window's specialness:
 *   0 = shape it (normal windows + floating docks)
 *   1 = skip it (desktop view, panels, transients)
 *   2 = dock-round it (floating dock windows, Win11 radius)
 *   3 = leave it alone (aegis-island owns its own shape, 60x/s)
 * A dock window is FLOATING when it does not touch the top edge and
 * spans less than 85% of the screen width — the statusbar is a dock-
 * type window flush across the top and stays square; the cutefish
 * dock pill floats bottom-center and gets the capsule. */

/* class_matches — does this window (or, when the window carries no class
 * hint of its own — a kwin frame — any of its direct children) carry the
 * WM_CLASS atom `want`? Returns 1 on a match. Both res_class and res_name
 * are compared: the client table shows "cutefish-dock", "cutefish-dock"
 * but a different build could set only one of the two. */
static int class_one_window(Window w, const char *want)
{
    XClassHint ch;
    int hit = 0;
    if (!XGetClassHint(dpy, w, &ch)) return 0;
    if ((ch.res_class && strcmp(ch.res_class, want) == 0) ||
        (ch.res_name && strcmp(ch.res_name, want) == 0))
        hit = 1;
    if (ch.res_name) XFree(ch.res_name);
    if (ch.res_class) XFree(ch.res_class);
    return hit;
}

static int class_matches(Window w, const char *want)
{
    if (class_one_window(w, want)) return 1;
    /* framed: the frame window has no WM_CLASS; the client does */
    Window r, p, *kids = NULL;
    unsigned int n = 0;
    if (!XQueryTree(dpy, w, &r, &p, &kids, &n) || !kids) return 0;
    int hit = 0;
    for (unsigned int i = 0; i < n && !hit; i++)
        hit = class_one_window(kids[i], want);
    XFree(kids);
    return hit;
}

static int classify(Window w, int win_w, int win_h, int win_y)
{
    Atom actual;
    int fmt, verdict = 0;
    unsigned long n, rest;
    unsigned char *prop = NULL;

    /* v3 — class-based verdicts come FIRST. The type-atom dock path
     * never fired on the live desktop (run 52265105085: settings got its
     * radius but the dock stayed square — cutefish-dock 0.8 either does
     * not advertise _NET_WM_WINDOW_TYPE_DOCK, or kwin frames it and the
     * frame carries no properties at all, and either way the 64px floor
     * eats the 55px pill). WM_CLASS is the one identity every branch of
     * that decision tree still carries — the CARD-STAGE client table
     * proves it: WM_CLASS = "cutefish-dock", "cutefish-dock".
     *
     * The class may live one level down: a kwin-framed window is a frame
     * child of the root WITH NO class hint; the client holding WM_CLASS
     * is the frame's child. class_matches() checks the window itself and,
     * when the window has no class, its direct children. */
    if (class_matches(w, "aegis-island")) return 3;
    if (class_matches(w, "cutefish-dock")) return 2;
    if (class_matches(w, "cutefish-statusbar")) return 1;

    XClassHint ch;
    if (XGetClassHint(dpy, w, &ch)) {
        int island = ch.res_name && strcmp(ch.res_name, "aegis-island") == 0;
        if (ch.res_name) XFree(ch.res_name);
        if (ch.res_class) XFree(ch.res_class);
        if (island) return 3;
    }

    if (XGetWindowProperty(dpy, w, a_net_wm_window_type, 0, 64, False,
                           XA_ATOM, &actual, &fmt, &n, &rest,
                           &prop) == Success && prop) {
        Atom *a = (Atom *)prop;
        for (unsigned long i = 0; i < n; i++) {
            if (a[i] == at_dock) {
                int sw = XDisplayWidth(dpy, DefaultScreen(dpy));
                if (win_y > 4 && win_w < sw * 85 / 100)
                    verdict = 2;
                else
                    verdict = 1;
                break;
            }
            if (a[i] == at_desktop || a[i] == at_menu ||
                a[i] == at_tooltip || a[i] == at_splash ||
                a[i] == at_popup_menu || a[i] == at_combo ||
                a[i] == at_dnd || a[i] == at_notification) {
                verdict = 1;
                break;
            }
        }
        XFree(prop);
    }
    (void)win_h;
    return verdict;
}

static void shape_rounded_r(Window w, int wd, int ht, int rad)
{
    XGCValues gcv;
    gcv.graphics_exposures = False;
    Pixmap pm = XCreatePixmap(dpy, w, (unsigned)wd, (unsigned)ht, 1);
    GC gc = XCreateGC(dpy, pm, GCGraphicsExposures, &gcv);

    XSetFunction(dpy, gc, GXset);
    XFillRectangle(dpy, pm, gc, 0, 0, (unsigned)wd, (unsigned)ht);

    /* clear the four corner squares, then fill the quarter circles back;
     * radius never exceeds half the smaller side (a capsule at the cap) */
    if (rad > wd / 2) rad = wd / 2;
    if (rad > ht / 2) rad = ht / 2;
    if (rad < 1) rad = 1;
    XSetFunction(dpy, gc, GXclear);
    XFillRectangle(dpy, pm, gc, 0, 0, rad, rad);
    XFillRectangle(dpy, pm, gc, wd - rad, 0, rad, rad);
    XFillRectangle(dpy, pm, gc, 0, ht - rad, rad, rad);
    XFillRectangle(dpy, pm, gc, wd - rad, ht - rad, rad, rad);

    XSetFunction(dpy, gc, GXset);
    XFillArc(dpy, pm, gc, 0, 0, 2 * rad, 2 * rad, 90 * 64, 90 * 64);
    XFillArc(dpy, pm, gc, wd - 2 * rad, 0, 2 * rad, 2 * rad,
             0 * 64, 90 * 64);
    XFillArc(dpy, pm, gc, 0, ht - 2 * rad, 2 * rad, 2 * rad,
             180 * 64, 90 * 64);
    XFillArc(dpy, pm, gc, wd - 2 * rad, ht - 2 * rad, 2 * rad,
             2 * rad, 270 * 64, 90 * 64);

    XShapeCombineMask(dpy, w, ShapeBounding, 0, 0, pm, ShapeSet);
    XFreeGC(dpy, gc);
    XFreePixmap(dpy, pm);
}

static void shape_rounded(Window w, int wd, int ht)
{
    shape_rounded_r(w, wd, ht, RADIUS);
}

static void unshape(Window w)
{
    XShapeCombineMask(dpy, w, ShapeBounding, 0, 0, None, ShapeSet);
}

int main(void)
{
    int ev_base, err_base;
    Window root;
    struct timespec ts = {0, POLL_USEC};

    /* the prune pass probes windows that may have just been destroyed —
     * without this handler the default Xlib handler exits the process on
     * the first BadWindow (caught by the Xvfb functional test) */
    XSetErrorHandler(error_handler);

    dpy = XOpenDisplay(NULL);
    if (!dpy) {
        fprintf(stderr, "aegis-roundcorners: cannot open display\n");
        return 1;
    }
    if (!XShapeQueryExtension(dpy, &ev_base, &err_base)) {
        fprintf(stderr, "aegis-roundcorners: no XShape extension\n");
        return 1;
    }
    root = DefaultRootWindow(dpy);

    a_net_wm_window_type = XInternAtom(dpy, "_NET_WM_WINDOW_TYPE", False);
    at_desktop = XInternAtom(dpy, "_NET_WM_WINDOW_TYPE_DESKTOP", False);
    at_dock = XInternAtom(dpy, "_NET_WM_WINDOW_TYPE_DOCK", False);
    at_menu = XInternAtom(dpy, "_NET_WM_WINDOW_TYPE_MENU", False);
    at_tooltip = XInternAtom(dpy, "_NET_WM_WINDOW_TYPE_TOOLTIP", False);
    at_splash = XInternAtom(dpy, "_NET_WM_WINDOW_TYPE_SPLASH", False);
    at_popup_menu = XInternAtom(dpy, "_NET_WM_WINDOW_TYPE_POPUP_MENU", False);
    at_combo = XInternAtom(dpy, "_NET_WM_WINDOW_TYPE_COMBO", False);
    at_dnd = XInternAtom(dpy, "_NET_WM_WINDOW_TYPE_DND", False);
    at_notification = XInternAtom(dpy, "_NET_WM_WINDOW_TYPE_NOTIFICATION", False);
    a_net_client_list = XInternAtom(dpy, "_NET_CLIENT_LIST", False);

    fprintf(stderr, "aegis-roundcorners: running, radius %d\n", RADIUS);
    fflush(stderr);

    for (;;) {
        Window r, parent;
        Window *kids = NULL;
        unsigned int n = 0;
        size_t live = 0, shaped_now = 0;
        time_t now = time(NULL);

        if (XQueryTree(dpy, root, &r, &parent, &kids, &n) && kids) {
            for (unsigned int i = 0; i < n; i++) {
                Window w = kids[i];
                XWindowAttributes at;
                if (!XGetWindowAttributes(dpy, w, &at)) continue;
                if (at.class == InputOnly || at.map_state != IsViewable)
                    continue;
                /* classify FIRST — the 64px floor that guards normal
                 * windows against 1px helper shells must NOT eat the
                 * floating dock: the cutefish dock pill is 55px tall,
                 * smaller than the floor, and exactly what v2 exists to
                 * capsule. Docks get their own 20px floor. */
                struct shaped *s = tab_find(w);
                int verdict = classify(w, at.width, at.height, at.y);
                if (verdict == 3) {
                    /* the island self-shapes: hands off entirely */
                    if (!s) {
                        if (tab_len == tab_cap) {
                            tab_cap = tab_cap ? tab_cap * 2 : 32;
                            tab = realloc(tab, tab_cap * sizeof(*tab));
                            if (!tab) exit(2);
                        }
                        s = &tab[tab_len++];
                        s->w = w;
                    }
                    s->wd = at.width;
                    s->ht = at.height;
                    s->verdict = verdict;
                    live++;
                    continue;
                }
                if (verdict == 0 && (at.width < 64 || at.height < 64))
                    continue;
                if (verdict == 2 && (at.width < 20 || at.height < 20))
                    continue;
                if (verdict == 1) {
                    /* once, in case it was shaped before becoming special */
                    if (!s || !SKIPPED(s)) unshape(w);
                } else if (verdict == 2) {
                    /* floating dock → the Windows 11 rounding: fixed 10px
                     * (the 1:6 taskbar proportion), NOT the island capsule
                     * r = h/2 — v5 user feedback: the full capsule read as
                     * "too much curved". The dock window is exactly the
                     * visible bar (no shadow margin — there is no
                     * compositor to paint one), so the mask IS the dock's
                     * silhouette. */
                    int dr = at.height / 2;
                    if (dr > DOCK_RADIUS_WIN) dr = DOCK_RADIUS_WIN;
                    if (!s || s->wd != at.width || s->ht != at.height ||
                        s->verdict != 2) {
                        shape_rounded_r(w, at.width, at.height, dr);
                        shaped_now++;
                    }
                } else if (!s || s->wd != at.width || s->ht != at.height ||
                           SKIPPED(s) || s->verdict != 0) {
                    shape_rounded(w, at.width, at.height);
                    shaped_now++;
                }
                if (!s) {
                    if (tab_len == tab_cap) {
                        tab_cap = tab_cap ? tab_cap * 2 : 32;
                        tab = realloc(tab, tab_cap * sizeof(*tab));
                        if (!tab) exit(2);
                    }
                    s = &tab[tab_len++];
                    s->w = w;
                }
                s->wd = at.width;
                s->ht = at.height;
                s->verdict = verdict;
                live++;
            }
            XFree(kids);
        }

        /* v4 — the CLIENT-LIST walk. _NET_CLIENT_LIST is maintained by
         * the window manager and carries MANAGED clients DIRECTLY: the
         * cutefish dock sits there (run 52280312186 CARD-STAGE client
         * table) with its WM_CLASS reachable no matter how deeply kwin
         * nests it under a frame the root walk cannot classify. The
         * capsule lands on the CLIENT window — the one that owns the
         * painted pixels — and is re-applied EVERY pass: the dock ships
         * no setMask, but kwin propagates client shapes to frames and a
         * future dock build may start masking itself; one 400 ms poll
         * then heals it. Only "cutefish-dock" is capsule'd here — the
         * island is not in this walk's interest (it self-shapes and
         * takes verdict 3 in the root walk; its client never carries
         * the dock class), the statusbar is deliberately square. */
        {
            Atom actual;
            int fmt;
            unsigned long ncl, rest;
            unsigned char *data = NULL;
            if (XGetWindowProperty(dpy, root, a_net_client_list, 0, 4096,
                                   False, XA_WINDOW, &actual, &fmt, &ncl,
                                   &rest, &data) == Success && data && ncl) {
                Window *cl = (Window *)data;
                for (unsigned long i = 0; i < ncl; i++) {
                    Window w = cl[i];
                    XWindowAttributes at;
                    if (!XGetWindowAttributes(dpy, w, &at)) continue;
                    if (at.class == InputOnly ||
                        at.map_state != IsViewable)
                        continue;
                    if (!class_one_window(w, "cutefish-dock")) continue;
                    if (at.width < 20 || at.height < 20) continue;
                    struct shaped *s = tab_find(w);
                    int changed = !s || s->wd != at.width ||
                                  s->ht != at.height;
                    /* v5 — the Win11 rounding, same as the root walk */
                    int dr = at.height / 2;
                    if (dr > DOCK_RADIUS_WIN) dr = DOCK_RADIUS_WIN;
                    /* EVERY pass — see the block comment above */
                    shape_rounded_r(w, at.width, at.height, dr);
                    if (changed) shaped_now++;
                    if (!s) {
                        if (tab_len == tab_cap) {
                            tab_cap = tab_cap ? tab_cap * 2 : 32;
                            tab = realloc(tab, tab_cap * sizeof(*tab));
                            if (!tab) exit(2);
                        }
                        s = &tab[tab_len++];
                        s->w = w;
                    }
                    s->wd = at.width;
                    s->ht = at.height;
                    s->verdict = 2;
                    live++;
                }
                XFree(data);
            }
        }

        /* prune dead windows from the table */
        for (size_t i = 0; i < tab_len;) {
            XWindowAttributes at;
            if (XGetWindowAttributes(dpy, tab[i].w, &at)) {
                i++;
                continue;
            }
            tab[i] = tab[tab_len - 1];
            tab_len--;
        }

        if (shaped_now)
            fprintf(stderr, "aegis-roundcorners %ld: shaped %zu of %zu\n",
                    (long)now, shaped_now, live);
        nanosleep(&ts, NULL);
    }
}
