#!/usr/bin/env python3
"""画面用のフォント（LVGL の C ファイル）を作る

Montserrat（SIL OFL）の可変フォントから太さ違いを切り出し、ASCII と、
anchor_ui_view.c の文字列に出てくる ASCII 以外の文字だけを LVGL 形式にする。

必要なもの:
  npm install lv_font_conv@1.5.3
  pip install fonttools
  python3 gen_fonts.py [--montserrat path/to/Montserrat[wght].ttf] [--conv "npx lv_font_conv"]
"""
import argparse
import os
import re
import subprocess
import tempfile

from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "anchor_ui_view.c")

ap = argparse.ArgumentParser()
ap.add_argument("--montserrat", default="/usr/share/fonts/truetype/google-fonts/ofl/montserrat/Montserrat[wght].ttf")
ap.add_argument("--conv", default="npx lv_font_conv")
args = ap.parse_args()

code = open(SRC, encoding="utf-8").read()
code = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
code = re.sub(r"//[^\n]*", "", code)
lits = re.findall(r'"((?:[^"\\]|\\.)*)"', code)
extra = "".join(sorted({c for s in lits for c in s if ord(c) > 0x7E}))
print(f"ASCII 以外の文字: {extra!r}")

tmp = tempfile.mkdtemp()
weights = {}
for name, w in (("Medium", 500), ("SemiBold", 600), ("Bold", 700)):
    path = os.path.join(tmp, f"Montserrat-{name}.ttf")
    instancer.instantiateVariableFont(TTFont(args.montserrat), {"wght": w}).save(path)
    weights[name] = path

jobs = [
    # 名前, 太さ, サイズ, フォールバック（LV_SYMBOL_* 用の標準フォント）
    ("ui_16", "Medium", 16, None),
    ("ui_20", "Medium", 20, None),
    ("ui_24b", "SemiBold", 24, "lv_font_montserrat_24"),
    ("ui_32b", "Bold", 32, "lv_font_montserrat_28"),
    ("num_56b", "Bold", 56, None),
]
for name, wname, size, fb in jobs:
    cmd = args.conv.split() + ["--font", weights[wname], "-r", "0x20-0x7E"]
    if extra:
        cmd += ["--symbols", extra]
    cmd += ["--size", str(size), "--bpp", "4", "--format", "lvgl", "--no-compress",
            "--lv-include", "lvgl.h", "--lv-font-name", name, "-o", os.path.join(HERE, f"{name}.c")]
    if fb:
        cmd += ["--lv-fallback", fb]
    print("生成:", name)
    subprocess.run(cmd, check=True)
print("ok")
