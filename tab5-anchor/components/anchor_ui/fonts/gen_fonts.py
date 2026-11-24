#!/usr/bin/env python3
"""画面用のフォント（LVGL の C ファイル）を作る

anchor_ui_view.c の文字列に出てくる日本語などの文字だけを抜き出して、
Noto Sans CJK JP（SIL OFL）からサブセットのフォントを作る。数字用は Montserrat Bold（SIL OFL）。

必要なもの:
  npm install lv_font_conv@1.5.3
  pip install fonttools
  Noto Sans CJK の TTC（Ubuntu なら fonts-noto-cjk）、Montserrat の可変フォント

  python3 gen_fonts.py [--noto-dir /usr/share/fonts/opentype/noto] [--montserrat path/to/Montserrat[wght].ttf]
"""
import argparse
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "anchor_ui_view.c")

ap = argparse.ArgumentParser()
ap.add_argument("--noto-dir", default="/usr/share/fonts/opentype/noto")
ap.add_argument("--montserrat", default="/usr/share/fonts/truetype/google-fonts/ofl/montserrat/Montserrat[wght].ttf")
ap.add_argument("--conv", default="npx lv_font_conv")
args = ap.parse_args()

# ---- 文字列リテラルから、ASCII 以外の文字を集める ----
code = open(SRC, encoding="utf-8").read()
code = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
code = re.sub(r"//[^\n]*", "", code)
lits = re.findall(r'"((?:[^"\\]|\\.)*)"', code)
chars = sorted({c for s in lits for c in s if ord(c) > 0x7E})
symbols = "".join(chars)
print(f"日本語など {len(chars)} 文字: {symbols}")

# ---- フォントファイルの準備（TTC から JP を取り出す、Montserrat の Bold を作る） ----
from fontTools.ttLib import TTCollection, TTFont  # noqa: E402
from fontTools.varLib import instancer  # noqa: E402

tmp = tempfile.mkdtemp()
otf = {}
for w in ("Regular", "Bold"):
    col = TTCollection(os.path.join(args.noto_dir, f"NotoSansCJK-{w}.ttc"))
    for f in col.fonts:
        if "JP" in f["name"].getDebugName(1):
            otf[w] = os.path.join(tmp, f"NotoSansJP-{w}.otf")
            f.save(otf[w])
            break
mb = os.path.join(tmp, "Montserrat-Bold.ttf")
instancer.instantiateVariableFont(TTFont(args.montserrat), {"wght": 700}).save(mb)

# ---- 生成 ----
jobs = [
    # 名前, フォント, サイズ, 日本語を含むか, フォールバック（LV_SYMBOL_* 用）
    ("jp_16", otf["Regular"], 16, True, None),
    ("jp_20", otf["Regular"], 20, True, None),
    ("jp_24b", otf["Bold"], 24, True, "lv_font_montserrat_24"),
    ("jp_32b", otf["Bold"], 32, True, "lv_font_montserrat_28"),
    ("num_56b", mb, 56, False, None),
]
for name, font, size, jp, fb in jobs:
    cmd = args.conv.split() + ["--font", font, "-r", "0x20-0x7E"]
    if jp and symbols:
        cmd += ["--symbols", symbols]
    cmd += ["--size", str(size), "--bpp", "4", "--format", "lvgl", "--no-compress",
            "--lv-include", "lvgl.h", "--lv-font-name", name, "-o", os.path.join(HERE, f"{name}.c")]
    if fb:
        cmd += ["--lv-fallback", fb]
    print(" ".join(cmd[:3]), "...", name)
    subprocess.run(cmd, check=True)
print("ok")
