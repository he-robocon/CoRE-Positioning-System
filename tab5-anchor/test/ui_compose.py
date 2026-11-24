#!/usr/bin/env python3
"""ui_render の出力（PPM）を PNG にし、一覧画像にまとめる"""
import sys
from PIL import Image, ImageDraw, ImageFont
out = sys.argv[1] if len(sys.argv) > 1 else "out"
dst = sys.argv[2] if len(sys.argv) > 2 else out
F = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
names = [("master", "Anchor 0 - master"), ("slave", "Anchor 2 - slave"), ("error", "UWB init error"), ("settings", "Settings sheet")]
ims = {n: Image.open(f"{out}/ui_{n}.ppm").convert("RGB") for n, _ in names + [("landscape", "")]}
for n, im in ims.items():
    im.save(f"{dst}/ui_{n}.png")
sc = 0.42; w, h = int(720 * sc), int(1280 * sc); pad, top = 24, 48
sheet = Image.new("RGB", (pad + (w + pad) * 4, top + h + pad), (238, 240, 243))
d = ImageDraw.Draw(sheet)
f = ImageFont.truetype(F, 18)
for i, (n, cap) in enumerate(names):
    x = pad + i * (w + pad)
    sheet.paste(ims[n].resize((w, h), Image.LANCZOS), (x, top))
    d.text((x, 16), cap, font=f, fill=(40, 40, 40))
sheet.save(f"{dst}/ui_portrait_all.png")
ims["landscape"].resize((960, 540), Image.LANCZOS).save(f"{dst}/ui_landscape_small.png")
print("ok")
