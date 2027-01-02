#!/usr/bin/env python3
"""gen-svg.py — the kwin decoration's traffic-light images, at the old
shell's anatomy.

The kwin decoration renders each button SVG into a 20 px imgRect (see
patch-decoration.sh: imgRect 24 -> 20) and the button cell is 20 px, so
the dot must be 12 px = 60% of the 7.9375 viewBox -> r = 2.38125, with a
1 px darkened rim (stroke 7.9375/20 = 0.39688 viewBox units at the 20 px
render). Same hues + rim hues as the fishui window buttons:
  close    #FF5F57 / rim #993934
  minimize #FEBC2E / rim #98711B
  maximize #28C840 / rim #187826
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
R = 2.38125           # 12 px dot on a 20 px button (0.6 * 3.96875)
STROKE = 0.39688      # 1 px at the 20 px render
C = 3.96875           # viewBox center

BUTTONS = [
    ("close", "#FF5F57", "#993934"),
    ("minimize", "#FEBC2E", "#98711B"),
    ("maximize", "#28C840", "#187826"),
    ("restore", "#28C840", "#187826"),
]

for theme in ("light", "dark"):
    d = os.path.join(HERE, "images", theme)
    os.makedirs(d, exist_ok=True)
    for name, fill, rim in BUTTONS:
        svg = (
            '<svg width="30" height="30" version="1.1" viewBox="0 0 7.9375 7.9375" '
            'xmlns="http://www.w3.org/2000/svg">\n'
            f' <circle cx="{C}" cy="{C}" r="{R}" fill="{fill}"/>\n'
            f' <circle cx="{C}" cy="{C}" r="{R}" fill="none" stroke="{rim}" stroke-width="{STROKE}"/>\n'
            '</svg>\n'
        )
        with open(os.path.join(d, f"{name}_normal.svg"), "w") as f:
            f.write(svg)
        print("wrote", os.path.join(theme, f"{name}_normal.svg"))
