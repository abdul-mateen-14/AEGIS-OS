#!/usr/bin/env python3
"""make-ink-wallpaper.py — the AEGIS OS default desktop background.

The user's brand is BLACK AND WHITE ("why the color is not aegis black
and white") and the desktop must read premium ("make the whole desktop
more premium"). The previous default (aurora-ink) was premium but BLUE.

This generator composes the shipped monochrome dune plate
(branding/theme/wallpapers/graphite-dune.jpg — a black & white render,
the only plate in the set that already IS the brand palette) into the
desktop default:

    1. center-crop to the 16:10 design aspect, upscale to 2560x1600
    2. force pure monochrome (R = G = B — a color cast would break the
       brand), gentle tone curve that keeps the dunes' silver range
    3. soft vignette so the ink panels of the desktop fall into it
    4. the real Aegis mark laid in bottom-right at watermark opacity

Deterministic; one output: the includes.chroot JPEG the brand hook
copies over the stock Cutefish wallpaper.

Usage: python3 make-ink-wallpaper.py [out.jpg]
"""
import os
import sys
import numpy as np
from PIL import Image, ImageFilter

W, H = 2560, 1600
ASPECT = W / H

def smooth_step(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3 - 2 * t)

def render(mark_path, plate_path):
    plate = Image.open(plate_path).convert("L")

    # 1. center-crop to 16:10, then upscale to the design size
    pw, ph = plate.size
    target_w = min(pw, int(ph * ASPECT))
    target_h = min(ph, int(pw / ASPECT))
    left = (pw - target_w) // 2
    top = (ph - target_h) // 2
    plate = plate.crop((left, top, left + target_w, top + target_h))
    plate = plate.resize((W, H), Image.LANCZOS)
    # a light unsharp restores the dune edges after the upscale
    plate = plate.filter(ImageFilter.UnsharpMask(radius=2.2,
                                                 percent=68, threshold=2))

    g = np.asarray(plate).astype(np.float32)

    # 2. pure monochrome (already L) + tone: pull the floor toward ink
    #    without grey-lifting the silver range — the twilight curve that
    #    lets the dark panels of the desktop sit IN the wallpaper
    g = 255.0 * np.power(g / 255.0, 1.55)
    g = np.clip(g, 0, 255)

    yy, xx = np.mgrid[0:H, 0:W]
    u = xx / (W - 1.0)
    v = yy / (H - 1.0)

    # 3. vignette: edges fall into ink so the dark panels sit in it
    r = np.sqrt((u - 0.5) ** 2 + (v - 0.5) ** 2)
    g *= (1.0 - 0.34 * smooth_step(0.30, 0.80, r))

    # fine dither kills 8-bit banding
    rng = np.random.default_rng(20261228)
    g += rng.normal(0.0, 1.2, g.shape)
    g = np.clip(g, 0, 255).astype(np.uint8)

    im = Image.fromarray(g).convert("RGB")

    # 4. the mark: the real Aegis glyph, bottom-right, watermark opacity
    mark = Image.open(mark_path).convert("RGBA")
    target_w2 = 560
    target_h2 = int(mark.size[1] * target_w2 / mark.size[0])
    mark = mark.resize((target_w2, target_h2), Image.LANCZOS)
    a = np.array(mark).astype(np.float32)
    a[..., 3] = a[..., 3] * 0.07  # 7% — found, not seen
    mark = Image.fromarray(a.astype(np.uint8))
    mx = W - target_w2 - 150
    my = H - target_h2 - 120
    im = im.convert("RGBA")
    im.alpha_composite(mark, (mx, my))
    return im.convert("RGB")

if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    repo = os.path.join(here, "..", "..")
    mark_path = os.path.join(repo, "branding", "logos", "logo.png")
    plate_path = os.path.join(repo, "branding", "theme", "wallpapers",
                              "graphite-dune.jpg")
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        repo, "iso/live/config/includes.chroot/usr/share/backgrounds/"
        "aegis-aurora-ink.jpg")
    render(mark_path, plate_path).save(out, quality=92, subsampling=1)
    print(f"ink wallpaper written: {out}")
