#!/usr/bin/env python3
"""Render the standby card used for state/frame_*.jpg and state/live.jpg.

Usage:  python deploy/standby_card.py            # FC Goa defaults
        python deploy/standby_card.py --line1 "..." --line2 "..."
Requires: pillow (pip install pillow)
"""
from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT_DIR = "/usr/share/fonts/truetype/dejavu"
BG = (5, 7, 10)
TITLE = (214, 222, 230)
GREEN = (37, 224, 110)
GREY = (130, 150, 168)


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(f"{FONT_DIR}/{name}", size)


def render(w: int, h: int, line1: str, line2: str) -> Image.Image:
    scale = w / 640.0
    img = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(img)
    cx = w / 2

    f_title = font("DejaVuSans.ttf", int(30 * scale))
    f_line = font("DejaVuSansMono.ttf", int(13 * scale))
    f_meta = font("DejaVuSansMono.ttf", int(13 * scale))

    y = h * 0.34
    d.text((cx, y), "OPTI ANALYSE", font=f_title, fill=TITLE, anchor="mm")
    y += 46 * scale
    d.text((cx, y), line1, font=f_line, fill=GREEN, anchor="mm")
    y += 34 * scale
    d.text((cx, y), line2, font=f_meta, fill=GREY, anchor="mm")
    return img


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--line1", default="STANDBY \u00b7 CAPTURE STARTS 19:15 IST")
    ap.add_argument("--line2", default="FC GOA vs MOHUN BAGAN \u00b7 19:30 IST")
    ap.add_argument("--state", default="state")
    args = ap.parse_args()

    state = Path(args.state)
    small = render(640, 360, args.line1, args.line2)
    big = render(960, 540, args.line1, args.line2)
    for i in (1, 2, 3):
        small.save(state / f"frame_{i}.jpg", quality=85)
    big.save(state / "live.jpg", quality=85)
    print("standby cards written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
