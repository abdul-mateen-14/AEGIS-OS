#!/bin/bash
# patch-window.sh — apply the traffic-light geometry to the fishui 0.8 tree.
# /src = cloned cutefishos-ubuntu/fishui. Exact-match edits with grep guards:
# the script fails loudly if upstream shifts (house rule — no silent no-ops).
set -euxo pipefail

SRC="${1:-/src}"
W="$SRC/src/controls/Window.qml"

# ── guard: the upstream lines we patch must exist verbatim ──────────────
grep -q "property int buttonSize: 31" "$W"
grep -q "spacing: FishUI.Units.smallSpacing" "$W"

# ── 1. the buttons shrink: 31 -> 20 (the old folder's 18px cell + room
#       for the hover plate; the dot stays 12px optical) ─────────────────
sed -i 's/property int buttonSize: 31/property int buttonSize: 20/' "$W"

# ── 2. the buttons close in: the window-buttons RowLayout drops the 6px
#       smallSpacing so the dots sit 8px apart (4px inset + 0 spacing +
#       4px inset), the old TrafficLights.qml geometry. ONLY the window
#       buttons row is touched: the row that carries "// Window buttons". ─
python3 - "$W" <<'PY'
import sys
path = sys.argv[1]
text = open(path).read()
marker = "// Window buttons"
i = text.find(marker)
assert i >= 0, "marker '// Window buttons' not found"
# the row's own "spacing: FishUI.Units.smallSpacing" sits ABOVE the marker
# inside the same RowLayout block; patch the nearest occurrence before it.
head, tail = text[:i], text[i:]
j = head.rfind("spacing: FishUI.Units.smallSpacing")
assert j >= 0, "window-buttons RowLayout spacing not found"
# confirm the spacing belongs to a RowLayout (the line just above declares it)
ctx = head[max(0, j - 120):j]
assert "RowLayout" in ctx, f"unexpected spacing context: {ctx!r}"
head = head[:j] + "spacing: 0" + head[j + len("spacing: FishUI.Units.smallSpacing"):]
open(path, "w").write(head + tail)
print("window-buttons row spacing: 6 -> 0")
PY

# ── 3. guards: the patched state is the ONLY acceptable state ───────────
grep -q "property int buttonSize: 20" "$W"
! grep -q "property int buttonSize: 31" "$W"

echo "fishui Window.qml patched for traffic lights"
