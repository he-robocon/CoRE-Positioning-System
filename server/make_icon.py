#!/usr/bin/env python3
"""アプリのアイコン（web/app-icon.png）を作る。

CoRE のロゴ（web/core-logo.png の左のリング）を白い角丸の台に置き、右下に「位置」を表すバッジ
（オレンジの円に白い十字線と点）をつける。CoRE-Venue-Sim のアイコン（リングだけ）と、メニューで見分けるため。
ロゴやデザインを変えたときだけ、もう一度実行する（出力は web/app-icon.png。Pillow が要る）。

  python3 server/make_icon.py [--out web/app-icon.png] [--size 512]
"""
import argparse
import os

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ORANGE = (255, 159, 46, 255)      # ロゴの "CoRE" の文字と同じオレンジ
WHITE = (255, 255, 255, 255)
SS = 4                            # 縮小で縁をなめらかにするため、4 倍で描く


def ring_from_logo(logo_path):
    """ロゴの左のリング（文字の手前まで）だけを切り出す。"""
    logo = Image.open(logo_path).convert("RGBA")
    left = logo.crop((0, 0, int(logo.width * 0.36), logo.height))   # 文字 "CoRE" は x≈0.38 から右
    box = left.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox()
    if box is None:
        raise SystemExit(f"error: no ring found in {logo_path}")
    return left.crop(box)


def make_icon(logo_path, size):
    s = size * SS
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # 台: 白い角丸の四角（細い縁つき。暗い背景でも明るい背景でも見える）
    d.rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.22), fill=WHITE)
    d.rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.22), outline=(0, 0, 0, 36), width=SS * 2)
    # リング: 台の中に少し左上寄せで置く（右下のバッジの場所をあける）
    ring = ring_from_logo(logo_path)
    target = int(s * 0.62)
    ring = ring.resize((target, int(ring.height * target / ring.width)), Image.LANCZOS)
    img.alpha_composite(ring, (int(s * 0.08), int(s * 0.08)))
    # バッジ: オレンジの円 + 白い十字線 + 中心の点
    r = int(s * 0.145)
    cx = cy = int(s * 0.765)
    d.ellipse((cx - r - SS * 5, cy - r - SS * 5, cx + r + SS * 5, cy + r + SS * 5), fill=WHITE)   # 白いふち
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=ORANGE)
    w = max(SS * 3, int(s * 0.012))
    gap, reach = int(r * 0.28), int(r * 0.78)
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        d.line((cx + dx * gap, cy + dy * gap, cx + dx * reach, cy + dy * reach), fill=WHITE, width=w)
    d.ellipse((cx - int(r * 0.2), cy - int(r * 0.2), cx + int(r * 0.2), cy + int(r * 0.2)), fill=WHITE)
    return img.resize((size, size), Image.LANCZOS)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--logo", default=os.path.join(HERE, "web", "core-logo.png"))
    ap.add_argument("--out", default=os.path.join(HERE, "web", "app-icon.png"))
    ap.add_argument("--size", type=int, default=512)
    a = ap.parse_args()
    make_icon(a.logo, a.size).save(a.out, optimize=True)
    print("Wrote:", a.out)


if __name__ == "__main__":
    main()
