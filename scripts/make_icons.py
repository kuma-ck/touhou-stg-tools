# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""東方クリア表のアプリアイコン（ホーム画面・タブ用）を作る。

図案はクリア表のマス目（3×3）を達成段階の色で塗ったもの。ゲームの画像は使わない。
SVG と PNG を同じ図形の定義から書き出すので、図案を変えるときはこのファイルだけを直す。

使い方:
    uv run scripts/make_icons.py          # clear-tracker/ にアイコンを書き出す
    uv run scripts/make_icons.py --check  # 書き出し結果と違えば終了コード 1
"""

from __future__ import annotations

import argparse
import math
import struct
import sys
import zlib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "clear-tracker"

# 色は design/tokens.css のダークの値から取る（アイコンはテーマに関係なく 1 種類）
BG = "#13151e"          # --surface（ダーク）
EMPTY = "#2a2f46"       # --t1（ダーク）: 未記録のマス
T1 = "#8f98cd"          # --t1-bar: クリア
T2 = "#5856ef"          # --t2: ノーコン
T3 = "#e266b8"          # --t3（ダーク）: NB / NM
T4 = ("#f7bd55", "#f07b46")  # --t4a / --t4b（ダーク）: NMNB（左上→右下のグラデーション）

# 3×3 のマス。左上ほど上の段階で、右下が未記録
PATTERN = [
    [T4, T3, T2],
    [T3, T2, T1],
    [T2, T1, EMPTY],
]


@dataclass(frozen=True)
class Variant:
    """rounded: 角丸の地（タブ・一般用）。False なら全面を塗る（maskable・iOS 用）。
    grid: マス目全体の幅（アイコンの幅に対する割合）。maskable は中心から半径 40% の円に収める。"""
    rounded: bool
    grid: float


ANY = Variant(rounded=True, grid=0.64)
FULL = Variant(rounded=False, grid=0.56)

# 出力ファイル: 名前 -> (図案, 一辺の px)。SVG は ANY の図案
PNGS: dict[str, tuple[Variant, int]] = {
    "icon-192.png": (ANY, 192),
    "icon-512.png": (ANY, 512),
    "icon-maskable-512.png": (FULL, 512),
    "apple-touch-icon.png": (FULL, 180),
}
SVG_NAME = "icon.svg"


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    w: float
    h: float
    r: float
    color: str | tuple[str, str]


def shapes(v: Variant, size: float) -> list[Rect]:
    """図案を、一辺 size の座標系の角丸長方形の列にする（先頭が一番下）。"""
    out = [Rect(0, 0, size, size, size * 0.2 if v.rounded else 0, BG)]
    g = v.grid * size
    cell, gap = g * 100 / 340, g * 20 / 340
    x0 = (size - g) / 2
    for row, colors in enumerate(PATTERN):
        for col, color in enumerate(colors):
            out.append(Rect(x0 + col * (cell + gap), x0 + row * (cell + gap), cell, cell, cell * 0.2, color))
    return out


def rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def fmt(n: float) -> str:
    return f"{n:.2f}".rstrip("0").rstrip(".")


def svg(v: Variant = ANY, size: int = 512) -> str:
    defs, body = [], []
    for i, s in enumerate(shapes(v, size)):
        fill = s.color
        if isinstance(s.color, tuple):
            gid = f"g{i}"
            defs.append(f'<linearGradient id="{gid}" x1="0" y1="0" x2="1" y2="1">'
                        f'<stop offset="0" stop-color="{s.color[0]}"/><stop offset="1" stop-color="{s.color[1]}"/></linearGradient>')
            fill = f"url(#{gid})"
        rx = f' rx="{fmt(s.r)}"' if s.r else ""
        body.append(f'<rect x="{fmt(s.x)}" y="{fmt(s.y)}" width="{fmt(s.w)}" height="{fmt(s.h)}"{rx} fill="{fill}"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}">'
            + (f"<defs>{''.join(defs)}</defs>" if defs else "") + "".join(body) + "</svg>\n")


def coverage(s: Rect, px: float, py: float) -> float:
    """画素の中心 (px, py) が角丸長方形にどれだけ掛かるか（符号付き距離による簡易アンチエイリアス）。"""
    hx, hy = s.w / 2, s.h / 2
    qx = abs(px - (s.x + hx)) - (hx - s.r)
    qy = abs(py - (s.y + hy)) - (hy - s.r)
    d = math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - s.r
    return min(max(0.5 - d, 0.0), 1.0)


def color_at(s: Rect, px: float, py: float) -> tuple[float, float, float]:
    if isinstance(s.color, str):
        return rgb(s.color)
    a, b = rgb(s.color[0]), rgb(s.color[1])
    t = min(max(((px - s.x) + (py - s.y)) / (s.w + s.h), 0.0), 1.0)
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def render(v: Variant, size: int) -> bytes:
    """図案を RGBA の画素列（1 行ごとに 4×size バイト）にする。"""
    layers = shapes(v, size)
    rows = []
    for y in range(size):
        row = bytearray()
        py = y + 0.5
        for x in range(size):
            px = x + 0.5
            r = g = b = a = 0.0  # 乗算済みアルファで重ねる
            for s in layers:
                if px < s.x - 1 or px > s.x + s.w + 1 or py < s.y - 1 or py > s.y + s.h + 1:
                    continue
                c = coverage(s, px, py)
                if c <= 0:
                    continue
                cr, cg, cb = color_at(s, px, py)
                r, g, b, a = cr * c + r * (1 - c), cg * c + g * (1 - c), cb * c + b * (1 - c), c + a * (1 - c)
            if a > 0:
                row += bytes((round(r / a), round(g / a), round(b / a), round(a * 255)))
            else:
                row += b"\0\0\0\0"
        rows.append(bytes(row))
    return b"".join(rows)


def png(v: Variant, size: int) -> bytes:
    pixels = render(v, size)
    stride = size * 4
    raw = b"".join(b"\0" + pixels[i:i + stride] for i in range(0, len(pixels), stride))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))


def outputs() -> dict[str, bytes]:
    files = {SVG_NAME: svg().encode("utf-8")}
    for name, (v, size) in PNGS.items():
        files[name] = png(v, size)
    return files


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="書き出さずに、ファイルが最新かだけを確かめる")
    args = ap.parse_args(argv)
    stale = []
    for name, data in outputs().items():
        path = OUT / name
        if path.exists() and path.read_bytes() == data:
            continue
        stale.append(name)
        if not args.check:
            path.write_bytes(data)
    if args.check and stale:
        print("アイコンが古くなっています。uv run scripts/make_icons.py を実行してください: " + ", ".join(stale))
        return 1
    for name in stale:
        print(f"更新: clear-tracker/{name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
