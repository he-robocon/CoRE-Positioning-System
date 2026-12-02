"""リーグ（CoRE-1 / CoRE-2）ごとの設定（simulator/config/leagues.yaml）を読んで、測位サーバの設定に当てはめる。

リーグで変わるもの: フィールドの形（大きさ・ゾーン・構造物）、Anchor・基準点の座標、Tag の一覧。
server.yaml が基本の設定（いまは CoRE-2）で、リーグごとの違いは leagues.yaml の override に書く。
校正した Anchor 座標・基準点バイアスの保存先はリーグごとに分ける（derived_path）。
"""
from __future__ import annotations

import copy
import os
from pathlib import Path

import yaml

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"
DEFAULT_PATH = CONFIG_DIR / "leagues.yaml"


def load(path=None) -> dict:
    with open(path or DEFAULT_PATH, encoding="utf-8") as f:
        book = yaml.safe_load(f)
    if book.get("default") not in book.get("leagues", {}):
        raise ValueError(f"leagues.yaml の default（{book.get('default')}）が leagues にありません")
    book["_dir"] = str(Path(path).resolve().parent) if path else str(CONFIG_DIR)
    return book


def ids(book: dict) -> list[str]:
    return list(book["leagues"])


def default(book: dict) -> str:
    return book["default"]


def entry(book: dict, name: str) -> dict:
    """リーグの設定。知らない名前なら ValueError"""
    if name not in book["leagues"]:
        raise ValueError(f"知らないリーグです: {name}（{', '.join(ids(book))}）")
    return book["leagues"][name]


def label(book: dict, name: str) -> str:
    return str(entry(book, name).get("label") or name)


def pick(book: dict, arg: str | None, from_cfg: str | None) -> str:
    """起動時のリーグ: 引数（--league）> 設定ファイル（server.yaml の league）> leagues.yaml の default"""
    name = arg or from_cfg or default(book)
    entry(book, name)          # 知らない名前はここで ValueError
    return name


def field_path(book: dict, name: str) -> Path:
    return Path(book.get("_dir") or CONFIG_DIR) / entry(book, name)["field_file"]


def field3d_file(book: dict, name: str) -> str | None:
    """3D 表示の部品（CAD から作った JSON）のファイル名（server/web/ の中）。なければ None"""
    return entry(book, name).get("field3d") or None


def apply(cfg: dict, book: dict, name: str) -> dict:
    """server.yaml の設定 cfg に、リーグの override を当てた新しい設定を返す（cfg は書き換えない）。
    league（名前）と field_file（フィールドの形のファイル）も入れる"""
    out = copy.deepcopy(cfg)
    for k, v in (entry(book, name).get("override") or {}).items():
        out[k] = copy.deepcopy(v)
    if "reference" in (entry(book, name).get("override") or {}) and "references" not in entry(book, name)["override"]:
        out.pop("references", None)         # 基準点を置き換えたのに、server.yaml の references が残らないように
    out["league"] = name
    out["field_file"] = str(field_path(book, name))
    return out


def derived_path(path: str | None, name: str, book: dict) -> str | None:
    """校正・バイアスの保存先をリーグごとに分ける。既定のリーグは今までと同じ名前、ほかは <名前>.<リーグ>.<拡張子>。
    空（保存しない）ならそのまま"""
    if not path or name == default(book):
        return path
    root, ext = os.path.splitext(path)
    return f"{root}.{name}{ext}"
