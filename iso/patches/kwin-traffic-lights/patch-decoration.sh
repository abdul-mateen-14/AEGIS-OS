#!/bin/bash
# patch-decoration.sh — the kwin decoration gets the old shell's traffic-
# light anatomy. Exact-match edits with grep guards: the script fails
# loudly if upstream shifts (house rule — no silent no-ops).
#
# Evidence (run 53287822381, installer-wizard-t1): the wizard's kwin-drawn
# titlebar still showed ~16 px dots ~8 px apart in min/max/close order —
# the December image swap replaced the SVG FILES but the geometry lives in
# the C++: Button::paint renders the SVG into a HARDCODED 24 px imgRect
# (26 px hover plate) and Decoration::updateButtonsGeometry sizes every
# button to the full 30 px titlebar with 8 px spacing.
#
# Contract = old/shell/src/qml/TrafficLights.qml (the same one fishui
# follows): 20 px button cells, 12 px dots (the SVG carries the dot), 0
# spacing (dots 8 px apart via the SVG's own insets), vertically centered,
# and the close button FIRST — kwinrc ButtonsOnRight=XIA (the hook).
set -euxo pipefail

SRC="${1:-/src}"
DEC="$SRC/plugins/decoration/decoration.cpp"
BTN="$SRC/plugins/decoration/button.cpp"

# ── guards: the upstream lines we patch must exist verbatim ─────────────
grep -q "int btnSpacing = 8;" "$DEC"
grep -q "QSizeF(titleBarHeight(), titleBarHeight())" "$DEC"
grep -q "QRect btnRect(0, 0, 26 \* decoration->devicePixelRatio()," "$BTN"
grep -q "QRect imgRect(0, 0, 24 \* decoration->devicePixelRatio()," "$BTN"

# ── 1. the button cells: 20 px (not the full 30 px titlebar), 0 spacing,
#       vertically centered — the fishui Window.qml contract. ────────────
python3 - "$DEC" <<'PY'
import sys

path = sys.argv[1]
text = open(path).read()

old = """    int rightMargin = 2;
    int btnSpacing = 8;

    foreach (const QPointer<KDecoration2::DecorationButton> &button, m_leftButtons->buttons() + m_rightButtons->buttons()) {
        button.data()->setGeometry(QRectF(QPoint(0, 0), QSizeF(titleBarHeight(), titleBarHeight())));
    }

    if (!m_leftButtons->buttons().isEmpty()) {
        m_leftButtons->setPos(QPointF(0, 0));
        m_leftButtons->setSpacing(btnSpacing);
    }

    if (!m_rightButtons->buttons().isEmpty()) {
        m_rightButtons->setSpacing(btnSpacing);
        m_rightButtons->setPos(QPointF(size().width() - m_rightButtons->geometry().width() - rightMargin, 0));
    }"""

new = """    int rightMargin = 2;
    // AEGIS: the old shell's traffic-light anatomy (the same contract the
    // fishui Window.qml patch follows) — 20 px button cells with the 12 px
    // dot carried by the SVG, 0 spacing so the dots sit 8 px apart via the
    // SVG's own insets, vertically centered in the titlebar.
    int btnSpacing = 0;
    const qreal buttonSize = 20 * m_devicePixelRatio;
    const qreal buttonY = (titleBarHeight() - buttonSize) / 2.0;

    foreach (const QPointer<KDecoration2::DecorationButton> &button, m_leftButtons->buttons() + m_rightButtons->buttons()) {
        button.data()->setGeometry(QRectF(QPoint(0, 0), QSizeF(buttonSize, buttonSize)));
    }

    if (!m_leftButtons->buttons().isEmpty()) {
        m_leftButtons->setPos(QPointF(0, buttonY));
        m_leftButtons->setSpacing(btnSpacing);
    }

    if (!m_rightButtons->buttons().isEmpty()) {
        m_rightButtons->setSpacing(btnSpacing);
        m_rightButtons->setPos(QPointF(size().width() - m_rightButtons->geometry().width() - rightMargin, buttonY));
    }"""

assert old in text, "decoration.cpp geometry block drifted"
text = text.replace(old, new, 1)
open(path, "w").write(text)
print("decoration.cpp: 20px cells, spacing 0, y-centered")
PY

# ── 2. the paint rects: the SVG renders into 20 px (was 24), the hover
#       plate 20 px (was 26) — the dot lands at exactly 12 px. ───────────
python3 - "$BTN" <<'PY'
import sys

path = sys.argv[1]
text = open(path).read()

pairs = [
    ("    QRect btnRect(0, 0, 26 * decoration->devicePixelRatio(),\n"
     "                        26 * decoration->devicePixelRatio());",
     "    QRect btnRect(0, 0, 20 * decoration->devicePixelRatio(),\n"
     "                        20 * decoration->devicePixelRatio());"),
    ("    QRect imgRect(0, 0, 24 * decoration->devicePixelRatio(),\n"
     "                        24 * decoration->devicePixelRatio());",
     "    QRect imgRect(0, 0, 20 * decoration->devicePixelRatio(),\n"
     "                        20 * decoration->devicePixelRatio());"),
]
for old, new in pairs:
    assert old in text, f"button.cpp rect block drifted: {old.splitlines()[0]!r}"
    text = text.replace(old, new, 1)
open(path, "w").write(text)
print("button.cpp: btnRect/imgRect 26/24 -> 20/20")
PY

# ── 3. guards: the patched state is the ONLY acceptable state ───────────
grep -q "int btnSpacing = 0;" "$DEC"
grep -q "QSizeF(buttonSize, buttonSize)" "$DEC"
! grep -q "int btnSpacing = 8;" "$DEC"
grep -q "QRect btnRect(0, 0, 20 \* decoration->devicePixelRatio()," "$BTN"
grep -q "QRect imgRect(0, 0, 20 \* decoration->devicePixelRatio()," "$BTN"

echo "kwin decoration patched for traffic lights"
