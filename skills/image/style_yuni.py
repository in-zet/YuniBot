# skills/image/style_yuni.py
"""유니 스타일(기본): UNIVERSE·YOUNITHM의 밝은 하늘과 육각 무늬를 따온 그림. 2026-12-27 사용자 결정.

좌표와 크기는 완성 그림 기준이고, 실제로는 `_K`배로 크게 그린 뒤 마지막에 줄여서 가장자리를 매끈하게 한다.
카드의 왼쪽 위와 오른쪽 아래는 육각형 빗변과 같은 30도로 자르고, 번호 육각형은 그 안쪽에 같은 간격으로 앉힌다."""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from core.sibling import load_sibling

if TYPE_CHECKING:
    from skills.image.view import Card, Fields, Head, Section

common: Any = load_sibling(__file__, "common", prefix="image")
look: Any = load_sibling(__file__, "rating_look", prefix="image")

Color = tuple[int, int, int]
Colors = Sequence[Color]
Point = tuple[float, float]
Font = ImageFont.FreeTypeFont

_K = 2
_ROOT3 = math.sqrt(3)

# ---------------------------------------------------------------- 색

_WHITE: Color = (255, 255, 255)
_INK: Color = (52, 50, 72)
_SUB: Color = (124, 120, 156)
_DARK_SUB: Color = (180, 174, 204)  # 어두운 판(ULTIMA) 위의 작은 글자
_DIM: Color = (228, 225, 240)  # 기록 없는 카드를 흐리게 섞는 색
_LIME: Color = (150, 232, 70)
_ORCHID: Color = (226, 120, 232)
_LAVENDER: Color = (164, 150, 226)
_CYAN: Color = (70, 214, 226)
_VIOLET: Color = (142, 82, 226)
_TEAL: Color = (0, 158, 150)  # 가정한 행
_AMBER: Color = (222, 118, 10)  # 동기화 전 값
_LINE: Colors = (_ORCHID, _LAVENDER, _CYAN)
_GROUP_COLORS: Colors = ((236, 120, 200), (150, 130, 240), (70, 190, 240), (80, 206, 150), (246, 176, 60))

# 난이도: (띠, 판, 글자)
_DIFFICULTIES: dict[str, tuple[Color, Color, Color]] = {
    "BAS": ((30, 176, 130), (238, 251, 246), _INK),
    "ADV": ((246, 150, 50), (255, 247, 236), _INK),
    "EXP": ((234, 64, 98), (255, 240, 244), _INK),
    "MAS": (_VIOLET, (249, 247, 255), _INK),
    "ULT": ((214, 34, 58), (40, 34, 48), _WHITE),
    "WE": ((60, 150, 220), (240, 248, 255), _INK),
    "REM": ((190, 142, 240), (252, 247, 255), _INK),
    "UTA": ((236, 90, 170), (255, 241, 249), _INK),
    "PST": ((56, 166, 220), (240, 250, 255), _INK),
    "PRS": ((126, 176, 48), (247, 252, 238), _INK),
    "FTR": ((172, 64, 190), (254, 240, 255), _INK),
    "BYD": ((208, 30, 70), (255, 240, 244), _INK),
    "ETR": ((122, 112, 206), (238, 238, 255), _INK),
    "INS": ((72, 92, 214), (243, 245, 255), _INK),
}
_NO_DIFFICULTY = ((124, 112, 200), (249, 247, 255), _INK)
_KINDS: dict[str, Color] = {"DX": (255, 146, 54), "STD": (66, 148, 240)}

_RAINBOW: Colors = ((255, 70, 140), (255, 150, 50), (250, 214, 50), (60, 210, 120), (40, 170, 255), (150, 90, 255))
_RAINBOW_TEXT: Colors = ((255, 130, 180), (255, 206, 90), (130, 240, 150), (110, 206, 255), (206, 160, 255))


@dataclass(frozen=True, slots=True)
class _Lamp:
    """램프 하나. `level`이 오를수록 테두리가 두꺼워진다: 3은 빛 번짐, 4는 무지개와 반짝임."""

    level: int
    name: str
    colors: Colors


_LAMPS: dict[str, _Lamp] = {
    "FC": _Lamp(1, "FULL COMBO", ((64, 196, 84), (140, 226, 70))),
    "FC+": _Lamp(2, "FULL COMBO+", ((20, 190, 150), (120, 226, 70), (244, 232, 70))),
    "AJ": _Lamp(3, "ALL JUSTICE", ((255, 132, 30), (255, 206, 50), (255, 150, 30))),
    "AJC": _Lamp(4, "AJ CRITICAL", _RAINBOW),
    "AP": _Lamp(3, "ALL PERFECT", ((255, 132, 30), (255, 206, 50), (255, 150, 30))),
    "AP+": _Lamp(4, "ALL PERFECT+", _RAINBOW),
    "FR": _Lamp(1, "FULL RECALL", ((176, 92, 240), (226, 150, 255))),
    "PM": _Lamp(3, "PURE MEMORY", ((50, 160, 250), (130, 226, 255), (70, 176, 250))),
    "MAX": _Lamp(4, "MAX", _RAINBOW),
}
_LAMP_EDGES = {1: 5, 2: 6, 3: 7, 4: 7}

# 레이팅 숫자. 밝은 바탕에서 읽히도록 단계마다 (위, 아래) 두 색을 따로 정한다.
_TIERS: dict[str, tuple[Color, Color]] = {
    "하양": ((168, 182, 214), (120, 134, 172)),
    "파랑": ((70, 160, 246), (36, 104, 208)),
    "하늘": ((50, 186, 220), (20, 136, 182)),
    "초록": ((96, 204, 60), (40, 148, 50)),
    "노랑": ((250, 196, 20), (222, 146, 0)),
    "주황": ((255, 166, 40), (232, 112, 10)),
    "빨강": ((248, 92, 104), (208, 40, 66)),
    "자주": ((236, 96, 208), (184, 44, 160)),
    "보라": ((180, 122, 240), (124, 70, 206)),
    "동": ((206, 122, 72), (142, 74, 38)),
    "은": ((150, 178, 204), (88, 112, 146)),
    "금": ((244, 190, 30), (196, 132, 0)),
    "백금": ((242, 218, 140), (212, 166, 74)),
    "빛나는 보라": ((190, 90, 236), (130, 40, 190)),
    "빛나는 빨강": ((246, 66, 92), (196, 24, 60)),
    "빨강 1성": ((248, 62, 104), (196, 30, 80)),
    "빨강 2성": ((250, 58, 124), (190, 24, 96)),
    "3성": ((255, 96, 170), (214, 40, 130)),
}
_RAINBOW_RATING: Colors = ((244, 96, 140), (246, 158, 60), (226, 188, 40), (70, 196, 120), (50, 170, 240), (150, 100, 240))
_EXTREME_RATING: Colors = (
    (255, 40, 120), (255, 110, 30), (245, 190, 0), (0, 190, 110), (0, 140, 255), (130, 50, 255), (240, 40, 200)
)

# ---------------------------------------------------------------- 크기

_MARGIN = 48
_GAP = 16
_WIDTH = 2240  # 레이팅표 너비
_RATING_HEAD_H = 400
_HEAD_H = 226
_SECTION_H = 76  # 묶음 이름 줄
_SECTION_GAP = 28
_HERO_H = 246
_CUT = 20  # 작은 카드의 잘린 모서리(세로 길이)
_HERO_CUT = 26
_HERO_EXTRA_H = 38  # 범용 칸을 한 줄에 나란히 적는 자리
_EXTRA_LINE = 27
_EXTRA_PAD = 10  # 점수 줄과 범용 칸 사이(가는 줄이 들어간다)
_SLIM = 330  # 큰 카드에서 재킷을 뺀 폭이 이보다 좁으면 줄여 쓴 배치로 그린다
_FEW_CARDS = 18  # 이 수까지는 한 줄에 6장
_CARD_W = {"arcaea": 254}  # 소수점 아래가 긴 곡 레이팅이 들어가게 넓다
_CARD_W_DEFAULT = 224
_ROW_H = 84
_ROW_GAP = 14
_ROW_HEXAGON = 24
_ROW_PAD = 11
_ROW_CUT = _ROW_H / 2 - _ROW_HEXAGON / 2 - _ROW_PAD / _ROOT3  # 번호 육각형이 세로 가운데에 오면서 간격이 고른 값
_TWO_COLUMN_W = 1064
_ONE_COLUMN_W = 1384
_ONE_COLUMN_EXTRAS = 2  # 한 단에서 이 수를 넘는 범용 칸은 그만큼 줄을 넓혀 제목 자리를 지킨다
_ONE_COLUMN_ROWS = 20  # 목록이 이 수를 넘고 범용 칸이 없으면 두 단
_LIST_EXTRA_W = 176


@dataclass(frozen=True, slots=True)
class _RatingLayout:
    """레이팅표 배치. `frames`는 묶음마다 (큰 카드 수, 그 줄에 같이 놓는 작은 카드 수)."""

    columns: int
    frames: tuple[tuple[int, int], tuple[int, int]]
    continuous: bool = False  # 두 묶음이 한 틀을 나눈 것이라 번호를 이어서 센다(상위 10 → 하위 40은 11번부터)


# 묶음 크기(30+20·35+15·10+40)가 빈칸 없이 떨어지게 게임마다 줄 수를 맞췄다.
_LAYOUTS = {
    "chunithm": _RatingLayout(9, ((3, 0), (2, 0))),
    "maimai": _RatingLayout(10, ((3, 2), (2, 3))),
    "arcaea": _RatingLayout(8, ((2, 0), (0, 0)), continuous=True),
}


# ---------------------------------------------------------------- 글자

_FONTS = Path(__file__).parent / "fonts"
_LATIN, _KOREAN_BOLD, _KOREAN = 0, 2, 3
# 앞에서부터 그 글자가 있는 글꼴로 그린다: 영문·숫자 → 일본어 → 한글(굵기 둘. 가나도 있어 일본어 뒤에 둔다) → 그 밖 → 이미지에 깐 Noto(있으면).
_FONT_CHAIN = tuple(
    str(path) for path in (
        _FONTS / "Jost.ttf", _FONTS / "NotoSansJP.ttf", _FONTS / "GmarketSansTTFBold.ttf",
        _FONTS / "GmarketSansTTFMedium.ttf", _FONTS / "PretendardJP-Bold.otf",
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
    ) if path.is_file()
)
_VARIABLE = {"Jost.ttf": None, "NotoSansJP.ttf": 750}  # 굵기를 고를 수 있는 글꼴과 고정할 굵기(None이면 글자 종류대로)
_KOREAN_SCALE = 0.86  # 한글이 숫자보다 커 보이지 않게 줄이고, 줄인 만큼 올려 가운데를 맞춘다
_KOREAN_RAISE = 0.08

# 글자 굵기. 700부터 한글도 굵은 글꼴을 쓴다.
_HEAVY, _BOLD, _TITLE, _NARROW, _PLAIN = 800, 700, 680, 650, 600


@lru_cache(maxsize=512)
def _load(index: int, size: float, weight: int) -> Font:
    path = Path(_FONT_CHAIN[index])
    if index in (_KOREAN_BOLD, _KOREAN):
        return ImageFont.truetype(path, round(size * _KOREAN_SCALE * _K))
    font = ImageFont.truetype(path, int(size * _K))
    if path.name in _VARIABLE:
        font.set_variation_by_axes([_VARIABLE[path.name] or weight])
    return font


@lru_cache(maxsize=8192)
def _font_index(char: str) -> int:
    if char.isspace():
        return _LATIN
    return next((index for index, path in enumerate(_FONT_CHAIN) if common.has_glyph(path, char)), _LATIN)


@lru_cache(maxsize=4096)
def _runs(text: str, weight: int) -> tuple[tuple[int, str], ...]:
    runs: list[tuple[int, str]] = []
    for char in common.clean(text):
        index = _font_index(char)
        if index == _KOREAN_BOLD and weight < _BOLD:
            index = _KOREAN
        if runs and runs[-1][0] == index:
            runs[-1] = (index, runs[-1][1] + char)
        else:
            runs.append((index, char))
    return tuple(runs)


def _width(size: float, text: str, weight: int = _HEAVY) -> float:
    return sum(_load(index, size, weight).getlength(part) for index, part in _runs(text, weight)) / _K


def _write(draw: ImageDraw.ImageDraw, x: float, y: float, text: str, size: float, weight: int, fill: Any, stroke: int = 0) -> None:
    """확대한 좌표로 글자를 쓴다. y는 바닥선이다."""
    for index, part in _runs(text, weight):
        font = _load(index, size, weight)
        rise = size * _KOREAN_RAISE * _K if index in (_KOREAN_BOLD, _KOREAN) else 0
        draw.text((x, y - rise), part, font=font, fill=fill, anchor="ls", stroke_width=stroke)
        x += font.getlength(part)


def _text(
    image: Image.Image, xy: Point, text: str, size: float, color: Color, weight: int = _HEAVY, align: str = "left"
) -> float:
    """글자를 쓰고 폭을 돌려준다. y는 바닥선이다."""
    width = _width(size, text, weight)
    x = xy[0] - {"left": 0.0, "center": width / 2, "right": width}[align]
    _write(ImageDraw.Draw(image), x * _K, xy[1] * _K, text, size, weight, color)
    return width


def _gradient_text(
    image: Image.Image, x: float, y: float, text: str, size: float, colors: Colors, *, align: str = "left",
    outline: float = 0, vertical: bool = False, weight: int = _HEAVY,
) -> float:
    """보이는 가장자리를 x에 맞춘 그라데이션 글씨. `outline`은 흰 테두리 두께."""
    size_px = (int(_width(size, text, weight) * _K + size * _K), int(size * 1.5 * _K))
    base = int(size_px[1] * 0.78)
    face, edge = Image.new("L", size_px), Image.new("L", size_px)
    _write(ImageDraw.Draw(face), size * _K / 4, base, text, size, weight, 255)
    if outline:
        _write(ImageDraw.Draw(edge), size * _K / 4, base, text, size, weight, 255, int(outline * _K))
    box = (edge if outline else face).getbbox()
    if box is None:
        return 0
    left = int(x * _K - {"left": box[0], "center": (box[0] + box[2]) / 2, "right": box[2]}[align])
    at = (left, int(y * _K) - base)
    if outline:
        common.over(image, at, _WHITE, edge)
    image.paste(_ramp(size_px, colors, vertical=vertical), at, face)
    return (box[2] - box[0]) / _K


def _flat_text(image: Image.Image, x: float, y: float, text: str, size: float, color: Color, align: str = "left") -> float:
    """큰 숫자용. 글꼴의 여백이 아니라 보이는 가장자리를 x에 맞춘다."""
    return _gradient_text(image, x, y, text, size, (color, color), align=align)


def _fit(size: float, text: str, width: float, weight: int = _HEAVY) -> str:
    return common.fit(lambda part: _width(size, part, weight), text, width)


def _shrink(sizes: Sequence[float], text: str, width: float, weight: int = _HEAVY) -> float:
    """`text`가 들어가는 가장 큰 크기. 다 안 들어가면 마지막 크기."""
    return next((size for size in sizes if _width(size, text, weight) <= width), sizes[-1])


# ---------------------------------------------------------------- 도형

def _ramp(size: tuple[int, int], colors: Colors, *, vertical: bool = False) -> Image.Image:
    """양 끝이 첫 색과 마지막 색에 딱 맞는 그라데이션."""
    count = len(colors)
    strip = Image.new("RGB", (1, count) if vertical else (count, 1))
    strip.putdata(list(colors))
    box = (0, 0.5, 1, count - 0.5) if vertical else (0.5, 0, count - 0.5, 1)
    return strip.resize((max(1, size[0]), max(1, size[1])), Image.Resampling.BILINEAR, box=box)


def _mask(size: tuple[int, int], points: Sequence[Point]) -> Image.Image:
    """`points`는 완성 그림 좌표, `size`는 확대한 크기."""
    mask = Image.new("L", size)
    ImageDraw.Draw(mask).polygon([(x * _K, y * _K) for x, y in points], fill=255)
    return mask


def _framed(points: Sequence[Point], pad: float = 0) -> tuple[Point, tuple[int, int], list[Point]]:
    """도형을 담는 상자: (왼쪽 위, 확대한 크기, 상자 안 좌표)."""
    x0, y0 = min(x for x, _ in points) - pad, min(y for _, y in points) - pad
    x1, y1 = max(x for x, _ in points) + pad, max(y for _, y in points) + pad
    return (x0, y0), (math.ceil((x1 - x0) * _K), math.ceil((y1 - y0) * _K)), [(x - x0, y - y0) for x, y in points]


def _px(point: Point) -> tuple[int, int]:
    return int(point[0] * _K), int(point[1] * _K)


def _polygon(image: Image.Image, points: Sequence[Point], color: Color) -> None:
    ImageDraw.Draw(image).polygon([(x * _K, y * _K) for x, y in points], fill=color)


def _gradient_polygon(image: Image.Image, points: Sequence[Point], colors: Colors, *, vertical: bool = False) -> None:
    at, size, inner = _framed(points)
    image.paste(_ramp(size, colors, vertical=vertical), _px(at), _mask(size, inner))


def _glow(image: Image.Image, points: Sequence[Point], colors: Colors, alpha: float, blur: float) -> None:
    """도형 둘레로 번지는 빛."""
    at, size, inner = _framed(points, 40)
    mask = _mask(size, inner).filter(ImageFilter.GaussianBlur(blur * _K)).point([int(v * alpha) for v in range(256)])
    image.paste(_ramp(size, colors), _px(at), mask)


def _box(x: float, y: float, w: float, h: float) -> list[Point]:
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def _rect(image: Image.Image, x: float, y: float, w: float, h: float, color: Color) -> None:
    _polygon(image, _box(x, y, w, h), color)


def _rule(image: Image.Image, x: float, y: float, w: float, h: float) -> None:
    """분홍에서 하늘색으로 흐르는 가는 줄."""
    _gradient_polygon(image, _box(x, y, w, h), _LINE)


def _hexagon(cx: float, cy: float, r: float) -> list[Point]:
    return [(cx + r * math.sin(i * math.pi / 3), cy - r * math.cos(i * math.pi / 3)) for i in range(6)]


def _plate(x: float, y: float, w: float, h: float, cut: float) -> list[Point]:
    """왼쪽 위와 오른쪽 아래를 육각형 빗변(30도)으로 자른 틀. `cut`은 세로로 잘리는 길이."""
    d = cut * _ROOT3
    return [(x + d, y), (x + w, y), (x + w, y + h - cut), (x + w - d, y + h), (x, y + h), (x, y + cut)]


def _nest(cut: float, r: float, gap: float) -> Point:
    """잘린 모서리의 빗변과 왼쪽 변에서 똑같이 `gap`만큼 떨어지는 육각형의 중심."""
    return gap + r * _ROOT3 / 2, cut + r / 2 + gap / _ROOT3


def _sparkle(image: Image.Image, x: float, y: float, r: float, color: Color) -> None:
    """네 갈래 별."""
    k = r * 0.16
    points = [(0, -r), (k, -k), (r * 0.8, 0), (k, k), (0, r), (-k, k), (-r * 0.8, 0), (-k, -k)]
    _polygon(image, [(x + dx, y + dy) for dx, dy in points], color)


def _coin(image: Image.Image, cx: float, cy: float, r: float, color: Color, symbol: str) -> None:
    """유리 테두리 육각형 안에 단순한 표시."""
    dark, pale = common.mix((0, 0, 0), color, 0.72), common.mix(color, _WHITE, 0.72)
    _glow(image, _hexagon(cx, cy, r), (color, color), 0.43, 9)
    for scale, fill in ((1, _WHITE), (0.93, color), (0.82, pale)):
        _polygon(image, _hexagon(cx, cy, r * scale), fill)
    q = r * 0.42
    if symbol == "star":
        _sparkle(image, cx, cy, q * 1.25, dark)
    elif symbol == "ring":
        box = ((cx - q) * _K, (cy - q) * _K, (cx + q) * _K, (cy + q) * _K)
        ImageDraw.Draw(image).ellipse(box, outline=dark, width=int(q * 0.42 * _K))
    else:
        shape = {
            "triangle": [(-1, -0.6), (1, -0.6), (0, 1)],
            "plane": [(-1.1, 0.1), (1.1, -0.8), (0.3, 0.8), (0, 0.2)],
            "diamond": [(0, -1), (1, 0), (0, 1), (-1, 0)],
        }[symbol]
        _polygon(image, [(cx + q * dx, cy + q * dy) for dx, dy in shape], dark)


# ---------------------------------------------------------------- 바탕

def _background(width: int, height: int, head_h: int) -> Image.Image:
    """옅은 하늘에 삼각 격자, 그 마디에서 반짝이는 별, 양 끝의 빛줄기."""
    size = (width * _K, height * _K)
    image = Image.blend(
        _ramp(size, ((236, 232, 250), (214, 210, 242), (206, 220, 244), (222, 212, 244)), vertical=True),
        _ramp(size, ((214, 240, 244), (224, 216, 246), (242, 214, 242))), 0.5,
    )
    cell, step, slope = 112, 112 * _ROOT3 / 2, height / _ROOT3
    grid = Image.new("L", size)
    draw = ImageDraw.Draw(grid)
    lines = int(height / step) + 2
    for i in range(lines):
        draw.line((0, i * step * _K, width * _K, i * step * _K), fill=105, width=int(1.5 * _K))
    for i in range(-int(height / cell) - 2, int(width / cell) + int(height / cell) + 4):
        for lean in (slope, -slope):
            draw.line((i * cell * _K, 0, (i * cell + lean) * _K, height * _K), fill=105, width=int(1.5 * _K))
    common.over(image, (0, 0), _WHITE, grid)
    rng = random.Random(7)
    for i in range(lines):
        for j in range(int(width / cell) + 2):
            if rng.random() < 0.16:
                _sparkle(image, j * cell + i % 2 * cell / 2, i * step, rng.choice((7, 10, 14)), _WHITE)
    light = Image.new("L", (width // 8, height // 8))
    w, h = width / 8, head_h / 8
    ImageDraw.Draw(light).ellipse((w * 0.2, -h * 0.5, w * 0.8, h * 1.35), fill=235)
    common.over(image, (0, 0), _WHITE, light.filter(ImageFilter.GaussianBlur(28)).resize(size, Image.Resampling.BILINEAR))
    ribbons: tuple[tuple[int, int, Colors], ...] = (
        (34, 40, (_ORCHID, _LAVENDER, (120, 150, 250))), (80, 9, (_LIME, _CYAN, _LIME)), (95, 5, ((255, 220, 120), _ORCHID)),
    )
    for y, thick, colors in ribbons:
        band = [(width, y), (width, y + thick), (width - 760, y + thick - 760 * 0.17), (width - 760, y - 760 * 0.17)]
        _gradient_polygon(image, band, colors)
        _gradient_polygon(image, [(width - px, height - py) for px, py in band], colors[::-1])
    return image


def _finish(image: Image.Image) -> Image.Image:
    return image.resize((image.width // _K, image.height // _K), Image.Resampling.LANCZOS)


# ---------------------------------------------------------------- 카드 부품

def _tag(image: Image.Image, x: float, y: float, code: str | None, const: str | None, size: float, colors: tuple[Color, Color, Color], h: float) -> float:
    """"MAS|15.0": 채운 칸과 테두리 칸. 없는 쪽은 뺀다. 오른쪽 끝을 돌려준다."""
    fill, panel, ink = colors
    base = y + h / 2 + size * 0.36
    if code:
        w = _width(size, code) + size * (0.9 if const else 1.1)
        _rect(image, x, y, w, h, fill)
        _text(image, (x + w / 2, base), code, size, _WHITE, align="center")
        x += w
    if const:
        w = _width(size, const) + size * 0.9
        _rect(image, x - (0 if code else 2), y, w + (0 if code else 2), h, fill)
        _rect(image, x, y + 2, w - 2, h - 4, panel)
        _text(image, (x + w / 2 - 1, base), const, size, ink, align="center")
        x += w
    return x


def _badge(image: Image.Image, cx: float, cy: float, r: float, card: Card) -> None:
    """번호 육각형. 표 번호가 다르면 오른쪽에 작은 흰 육각형으로 하나 더."""
    _polygon(image, _hexagon(cx, cy, r + 3), _WHITE)
    _polygon(image, _hexagon(cx, cy, r), _INK)
    size = r * (0.86 if card.number < 100 else 0.68)
    _text(image, (cx, cy + size * 0.36), str(card.number), size, _WHITE, align="center")
    if card.table_number != card.number:
        x, small = cx + r * 1.78, r * 0.8
        _polygon(image, _hexagon(x, cy, small), _WHITE)
        size = small * (0.8 if card.table_number < 100 else 0.68)
        _text(image, (x, cy + size * 0.36), str(card.table_number), size, (126, 96, 206), align="center")


def _kind_tab(image: Image.Image, x: float, bottom: float, kind: str, size: float, h: float) -> None:
    """재킷 왼쪽 아래 모서리에 붙는 채보 종류."""
    w = _width(size, kind) + size * 1.1
    points = [(x, bottom - h), (x + w - h * 0.35 * _ROOT3, bottom - h), (x + w, bottom - h * 0.65), (x + w, bottom), (x, bottom)]
    _polygon(image, points, _KINDS.get(kind, _SUB))
    _text(image, (x + (w - h * 0.12) / 2, bottom - h / 2 + size * 0.36), kind, size, _WHITE, align="center")


def _assumed_tab(image: Image.Image, right: float, bottom: float, size: float, h: float) -> None:
    """재킷 오른쪽 아래 모서리에 붙는 가정 표시."""
    w, cut = _width(size, "가정") + size * 1.3, h * 0.35
    points = [(right - w + cut * _ROOT3, bottom - h), (right, bottom - h), (right, bottom), (right - w, bottom), (right - w, bottom - h + cut)]
    _polygon(image, points, _TEAL)
    _text(image, (right - w / 2 + h * 0.06, bottom - h / 2 + size * 0.36), "가정", size, _WHITE, align="center")


def _lamp_text(image: Image.Image, lamp: str, cx: float, cy: float, size: float, text: str) -> None:
    if _LAMPS[lamp].level == 4:
        _gradient_text(image, cx, cy + size * 0.36, text, size, _RAINBOW_TEXT, align="center")
    else:
        _text(image, (cx, cy + size * 0.36), text, size, _INK, align="center")


def _lamp_tab(image: Image.Image, right: float, y: float, lamp: str, text: str, size: float, h: float) -> None:
    """오른쪽 위 모서리에 붙는 램프 이름표. 왼쪽 아래를 육각 각도로 자른다."""
    cut = h * 0.36
    w = _width(size, text) + size * 1.1 + cut * 0.6

    def shape(e: float) -> list[Point]:
        left = right - w - e
        return [(left, y), (right, y), (right, y + h + e), (left + e * 0.4 + cut * _ROOT3, y + h + e), (left, y + h - cut + e * 0.6)]

    _polygon(image, shape(3), _WHITE)
    if _LAMPS[lamp].level == 4:
        _polygon(image, shape(0), _INK)
    else:
        _gradient_polygon(image, shape(0), _LAMPS[lamp].colors)
    _lamp_text(image, lamp, right - w / 2 + cut * 0.3, y + h / 2 - 1, size, text)


def _lamp_sparkles(image: Image.Image, lamp: str, x: float, y: float, w: float, h: float, r: float) -> None:
    if _LAMPS[lamp].level != 4:
        return
    for px, py, size in ((x + 4, y + h - 2, r), (x + w - 2, y + h * 0.62, r * 0.7), (x + w * 0.55, y - 6, r * 0.6)):
        _sparkle(image, px, py, size * 1.45, _RAINBOW[4])
        _sparkle(image, px, py, size, _WHITE)


def _colors(card: Card) -> tuple[Color, Color, Color]:
    """(띠, 판, 글자). 기록이 없으면 흐리게."""
    fill, panel, ink = _DIFFICULTIES.get(card.code or "", _NO_DIFFICULTY)
    if card.no_record is not None:
        return common.mix(fill, _DIM, 0.45), common.mix((240, 238, 248), fill, 0.05), (142, 138, 170)
    return fill, panel, ink


def _frame(image: Image.Image, card: Card, x: float, y: float, w: float, h: float, cut: float, *, thin: bool = False) -> tuple[Color, Color, Color]:
    """카드의 그림자와 램프(가정한 행은 청록) 테두리, 판. 카드 색을 돌려준다."""
    colors, shape = _colors(card), _plate(x, y, w, h, cut)
    _glow(image, [(px, py + 5) for px, py in shape], ((110, 90, 180),) * 2, 0.33, 7)
    lamp = _LAMPS.get(card.lamp or "")
    if card.assumed or lamp is not None:
        level = lamp.level if lamp is not None and not card.assumed else 2
        edge: Colors = lamp.colors if lamp is not None and not card.assumed else (_TEAL, _TEAL)
        o = _LAMP_EDGES[level] - (thin and level > 2)
        outer = _plate(x - o, y - o, w + 2 * o, h + 2 * o, cut + o * 0.4226)
        if level > 2:
            _glow(image, outer, edge, 0.95 if level == 4 else 0.7, 5 if thin else 9)
        _gradient_polygon(image, outer, edge)
        _polygon(image, _plate(x - 2, y - 2, w + 4, h + 4, cut + 2 * 0.4226), _WHITE)
    _polygon(image, shape, colors[1])
    return colors


def _jacket(image: Image.Image, card: Card, x: float, y: float, side: float, cut: float) -> None:
    """재킷. `cut`이 있으면 왼쪽 위를 카드 모서리대로 자른다."""
    size = round(side * _K)
    cover = common.cover(card.jacket, size)
    if card.no_record is not None:
        cover = Image.blend(cover, Image.new("RGB", cover.size, _DIM), 0.62)
    points = [(cut * _ROOT3, 0), (side, 0), (side, side), (0, side), (0, cut)]
    image.paste(cover, _px((x, y)), _mask((size, size), points))


def _rank_colors(rank: str, *, dark: bool) -> Colors:
    if rank.startswith("SSS") or rank == "EX+":
        return ((255, 170, 236), (190, 180, 255), (130, 232, 250)) if dark else ((236, 96, 214), (150, 120, 250), (40, 190, 226))
    if rank.startswith("S") or rank == "EX":
        return ((255, 222, 110), (255, 176, 80)) if dark else ((246, 176, 40), (236, 128, 40))
    return ((200, 200, 220),) * 2 if dark else (_SUB, _SUB)


def _dark(card: Card) -> bool:
    return card.code == "ULT" and card.no_record is None


def _extra_line(image: Image.Image, left: float, right: float, y: float, item: tuple[str, str], *, ink: Color, sub: Color) -> None:
    """범용 칸 한 줄: 이름은 왼쪽, 값은 오른쪽. 이름이 없으면 값만 왼쪽."""
    label, value = item
    if not label:
        _text(image, (left, y), _fit(17, value, right - left, _NARROW), 17, ink, _NARROW)
        return
    label = _fit(15, label, (right - left) * 0.6, _NARROW)
    used = _text(image, (left, y), label, 15, sub, _NARROW)
    _text(image, (right, y), _fit(17, value, right - left - used - 10, _NARROW), 17, ink, _NARROW, "right")


# ---------------------------------------------------------------- 카드

def _extras_height(lines: int) -> int:
    return _EXTRA_LINE * lines + _EXTRA_PAD if lines else 0


def _card_height(width: float, fields: Fields) -> float:
    foot = 21 if fields.score or fields.extras else 18
    return width + 33 + 36 * fields.chart + 31 * fields.score + foot + _extras_height(fields.extras)


def _small_card(image: Image.Image, card: Card, x: float, y: float, w: float, fields: Fields) -> None:
    """세로 카드: 재킷, 제목, 난이도·상수와 곡 레이팅, 점수와 랭크, 범용 칸."""
    h = _card_height(w, fields)
    colors = _frame(image, card, x, y, w, h, _CUT)
    fill, _, ink = colors
    left, right, base = x + 14, x + w - 14, y + w + 33
    _jacket(image, card, x, y, w, _CUT)
    _rect(image, x, y + w, w, 5, fill)
    nx, ny = _nest(_CUT, 22, 6)
    _badge(image, x + nx, y + ny, 19, card)
    if card.lamp in _LAMPS:
        _lamp_tab(image, x + w, y, card.lamp, card.lamp, 21, 32)
        _lamp_sparkles(image, card.lamp, x, y, w, h, 11)
    if card.kind:
        _kind_tab(image, x, y + w, card.kind, 14, 24)
    if card.assumed:
        _assumed_tab(image, x + w, y + w, 16, 26)
    size = _shrink((18, 17, 16), card.title, right - left, _NARROW)
    _text(image, (left, base), _fit(size, card.title, right - left, _NARROW), size, ink, _NARROW)
    if fields.chart:
        base += 36
        plain = not fields.rating and not fields.score  # 점수가 없는 표는 상수를 오른쪽에 크게 쓴다
        _tag(image, left, base - 23, card.code, None if plain else card.const, 14, colors, 23)
        _flat_text(image, right, base, (card.const if plain else card.rating) or "", 32, ink, "right")
    if fields.score:
        base += 31
        _text(image, (left, base), card.score or card.no_record or "", 20, ink, _PLAIN)
        _gradient_text(image, right, base, card.rank or "", 21, _rank_colors(card.rank or "", dark=_dark(card)), align="right")
    if card.extras:
        _rect(image, left, base + 11, right - left, 1.5, common.mix(colors[1], ink, 0.16))
    for i, item in enumerate(card.extras, start=1):
        _extra_line(image, left, right, base + _EXTRA_PAD + _EXTRA_LINE * i, item, ink=ink, sub=_DARK_SUB if _dark(card) else _SUB)


def _hero(image: Image.Image, card: Card, x: float, y: float, w: float, body: float, extra_h: float, extra_lines: int) -> None:
    """큰 카드: 왼쪽에 재킷, 오른쪽에 이름과 숫자. 범용 칸은 아래에 이어 붙인다(`body`는 그 윗부분, `extra_h`는 붙인 부분의 높이).
    `extra_lines`는 그 안에서 나눠 적을 줄 수."""
    h = body + extra_h
    colors = _frame(image, card, x, y, w, h, _HERO_CUT)
    fill, _, ink = colors
    _hexagon_pattern(image, x, y, w, h, fill)
    _jacket(image, card, x, y, body, _HERO_CUT)
    _rect(image, x + body, y, 7, body, fill)
    nx, ny = _nest(_HERO_CUT, 29, 8)
    _badge(image, x + nx, y + ny, 26, card)
    if card.kind:
        _kind_tab(image, x, y + body, card.kind, 19, 34)
    if card.assumed:
        _assumed_tab(image, x + body, y + body, 20, 34)
    slim = w - body < _SLIM
    pad = 18 if slim else 26
    left, right, bottom = x + body + 7 + pad, x + w - pad, y + body
    name = common.DIFFICULTY_NAMES.get(card.code or "", card.code)
    size = next((s for s in range(20, 11, -1) if _width(s, (name or "") + (card.const or "")) + 1.8 * s <= right - left), 11)
    _tag(image, left, y + 24, name, card.const, size, colors, 34)
    if card.lamp in _LAMPS:
        if slim:
            _lamp_tab(image, x + body, y, card.lamp, card.lamp, 27, 40)
        else:
            _lamp_tab(image, x + w, y, card.lamp, _LAMPS[card.lamp].name, 20, 38)
        _lamp_sparkles(image, card.lamp, x, y, w, h, 15)
    rank, ranks = card.rank or "", _rank_colors(card.rank or "", dark=_dark(card))
    score = card.score or card.no_record or ""
    if slim:
        lines = common.wrap(lambda part: _width(23, part, _TITLE), card.title, right - left)
        for i, line in enumerate(lines):
            _text(image, (left, y + (98 if len(lines) == 2 else 114) + i * 31), line, 23, ink, _TITLE)
        _rule(image, left, y + 146, right - left, 3)
        _flat_text(image, right, bottom - 66, card.rating or "", 60, ink, "right")
        _gradient_text(image, left, bottom - 66, rank, 28, ranks)
        _text(image, (right, bottom - 26), score, 27, ink, _PLAIN, "right")
    else:
        _text(image, (left, y + 99), _fit(28, card.title, right - left, _TITLE), 28, ink, _TITLE)
        _rule(image, left, y + 115, right - left, 3)
        _flat_text(image, right, bottom - 60, card.rating or "", 72, ink, "right")
        _gradient_text(image, left, bottom - 20, rank, 36, ranks)
        _text(image, (right, bottom - 20), score, 28, ink, _PLAIN, "right")
    if not card.extras:
        return
    _rect(image, x, bottom, w, 3, fill)
    # 첫 열은 재킷 아래, 나머지 열은 제목과 같은 자리에서 시작한다
    sub, columns = _DARK_SUB if _dark(card) else _SUB, -(-len(card.extras) // extra_lines)
    room = (right - left) / max(1, columns - 1)
    line = min(30, (extra_h - 3) / extra_lines)
    top = bottom + 3 + (extra_h - 3 - line * extra_lines) / 2
    for i, (label, value) in enumerate(card.extras):
        row, column = divmod(i, columns)
        at, end = (x + 14, x + body) if column == 0 else (left + (column - 1) * room, left + column * room - 14)
        base = top + line * (row + 0.5) + 6.5
        if label:
            at += _text(image, (at, base), _fit(16, label, (end - at) * 0.5, _NARROW), 16, sub, _NARROW) + 8
        _text(image, (at, base), _fit(19, value, end - at, _NARROW), 19, ink, _NARROW)


def _hexagon_pattern(image: Image.Image, x: float, y: float, w: float, h: float, color: Color) -> None:
    """큰 카드 오른쪽 아래에서 옅어지는 육각 무늬."""
    layer = Image.new("L", (int(w * _K), int(h * _K)))
    draw = ImageDraw.Draw(layer)
    for i in range(7):
        for j in range(5):
            points = _hexagon(w - 20 - i * 52 - j % 2 * 26, h - 14 - j * 45, 27)
            draw.line([(px * _K, py * _K) for px, py in (*points, points[0])], fill=max(0, 75 - i * 11 - j * 9), width=2 * _K)
    layer.paste(0, (0, 0), _mask(layer.size, _plate(0, 0, w, h, _HERO_CUT)).point([255 - v for v in range(256)]))
    common.over(image, _px((x, y)), color, layer)


def _empty_card(image: Image.Image, x: float, y: float, w: float, h: float, cut: float) -> None:
    """레이팅표 틀에서 아직 곡이 없는 자리."""
    _polygon(image, _plate(x, y, w, h, cut), (190, 182, 226))
    _polygon(image, _plate(x + 2, y + 2, w - 4, h - 4, cut), (236, 233, 247))
    _text(image, (x + w / 2, y + h / 2 + 8), "기록 없음", 22, (160, 154, 190), _PLAIN, "center")


# ---------------------------------------------------------------- 목록 줄

def _row(image: Image.Image, card: Card, x: float, y: float, w: float, fields: Fields, *, lamps: bool) -> None:
    """목록 한 줄: 번호, 재킷, 제목(아래에 난이도·상수), 범용 칸, 점수·랭크·곡 레이팅, 램프. `lamps`는 표에 램프가 있는가."""
    colors = _frame(image, card, x, y, w, _ROW_H, _ROW_CUT, thin=True)
    fill, _, ink = colors
    dim, dark = card.no_record is not None, _dark(card)
    nx, cy, base = _nest(_ROW_CUT, _ROW_HEXAGON, _ROW_PAD)[0], y + _ROW_H / 2, y + 55
    hexagon = (74, 64, 86) if dark else common.mix(_INK, _DIM, 0.5) if dim else _INK
    _polygon(image, _hexagon(x + nx, cy, _ROW_HEXAGON), hexagon)
    if card.number == card.table_number:
        size = 21 if card.number < 100 else 17
        _text(image, (x + nx, cy + size * 0.36), str(card.number), size, _WHITE, align="center")
    else:
        _text(image, (x + nx, cy + 3), str(card.number), 20 if card.number < 100 else 16, _WHITE, align="center")
        _text(image, (x + nx, cy + 16.5), str(card.table_number), 13, (206, 190, 250), align="center")
    jacket_x = x + 2 * nx
    _jacket(image, card, jacket_x, y, _ROW_H, 0)
    _rect(image, jacket_x + _ROW_H, y, 6, _ROW_H, fill)
    if card.kind:
        _kind_tab(image, jacket_x, y + _ROW_H, card.kind, 12, 20)
    if card.lamp in _LAMPS:
        _lamp_end(image, card.lamp, x + w, y)
        _lamp_sparkles(image, card.lamp, x, y, w, _ROW_H, 8)

    plain = not fields.rating and not fields.score  # 점수가 없는 표는 상수를 오른쪽에 크게 쓴다
    left, right = jacket_x + _ROW_H + 24, x + w - (84 if lamps or not plain else 52)
    if dim and card.no_record:
        _text(image, (right, base - 3), card.no_record, 26, ink, _PLAIN, "right")
    else:
        _flat_text(image, right, base, (card.const if plain else card.rating) or "", 42, ink, "right")
    edge = right - 120
    if not plain:
        edge = right - ((146 + (16 if len(card.rating or "") > 5 else 0)) if fields.rating else 0)
    if fields.score:
        _gradient_text(image, edge - 76, base, card.rank or "", 27, _rank_colors(card.rank or "", dark=dark))
        _text(image, (edge - 102, base), card.score or "", 28, ink, _PLAIN, "right")
        edge -= 242
    for i, (label, value) in enumerate(reversed(card.extras)):
        at = edge - 26 - (i + 0.5) * _LIST_EXTRA_W
        if label:
            _text(image, (at, y + 32), _fit(16, label, 160, _NARROW), 16, _DARK_SUB if dark else _SUB, _NARROW, "center")
        size = _shrink((22, 21, 20, 19, 18), value, 160, _NARROW)
        _text(image, (at, y + 58 if label else cy + size * 0.36), _fit(size, value, 160, _NARROW), size, ink, _NARROW, "center")
    room = edge - (38 if card.extras else 24) - left - _LIST_EXTRA_W * len(card.extras)
    size = _shrink((25, 24, 23, 22), card.title, room, _NARROW)
    _text(image, (left, y + 36), _fit(size, card.title, room, _NARROW), size, ink, _NARROW)
    end = _tag(image, left, y + 48, card.code, None if plain else card.const, 15, colors, 24)
    if card.assumed:
        _tag(image, end + (10 if end > left else 0), y + 48, "가정", None, 15, (_TEAL, _TEAL, _WHITE), 24)


def _lamp_end(image: Image.Image, lamp: str, right: float, y: float) -> None:
    """줄 오른쪽 끝을 램프 색으로 채운다(잘린 모서리는 줄 틀 그대로)."""
    w, h = 66, _ROW_H
    left = right - w
    points = [(left, y), (right, y), (right, y + h - _ROW_CUT), (right - _ROW_CUT * _ROOT3, y + h), (left, y + h)]
    if _LAMPS[lamp].level == 4:
        _polygon(image, points, _INK)
    else:
        _gradient_polygon(image, points, _LAMPS[lamp].colors)
    _lamp_text(image, lamp, right - w / 2, y + h / 2 - 3, 27 if len(lamp) == 2 else 23, lamp)


# ---------------------------------------------------------------- 레이팅

def _stars(image: Image.Image, right: float, cy: float, count: int) -> None:
    """오른쪽 끝에 맞춘 별. 밝은 바탕에서 보이게 짙은 육각형에 담는다."""
    r = 23
    for i in range(count):
        x = right - r * _ROOT3 / 2 - 3 - (count - 1 - i) * r * 2.02
        _polygon(image, _hexagon(x, cy, r + 3), _WHITE)
        _polygon(image, _hexagon(x, cy, r), _INK)
        points: list[Point] = []
        for k in range(10):
            reach = r * 0.68 * (1 if k % 2 == 0 else 0.46)
            points.append((x + reach * math.sin(k * math.pi / 5), cy + 0.5 - reach * math.cos(k * math.pi / 5)))
        _gradient_polygon(image, points, ((255, 240, 130), (255, 186, 30)), vertical=True)


_NUMBER, _DECIMALS = 112, 54  # 최종 레이팅의 글자 크기: 앞 숫자, 작게 쓰는 셋째·넷째 자리
_HALO = 60


def _number_layer(text: str, stroke: int) -> Image.Image:
    """최종 레이팅 숫자의 모양. 둘레에 빛이 번질 자리 `_HALO`를 둔다."""
    layer = Image.new("L", (int((_width(_NUMBER, text) + 2 * _HALO) * _K), (_NUMBER + 2 * _HALO) * _K))
    _write(ImageDraw.Draw(layer), _HALO * _K, (_NUMBER + _HALO) * _K, text, _NUMBER, _HEAVY, 255, stroke * _K)
    return layer


def _halo(image: Image.Image, right: float, base: float, text: str, colors: Colors, alpha: float) -> None:
    """숫자 뒤에 옅게 번지는 빛."""
    mask = _number_layer(text, 7).filter(ImageFilter.GaussianBlur(9 * _K)).point([min(255, int(v * alpha)) for v in range(256)])
    at = _px((right - _width(_NUMBER, text) - _HALO, base - _NUMBER - _HALO))
    image.paste(_ramp(mask.size, colors), at, mask)


def _rating_number(image: Image.Image, right: float, base: float, rating: str, game: str) -> None:
    """최종 레이팅. 단계마다 색이 다르고, 무지개는 옅은 빛을, 극무지개는 비스듬한 그라데이션을 더한다."""
    big, small = look.split_rating(rating)
    tier = look.rating_tier(rating, game)
    name = tier[0] if tier is not None else "하양"
    x = right + 5 - (_text(image, (right, base), small, _DECIMALS, _SUB, align="right") + 13 if small else 0)
    if name == "극무지개":
        x -= 6 if small else 0
        _halo(image, x, base, big, _EXTREME_RATING, 0.78)
        _extreme_number(image, x, base, big)
        return
    if name == "무지개":
        _halo(image, x - 5, base, big, [common.mix((0, 0, 0), color, 0.8) for color in _RAINBOW_RATING], 0.36)
        _gradient_text(image, x, base, big, _NUMBER, _RAINBOW_RATING, align="right", outline=6)
        return
    colors = _TIERS.get(name, _TIERS["하양"])
    if look.rating_glows(rating, game):
        _halo(image, x, base, big, (colors[0], colors[0]), 0.8)
    _gradient_text(image, x, base, big, _NUMBER, colors, align="right", outline=6, vertical=True)


def _extreme_number(image: Image.Image, right: float, base: float, text: str) -> None:
    """극무지개 숫자: 비스듬히 흐르는 무지개에 위쪽이 밝다."""
    edge, face = _number_layer(text, 6), _number_layer(text, 0)
    at = _px((right - _width(_NUMBER, text) - _HALO, base - _NUMBER - _HALO))
    common.over(image, at, _WHITE, edge)
    w, h = face.size
    colors = Image.new("RGB", (w, h), _EXTREME_RATING[0])
    colors.paste(_ramp((int((_width(_NUMBER, text) + _NUMBER * 0.5) * _K), h), _EXTREME_RATING), (_HALO * _K, 0))
    colors = colors.transform((w, h), Image.Transform.AFFINE, (1, 0.5, -_HALO * _K * 0.5, 0, 1, 0), Image.Resampling.BILINEAR)
    shine = Image.new("L", (1, h))
    top, reach = _HALO + _NUMBER * 0.2, _NUMBER * 0.55
    shine.putdata([max(0, min(90, int(90 * (1 - (i / _K - top) / reach)))) for i in range(h)])
    common.over(colors, (0, 0), _WHITE, shine.resize((w, h)))
    image.paste(colors, at, face)


# ---------------------------------------------------------------- 머리말

def _portrait(image: Image.Image, cx: float, cy: float, r: float, ring: float, head: Head) -> None:
    """육각형 초상. 캐릭터가 없으면 별. Arcaea 파트너는 마름모 그림이라 칸이 가득 차게 키운다."""
    _glow(image, _hexagon(cx, cy, r), ((190, 150, 240),) * 2, 0.7, r * 0.12)
    _gradient_polygon(image, _hexagon(cx, cy, r), ((240, 150, 240), (190, 170, 250), (120, 226, 236)))
    _polygon(image, _hexagon(cx, cy, r - ring), _WHITE)
    inner = r - 2 * ring
    side = round(2 * inner * _K)
    face, mask = _ramp((side, side), ((236, 250, 244), (226, 214, 250)), vertical=True), _mask((side, side), _hexagon(inner, inner, inner))
    if head.character is not None:
        scale = side / max(head.character.size)
        if head.game == "arcaea":
            scale *= common.cover_scale(head.character, mask.resize((side // _K, side // _K)))
        size = (round(head.character.width * scale), round(head.character.height * scale))
        layer = head.character.resize(size, Image.Resampling.LANCZOS)
        face.paste(layer, ((side - size[0]) // 2, (side - size[1]) // 2), layer)
    image.paste(face, _px((cx - inner, cy - inner)), mask)
    if head.character is None:
        _sparkle(image, cx, cy, r * 0.56, _WHITE)
        _sparkle(image, cx, cy, r * 0.37, _ORCHID)


def _brackets(image: Image.Image, cx: float, cy: float, r: float, reach: Callable[[int], float], thick: int) -> None:
    """초상 둘레의 라임색 고리: 육각형 꼭짓점을 감싸는 얇은 꺾쇠."""
    points = _hexagon(cx, cy, r)
    draw = ImageDraw.Draw(image)
    for i, (px, py) in enumerate(points):
        ends = [(px + (qx - px) * reach(i), py + (qy - py) * reach(i)) for qx, qy in (points[i - 1], points[(i + 1) % 6])]
        line = [ends[0], (px, py), ends[1]]
        draw.line([(x * _K, y * _K) for x, y in line], fill=_LIME, width=thick * _K, joint="curve")


def _caption(image: Image.Image, x: float, base: float, text: str, *, right: bool = False) -> None:
    """"PLAYER"·"RATING" 이름표."""
    w = _width(20, text) + 26
    left = x - w - 70 if right else x
    _rect(image, left, base - 28, w + 70, 34, _INK)
    _rect(image, left + w, base - 25, 67, 28, _WHITE)
    _rule(image, left + w + 8, base - 17, 51, 12)
    _text(image, (left + 13, base - 4), text, 20, _WHITE)


_HEAD_TEXT_W = 620


def _sync_note(head: Head) -> tuple[str, Color] | None:
    if head.stale:
        return "동기화 전 값", _AMBER
    return (f"{head.synced_on.isoformat()} 동기화", _SUB) if head.synced_on is not None else None


def _draw_rating_head(image: Image.Image, head: Head, sections: Sequence[Section]) -> None:
    """레이팅표 머리말: 가운데 초상, 왼쪽에 플레이어, 오른쪽에 최종 레이팅."""
    width = image.width / _K
    left, right, cx, cy = _MARGIN, width - _MARGIN, width / 2, _MARGIN + 176
    draw = ImageDraw.Draw(image)
    for rx, ry, color in ((350, 80, _LAVENDER), (410, 104, _CYAN)):
        draw.ellipse([(cx - rx) * _K, (cy + 30 - ry) * _K, (cx + rx) * _K, (cy + 30 + ry) * _K], outline=color, width=2 * _K)
    _brackets(image, cx, cy, 196, lambda i: 0.2 if i % 3 else 0.3, 7)
    _portrait(image, cx, cy, 176, 8, head)
    for dx, dy, r, color, symbol in (
        (-300, -104, 34, (236, 84, 84), "star"), (-352, 92, 42, (80, 196, 240), "plane"), (-238, 150, 26, (120, 210, 80), "ring"),
        (300, -104, 34, (246, 200, 70), "diamond"), (352, 92, 42, (240, 150, 190), "triangle"), (238, 150, 26, (80, 220, 200), "star"),
    ):
        _coin(image, cx + dx, cy + dy, r, color, symbol)

    top, middle, low = _MARGIN + 82, _MARGIN + 192, _MARGIN + 258
    _caption(image, left, top, "PLAYER")
    nickname = common.nickname(head)
    size = _shrink(range(100, 35, -4), nickname, _HEAD_TEXT_W + 20)
    _flat_text(image, left, middle, _fit(size, nickname, _HEAD_TEXT_W + 20), size, _INK)
    _rule(image, left, middle + 22, _HEAD_TEXT_W, 4)
    x = left
    if head.level:
        x += _text(image, (x, low), head.level, 32, _VIOLET) + 22
    if (sync := _sync_note(head)) is not None:
        _text(image, (x, low), sync[0], 22, sync[1], _PLAIN)
    if notes := common.notes(head, sections):
        lines = common.wrap(lambda part: _width(21, part, _PLAIN), " · ".join(notes), _HEAD_TEXT_W + 20)
        for i, line in enumerate(lines):
            _text(image, (left, low + 40 + i * 30), line, 21, _INK, _PLAIN)

    start = right - _HEAD_TEXT_W
    if head.rating is not None:
        _rating_number(image, right, middle, head.rating, head.game)
        _stars(image, right, low - 4, look.rating_stars(head.rating, head.game))
    _caption(image, right, top, common.RATING_LABELS.get(head.game, "RATING"), right=True)
    _rule(image, start, middle + 22, _HEAD_TEXT_W, 4)
    logo = common.logo(head)
    if logo is not None:
        k = min(168 * _K / logo.width, 100 * _K / logo.height)
        logo = logo.resize((round(logo.width * k), round(logo.height * k)), Image.Resampling.LANCZOS)
        image.paste(logo, (int(start * _K), int((middle + 12) * _K - logo.height)), logo)
    if version := common.logo_note(head) or (head.version if logo is None else None):
        _text(image, (start, low), version, 22, _SUB, _PLAIN)


def _draw_head(image: Image.Image, head: Head) -> None:
    """보통 표의 머리말: 초상과 표 이름, 게임과 조건, 개수, 누구의 자료인지."""
    width, y = image.width / _K, _MARGIN
    cx, cy = _MARGIN + 92, y + 98
    _portrait(image, cx, cy, 92, 5, head)
    _brackets(image, cx, cy, 104, lambda _: 0.22, 5)
    left, right = _MARGIN + 218, width - _MARGIN
    coins = ((34, 128, 34, (240, 150, 190), "triangle"), (118, 142, 24, (80, 220, 200), "star"), (178, 124, 17, (246, 200, 70), "diamond"))
    if width < 1700:
        coins = coins[:2]
    for dx, dy, r, color, symbol in coins:
        _coin(image, right - dx, y + dy, r, color, symbol)
    room = right - coins[-1][0] - coins[-1][2] - 24 - left  # 문양 왼쪽까지
    size = _shrink(range(64, 35, -2), head.title, right - left)
    _flat_text(image, left, y + 72, _fit(size, head.title, right - left), size, _INK)
    _rule(image, left, y + 90, right - left, 4)
    pills = [(common.GAME_NAMES.get(head.game, head.game), _INK, _WHITE)]
    if head.stale:
        pills.append(("동기화 전 값", _AMBER, _WHITE))
    if head.pages > 1:
        pills.append((f"{head.page}/{head.pages}쪽", _WHITE, _VIOLET))
    x: float = left
    for text, fill, color in pills:
        w = _width(20, text) + 26
        _rect(image, x, y + 112, w, 34, fill)
        _text(image, (x + w / 2, y + 136), text, 20, color, align="center")
        x += w
    note = " · ".join((head.count, *head.steps))
    _text(image, (x + 18, y + 137), _fit(22, note, left + room - x - 18, _BOLD), 22, _INK, _BOLD)
    owner = " · ".join(part for part in (common.identity(head), *head.summary) if part)
    _text(image, (left, y + 180), _fit(20, owner, room, _PLAIN), 20, _SUB, _PLAIN)


def _section_line(image: Image.Image, y: float, name: str, count: str, note: str, value: str, index: int, *, rating: bool) -> None:
    """묶음 이름 줄: 이름, 개수, 가는 줄, 오른쪽 끝에 요약. 레이팅표는 개수와 평균을 크게 쓴다."""
    x, right, cy, base = _MARGIN, image.width / _K - _MARGIN, y + 30, y + 46
    color = (_ORCHID, _CYAN)[index % 2] if rating else _GROUP_COLORS[index % len(_GROUP_COLORS)]
    _gradient_polygon(image, _hexagon(x + 24.3, cy, 28), _LINE if rating else (color, color))
    _polygon(image, _hexagon(x + 24.3, cy, 22), _WHITE)
    _sparkle(image, x + 24.3, cy, 16, color)
    name = _fit(44, name, (right - x) * 0.5)
    start = x + 66 + _text(image, (x + 66, base), name, 44, _INK) + 16
    start += _text(image, (start, base), count, 44, _VIOLET) if rating else _text(image, (start, base - 1), count, 24, _SUB, _PLAIN)
    start, end = start + 26, right
    if value:
        end -= _flat_text(image, right, base, value, 44, _INK, "right") + 16
    if note:
        size, weight = (20, _PLAIN) if rating else (24, _PLAIN)
        note = _fit(size, note, max(0, end - start - 120), weight)
        end -= _text(image, (end, base - 1), note, size, _SUB if rating else _INK, weight, "right")
    end -= 60 if note or value else 0
    if end > start:
        _rule(image, start, cy - 1.5, end - start, 3)
        _sparkle(image, start, cy, 11, _WHITE)
        _sparkle(image, end, cy, 11, _WHITE)


def _rating_section(image: Image.Image, y: float, section: Section, index: int) -> None:
    label, value = common.average(section) or ("", "")
    name, count = common.section_name(section)
    _section_line(image, y, name, count, label, value, index, rating=True)


def _group_section(image: Image.Image, y: float, section: Section, index: int) -> None:
    count = f"{section.total}개" + (" · 이어서" if section.continued else "")
    note = " · ".join(f"{key} {value}" for key, value in section.summary.items())
    _section_line(image, y, section.title or "그 밖", count, note, "", index, rating=False)


# ---------------------------------------------------------------- 표

def card_columns(rows: int, game: str) -> int:
    """카드 한 줄의 장수. 표 전체 크기로 정해서 쪽마다 폭이 같다."""
    if rows <= _FEW_CARDS:
        return 6
    return 8 if game in _CARD_W else 9


def list_columns(rows: int, extras: int) -> int:
    """목록의 단 수. 범용 칸이 있거나 곡이 적으면 한 단."""
    return 2 if rows > _ONE_COLUMN_ROWS and not extras else 1


def _draw_rows(image: Image.Image, section: Section, fields: Fields, y: float, width: float, columns: int, *, lamps: bool) -> float:
    """행을 단마다 위에서 아래로 채우고 아래 끝 y를 돌려준다."""
    lines = -(-len(section.cards) // columns)
    for i, card in enumerate(section.cards):
        x = _MARGIN + i // lines * (width + _GAP)
        _row(image, card, x, y + i % lines * (_ROW_H + _ROW_GAP), width, fields, lamps=lamps)
    return y + lines * (_ROW_H + _ROW_GAP) - _ROW_GAP


def _has_lamps(sections: Sequence[Section]) -> bool:
    return any(card.lamp is not None for section in sections for card in section.cards)


def _ordinary(
    head: Head, sections: Sequence[Section], width: int, block: Callable[[Section], float],
    draw: Callable[[Image.Image, Section, float], object],
) -> Image.Image:
    """보통 표: 머리말 아래에 묶음을 차례로. `block`은 묶음의 높이, `draw`는 그 자리에 그리는 함수."""
    line = _SECTION_H if common.grouped(sections) else 0
    height = 2 * _MARGIN + _HEAD_H + sum(line + block(section) for section in sections) + _SECTION_GAP * (len(sections) - 1)
    image = _background(width, math.ceil(height), _MARGIN + _HEAD_H)
    _draw_head(image, head)
    y: float = _MARGIN + _HEAD_H
    for index, section in enumerate(sections):
        if line:
            _group_section(image, y, section, index)
        draw(image, section, y + line)
        y += line + block(section) + _SECTION_GAP
    return _finish(image)


def draw_cards(head: Head, sections: Sequence[Section], fields: Fields, rows: int) -> Image.Image:
    columns, card_w = card_columns(rows, head.game), _CARD_W.get(head.game, _CARD_W_DEFAULT)
    height = _card_height(card_w, fields)

    def draw(image: Image.Image, section: Section, y: float) -> None:
        for i, card in enumerate(section.cards):
            _small_card(image, card, _MARGIN + i % columns * (card_w + _GAP), y + i // columns * (height + _GAP), card_w, fields)

    return _ordinary(
        head, sections, 2 * _MARGIN + columns * (card_w + _GAP) - _GAP,
        lambda section: -(-len(section.cards) // columns) * (height + _GAP) - _GAP, draw,
    )


def draw_list(head: Head, sections: Sequence[Section], fields: Fields, rows: int) -> Image.Image:
    columns, lamps = list_columns(rows, fields.extras), _has_lamps(sections)
    row_w = _TWO_COLUMN_W if columns == 2 else _ONE_COLUMN_W + _LIST_EXTRA_W * max(0, fields.extras - _ONE_COLUMN_EXTRAS)
    return _ordinary(
        head, sections, 2 * _MARGIN + columns * (row_w + _GAP) - _GAP,
        lambda section: -(-len(section.cards) // columns) * (_ROW_H + _ROW_GAP) - _ROW_GAP,
        lambda image, section, y: _draw_rows(image, section, fields, y, row_w, columns, lamps=lamps),
    )


def _layout_for(game: str) -> _RatingLayout:
    return _LAYOUTS.get(game, _LAYOUTS["chunithm"])


def _numbered(section: Section, layout: _RatingLayout) -> Section:
    if not layout.continuous:
        return section
    return replace(section, cards=tuple(replace(card, number=card.table_number) for card in section.cards))


@dataclass(frozen=True, slots=True)
class _Slot:
    """레이팅표에서 카드 한 장의 자리(묶음의 왼쪽 위가 0, 0). `extra_h`는 큰 카드 아래에 붙는 범용 칸의 높이."""

    x: float
    y: float
    w: float
    h: float
    hero: bool = False
    extra_h: float = 0


def _slots(frame: tuple[int, int], columns: int, count: int, fields: Fields) -> list[_Slot]:
    heroes, beside = frame
    card_w = (_WIDTH - 2 * _MARGIN - _GAP * (columns - 1)) / columns
    step, height = card_w + _GAP, _card_height(card_w, fields)
    slots: list[_Slot] = []
    y = 0.0
    if heroes:
        # 옆에 작은 카드가 있으면 높이를 맞추고, 없으면 범용 칸을 한 줄에 나란히 쓴다
        extra_h = _extras_height(fields.extras) if beside else _HERO_EXTRA_H if fields.extras else 0
        hero_h = height if beside else _HERO_H + extra_h
        hero_w = ((columns - beside) * step - _GAP * heroes) / heroes
        slots += [_Slot(i * (hero_w + _GAP), 0, hero_w, hero_h, True, extra_h) for i in range(heroes)]
        slots += [_Slot((columns - beside + i) * step, 0, card_w, height) for i in range(beside)]
        y = hero_h + _GAP
    slots += [
        _Slot(i % columns * step, y + i // columns * (height + _GAP), card_w, height) for i in range(max(0, count - len(slots)))
    ]
    return slots[:count]


def draw_rating_cards(head: Head, sections: Sequence[Section], fields: Fields, rows: int) -> Image.Image:
    """레이팅표 카드형: 묶음마다 큰 카드 몇 장과 작은 카드."""
    del rows
    layout = _layout_for(head.game)
    blocks: list[tuple[Section, tuple[int, int], list[_Slot], float]] = []
    for index, section in enumerate(sections):
        second = index > 0 or (len(sections) == 1 and common.section_name(section)[0] == "NEW")
        frame = layout.frames[second]
        slots = _slots(frame, layout.columns, max(section.slots, len(section.cards)), fields)
        blocks.append((_numbered(section, layout), frame, slots, max(slot.y + slot.h for slot in slots)))
    height = 2 * _MARGIN + _RATING_HEAD_H + sum(_SECTION_H + block[3] for block in blocks) + _SECTION_GAP * (len(blocks) - 1)
    image = _background(_WIDTH, math.ceil(height), _MARGIN + _RATING_HEAD_H)
    _draw_rating_head(image, head, sections)
    y: float = _MARGIN + _RATING_HEAD_H
    for index, (section, frame, slots, block) in enumerate(blocks):
        _rating_section(image, y, section, index)
        y += _SECTION_H
        for i, slot in enumerate(slots):
            x, top = _MARGIN + slot.x, y + slot.y
            if i >= len(section.cards):
                _empty_card(image, x, top, slot.w, slot.h, _HERO_CUT if slot.hero else _CUT)
            elif slot.hero:
                _hero(image, section.cards[i], x, top, slot.w, slot.h - slot.extra_h, slot.extra_h, -(-fields.extras // 2) if frame[1] else 1)
            else:
                _small_card(image, section.cards[i], x, top, slot.w, fields)
        y += block + _SECTION_GAP
    return _finish(image)


def draw_rating_list(head: Head, sections: Sequence[Section], fields: Fields, rows: int) -> Image.Image:
    """레이팅표 목록형: 묶음마다 이름 줄과 두 단."""
    del rows
    layout, lamps = _layout_for(head.game), _has_lamps(sections)
    row_w = _TWO_COLUMN_W + _LIST_EXTRA_W * fields.extras
    lines = sum(-(-len(section.cards) // 2) for section in sections)
    height = (
        2 * _MARGIN + _RATING_HEAD_H + len(sections) * (_SECTION_H - _ROW_GAP) + lines * (_ROW_H + _ROW_GAP)
        + _SECTION_GAP * (len(sections) - 1)
    )
    image = _background(2 * _MARGIN + 2 * row_w + _GAP, height, _MARGIN + _RATING_HEAD_H)
    _draw_rating_head(image, head, sections)
    y: float = _MARGIN + _RATING_HEAD_H
    for index, section in enumerate(sections):
        _rating_section(image, y, section, index)
        y = _draw_rows(image, _numbered(section, layout), fields, y + _SECTION_H, row_w, 2, lamps=lamps) + _SECTION_GAP
    return _finish(image)
