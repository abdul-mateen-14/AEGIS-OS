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

# ── 3. the ORDER matches the old shell contract: close, minimize,
#       maximize (macOS anatomy — red dot leftmost). Upstream 0.8 rows
#       are minimize, maximize, close (close rightmost); the user's
#       reference is old/shell/src/qml/TrafficLights.qml whose model is
#       close/min/max in that order. ─────────────────────────────────────
python3 - "$W" <<'PY'
import sys

path = sys.argv[1]
text = open(path).read()
marker = "// Window buttons"
i = text.find(marker)
assert i >= 0, "marker '// Window buttons' not found"

# the enclosing RowLayout: the nearest 'RowLayout {' at or before the marker
row_start = text.rfind("RowLayout {", 0, i)
assert row_start >= 0, "window-buttons RowLayout not found"

# brace-walk to the row's closing brace (the block carries no brace-bearing
# string literals — qrc source strings are brace-free)
depth = 0
row_end = None
for k in range(row_start, len(text)):
    if text[k] == "{":
        depth += 1
    elif text[k] == "}":
        depth -= 1
        if depth == 0:
            row_end = k + 1
            break
assert row_end, "window-buttons RowLayout end not found"

row = text[row_start:row_end]

# split the row into the three RoundImageButton blocks by brace depth
spans = []
pos = 0
while True:
    b = row.find("RoundImageButton {", pos)
    if b < 0:
        break
    d = 0
    for k in range(b, len(row)):
        if row[k] == "{":
            d += 1
        elif row[k] == "}":
            d -= 1
            if d == 0:
                spans.append((b, k + 1))
                break
    pos = k + 1
assert len(spans) == 3, f"expected 3 window buttons, found {len(spans)}"

blocks = [row[a:b] for a, b in spans]
seps = [row[spans[n][1]:spans[n + 1][0]] for n in range(2)]
for name in ("minimize.svg", "maximize.svg", "close.svg"):
    assert sum(name in blk for blk in blocks) == 1, f"missing {name} block"

by_key = {
    # upstream block order is minimize, maximize, close — proven above.
    # The OLD shell row is close, minimize, maximize.
    "close.svg": blocks[2],
    "minimize.svg": blocks[0],
    "maximize.svg": blocks[1],
}
# upstream row order = minimize, maximize, close — proven, not assumed
assert "minimize.svg" in blocks[0] and "maximize.svg" in blocks[1] and "close.svg" in blocks[2], \
    "upstream row order shifted; reorder contract is stale"

prefix = row[: spans[0][0]]
suffix = row[spans[2][1]:]
new_row = prefix + by_key["close.svg"] + seps[0] + by_key["minimize.svg"] + seps[1] + by_key["maximize.svg"] + suffix

text = text[:row_start] + new_row + text[row_end:]
open(path, "w").write(text)
print("window-buttons order: close, minimize, maximize (old shell anatomy)")
PY

# ── 4. guards: the patched state is the ONLY acceptable state ───────────
grep -q "property int buttonSize: 20" "$W"
! grep -q "property int buttonSize: 31" "$W"
# the close block must sit BEFORE the minimize block now (old shell order)
test "$(grep -n 'close.svg' "$W" | head -1 | cut -d: -f1)" -lt "$(grep -n 'minimize.svg' "$W" | head -1 | cut -d: -f1)"

echo "fishui Window.qml patched for traffic lights"
