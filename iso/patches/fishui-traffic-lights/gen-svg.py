#!/usr/bin/env python3
"""Generate the eight fishui 0.8 window-button SVGs as macOS traffic lights.

The old Aegis shell's TrafficLights.qml (old/shell/src/qml/TrafficLights.qml)
is the design contract: 3 x 12 px filled circles, macOS hues, a 1 px inset
border of the same hue darkened 40%.  fishui renders each SVG into an image
area of (buttonSize - 2 * iconMargins) px; the patched Window.qml uses
buttonSize 20 and iconMargins 2, so the image area is 16 x 16 and a 12 px dot
needs r = 12 * (7.9375 / 2) / 16 = 2.9766 svg units on the stock 7.9375
viewBox.  The border renders 1 px with stroke-width 7.9375 / 16 = 0.496.

Palette (identical to old/scripts/gen-aurorae-buttons.py):
  close     #FF5F57  border #993934
  minimize  #FEBC2E  border #98711B
  maximize  #28C840  border #187826
  restore   = maximize (the green dot; state swaps the file, not the look)

Writes the SVGs into light/ and dark/ next to this script and prints the
rendered geometry for the record.
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
VIEW = 7.9375          # stock fishui SVG viewBox side
IMG_PX = 16            # rendered image area (buttonSize 20 - 2 * iconMargins 2)
DOT_PX = 12.0          # the old folder's optical dot size
BORDER_PX = 1.0        # the old folder's 1 px inset border

BUTTONS = {
    "close":    ("#FF5F57", "#993934"),
    "minimize": ("#FEBC2E", "#98711B"),
    "maximize": ("#28C840", "#187826"),
    "restore":  ("#28C840", "#187826"),
}

r = DOT_PX * (VIEW / 2.0) / IMG_PX
stroke = BORDER_PX * VIEW / IMG_PX
cx = VIEW / 2.0

TEMPLATE = (
    '<svg width="30" height="30" version="1.1" viewBox="0 0 {view} {view}" '
    'xmlns="http://www.w3.org/2000/svg">\n'
    ' <circle cx="{cx}" cy="{cx}" r="{r}" fill="{hue}"/>\n'
    ' <circle cx="{cx}" cy="{cx}" r="{r}" fill="none" stroke="{border}" '
    'stroke-width="{stroke}"/>\n'
    '</svg>\n'
)

for mode in ("light", "dark"):
    outdir = os.path.join(HERE, "images", mode)
    os.makedirs(outdir, exist_ok=True)
    for name, (hue, border) in BUTTONS.items():
        svg = TEMPLATE.format(view=VIEW, cx=f"{cx:.5f}", r=f"{r:.5f}",
                              hue=hue, border=border, stroke=f"{stroke:.5f}")
        with open(os.path.join(outdir, f"{name}.svg"), "w") as f:
            f.write(svg)

print(f"dot {DOT_PX}px in {IMG_PX}px image area: r={r:.4f} svg units, "
      f"border stroke {stroke:.4f} svg units ({BORDER_PX}px)")
print(f"gap check: buttons 20px, dot inset (20-12)/2=4px each side, "
      f"row spacing 0 -> edge gap {4 + 0 + 4}px (old design: 8px)")
print("OK")
