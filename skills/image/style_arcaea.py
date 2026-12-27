# skills/image/style_arcaea.py
"""아르케아 스타일: Divine Oblivion(DEINOS PHAINEIN)의 분위기를 따온 어두운 그림. 2026-12-27 사용자 결정.

남보라 밤에 옅은 고리·유리 조각·별을 깔고, 카드는 모두 같은 색에 라벤더 두 줄 테두리를 두른다. 금색은 후광·별·작은 이름에만
쓰고 램프 테두리와 레이팅 숫자는 게임의 원래 색을 지킨다. 그림이 스스로 붙이는 말은 영어로 적는다(표의 말은 그대로).
좌표와 크기는 완성 그림 기준이고, 실제로는 `_K`배로 크게 그린 뒤 줄여서 가장자리를 매끈하게 한다."""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from core.sibling import load_sibling

if TYPE_CHECKING:
    from skills.image.view import Card, Fields, Head, Section

common: Any = load_sibling(__file__, "common", prefix="image")
grid: Any = load_sibling(__file__, "grid", prefix="image")
look: Any = load_sibling(__file__, "rating_look", prefix="image")

Color = tuple[int, int, int]
Colors = Sequence[Color]
Point = tuple[float, float]

_K = 2

# ---------------------------------------------------------------- 색

_WHITE: Color = (255, 255, 255)
_NIGHT: Color = (8, 8, 22)
_PALE: Color = (236, 236, 249)
_LAVENDER: Color = (182, 182, 217)
_SUB: Color = (148, 148, 188)
_LINE: Color = (93, 93, 153)
_VIOLET: Color = (170, 158, 255)  # 개수
_GOLD: Color = (214, 190, 128)
_GOLD_LIGHT: Color = (250, 238, 200)
_TEAL: Color = (60, 206, 190)  # 가정한 행
_AMBER: Color = (250, 176, 80)  # 동기화 전 값
_SILVER: Colors = (_WHITE, _WHITE, (199, 199, 242))  # 곡 레이팅
_SILVER_TITLE: Colors = (_WHITE, (231, 230, 252), (168, 167, 223))  # 닉네임과 표 이름

_DIFFICULTIES: dict[str, Color] = {
    "BAS": (26, 150, 110),
    "ADV": (216, 122, 30),
    "EXP": (214, 52, 88),
    "MAS": (126, 66, 214),
    "ULT": (230, 40, 60),
    "WE": (56, 140, 214),
    "REM": (196, 150, 246),
    "UTA": (226, 80, 160),
    "PST": (52, 150, 204),
    "PRS": (112, 164, 60),
    "FTR": (158, 62, 190),
    "BYD": (196, 36, 72),
    "ETR": (112, 104, 206),
    "INS": (70, 84, 220),
}
_NO_DIFFICULTY: Color = (104, 110, 190)
_KINDS: dict[str, Color] = {"DX": (255, 150, 60), "STD": (80, 160, 246)}

_RAINBOW: Colors = ((255, 110, 170), (255, 196, 90), (130, 236, 170), (110, 200, 255), (190, 130, 255))
_ORANGE: Colors = ((255, 140, 50), (255, 222, 110), (255, 160, 50))


@dataclass(frozen=True, slots=True)
class _Lamp:
    name: str
    colors: Colors
    edge: float  # 테두리 두께


_LAMPS: dict[str, _Lamp] = {
    "FC": _Lamp("FULL COMBO", ((80, 210, 100), (180, 246, 120), (80, 210, 100)), 3.5),
    "FC+": _Lamp("FULL COMBO+", ((30, 190, 220), (110, 240, 226), (30, 190, 220)), 3.5),
    "AJ": _Lamp("ALL JUSTICE", _ORANGE, 4.5),
    "AJC": _Lamp("AJ CRITICAL", _RAINBOW, 4.5),
    "AP": _Lamp("ALL PERFECT", _ORANGE, 4.5),
    "AP+": _Lamp("ALL PERFECT+", _RAINBOW, 4.5),
    "FR": _Lamp("FULL RECALL", ((206, 130, 255), (150, 80, 240), (226, 170, 255)), 3.5),
    "PM": _Lamp("PURE MEMORY", ((80, 190, 255), (190, 246, 255), (80, 190, 255)), 4.5),
    "MAX": _Lamp("MAX PURE MEMORY", _RAINBOW, 4.5),
}

# 아르케아 포텐셜 단계의 (밝은 쪽, 진한 쪽). 다른 게임은 `rating_look`의 단계 색을 그대로 쓴다.
_POTENTIALS: dict[str, tuple[Color, Color]] = {
    "하늘": ((190, 246, 255), (90, 200, 220)),
    "초록": ((206, 255, 170), (96, 204, 70)),
    "보라": ((236, 212, 255), (186, 140, 240)),
    "빛나는 보라": ((240, 184, 255), (178, 80, 238)),
    "빛나는 빨강": ((255, 150, 160), (238, 44, 80)),
    "빨강 1성": ((255, 166, 190), (244, 52, 104)),
    "빨강 2성": ((255, 176, 208), (248, 48, 120)),
    "3성": ((255, 214, 236), (255, 92, 172)),
}
_PLATINUM: Color = (238, 204, 120)
_NO_TIER: Color = (226, 236, 250)
_RAINBOW_RATING: Colors = ((255, 130, 176), (255, 206, 110), (150, 240, 150), (120, 210, 255), (206, 160, 255))
_EXTREME_RATING: Colors = (
    (255, 84, 150), (255, 160, 70), (255, 222, 90), (80, 230, 150), (70, 184, 255), (160, 110, 255), (255, 100, 220)
)

# ---------------------------------------------------------------- 크기

_MARGIN, _GAP = grid.MARGIN, grid.GAP
_RATING_HEAD_H = 436
_HEAD_H = 252
_CUT = 14  # 잘린 모서리
_HERO_CUT = 20
_PAD = 9  # 작은 카드의 테두리와 재킷 사이
_HERO_PAD = 10
_HERO_EXTRA_H = 42  # 범용 칸을 한 줄에 나란히 적는 자리
_EXTRA_LINE = 26
_SLIM = 300  # 큰 카드의 재킷이 이보다 크면 글자를 가운데로 모은 배치로 그린다
_NUMBER = 120  # 최종 레이팅의 글자 크기


# ---------------------------------------------------------------- 글자

_FONTS = Path(__file__).parent / "fonts"
_FALLBACK = (
    common.FontFile(_FONTS / "Exo.ttf", variable=True),
    common.FontFile(_FONTS / "NotoSansJP.ttf", variable=True),
    common.FontFile(_FONTS / "PretendardJP-Bold.otf", scale=0.9, rise=0.03),
)
_SANS = common.Typeface(_K, _FALLBACK)
_SERIF = common.Typeface(_K, (common.FontFile(_FONTS / "Cinzel.ttf", variable=True), *_FALLBACK))

_HEAVY, _BOLD, _TITLE, _PLAIN = 800, 700, 600, 500  # 글자 굵기


def _width(size: float, text: str, weight: int = _TITLE, face: Any = _SANS) -> float:
    return face.width(size, text, weight)


def _start(x: float, width: float, align: str) -> float:
    return x - {"left": 0.0, "center": width / 2, "right": width}[align]


def _text(
    image: Image.Image, xy: Point, text: str, size: float, color: Color, weight: int = _TITLE, align: str = "left", face: Any = _SANS
) -> float:
    """글자를 쓰고 폭을 돌려준다. y는 바닥선이다."""
    width = _width(size, text, weight, face)
    face.write(ImageDraw.Draw(image), _start(xy[0], width, align) * _K, xy[1] * _K, text, size, weight, color)
    return width


def _gradient_text(
    image: Image.Image, x: float, y: float, text: str, size: float, colors: Colors, *, weight: int = _TITLE, align: str = "left",
    face: Any = _SANS, slanted: bool = False,
) -> float:
    """위에서 아래로(`slanted`면 비스듬히 가로로) 색이 흐르는 글씨. 폭을 돌려준다."""
    width, pad = _width(size, text, weight, face), 10
    mask = Image.new("L", (round((width + 2 * pad) * _K), round(size * 1.5 * _K)))
    face.write(ImageDraw.Draw(mask), pad * _K, size * 1.1 * _K, text, size, weight, 255)
    paint = _slanted(mask.size, colors) if slanted else common.gradient(mask.size, colors, vertical=True)
    image.paste(paint, _px((_start(x, width, align) - pad, y - size * 1.1)), mask)
    return width


def _fit(size: float, text: str, width: float, weight: int = _TITLE) -> str:
    return common.fit(lambda part: _width(size, part, weight), text, width)


def _shrink(sizes: Sequence[float], text: str, width: float, weight: int = _TITLE, face: Any = _SANS) -> float:
    """`text`가 들어가는 가장 큰 크기. 다 안 들어가면 마지막 크기."""
    return next((size for size in sizes if _width(size, text, weight, face) <= width), sizes[-1])


# ---------------------------------------------------------------- 도형

def _px(point: Point) -> tuple[int, int]:
    return round(point[0] * _K), round(point[1] * _K)


def _polygon(image: Image.Image, points: Sequence[Point], fill: Any = None, line: Color | None = None, width: float = 2) -> None:
    draw, scaled = ImageDraw.Draw(image), [_px(point) for point in points]
    if fill is not None:
        draw.polygon(scaled, fill=fill)
    if line is not None:
        draw.line(scaled + scaled[:2], fill=line, width=round(width * _K), joint="curve")


def _line(image: Image.Image, a: Point, b: Point, color: Color, width: float = 1) -> None:
    ImageDraw.Draw(image).line((_px(a), _px(b)), fill=color, width=round(width * _K))


def _diamond(x: float, y: float, r: float) -> list[Point]:
    return [(x, y - r), (x + r, y), (x, y + r), (x - r, y)]


def _octagon(x: float, y: float, w: float, h: float, cut: float) -> list[Point]:
    return [
        (x + cut, y), (x + w - cut, y), (x + w, y + cut), (x + w, y + h - cut),
        (x + w - cut, y + h), (x + cut, y + h), (x, y + h - cut), (x, y + cut),
    ]


def _star(image: Image.Image, x: float, y: float, rx: float, color: Color, ry: float | None = None) -> None:
    """네 갈래 별."""
    ry, q = ry or rx, rx * 0.16
    points = [(x, y - ry), (x + q, y - q), (x + rx, y), (x + q, y + q), (x, y + ry), (x - q, y + q), (x - rx, y), (x - q, y - q)]
    _polygon(image, points, color)


def _slanted(size: tuple[int, int], colors: Colors) -> Image.Image:
    """비스듬히 흐르는 가로 그라데이션."""
    width, height = size
    flat = common.gradient((width + height, 1), colors).resize((width + height, height))
    return flat.transform((width, height), Image.Transform.AFFINE, (1, 0.6, 0, 0, 1, 0))


def _screen(image: Image.Image, at: Point, layer: Image.Image) -> None:
    """빛처럼 더한다."""
    left, top = _px(at)
    under = image.crop((left, top, left + layer.width, top + layer.height))
    image.paste(ImageChops.screen(under, layer), (left, top))


def _shine(image: Image.Image, box: tuple[float, float, float, float], blur: float, draw: Callable[[Image.Image, Point], None]) -> None:
    """`box`(왼쪽, 위, 너비, 높이) 안에 그린 것을 흐리게 번져 더한다. `draw`는 그릴 그림과 그 왼쪽 위 좌표를 받는다."""
    x, y, w, h = box
    layer = Image.new("RGB", _px((w, h)))
    draw(layer, (x, y))
    small = layer.resize((max(1, layer.width // 4), max(1, layer.height // 4)), Image.Resampling.BOX)
    _screen(image, (x, y), small.filter(ImageFilter.GaussianBlur(blur * _K / 4)).resize(layer.size, Image.Resampling.BICUBIC))


def _rule(image: Image.Image, x0: float, x1: float, y: float, color: Color) -> None:
    """양 끝에 작은 마름모가 달린 줄."""
    _line(image, (x0, y), (x1, y), color, 1.5)
    for x in (x0, x1):
        _polygon(image, _diamond(x, y, 6), _NIGHT, color, 1.5)


def _ring(image: Image.Image, cx: float, cy: float, r: float, color: Color, width: float, start: float = 0, end: float = 360) -> None:
    box = (*_px((cx - r, cy - r)), *_px((cx + r, cy + r)))
    ImageDraw.Draw(image).arc(box, start, end, fill=color, width=round(width * _K))


def _sigil(image: Image.Image, cx: float, cy: float, r: float, color: Color, seed: int) -> None:
    """겹친 고리와 눈금 문양."""
    for scale, width in ((1, 2), (0.965, 1), (0.8, 1.5), (0.62, 1)):
        _ring(image, cx, cy, r * scale, color, width)
    for i in range(72):
        sin, cos, inner = math.sin(i * math.pi / 36), math.cos(i * math.pi / 36), 0.93 if i % 6 else 0.88
        _line(image, (cx + r * 0.965 * sin, cy - r * 0.965 * cos), (cx + r * inner * sin, cy - r * inner * cos), color)
    rng = random.Random(seed)
    for _ in range(7):
        start = rng.uniform(0, 360)
        _ring(image, cx, cy, r * rng.uniform(0.66, 0.78), color, rng.choice((1, 3)), start, start + rng.uniform(20, 80))


# ---------------------------------------------------------------- 바탕

def _background(width: int, height: int, rating: bool) -> Image.Image:
    """밤하늘에 옅은 고리, 유리 조각, 별. 글자 자리에는 조각과 별을 놓지 않는다."""
    size = (width * _K, height * _K)
    image = common.gradient(size, ((11, 12, 36), (10, 10, 29), (8, 8, 22), (8, 10, 24), (10, 12, 34)), vertical=True)
    w, h = width // 4, height // 4
    light = Image.new("RGB", (w, h))
    draw = ImageDraw.Draw(light)
    cx, reach = (w / 2, w * 0.28) if rating else (60, 190)
    draw.ellipse((cx - reach, -170, cx + reach, 120 if rating else 70), fill=(38, 32, 106))
    draw.ellipse((cx - reach * 0.36, -50, cx + reach * 0.36, 70 if rating else 40), fill=(71, 61, 155))
    draw.ellipse((-90, h * 0.55, 90, h * 0.8), fill=(20, 24, 68))
    draw.ellipse((w - 90, h * 0.3, w + 90, h * 0.5), fill=(28, 23, 74))
    glow = light.filter(ImageFilter.GaussianBlur(52)).resize(size, Image.Resampling.BICUBIC)

    layer = Image.new("RGB", size)
    if rating:
        _sigil(layer, width / 2, 246, 520, (26, 27, 59), 3)
    else:
        _sigil(layer, 172, 166, 300, (26, 27, 59), 3)
    _sigil(layer, width / 2, height * 0.62, 900, (14, 16, 36), 5)
    _sigil(layer, 60, height - 60, 420, (17, 19, 43), 8)

    def on_text(x: float, y: float) -> bool:
        section = _MARGIN + (_RATING_HEAD_H if rating else _HEAD_H)
        if section - 40 < y < section + 100 and (x < 700 or x > width - 480):  # 첫 묶음 이름과 요약
            return True
        if rating:
            return y < 390 and (x < 740 or x > width - 740)
        return y < 290 and x > 280

    rng = random.Random(12)
    for _ in range(46):
        x, y = rng.uniform(0, width), rng.uniform(0, 470) if rng.random() < 0.6 else rng.uniform(0, height)
        if y > 470 and 90 < x < width - 90:  # 카드 자리에서는 가장자리에만
            x = rng.choice((rng.uniform(-10, 40), rng.uniform(width - 40, width + 10)))
        size_, turn, thin = rng.uniform(12, 54), rng.uniform(0, 2 * math.pi), rng.uniform(0.12, 0.4)
        color = rng.choice(((36, 35, 89), (50, 49, 109), (25, 30, 73)))
        if on_text(x, y):
            continue
        shard = [
            (x + size_ * far * math.cos(turn + angle), y + size_ * far * math.sin(turn + angle))
            for angle, far in ((0, 1), (1.2, thin), (3.1, 0.8), (4.6, thin * 1.2))
        ]
        _polygon(layer, shard, color, (84, 85, 151), 0.8)
        _polygon(layer, shard[:3], tuple(int(v * 1.25) for v in color))
    for _ in range(90):
        x, y, r = rng.uniform(0, width), rng.uniform(0, height), rng.uniform(2, 7)
        if not on_text(x, y):
            _star(layer, x, y, r, (112, 111, 180))
    return ImageChops.screen(ImageChops.screen(image, glow), layer)


def _finish(image: Image.Image) -> Image.Image:
    return image.resize((image.width // _K, image.height // _K), Image.Resampling.LANCZOS)


# ---------------------------------------------------------------- 카드 부품

def _frame(image: Image.Image, x: float, y: float, w: float, h: float, cut: float, outer: Color, inner: Color) -> None:
    """모든 카드가 같은 판: 어두운 남보라에 두 줄 테두리."""
    mask = Image.new("L", _px((w, h)))
    _polygon(mask, _octagon(0, 0, w, h, cut), 255)
    image.paste(common.gradient(mask.size, ((16, 18, 39), (22, 22, 50), (37, 38, 83)), vertical=True), _px((x, y)), mask)
    _polygon(image, _octagon(x, y, w, h, cut), None, outer, 2)
    _polygon(image, _octagon(x + 5, y + 5, w - 10, h - 10, cut - 2), None, inner, 1)


def _lamp_edge(image: Image.Image, lamp: _Lamp, x: float, y: float, w: float, h: float, cut: float, spikes: Point) -> None:
    """램프 색 테두리. 가장 높은 램프는 무지개 줄에, 위아래 가운데마다 뾰족한 마름모 장식 셋(`spikes`는 바깥쪽과 안쪽 길이의 배율)."""
    pad = 20
    mask = Image.new("L", _px((w + 2 * pad, h + 2 * pad)))
    points = [_px(point) for point in _octagon(pad, pad, w, h, cut)]
    ImageDraw.Draw(mask).line(points + points[:2], fill=255, width=round(lamp.edge * _K), joint="curve")
    if lamp.colors is _RAINBOW:
        outward, inward = spikes
        middle = pad + w / 2
        for dx, r in ((0, 15), (-34, 8), (34, 8)):
            half = r / 2 * outward
            for base, up, down in ((pad, r * outward, r * inward), (pad + h, r * inward, r * outward)):
                cx = middle + dx * outward
                _polygon(mask, [(cx - half, base), (cx, base - up), (cx + half, base), (cx, base + down)], 255)
    image.paste(_slanted(mask.size, lamp.colors), _px((x - pad, y - pad)), mask)


def _shell(image: Image.Image, card: Card, x: float, y: float, w: float, h: float, cut: float, spikes: Point) -> None:
    """카드의 판과 테두리, 램프가 있으면 둘레로 번지는 빛."""
    lamp = _LAMPS[card.lamp] if card.lamp else None
    if lamp is not None:
        color = common.mix(_NIGHT, lamp.colors[0], 0.7)

        def draw(layer: Image.Image, at: Point) -> None:
            _polygon(layer, _octagon(x - at[0], y - at[1], w, h, 0), color)

        _shine(image, (x - 30, y - 30, w + 60, h + 60), 9, draw)
    if card.assumed:
        _frame(image, x, y, w, h, cut, _TEAL, common.mix(_NIGHT, _TEAL, 0.5))
    else:
        _frame(image, x, y, w, h, cut, (118, 120, 182), (54, 56, 102))
    if lamp is not None:
        _lamp_edge(image, lamp, x, y, w, h, cut, spikes)


@lru_cache(maxsize=1)
def _missing_jacket() -> Image.Image:
    """남색 음표."""
    return common.default_jacket(((30, 28, 72), (44, 40, 104), (74, 62, 150)), (198, 190, 240)).convert("RGBA")


def _jacket(image: Image.Image, card: Card, x: float, y: float, side: float, cut: float) -> None:
    """위쪽 두 모서리를 자른 재킷. 기록 없는 채보는 어둡게."""
    pixels = round(side * _K)
    jacket = common.cover(_missing_jacket() if card.jacket is None else card.jacket, pixels)
    if card.no_record:
        jacket = Image.blend(jacket, Image.new("RGB", jacket.size, _NIGHT), 0.55)
    mask = Image.new("L", jacket.size)
    _polygon(mask, [(cut, 0), (side - cut, 0), (side, cut), (side, side), (0, side), (0, cut)], 255)
    image.paste(jacket, _px((x, y)), mask)


def _rank_color(rank: str) -> Color:
    exact = {"EX+": (214, 176, 255), "EX": (178, 196, 250), "AA": (178, 170, 200)}
    if rank in exact:
        return exact[rank]
    colors = (("SSS", (255, 226, 150)), ("SS", (255, 196, 140)), ("S", (255, 166, 160)), ("AA", (214, 176, 255)))
    return next((color for prefix, color in colors if rank.startswith(prefix)), _LAVENDER)


def _badge(image: Image.Image, cx: float, cy: float, r: float, wing: float, card: Card) -> None:
    """가운데 마름모에 상수, 왼쪽 날개에 난이도, 오른쪽 날개에 랭크. 없는 것은 별로 채운다. ULTIMA는 검은 바탕에 붉은 줄."""
    color = _DIFFICULTIES.get(card.code or "", _NO_DIFFICULTY)
    ultima, half, small = card.code == "ULT", r * 0.44, r * 0.5
    line = color if ultima else _LAVENDER
    left_fill = (34, 10, 20) if ultima else common.mix(_NIGHT, color, 0.72)
    for side, fill in ((-1, left_fill), (1, (22, 30, 62))):
        end, tip = cx + side * (wing - half), cx + side * wing
        _polygon(image, [(cx, cy - half), (end, cy - half), (tip, cy), (end, cy + half), (cx, cy + half)], fill, line, 1.5)
    _polygon(image, _diamond(cx, cy, r + 5), _NIGHT)
    _polygon(image, _diamond(cx, cy, r), (26, 8, 16) if ultima else common.mix(_NIGHT, color, 0.5), line, 2)
    _polygon(image, _diamond(cx, cy, r - 5), None, common.mix(color, _WHITE, 0.25), 1)
    if card.const:
        _text(image, (cx, cy + r * 0.21), card.const, r * 0.6, _WHITE, align="center")
    else:
        _star(image, cx, cy, r * 0.4, _PALE)
    middle, room = (r + 5 + wing - half * 0.7) / 2 + 2, wing - r - 5 - half * 0.6
    if card.code:
        size = _shrink((small, small * 0.9, small * 0.8), card.code, room, _BOLD)
        _text(image, (cx - middle, cy + small * 0.36), card.code, size, (255, 140, 150) if ultima else _WHITE, _BOLD, "center")
    else:
        _star(image, cx - middle, cy, small * 0.55, _LINE)
    if card.rank:
        size = _shrink((small * 1.08, small * 0.95, small * 0.85), card.rank, room, _BOLD)
        _text(image, (cx + middle, cy + size * 0.35), card.rank, size, _rank_color(card.rank), _BOLD, "center")
    else:
        _star(image, cx + middle, cy, small * 0.55, _LINE)


def _tab(image: Image.Image, x: float, bottom: float, text: str, color: Color, size: float, *, right: bool = False) -> None:
    """재킷 아래 모서리의 이름표(채보 종류, 가정). `right`면 x가 오른쪽 끝이다."""
    w, h, cut = _width(size, text, _HEAVY) + size * 1.3, size * 1.45, size * 0.45
    left, top = x - w if right else x, bottom - h
    if right:
        points = [(left + cut, top), (left + w, top), (left + w, bottom), (left, bottom), (left, top + cut)]
    else:
        points = [(left, top), (left + w - cut, top), (left + w, top + cut), (left + w, bottom), (left, bottom)]
    _polygon(image, points, color)
    _text(image, (left + w / 2, bottom - h / 2 + size * 0.36), text, size, _NIGHT, _HEAVY, "center")


def _kind_tab(image: Image.Image, card: Card, x: float, bottom: float, size: float) -> None:
    if card.kind:
        _tab(image, x, bottom, card.kind, _KINDS.get(card.kind, _LAVENDER), size)


def _lamp_tab(image: Image.Image, right: float, y: float, lamp: str, size: float) -> None:
    """재킷 오른쪽 위의 램프 이름표."""
    w, h = _width(size, lamp, _HEAVY) + size * 2, size * 1.56
    mask = Image.new("L", _px((w, h)))
    _polygon(mask, [(size * 0.1, 0), (w - 10, 0), (w, 10), (w, h), (size * 0.9, h)], 255)
    image.paste(_slanted(mask.size, _LAMPS[lamp].colors), _px((right - w, y)), mask)
    _text(image, (right - size * 0.55, y + size * 1.14), lamp, size, _NIGHT, _HEAVY, "right")


def _lamp_text(image: Image.Image, x: float, y: float, lamp: str, text: str, size: float, align: str) -> None:
    colors = [common.mix(color, _WHITE, 0.25) for color in _LAMPS[lamp].colors]
    _gradient_text(image, x, y, text, size, colors, weight=_BOLD, align=align, face=_SERIF, slanted=True)


def _number_badge(image: Image.Image, cx: float, cy: float, r: float, card: Card) -> None:
    """번호 마름모. 표 번호가 다르면 아래에 작게 같이 적는다."""
    _polygon(image, _diamond(cx, cy, r), _NIGHT, _LAVENDER, 1.6)
    both, size = card.number != card.table_number, r * (0.8 if card.number < 100 else 0.62)
    _text(image, (cx, cy + size * 0.36 - (r * 0.16 if both else 0)), str(card.number), size, _PALE, _BOLD, "center")
    if both:
        _text(image, (cx, cy + r * 0.6), str(card.table_number), r * 0.42, _SUB, _BOLD, "center")


def _no_record(image: Image.Image, x: float, y: float, size: float, align: str, color: Color = _SUB) -> None:
    _text(image, (x, y), "NO RECORD", size, color, align=align, face=_SERIF)


# ---------------------------------------------------------------- 카드

def _extras_height(lines: int) -> int:
    return 14 + _EXTRA_LINE * lines if lines else 0


def _card_height(width: float, fields: Fields) -> float:
    lines = (43 if fields.rating else 0) + (30 if fields.score else 0) or 2
    return width - _PAD + 74 + lines + _extras_height(fields.extras)


def _extra_line(image: Image.Image, left: float, right: float, y: float, item: tuple[str, str]) -> None:
    """작은 카드의 범용 칸 한 줄: 이름은 왼쪽, 값은 오른쪽. 이름이 없으면 값만 가운데."""
    label, value = item
    if not label:
        _text(image, ((left + right) / 2, y), _fit(17, value, right - left, _PLAIN), 17, _PALE, _PLAIN, "center")
        return
    used = _text(image, (left, y), _fit(15, label, (right - left) * 0.6, _PLAIN), 15, _SUB, _PLAIN)
    _text(image, (right, y), _fit(17, value, right - left - used - 10, _PLAIN), 17, _PALE, _PLAIN, "right")


def _small_card(image: Image.Image, card: Card, x: float, y: float, w: float, fields: Fields) -> None:
    h, side, cx = _card_height(w, fields), w - 2 * _PAD, x + w / 2
    _shell(image, card, x, y, w, h, _CUT, (1, 0.5))
    _jacket(image, card, x + _PAD, y + _PAD, side, 10)
    edge, r = y + _PAD + side, min(31, w * 0.128)  # 재킷 아래 끝에 배지가 걸린다
    _kind_tab(image, card, x + _PAD, edge - r * 0.44 - 4, 14)
    if card.assumed:
        _tab(image, x + w - _PAD, edge - r * 0.44 - 4, "ASSUMED", _TEAL, 13, right=True)
    _badge(image, cx, edge, r, w / 2 - _PAD, card)
    _number_badge(image, x + 22, y + 22, 21, card)
    if card.lamp:
        _lamp_tab(image, x + w - _PAD, y + _PAD, card.lamp, 18)
    base = edge + 58
    size = _shrink((19, 18, 17, 16, 15), card.title, w - 28)
    _text(image, (cx, base), _fit(size, card.title, w - 28), size, _PALE, align="center")
    if fields.rating:
        base += 45
        if card.no_record:
            _no_record(image, cx, base - 5, 22, "center")
        elif card.rating:
            _gradient_text(image, cx, base, card.rating, 42, _SILVER, align="center")
        else:
            _text(image, (cx, base - 5), "—", 22, _SUB, align="center")
    if fields.score:
        base += 30
        if card.score:
            half = _text(image, (cx, base), card.score, 20, _LAVENDER, _PLAIN, "center") / 2
            for side_ in (-1, 1):
                if w / 2 - 20 > half + 20:
                    _line(image, (cx + side_ * (half + 14), base - 7), (cx + side_ * (w / 2 - 20), base - 7), _LINE)
                    _polygon(image, _diamond(cx + side_ * (half + 13), base - 7, 3.5), _LINE)
        elif not fields.rating:
            _no_record(image, cx, base, 18, "center")
    if fields.extras:
        _line(image, (x + 18, base + 14), (x + w - 18, base + 14), common.mix(_NIGHT, _LINE, 0.6))
    for i, item in enumerate(card.extras, 1):
        _extra_line(image, x + 18, x + w - 18, base + 12 + _EXTRA_LINE * i, item)


def _hero(image: Image.Image, card: Card, slot: Any, x: float, y: float, extra_lines: int) -> None:
    """상위 곡의 큰 카드. 왼쪽에 재킷, 오른쪽에 글자. 범용 칸은 아래에 이어 붙인다(`slot.extra_h`가 그 높이)."""
    w, body = slot.w, slot.h - slot.extra_h
    _shell(image, card, x, y, w, slot.h, _HERO_CUT, (1, 1))
    side, slim = body - 2 * _HERO_PAD, body > _SLIM
    room = w - body - 7  # 재킷 오른쪽의 글자 자리
    pattern = Image.new("RGB", _px((room, body - 14)))
    r = min(150, room * 0.46) if slim else 150
    _sigil(pattern, room / 2 if slim else room - 150, body / 2 - 7, r, (34, 34, 74), card.number)
    _screen(image, (x + body, y + 7), pattern)
    _jacket(image, card, x + _HERO_PAD, y + _HERO_PAD, side, 14)
    _number_badge(image, x + 30, y + 30, 26, card)
    edge = x + _HERO_PAD + side
    _kind_tab(image, card, x + _HERO_PAD, y + _HERO_PAD + side, 20)
    if card.assumed:
        _tab(image, edge, y + _HERO_PAD + side, "ASSUMED", _TEAL, 17, right=True)
    if slim:
        _hero_centered(image, card, edge, x + w - 7, y, body)
    else:
        _hero_wide(image, card, edge + 28, x + w - 34, y)
    if card.extras:
        _hero_extras(image, card, x, y + body, w, slot.extra_h, extra_lines)


def _hero_wide(image: Image.Image, card: Card, left: float, right: float, y: float) -> None:
    _badge(image, left + 108, y + 52, 34, 108, card)
    if card.lamp:
        name = _LAMPS[card.lamp].name
        size = _shrink((22, 20, 18), name, right - left - 240, _BOLD, _SERIF)
        _lamp_text(image, right, y + 60, card.lamp, name, size, "right")
    size = _shrink((32, 30, 28, 26, 24), card.title, right - left)
    _text(image, (left, y + 128), _fit(size, card.title, right - left), size, _PALE)
    _rule(image, left + 6, right - 6, y + 146, _LINE)
    if card.no_record:
        _no_record(image, right, y + 206, 30, "right")
        return
    _gradient_text(image, right, y + 216, card.rating or "—", 76, _SILVER, align="right")
    _text(image, (left, y + 212), card.score or "", 34, _LAVENDER, _PLAIN)


def _hero_centered(image: Image.Image, card: Card, left: float, right: float, y: float, body: float) -> None:
    """재킷이 커서 글자 자리가 좁은 큰 카드(maimai): 모두 가운데로 모은다."""
    cx, half = (left + right) / 2, (right - left) / 2
    if card.lamp:
        _lamp_tab(image, left, y + _HERO_PAD, card.lamp, 24)
    _badge(image, cx, y + body * 0.17, 36, min(half - 12, 120), card)
    lines = common.wrap(lambda part: _width(24, part), card.title, 2 * half - 34)
    for i, line in enumerate(lines):
        _text(image, (cx, y + body * 0.385 + (i - (len(lines) - 1) / 2) * 30 + 8), line, 24, _PALE, align="center")
    _rule(image, cx - half + 22, cx + half - 22, y + body * 0.53, _LINE)
    if card.no_record:
        _no_record(image, cx, y + body * 0.72, 26, "center")
        return
    _gradient_text(image, cx, y + body * 0.76, card.rating or "—", 68, _SILVER, align="center")
    _text(image, (cx, y + body * 0.89), card.score or "", 28, _LAVENDER, _PLAIN, "center")


def _hero_extras(image: Image.Image, card: Card, x: float, y: float, w: float, h: float, lines: int) -> None:
    _line(image, (x + 18, y), (x + w - 18, y), _LINE)
    columns = -(-len(card.extras) // lines)
    cell, step = (w - 36) / columns, min(28, (h - 10) / lines)
    for i, (label, value) in enumerate(card.extras):
        row, column = divmod(i, columns)
        left, end = x + 22 + column * cell, x + 22 + (column + 1) * cell - 16
        base = y + (h - 7 - step * lines) / 2 + step * (row + 0.5) + 6
        if label:
            left += _text(image, (left, base), _fit(16, label, cell * 0.5, _PLAIN), 16, _SUB, _PLAIN) + 9
        _text(image, (left, base), _fit(19, value, end - left, _PLAIN), 19, _PALE, _PLAIN)


def _empty_card(image: Image.Image, slot: Any, x: float, y: float) -> None:
    """레이팅표 틀에서 아직 곡이 없는 자리."""
    _frame(image, x, y, slot.w, slot.h, _CUT, (64, 64, 110), (34, 34, 66))
    cx, cy = x + slot.w / 2, y + slot.h / 2
    _star(image, cx, cy - 16, 22, (70, 70, 120))
    _no_record(image, cx, cy + 34, 18, "center", (104, 104, 156))


# ---------------------------------------------------------------- 목록 줄

def _row(image: Image.Image, card: Card, x: float, y: float, w: float, fields: Fields, lamps: bool) -> None:
    """목록 한 줄. 오른쪽 끝에서부터 곡 레이팅·점수·램프·범용 칸 순으로 자리를 잡고 남는 곳에 제목을 쓴다."""
    h, cy = grid.ROW_H, y + grid.ROW_H / 2
    _shell(image, card, x, y, w, h, _CUT, (0.6, 0.4))
    _number_badge(image, x + 36, cy, 23, card)
    side, left = h - 2 * _PAD, x + 70
    _jacket(image, card, left, y + _PAD, side, 7)
    _kind_tab(image, card, left, y + _PAD + side, 12)
    left += side + 16
    _badge(image, left + 84, cy, 27, 84, card)
    left += 188
    right = x + w - 24
    if fields.rating:
        if card.no_record:
            _no_record(image, right, cy + 6, 18, "right")
        elif card.rating:
            _gradient_text(image, right, cy + 13, card.rating, 38, _SILVER, align="right")
        else:
            _text(image, (right, cy + 8), "—", 22, _SUB, align="right")
        right -= 134
        if not card.no_record:
            _line(image, (right, cy - 18), (right, cy + 18), _LINE)
        right -= 18
    if fields.score:
        if card.score:
            _text(image, (right, cy + 8), card.score, 24, _LAVENDER, _PLAIN, "right")
        elif not fields.rating:
            _no_record(image, right, cy + 7, 19, "right")
        right -= 132
    if lamps:
        if card.lamp:
            _lamp_text(image, right - 24, cy + 8, card.lamp, card.lamp, 22, "center")
        right -= 58
    if card.extras:
        right -= 12
    room = grid.LIST_EXTRA_W - 14
    for label, value in reversed(card.extras):
        middle, size = right - grid.LIST_EXTRA_W / 2, _shrink((21, 20, 19, 18, 17), value, room, _PLAIN)
        if label:
            _text(image, (middle, cy - 9), _fit(15, label, room, _PLAIN), 15, _SUB, _PLAIN, "center")
        base = cy + 18 if label else cy + size * 0.35
        _text(image, (middle, base), _fit(size, value, room, _PLAIN), size, _PALE, _PLAIN, "center")
        right -= grid.LIST_EXTRA_W
    if card.assumed:
        right -= _text(image, (right - 14, cy + 6), "ASSUMED", 15, _TEAL, align="right", face=_SERIF) + 16
    room = right - 14 - left
    size = _shrink((25, 24, 23, 22, 21, 20), card.title, room)
    _text(image, (left, cy + size * 0.36), _fit(size, card.title, room), size, _PALE)


# ---------------------------------------------------------------- 머리말

def _halo(image: Image.Image, cx: float, cy: float, r: float) -> None:
    """초상 뒤의 가시 돋친 금빛 고리."""
    def draw(layer: Image.Image, at: Point) -> None:
        x, y = cx - at[0], cy - at[1]
        _ring(layer, x, y, r, _GOLD, 2.4 * r / 210 + 0.4)
        _ring(layer, x, y, r * 0.933, _GOLD, 1.2)
        rng = random.Random(4)
        for _ in range(9):
            start = rng.uniform(0, 360)
            _ring(layer, x, y, r * rng.choice((0.967, 1.04, 1.066)), _GOLD_LIGHT, rng.choice((1.2, 2.4)), start, start + rng.uniform(14, 60))
        for i in range(16):
            if i % 4 == 0:  # 초상의 네 꼭짓점 자리
                continue
            angle, far = i * math.pi / 8, r * (1.105 if i % 2 else 1.22)
            _polygon(layer, [
                (x + d * math.sin(angle + turn), y - d * math.cos(angle + turn)) for d, turn in ((r, -0.036), (far, 0), (r, 0.036))
            ], _GOLD)

    reach = r * 1.5
    _shine(image, (cx - reach, cy - reach, 2 * reach, 2 * reach), 14 * r / 210, draw)
    draw(image, (0, 0))


def _portrait(image: Image.Image, cx: float, cy: float, r: float, head: Head) -> None:
    """금빛 고리 앞의 마름모 초상. 아르케아 파트너는 마름모 그림이라 칸이 가득 차게 키운다."""
    unit = r / 188
    _halo(image, cx, cy, r * 210 / 188)
    reach = r * 1.4
    _shine(
        image, (cx - reach, cy - reach, 2 * reach, 2 * reach), 16 * unit,
        lambda layer, at: _polygon(layer, _diamond(cx - at[0], cy - at[1], r), (71, 62, 142)),
    )
    _polygon(image, _diamond(cx, cy, r + 8 * unit), _NIGHT, _LAVENDER, 2)
    _polygon(image, _diamond(cx, cy, r), _LAVENDER)
    inside = r - max(2, 4 * unit)
    mask = Image.new("L", _px((2 * inside, 2 * inside)))
    _polygon(mask, _diamond(inside, inside, inside), 255)
    face = common.gradient(mask.size, ((57, 55, 133), (20, 21, 52)), vertical=True)
    character = head.character
    if character is not None:
        scale = mask.width / max(character.size)
        if head.game == "arcaea":
            scale *= common.cover_scale(character, mask.resize((mask.width // _K, mask.height // _K)))
        shown = character.resize((round(character.width * scale), round(character.height * scale)), Image.Resampling.LANCZOS)
        face.paste(shown, ((face.width - shown.width) // 2, (face.height - shown.height) // 2), shown)
    image.paste(face, _px((cx - inside, cy - inside)), mask)
    if character is None:
        _star(image, cx, cy, r * 0.5, _PALE)
    for side in (-1, 1):
        _star(image, cx + side * (r + 8 * unit), cy, 30 * unit, _GOLD_LIGHT, 14 * unit)
        _star(image, cx, cy + side * (r + 8 * unit), 14 * unit, _GOLD_LIGHT, 30 * unit)


def _rating_number(image: Image.Image, right: float, base: float, rating: str, game: str) -> None:
    """최종 레이팅. 색은 게임의 단계 색이고, 셋째·넷째 자리는 작은 회색이다."""
    big, small = look.split_rating(rating)
    if small:
        right -= _text(image, (right, base), small, _NUMBER * 0.46, _LAVENDER, _PLAIN, "right") + 10
    name, color = look.rating_tier(rating, game) or ("", _NO_TIER)
    if color is None:
        _rainbow_number(image, right, base, big, extreme=name == "극무지개")
        return
    if game == "arcaea" and name in _POTENTIALS:
        light, deep = _POTENTIALS[name]
        colors = (common.mix(light, _WHITE, 0.4), light, deep, deep)
    else:
        deep = _PLATINUM if name == "백금" else color
        colors = (common.mix(deep, _WHITE, 0.7), common.mix(deep, _WHITE, 0.5), deep, deep)
    if look.rating_glows(rating, game):
        width = _width(_NUMBER, big)
        _shine(
            image, (right - width - 60, base - _NUMBER - 60, width + 120, _NUMBER + 120), _NUMBER * 0.13,
            lambda layer, at: _write_plain(layer, right - width - at[0], base - at[1], big, deep),
        )
    _gradient_text(image, right, base, big, _NUMBER, colors, align="right")


def _write_plain(layer: Image.Image, x: float, y: float, text: str, fill: Any) -> None:
    _SANS.write(ImageDraw.Draw(layer), x * _K, y * _K, text, _NUMBER, _TITLE, fill)


def _rainbow_number(image: Image.Image, right: float, base: float, text: str, *, extreme: bool) -> None:
    """무지개는 파스텔에 옅은 빛. 극무지개는 비스듬한 진한 무지개에 더 센 빛과 윗면의 흰 윤."""
    width, pad = _width(_NUMBER, text), 50
    mask = Image.new("L", _px((width + 2 * pad, _NUMBER + 2 * pad)))
    _write_plain(mask, pad, pad + _NUMBER, text, 255)
    colors = _EXTREME_RATING if extreme else _RAINBOW_RATING
    slant = 0.5 if extreme else 0.0
    band = common.gradient((round((width + (_NUMBER * 0.4 if extreme else 0)) * _K), mask.height), colors)
    paint = Image.new("RGB", mask.size, colors[0])
    paint.paste(colors[-1], (pad * _K, 0, *mask.size))
    paint.paste(band, (pad * _K, 0))
    paint = paint.transform(
        mask.size, Image.Transform.AFFINE, (1, slant, -pad * _K * slant, 0, 1, 0), Image.Resampling.BILINEAR, fillcolor=colors[-1]
    )
    strength = 1.15 if extreme else 0.9
    halo = mask.filter(ImageFilter.GaussianBlur(8 * _K)).point([min(255, int(v * strength)) for v in range(256)])
    at = (right - width - pad, base - _NUMBER - pad)
    _screen(image, at, ImageChops.multiply(paint, Image.merge("RGB", [halo] * 3)))
    image.paste(paint, _px(at), mask)
    if extreme:
        inner = mask.filter(ImageFilter.MinFilter(5))
        gloss = ImageChops.subtract(inner, ImageChops.offset(inner, 0, 5)).point([int(v * 0.85) for v in range(256)])
        common.over(image, _px(at), _WHITE, gloss)


def _silver_mask(logo: Image.Image) -> Image.Image:
    """아르케아 로고의 글자만 남긴 마스크(흰 번짐은 뺀다)."""
    dark = logo.convert("L").point([max(0, min(255, int((205 - v) * 2.2))) for v in range(256)])
    mask = ImageChops.multiply(logo.getchannel("A"), dark)
    return mask.crop(mask.point([255 * (v > 60) for v in range(256)]).getbbox())


def _logo(image: Image.Image, x: float, bottom: float, head: Head) -> str:
    """로고를 그리고 아래에 적을 버전 글자를 돌려준다. 그 버전의 로고가 없으면 버전 이름만 적는다."""
    logo = common.logo(head)
    if logo is None:
        return head.version or ""
    if head.game == "arcaea":  # 어두운 로고라 은빛으로 바꾼다
        mask = _silver_mask(logo)
        mask = mask.resize((250 * _K, round(mask.height * 250 * _K / mask.width)), Image.Resampling.LANCZOS)
        image.paste(common.gradient(mask.size, (_WHITE, (187, 184, 241))), _px((x, bottom - mask.height / _K)), mask)
    else:
        scale = min(210 * _K / logo.width, 120 * _K / logo.height)
        logo = logo.resize((round(logo.width * scale), round(logo.height * scale)), Image.Resampling.LANCZOS)
        image.paste(logo, _px((x, bottom - logo.height / _K)), logo)
    return common.logo_note(head) or ""


def _draw_rating_head(image: Image.Image, head: Head, sections: Sequence[Section]) -> None:
    """레이팅표의 머리말: 가운데 초상, 왼쪽에 플레이어, 오른쪽에 최종 레이팅과 별·로고."""
    width = image.width / _K
    left, right = _MARGIN, width - _MARGIN
    _portrait(image, width / 2, 246, 188, head)

    _text(image, (left, 128), "PLAYER", 24, _GOLD, face=_SERIF)
    name = common.nickname(head)
    size = _shrink(range(104, 40, -4), name, 640, _PLAIN, _SERIF)
    _gradient_text(image, left, 238, name, size, _SILVER_TITLE, weight=_PLAIN, face=_SERIF)
    _rule(image, left + 6, 700, 266, _LAVENDER)
    x: float = left
    if head.level:
        x += _text(image, (x, 312), head.level, 30, _PALE) + 22
    if head.stale:
        _text(image, (x, 312), "NOT SYNCED YET", 22, _AMBER, _PLAIN)
    elif head.synced_on:
        _text(image, (x, 312), f"SYNCED {head.synced_on}", 22, _SUB, _PLAIN)
    notes = " · ".join(common.notes(head, sections))
    for i, line in enumerate(common.wrap(lambda part: _width(21, part, _PLAIN), notes, 650) if notes else []):
        _text(image, (left, 350 + i * 30), line, 21, _PALE, _PLAIN)

    label = {"maimai": "DX RATING", "arcaea": "POTENTIAL"}.get(head.game, "RATING")
    _text(image, (right, 128), label, 24, _GOLD, align="right", face=_SERIF)
    rating = head.rating or ""
    _rating_number(image, right, 238, rating, head.game)
    _rule(image, width - 700, right - 6, 266, _LAVENDER)
    for i in range(look.rating_stars(rating, head.game)):
        _star(image, right - 17 - i * 39, 305, 17, _GOLD_LIGHT)
    _text(image, (width - 700, 312), _logo(image, width - 700, 254, head), 23, _SUB, _PLAIN)


def _draw_head(image: Image.Image, head: Head) -> None:
    """보통 표의 머리말: 초상과 표 이름, 게임·개수·조건, 누구의 자료인지."""
    left, right = 326, image.width / _K - _MARGIN - 6
    _portrait(image, 172, 166, 92, head)
    size = _shrink(range(58, 33, -2), head.title, right - left)
    _gradient_text(image, left, 120, _fit(size, head.title, right - left), size, _SILVER_TITLE)
    _rule(image, left + 6, right, 144, _LAVENDER)
    end = right
    if head.pages > 1:
        end -= _text(image, (right, 190), f"{head.page} / {head.pages}", 24, _PALE, align="right") + 24
    x = left + _text(image, (left, 190), common.GAME_NAMES.get(head.game, head.game).upper(), 22, _GOLD, face=_SERIF) + 16
    if head.stale:
        x += _text(image, (x, 190), "NOT SYNCED YET", 18, _AMBER, face=_SERIF) + 16
    count = head.count.replace("채보", " CHARTS").replace("곡", " SONGS")
    x += _text(image, (x, 190), count, 22, _VIOLET) + 16
    if head.steps:
        _text(image, (x, 190), _fit(22, " · ".join(head.steps), end - x, _PLAIN), 22, _LAVENDER, _PLAIN)
    owner = " · ".join(part for part in (common.identity(head), *head.summary) if part)
    _text(image, (left, 230), _fit(20, owner, right - left, _PLAIN), 20, _SUB, _PLAIN)


# ---------------------------------------------------------------- 묶음 이름 줄

_SECTION_NAMES = {"상위": "TOP", "하위": "NEXT", "평균": "AVERAGE"}


def _section_mark(image: Image.Image, y: float) -> None:
    _polygon(image, _diamond(70, y + 30, 22), (32, 33, 72), _LAVENDER, 1.8)
    _star(image, 70, y + 30, 14, _PALE)


def _rating_section(image: Image.Image, y: float, section: Section, index: int) -> None:
    """레이팅표의 묶음: 이름과 개수, 오른쪽 끝에 평균."""
    del index
    right = image.width / _K - _MARGIN
    _section_mark(image, y)
    name, count = common.section_name(section)
    x = 106 + _text(image, (106, y + 42), _SECTION_NAMES.get(name) or name, 36, _PALE, face=_SERIF) + 12
    x += _text(image, (x, y + 42), count, 38, _VIOLET)
    average: tuple[str, str] | None = common.average(section)
    if average is not None:
        label, value = average
        right -= _gradient_text(image, right, y + 44, value, 40, (_WHITE, (209, 208, 241)), align="right") + 14
        right -= _text(image, (right, y + 42), _SECTION_NAMES.get(label, label), 18, _GOLD, align="right", face=_SERIF) + 18
    _rule(image, x + 22, right - 6, y + 30, _LINE)


def _group_section(image: Image.Image, y: float, section: Section, index: int) -> None:
    """보통 표의 묶음: 이름과 개수, 오른쪽 끝에 요약."""
    del index
    width = image.width / _K
    right = width - _MARGIN - 6
    _section_mark(image, y)
    x = 106 + _text(image, (106, y + 43), _fit(36, section.title or "ETC", width * 0.5), 36, _PALE) + 16
    count = f"{section.total} CHARTS" if any(card.code for card in section.cards) else str(section.total)
    x += _text(image, (x, y + 42), count + (" · CONT." if section.continued else ""), 18, _GOLD, face=_SERIF)
    note = " · ".join(f"{label} {value}" for label, value in section.summary.items())
    if note:
        note = _fit(22, note, max(0, right - x - 120), _PLAIN)
        right -= _text(image, (right, y + 42), note, 22, _LAVENDER, _PLAIN, "right") + 30
    if right > x + 40:
        _rule(image, x + 22, right, y + 30, _LINE)


# ---------------------------------------------------------------- 표

_PAGE = grid.Page(
    head_h=_HEAD_H, rating_head_h=_RATING_HEAD_H, section_gap=34, hero_extra_h=_HERO_EXTRA_H,
    card_height=_card_height, extras_height=_extras_height, background=_background, head=_draw_head, rating_head=_draw_rating_head,
    section=_group_section, rating_section=_rating_section, card=_small_card, hero=_hero, empty=_empty_card, row=_row, finish=_finish,
)
card_columns, list_columns = grid.card_columns, grid.list_columns
draw_cards, draw_list = _PAGE.draw_cards, _PAGE.draw_list
draw_rating_cards, draw_rating_list = _PAGE.draw_rating_cards, _PAGE.draw_rating_list
