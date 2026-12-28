/* selftest.c — the functional contract for aegis-roundcorners, run
 * against Xvfb inside the jammy build container (build.sh calls this
 * AFTER compiling the daemon; a FAIL fails the deb build and the CI
 * step).
 *
 * The six windows reproduce the live desktop's decision tree — the
 * cases run 52265105085 (30e5b56) taught us about, plus the v3 class
 * paths:
 *
 *   1. dock-u          unmanaged dock: WM_CLASS cutefish-dock, NO type
 *                      atom, 520x55 bottom-center  → capsule (v3 class
 *                      path; the v2 atom path never saw this window)
 *   2. dock-t          the same pill WITH _NET_WM_WINDOW_TYPE_DOCK
 *                      → capsule (the v2 fallback must keep working)
 *   3. frame+dock-c    a kwin-style FRAME window with no class hint of
 *                      its own holding a client child with WM_CLASS
 *                      cutefish-dock → the FRAME gets the capsule
 *   4. statusbar       WM_CLASS cutefish-statusbar, 1280x25 flush top
 *                      → stays square (verdict 1)
 *   5. island          WM_CLASS aegis-island → never touched (verdict 3,
 *                      the self-shaping canvas)
 *   6. normal          400x300 ordinary window → r12 rounded
 *   7. small           30x30 → below the 64px floor, untouched
 *
 * Resize contract: growing dock-u re-shapes (the dock changes width
 * every time an icon enters or leaves the pinned list).
 *
 * Assertion mechanics: XShapeQueryExtents' bounding_shaped flag (0 =
 * no bounding shape set by anyone). For the shaped windows the region
 * area (XShapeGetRectangles sum) must come in BELOW the full window
 * area — the corners were actually cut, not just a full-rect mask
 * stamped.
 */
#include <X11/Xlib.h>
#include <X11/Xatom.h>
#include <X11/Xutil.h>
#include <X11/extensions/shape.h>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
static int fails = 0;

static void expect(const char *what, int cond)
{
    printf("  %-52s %s\n", what, cond ? "PASS" : "FAIL");
    if (!cond) fails++;
}

static void set_class(Display *d, Window w, const char *name, const char *cls)
{
    XClassHint ch;
    ch.res_name = (char *)name;
    ch.res_class = (char *)cls;
    XSetClassHint(d, w, &ch);
}

static void set_dock_type(Display *d, Window w)
{
    Atom a = XInternAtom(d, "_NET_WM_WINDOW_TYPE", False);
    Atom dock = XInternAtom(d, "_NET_WM_WINDOW_TYPE_DOCK", False);
    XChangeProperty(d, w, a, XA_ATOM, 32, PropModeReplace,
                    (unsigned char *)&dock, 1);
}

/* pretend to be the window manager: _NET_CLIENT_LIST is just a property
 * on the root and the daemon reads it as one. Without a WM the X server
 * never maintains it, so the v4 client-list walk is exercised by
 * setting it here for the windows the test wants managed. */
static void set_client_list(Display *d, Window root, Window *wins, int n)
{
    Atom a = XInternAtom(d, "_NET_CLIENT_LIST", False);
    XChangeProperty(d, root, a, XA_WINDOW, 32, PropModeReplace,
                    (unsigned char *)wins, n);
}

static Window mkwin(Display *d, Window parent, int x, int y, int w, int h,
                    const char *name, const char *cls)
{
    XSetWindowAttributes at;
    at.override_redirect = True; /* unmanaged: the daemon sees these as
                                    direct children of the parent */
    Window win = XCreateWindow(d, parent, x, y, (unsigned)w, (unsigned)h,
                               0, CopyFromParent, InputOutput,
                               CopyFromParent, CWOverrideRedirect, &at);
    if (name) set_class(d, win, name, cls);
    XMapWindow(d, win);
    return win;
}

static int bounding_shaped(Display *d, Window w)
{
    int b = 0, c = 0;
    int x, y;
    unsigned int bw, bh, cw, ch;
    XShapeQueryExtents(d, w, &b, &x, &y, &bw, &bh, &c, &x, &y, &cw, &ch);
    return b;
}

static long shaped_area(Display *d, Window w)
{
    int count, ordering;
    XRectangle *rects = XShapeGetRectangles(d, w, ShapeBounding,
                                            &count, &ordering);
    if (!rects) return -1;
    long area = 0;
    for (int i = 0; i < count; i++)
        area += (long)rects[i].width * rects[i].height;
    XFree(rects);
    return area;
}

int main(void)
{
    Display *d = XOpenDisplay(NULL);
    if (!d) { fprintf(stderr, "selftest: cannot open display\n"); return 2; }
    int scr = DefaultScreen(d);
    Window root = RootWindow(d, scr);
    int sw = XDisplayWidth(d, scr), sh = XDisplayHeight(d, scr);

    /* the frame hosts its client as a mapped child; the frame itself is
     * an override-redirect child of the root exactly like kwin's frame
     * (no WM_CLASS on the frame, the client carries it) */
    XSetWindowAttributes at;
    at.override_redirect = True;
    Window frame = XCreateWindow(d, root, 380, 640, 520, 55, 0,
                                 CopyFromParent, InputOutput,
                                 CopyFromParent, CWOverrideRedirect, &at);
    XMapWindow(d, frame);
    Window dock_c = mkwin(d, frame, 0, 0, 520, 55,
                          "cutefish-dock", "cutefish-dock");

    Window dock_u = mkwin(d, root, 380, 720, 520, 55,
                          "cutefish-dock", "cutefish-dock");
    Window dock_t = mkwin(d, root, 380, 570, 520, 55,
                          "cutefish-dock", "cutefish-dock");
    set_dock_type(d, dock_t);
    Window statusbar = mkwin(d, root, 0, 0, sw, 25,
                             "cutefish-statusbar", "cutefish-statusbar");
    Window island = mkwin(d, root, (sw - 420) / 2, 26, 420, 140,
                          "aegis-island", "aegis-island");
    Window normal = mkwin(d, root, 100, 200, 400, 300,
                          "cutefish-settings", "cutefish-settings");
    Window small = mkwin(d, root, 600, 400, 30, 30,
                         "xterm", "xterm");

    /* the v4 case: a kwin-style NESTED frame — root → frame (no class)
     * → deco wrapper (no class) → client (cutefish-dock). The root
     * walk's one-level descent sees only the deco wrapper (no class) →
     * verdict 0 → the 64px floor eats the 55px frame — exactly what the
     * live desktop does. The client-list walk reaches the client
     * directly; the harness pretends to be the WM via _NET_CLIENT_LIST. */
    XSetWindowAttributes atf;
    atf.override_redirect = True;
    Window frame2 = XCreateWindow(d, root, 380, 480, 520, 55, 0,
                                  CopyFromParent, InputOutput,
                                  CopyFromParent, CWOverrideRedirect, &atf);
    XMapWindow(d, frame2);
    Window deco2 = XCreateWindow(d, frame2, 0, 0, 520, 55, 0,
                                 CopyFromParent, InputOutput, CopyFromParent,
                                 CWOverrideRedirect, &atf);
    XMapWindow(d, deco2);
    Window nested = mkwin(d, deco2, 0, 0, 520, 55,
                          "cutefish-dock", "cutefish-dock");
    {
        Window managed[2] = { nested, normal };
        set_client_list(d, root, managed, 2);
    }
    XFlush(d);

    /* the daemon polls every 400 ms; two passes for margin */
    sleep(2);

    printf("aegis-roundcorners selftest (Xvfb %dx%d):\n", sw, sh);
    expect("unmanaged dock (class, no atom) is Win11-rounded",
           bounding_shaped(d, dock_u));
    expect("atom dock (_NET_WM_WINDOW_TYPE_DOCK) is Win11-rounded",
           bounding_shaped(d, dock_t));
    expect("framed dock: the FRAME carries the Win11 rounding",
           bounding_shaped(d, frame));
    expect("statusbar stays square (no shape)",
           !bounding_shaped(d, statusbar));
    expect("island stays untouched (no shape)",
           !bounding_shaped(d, island));
    expect("normal window is rounded", bounding_shaped(d, normal));
    expect("30x30 helper is below the floor (no shape)",
           !bounding_shaped(d, small));

    /* the masks must actually CUT corners: shaped area < full area */
    long full = 520L * 55;
    long au = shaped_area(d, dock_u);
    long at_ = shaped_area(d, dock_t);
    long af = shaped_area(d, frame);
    long an = shaped_area(d, normal);

    /* v5: the client-list walk rounds the NESTED dock client directly */
    expect("nested dock client is Win11-rounded via _NET_CLIENT_LIST",
           bounding_shaped(d, nested));
    long anest = shaped_area(d, nested);
    expect("nested capsule area < full rect", anest > 0 && anest < 520L * 55);
    /* ... and does NOT capsule the non-dock client in the same list */
    expect("settings client (non-dock) keeps its r12, area still < full",
           an > 0 && an < 400L * 300);

    expect("dock-u Win11 area < full rect", au > 0 && au < full);
    expect("dock-t Win11 area < full rect", at_ > 0 && at_ < full);
    expect("framed Win11 area < full rect", af > 0 && af < full);
    expect("normal r12 area < full rect", an > 0 && an < 400L * 300);

    /* v5 — the radius is PINNED to the Windows 11 proportion (r = 10 on
     * a 520x55 dock): the rounded-rect area is w*h - (4-π)·r² ≈ 28514,
     * while the OLD full capsule (r = h/2 = 27.5) came out ≈ 27951 —
     * the band [28400, 28560] admits only the Win11 rounding and fails
     * if anyone reverts the dock to the island capsule record. */
    expect("dock-u radius pinned to Win11 r10 (area band)",
           au >= 28400 && au <= 28560);
    expect("nested radius pinned to Win11 r10 (area band)",
           anest >= 28400 && anest <= 28560);

    /* resize contract: the dock changes width whenever the pinned list
     * changes — the daemon must re-shape, not lose the rounding */
    XMoveResizeWindow(d, dock_u, 350, 720, 560, 55);
    XFlush(d);
    sleep(2);
    expect("after resize to 560px the dock is still Win11-rounded",
           bounding_shaped(d, dock_u));
    long ar = shaped_area(d, dock_u);
    expect("resized Win11 area < full rect", ar > 0 && ar < 560L * 55);
    expect("resized radius still pinned to Win11 r10 (area band)",
           ar >= 30600 && ar <= 30760);

    /* cleanup */
    XDestroyWindow(d, nested);
    XDestroyWindow(d, deco2);
    XDestroyWindow(d, frame2);
    XDestroyWindow(d, dock_c);
    XDestroyWindow(d, frame);
    XDestroyWindow(d, dock_u);
    XDestroyWindow(d, dock_t);
    XDestroyWindow(d, statusbar);
    XDestroyWindow(d, island);
    XDestroyWindow(d, normal);
    XDestroyWindow(d, small);
    XCloseDisplay(d);

    printf("%s (%d failure%s)\n", fails ? "SELFTEST FAILED" : "ALL PASS",
           fails, fails == 1 ? "" : "s");
    return fails ? 1 : 0;
}
