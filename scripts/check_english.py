#!/usr/bin/env python3
"""人が端末で読む出力（文字列リテラル）に日本語が残っていないかを調べる（docs/tasks/T05）

調べるのは「文字列リテラル」だけ。コメント・docstring（関数や module の説明文）は日本語のままでよい。
対象は下の TARGETS（Tab5 のコンソールとログ、RPi のデーモンと試験ツール、Python の実行コマンド）。

日本語のままにしてよい文字列（校正ページ /calibration はユーザーの希望で日本語）は、その行の末尾に
  # ja:   （Python）
  // ja:  （C）
と書いて印を付ける。理由を続けて書く（例: `# ja: 校正ページに出す文`）。印のない日本語はエラー。

使い方:
  python3 scripts/check_english.py            # 違反を表示。あれば終了コード 1
  python3 scripts/check_english.py --list     # 印がついて除外されたものも数えて表示
"""
from __future__ import annotations

import argparse
import ast
import glob
import os
import re
import sys

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
CJK = re.compile(r"[぀-ヿ㐀-䶿一-鿿ｦ-ﾟ]")     # ひらがな・カタカナ・漢字・半角カナ
MARK_PY = re.compile(r"#\s*ja:")
MARK_C = re.compile(r"//\s*ja:")

# (パターン, 種類)
TARGETS = [
    ("tab5-anchor/main/*.c", "c"),
    ("tab5-anchor/main/*.h", "c"),
    ("tab5-anchor/components/anchor_ui/*.c", "c"),
    ("uwbdrv/*.c", "c"),
    ("uwbdrv/*.h", "c"),
    ("rpi-tagd/src/*.c", "c"),
    ("rpi-tagd/src/*.h", "c"),
    ("server/live_server.py", "py"),
    ("server/publish.py", "py"),
    ("server/calibration.py", "py"),
    ("server/registry.py", "py"),
    ("server/dummy.py", "py"),
    ("server/aref_bridge.py", "py"),
    ("server/venue_link.py", "py"),
    ("server/desktop_app.py", "py"),
    ("server/bench.py", "py"),
    ("fieldtest/*.py", "py"),
    ("simulator/run_sim.py", "py"),
    ("simulator/tune.py", "py"),
]
# テストは、検査の文言（check の説明）が日本語でもよい。ここには含めない


def c_literals(src: str):
    """C のソースから (行番号, 文字列の中身) を取り出す。コメントと文字リテラルは読み飛ばす"""
    i, n, line = 0, len(src), 1
    out = []
    while i < n:
        c = src[i]
        if c == "\n":
            line += 1
            i += 1
        elif src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            line += src.count("\n", i, j)
            i = j
        elif c == "'":
            j = i + 1
            while j < n and src[j] != "'":
                j += 2 if src[j] == "\\" else 1
            i = j + 1
        elif c == '"':
            j, start_line = i + 1, line
            while j < n and src[j] != '"':
                if src[j] == "\\":
                    j += 1
                if j < n and src[j] == "\n":
                    line += 1
                j += 1
            out.append((start_line, src[i + 1:j]))
            i = j + 1
        else:
            i += 1
    return out


def py_literals(src: str):
    """Python のソースから (行番号, 文字列) を取り出す。docstring は除く"""
    tree = ast.parse(src)
    doc_ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
                    and isinstance(body[0].value.value, str):
                doc_ids.add(id(body[0].value))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in doc_ids:
            out.append((node.lineno, node.value))
    return out


def scan(path: str, kind: str):
    with open(path, encoding="utf-8") as f:
        src = f.read()
    lines = src.split("\n")
    mark = MARK_C if kind == "c" else MARK_PY
    bad, marked = [], []
    for ln, text in (c_literals(src) if kind == "c" else py_literals(src)):
        if not CJK.search(text):
            continue
        # 印は、文字列が始まる行・または終わる行（複数行の文字列）のどこかにあればよい
        end_ln = ln + text.count("\n")
        spans = lines[ln - 1:end_ln] if kind == "py" else lines[ln - 1:ln]
        if any(mark.search(s) for s in spans):
            marked.append((ln, text))
        else:
            bad.append((ln, text))
    return sorted(set(bad)), sorted(set(marked))


def main():
    ap = argparse.ArgumentParser(description="Check that terminal output strings contain no Japanese")
    ap.add_argument("--list", action="store_true", help="also list the strings excluded by a '# ja:' mark")
    ap.add_argument("--summary", action="store_true", help="only count violations per file")
    a = ap.parse_args()
    total_bad = total_marked = nfiles = 0
    for pattern, kind in TARGETS:
        for path in sorted(glob.glob(os.path.join(ROOT, pattern))):
            if os.path.basename(path).startswith("test_"):
                continue         # テストの検査の説明文は日本語でよい
            nfiles += 1
            bad, marked = scan(path, kind)
            rel = os.path.relpath(path, ROOT)
            total_bad += len(bad)
            total_marked += len(marked)
            if a.summary:
                if bad:
                    print(f"{len(bad):4d}  {rel}")
                continue
            for ln, text in bad:
                print(f"{rel}:{ln}: {text.strip()[:80]!r}")
            if a.list:
                for ln, text in marked:
                    print(f"{rel}:{ln}: (excluded) {text.strip()[:80]!r}")
    print(f"\nchecked {nfiles} files: {total_bad} strings with Japanese, {total_marked} excluded by '# ja:'")
    if total_bad:
        print("ERROR: translate these strings, or (calibration page only) add a '# ja: reason' mark to the line")
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
