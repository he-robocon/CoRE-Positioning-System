#!/usr/bin/env python3
"""ui_render の出力（PPM）を PNG にし、一覧画像にまとめる"""
import sys
from PIL import Image
out = sys.argv[1] if len(sys.argv) > 1 else "out"
dst = sys.argv[2] if len(sys.argv) > 2 else out
names = ["master", "slave", "details", "log", "cal", "cal_unstable", "six", "error", "settings"]
ims = {n: Image.open(f"{out}/ui_{n}.ppm").convert("RGB") for n in names}
for n, im in ims.items():
    im.save(f"{dst}/ui_{n}.png")
sc = 0.5; w, h = int(1280 * sc), int(720 * sc); pad = 16
sheet = Image.new("RGB", (pad + (w + pad) * 2, pad + (h + pad) * 4), (238, 240, 243))
for i, n in enumerate(["master", "slave", "details", "log", "cal", "cal_unstable", "error", "settings"]):
    sheet.paste(ims[n].resize((w, h), Image.LANCZOS), (pad + (i % 2) * (w + pad), pad + (i // 2) * (h + pad)))
sheet.save(f"{dst}/ui_all.png")
print("ok")
