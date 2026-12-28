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
 * Skipped: InputOnly windows, windows below 64px in either dimension,
 * and _NET_WM_WINDOW_TYPE DESKTOP/DOCK/MENU/TOOLTIP/SPLASH/POPUP_MENU/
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
#include <X11/extensions/shape.h>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define RADIUS 12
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
static Atom at_desktop, at_dock, at_menu, at_tooltip, at_splash,
    at_popup_menu, at_combo, at_dnd, at_notification;

/* last-shaped geometry, linear table (top-level count is small) */
struct shaped {
    Window w;
    int wd, ht;
    int skipped;
};
static struct shaped *tab;
static size_t tab_len, tab_cap;

static struct shaped *tab_find(Window w)
{
    for (size_t i = 0; i < tab_len; i++)
        if (tab[i].w == w) return &tab[i];
    return NULL;
}

static int type_skip(Window w)
{
    Atom actual;
    int fmt;
    unsigned long n, rest;
    unsigned char *prop = NULL;
    int skip = 0;
    if (XGetWindowProperty(dpy, w, a_net_wm_window_type, 0, 64, False,
                           XA_ATOM, &actual, &fmt, &n, &rest,
                           &prop) == Success && prop) {
        Atom *a = (Atom *)prop;
        for (unsigned long i = 0; i < n; i++)
            if (a[i] == at_desktop || a[i] == at_dock || a[i] == at_menu ||
                a[i] == at_tooltip || a[i] == at_splash ||
                a[i] == at_popup_menu || a[i] == at_combo ||
                a[i] == at_dnd || a[i] == at_notification) {
                skip = 1;
                break;
            }
        XFree(prop);
    }
    return skip;
}

static void shape_rounded(Window w, int wd, int ht)
{
    XGCValues gcv;
    gcv.graphics_exposures = False;
    Pixmap pm = XCreatePixmap(dpy, w, (unsigned)wd, (unsigned)ht, 1);
    GC gc = XCreateGC(dpy, pm, GCGraphicsExposures, &gcv);

    XSetFunction(dpy, gc, GXset);
    XFillRectangle(dpy, pm, gc, 0, 0, (unsigned)wd, (unsigned)ht);

    /* clear the four corner squares, then fill the quarter circles back */
    XSetFunction(dpy, gc, GXclear);
    XFillRectangle(dpy, pm, gc, 0, 0, RADIUS, RADIUS);
    XFillRectangle(dpy, pm, gc, wd - RADIUS, 0, RADIUS, RADIUS);
    XFillRectangle(dpy, pm, gc, 0, ht - RADIUS, RADIUS, RADIUS);
    XFillRectangle(dpy, pm, gc, wd - RADIUS, ht - RADIUS, RADIUS, RADIUS);

    XSetFunction(dpy, gc, GXset);
    XFillArc(dpy, pm, gc, 0, 0, 2 * RADIUS, 2 * RADIUS, 90 * 64, 90 * 64);
    XFillArc(dpy, pm, gc, wd - 2 * RADIUS, 0, 2 * RADIUS, 2 * RADIUS,
             0 * 64, 90 * 64);
    XFillArc(dpy, pm, gc, 0, ht - 2 * RADIUS, 2 * RADIUS, 2 * RADIUS,
             180 * 64, 90 * 64);
    XFillArc(dpy, pm, gc, wd - 2 * RADIUS, ht - 2 * RADIUS, 2 * RADIUS,
             2 * RADIUS, 270 * 64, 90 * 64);

    XShapeCombineMask(dpy, w, ShapeBounding, 0, 0, pm, ShapeSet);
    XFreeGC(dpy, gc);
    XFreePixmap(dpy, pm);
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
                if (at.width < 64 || at.height < 64) continue;

                struct shaped *s = tab_find(w);
                int skip = type_skip(w);
                if (skip) {
                    /* once, in case it was shaped before becoming special */
                    if (!s || !s->skipped) unshape(w);
                } else if (!s || s->wd != at.width || s->ht != at.height ||
                           s->skipped) {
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
                s->skipped = skip;
                live++;
            }
            XFree(kids);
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
