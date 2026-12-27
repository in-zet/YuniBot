# skills/image/style_maimai.py
"""마이마이 스타일(2026-12-27 사용자 결정): PRiSM·PRiSM PLUS의 분위기(오로라 막·얇은 무지개·별똥별)를 어두운 바탕에 옮긴 그림.

`view.py`의 자료만 보고 그린다. 좌표는 모두 픽셀이고, 시안을 사용자와 한 장씩 보며 정한 값이다. 디자인 설명은
`docs/design/skills/image.md`."""

from __future__ import annotations

import colorsys
import math
import random
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from PIL import Image, ImageChops, ImageDraw, ImageFont

from core.sibling import load_sibling

if TYPE_CHECKING:
    from skills.image.view import Card, Fields, Head, Section

look: Any = load_sibling(__file__, "rating_look", prefix="image")

Color = tuple[int, int, int]
Font = ImageFont.FreeTypeFont

# ---------------------------------------------------------------- 색

_WHITE: Color = (255, 255, 255)
_SUB: Color = (164, 170, 204)
_SOFT: Color = (214, 220, 246)
_INK: Color = (16, 17, 38)
_NIGHT: Color = (20, 22, 60)
_NAVY: Color = (20, 34, 88)  # 제목 띠
_SCORE: Color = (255, 222, 120)
_STAR: Color = (255, 226, 120)
_STALE: Color = (255, 176, 92)
_ASSUMED: Color = (60, 232, 220)
_KINDS: dict[str, Color] = {"DX": (255, 150, 60), "STD": (70, 150, 240)}

# 난이도: (카드 바탕, 글자색, 큰 카드에 쓰는 이름)
_PINK = ((170, 70, 130), (255, 206, 232))
_DIFFICULTIES: dict[str, tuple[Color, Color, str]] = {
    "BAS": ((24, 104, 70), (150, 240, 190), "BASIC"),
    "ADV": ((160, 92, 24), (255, 214, 150), "ADVANCED"),
    "EXP": ((150, 40, 70), (255, 176, 192), "EXPERT"),
    "MAS": ((82, 52, 152), (214, 194, 255), "MASTER"),
    "ULT": ((30, 18, 32), (255, 98, 118), "ULTIMA"),
    "WE": (*_PINK, "WORLD'S END"),
    "REM": ((150, 128, 200), (240, 228, 255), "Re:MASTER"),
    "UTA": (*_PINK, "宴"),
    "PST": ((34, 110, 160), (190, 232, 255), "PAST"),
    "PRS": ((76, 128, 40), (220, 248, 170), "PRESENT"),
    "FTR": ((112, 46, 136), (240, 190, 255), "FUTURE"),
    "BYD": ((166, 28, 56), (255, 184, 196), "BEYOND"),
    "ETR": ((120, 104, 176), (232, 222, 255), "ETERNAL"),
    "INS": ((46, 62, 150), (196, 210, 255), "INSCRIBED"),
}
_NO_DIFFICULTY: tuple[Color, Color, str] = ((52, 60, 112), (200, 208, 240), "")

_GOLD: Color = (255, 218, 112)
_ORANGE: Color = (255, 160, 104)
_LAMPS: dict[str, Color] = {
    "AJC": _GOLD, "AP+": _GOLD, "MAX": _GOLD, "AJ": _ORANGE, "AP": _ORANGE,
    "FC": (116, 222, 166), "FC+": (150, 240, 150), "PM": (120, 220, 255), "FR": (214, 150, 255),
}
_EDGE_ORANGE = ((255, 150, 60), (255, 226, 120), (255, 150, 60), (255, 112, 70))
_EDGE_RAINBOW = ((255, 126, 150), (255, 196, 96), (255, 244, 130), (130, 240, 170), (110, 206, 255), (190, 150, 255))
# 램프 테두리: (사선으로 흐르는 색 띠, 장식 단계). 1은 아래에 보석, 2는 위아래 보석과 아래 모서리의 별.
_EDGES: dict[str, tuple[Sequence[Color], int]] = {
    "FC": (((70, 214, 140), (176, 250, 204), (70, 214, 140), (36, 178, 112)), 0),
    "FC+": (((90, 226, 130), (246, 250, 150), (90, 226, 130), (48, 190, 110)), 1),
    "AJ": (_EDGE_ORANGE, 1), "AP": (_EDGE_ORANGE, 1),
    "AJC": (_EDGE_RAINBOW, 2), "AP+": (_EDGE_RAINBOW, 2), "MAX": (_EDGE_RAINBOW, 2),
    "FR": (((206, 130, 255), (246, 206, 255), (206, 130, 255), (160, 90, 226)), 0),
    "PM": (((90, 206, 255), (214, 248, 255), (90, 206, 255), (60, 160, 240)), 1),
}

_RANK_GEM: tuple[Color, ...] = (
    (140, 240, 232), (190, 200, 255), (255, 176, 232), (255, 226, 150), (160, 246, 206), (196, 176, 255)
)
_RANK_GOLD: tuple[Color, ...] = ((255, 240, 150), (255, 206, 70), (255, 160, 60))
_RANK_PLAIN: tuple[Color, ...] = ((206, 216, 240),) * 3
_RANK_EDGE: Color = (112, 84, 190)

_RAINBOW: tuple[Color, ...] = (
    (255, 150, 176), (255, 204, 140), (252, 240, 160), (150, 236, 200), (140, 206, 255), (196, 170, 255)
)


class _Palette(NamedTuple):
    sky: tuple[Color, ...]
    bars: tuple[Color, ...]
    accent: Color
    seed: int


_BEST = _Palette(
    ((58, 44, 148), (50, 72, 176), (36, 112, 172), (28, 116, 140)),
    ((190, 150, 255), (140, 240, 226), (150, 200, 255), (236, 170, 246)), (130, 226, 255), 4,
)
_NEW = _Palette(
    ((84, 46, 150), (132, 62, 160), (170, 84, 150), (150, 98, 140)),
    ((255, 176, 214), (200, 170, 255), (255, 212, 170), (160, 226, 246)), (255, 176, 214), 9,
)
_HEAD_SKY: tuple[Color, ...] = ((58, 44, 148), (44, 62, 160), (84, 60, 160), (132, 62, 150))
_GROUP_COLORS: tuple[Color, ...] = ((255, 150, 190), (196, 150, 255), (130, 180, 255), (110, 226, 214), (180, 236, 150))

# ---------------------------------------------------------------- 크기

_MARGIN = 48
_GAP = 12
_SIDE = 430  # 레이팅표 왼쪽 판 너비
_SIDE_GAP = 20
_SECTION_GAP = 44
_GROUP_W = 176  # 묶음 판 너비
_CARD_W = 200
_TITLE_H = 44
_EXTRA_LINE = 27
_HERO_NARROW = 620  # 큰 카드가 이보다 좁으면 램프를 재킷 위로 옮긴다
_HEAD_H = 230
_FEW_CARDS = 18  # 이 수까지는 한 줄에 6장, 넘으면 10장
_ROW_H = 88
_ROW_STEP = 98
_LIST_W = 1384
_TWO_COLUMN_W = 1140
_ONE_COLUMN_ROWS = 20  # 목록이 이 수를 넘고 범용 칸이 없으면 두 단


@dataclass(frozen=True, slots=True)
class _Frame:
    """레이팅표 묶음 하나의 배치: 큰 카드 수, 큰 카드 줄에 같이 놓는 일반 카드 수, 큰 카드 높이(0이면 일반 카드와 같다)."""

    heroes: int
    beside: int = 0
    hero_h: int = 300


@dataclass(frozen=True, slots=True)
class _RatingLayout:
    columns: int
    card_w: int
    frames: tuple[_Frame, _Frame]
    label: str
    continuous: bool = False  # 두 묶음이 한 틀을 나눈 것이라 번호를 이어서 센다(상위 10 → 하위 40은 11번부터)


# 묶음 크기(30+20·35+15·10+40)가 빈칸 없이 떨어지게 게임마다 줄 수를 맞췄다.
_LAYOUTS: dict[str, _RatingLayout] = {
    "chunithm": _RatingLayout(9, 200, (_Frame(3), _Frame(2)), "RATING"),
    "maimai": _RatingLayout(10, 200, (_Frame(3, 2, 0), _Frame(2, 3, 0)), "でらっくす RATING"),
    "arcaea": _RatingLayout(8, 230, (_Frame(2, 0, 350), _Frame(0)), "POTENTIAL", True),
}


def _layout_for(game: str) -> _RatingLayout:
    return _LAYOUTS.get(game, _LAYOUTS["chunithm"])


# ---------------------------------------------------------------- 글자

_FONTS = Path(__file__).parent / "fonts"
# 앞에서부터 그 글자가 있는 글꼴로 그린다: 둥근 영문·숫자·일본어 → 둥근 한글 → 그 밖 → 이미지에 깐 Noto(있으면).
_FONT_CHAIN = tuple(
    str(path) for path in (
        _FONTS / "MPLUSRounded1c-Black.ttf", _FONTS / "NanumSquareRoundEB.ttf", _FONTS / "PretendardJP-Bold.otf",
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
    ) if path.is_file()
)
_KOREAN_FONT = 1
_KOREAN_STROKE = 0.02  # 한글 글꼴이 둥근 영문보다 가늘어 글자 크기의 이 비율만큼 굵힌다
_MISSING = "\U000f1234"  # 어느 글꼴에도 없는 글자


@lru_cache(maxsize=256)
def _load(index: int, size: int) -> Font:
    return ImageFont.truetype(_FONT_CHAIN[index], size)


def _shape(index: int, char: str) -> bytes:
    image = Image.new("L", (80, 80))
    ImageDraw.Draw(image).text((20, 60), char, font=_load(index, 40), fill=255, anchor="ls")
    return image.tobytes()


@lru_cache(maxsize=8192)
def _font_index(char: str) -> int:
    """그 글자를 가진 첫 글꼴. 없는 글자의 모양과 같으면 없는 것으로 본다."""
    if char.isspace():
        return 0
    for index in range(len(_FONT_CHAIN)):
        if _shape(index, char) != _shape(index, _MISSING):
            return index
    return 0


@lru_cache(maxsize=4096)
def _clean(text: str) -> str:
    """앞 글자와 합쳐지지 않는 장식 기호를 뺀다(Arcaea의 "Ⅱ"에 겹쳐 찍힌 기호처럼 깨져 보인다)."""
    return "".join(c for c in unicodedata.normalize("NFC", text) if not 0x300 <= ord(c) < 0x370)


@lru_cache(maxsize=4096)
def _runs(text: str) -> tuple[tuple[int, str], ...]:
    runs: list[tuple[int, str]] = []
    for char in _clean(text):
        index = _font_index(char)
        if runs and runs[-1][0] == index:
            runs[-1] = (index, runs[-1][1] + char)
        else:
            runs.append((index, char))
    return tuple(runs)


def _width(size: int, text: str) -> float:
    return sum(_load(index, size).getlength(part) for index, part in _runs(text))


def _text(
    image: Image.Image, xy: tuple[float, float], text: str, size: int, color: Color = _WHITE, *, align: str = "left",
    middle: bool = False,
) -> None:
    """y는 글자의 바닥선이다. `middle`이면 세로 가운데."""
    x, y = xy
    if align != "left":
        x -= _width(size, text) / (2 if align == "center" else 1)
    if middle:
        y += size * 0.355
    draw = ImageDraw.Draw(image)
    for index, part in _runs(text):
        font = _load(index, size)
        stroke = size * _KOREAN_STROKE if index == _KOREAN_FONT else 0
        draw.text((x, y), part, font=font, fill=color, anchor="ls", stroke_width=stroke, stroke_fill=color)
        x += font.getlength(part)


def _fit(size: int, text: str, width: float) -> str:
    text = _clean(text)
    if _width(size, text) <= width:
        return text
    while text and _width(size, text + "…") > width:
        text = text[:-1]
    return text + "…"


def _shrink(sizes: Sequence[int], text: str, width: float) -> int:
    """`text`가 들어가는 가장 큰 크기. 다 안 들어가면 마지막 크기."""
    return next((size for size in sizes if _width(size, text) <= width), sizes[-1])


def _wrap(size: int, text: str, width: float) -> list[str]:
    """두 줄까지. 띄어쓰기가 뒤쪽에 있으면 거기서, 아니면 글자 단위로 끊는다."""
    text = _clean(text)
    if _width(size, text) <= width:
        return [text]
    cut = len(text)
    while cut > 1 and _width(size, text[:cut]) > width:
        cut -= 1
    space = text.rfind(" ", 0, cut + 1)
    if space > cut * 0.5:
        cut = space
    return [text[:cut].strip(), _fit(size, text[cut:].strip(), width)]


# ---------------------------------------------------------------- 도형

def _mix(a: Color, b: Color, t: float) -> Color:
    red, green, blue = (round(x + (y - x) * t) for x, y in zip(a, b, strict=True))
    return red, green, blue


def _scale(mask: Image.Image, k: float) -> Image.Image:
    return mask.point([round(v * k) for v in range(256)])


def _over(image: Image.Image, xy: tuple[int, int], color: Color, mask: Image.Image) -> None:
    image.paste(Image.new("RGB", mask.size, color), xy, mask)


@lru_cache(maxsize=256)
def _round_mask(size: tuple[int, int], radius: int) -> Image.Image:
    k = 4
    mask = Image.new("L", (size[0] * k, size[1] * k), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] * k - 1, size[1] * k - 1), radius * k, fill=255)
    return mask.resize(size, Image.Resampling.LANCZOS)


@lru_cache(maxsize=128)
def _ring_mask(size: tuple[int, int], radius: int, outer: float, inner: float) -> Image.Image:
    """바깥 가장자리에서 `outer`만큼 들어온 데부터 `inner`까지의 둥근 띠."""
    k = 3
    w, h = size
    mask = Image.new("L", (w * k, h * k), 0)
    draw = ImageDraw.Draw(mask)
    for inset, fill in ((outer, 255), (inner, 0)):
        draw.rounded_rectangle(
            (inset * k, inset * k, (w - inset) * k - 1, (h - inset) * k - 1), max(2, radius - inset) * k, fill=fill
        )
    return mask.resize(size, Image.Resampling.LANCZOS)


def _polygon(image: Image.Image, points: Sequence[tuple[float, float]], color: Color) -> None:
    k = 4
    x0, y0 = math.floor(min(p[0] for p in points)), math.floor(min(p[1] for p in points))
    size = (math.ceil(max(p[0] for p in points)) - x0, math.ceil(max(p[1] for p in points)) - y0)
    mask = Image.new("L", (size[0] * k, size[1] * k), 0)
    ImageDraw.Draw(mask).polygon([((x - x0) * k, (y - y0) * k) for x, y in points], fill=255)
    _over(image, (x0, y0), color, mask.resize(size, Image.Resampling.LANCZOS))


def _diamond(image: Image.Image, x: float, y: float, r: float, color: Color) -> None:
    _polygon(image, [(x, y - r), (x + r * 0.86, y), (x, y + r), (x - r * 0.86, y)], color)


def _sparkle(image: Image.Image, x: float, y: float, r: float, color: Color) -> None:
    """네 갈래 별."""
    points = []
    for i in range(8):
        angle, reach = i * math.pi / 4, r if i % 2 == 0 else r * 0.24
        points.append((x + reach * math.sin(angle), y - reach * math.cos(angle)))
    _polygon(image, points, color)


def _gradient(size: tuple[int, int], colors: Sequence[Color], *, vertical: bool = False) -> Image.Image:
    strip = Image.new("RGB", (1, len(colors)) if vertical else (len(colors), 1))
    strip.putdata(list(colors))
    return strip.resize(size, Image.Resampling.BICUBIC)


def _fade_mask(size: tuple[int, int], alpha: Callable[[int], float]) -> Image.Image:
    """줄마다 진하기(0~1)가 다른 마스크."""
    column = Image.new("L", (1, size[1]))
    column.putdata([round(255 * max(0.0, min(1.0, alpha(y)))) for y in range(size[1])])
    return column.resize(size)


def _curtain(image: Image.Image, height: int, colors: Sequence[Color], seed: int, alpha: float, step: int) -> None:
    """위에서 드리운 오로라 막: 폭과 길이가 다른 반투명 기둥이 겹친다."""
    rng = random.Random(seed)
    x = -rng.randrange(step)
    while x < image.width:
        w, h = round(step * rng.uniform(0.7, 1.9)), max(1, round(height * rng.uniform(0.35, 1)))
        color = rng.choice(colors)
        _over(image, (x, 0), color, _fade_mask((w, h), lambda y, h=h: alpha * (0.35 + 0.65 * y / h)))
        x += round(w * rng.uniform(0.62, 1.05))


def _meteor(image: Image.Image, x: float, y: float, tail: int, color: Color, scale: float) -> None:
    """별똥별: 별 뒤로 화살 무늬가 비스듬히 따라온다."""
    k = 3
    w, h = round(26 * scale * (tail + 3)) * k, round(40 * scale) * k
    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    unit = 17 * scale * k
    for i in range(tail):
        left = i * unit * 1.25
        points = ((0, 0.18), (0.55, 0.18), (1.15, 0.5), (0.55, 0.82), (0, 0.82), (0.6, 0.5))
        draw.polygon([(left + unit * px, h * py) for px, py in points], fill=round(204 * (i + 1) / (tail + 1)))
    cx = tail * unit * 1.25 + h * 0.62
    star = []
    for i in range(10):
        angle, reach = i * math.pi / 5 + 0.3, h * (0.48 if i % 2 == 0 else 0.21)
        star.append((cx + reach * math.sin(angle), h * 0.5 - reach * math.cos(angle)))
    draw.polygon(star, fill=255)
    mask = mask.rotate(38, expand=True, resample=Image.Resampling.BICUBIC)
    _over(image, (round(x), round(y)), color, mask.resize((mask.width // k, mask.height // k), Image.Resampling.LANCZOS))


def _rainbow_arc(image: Image.Image, cx: int, cy: int, radius: int, band: int, fade: float) -> None:
    """얇은 무지개 호. 아래로 갈수록 사라진다."""
    k = 2
    size = 2 * radius
    fading = _fade_mask((size, size), lambda y: (fade - y) / (fade * 0.55))
    for i, color in enumerate(_RAINBOW):
        mask = Image.new("L", (size * k, size * k), 0)
        draw = ImageDraw.Draw(mask)
        for reach, fill in ((radius - i * band, 255), (radius - (i + 1) * band, 0)):
            draw.ellipse(((radius - reach) * k, (radius - reach) * k, (radius + reach) * k, (radius + reach) * k), fill=fill)
        _over(image, (cx - radius, cy - radius), color, ImageChops.multiply(mask.resize((size, size), Image.Resampling.LANCZOS), fading))


def _chevrons(image: Image.Image, x: float, y: float, count: int, color: Color, height: int) -> None:
    """»» 무늬. 오른쪽으로 갈수록 옅다."""
    k = 3
    for i in range(count):
        mask = Image.new("L", (14 * k, height * k), 0)
        ImageDraw.Draw(mask).polygon(
            [(0, 0), (6 * k, 0), (13 * k, height * k / 2), (6 * k, height * k), (0, height * k), (7 * k, height * k / 2)],
            fill=round(255 * 0.75 * (1 - i / count)),
        )
        _over(image, (round(x + i * 13), round(y)), color, mask.resize((14, height), Image.Resampling.LANCZOS))


def _pill(
    image: Image.Image, x: float, y: float, text: str, size: int, height: int, fill: Color, color: Color, *,
    right: bool = False,
) -> int:
    """알약 모양 표시. 너비를 돌려준다. `right`면 `x`가 오른쪽 끝이다."""
    width = round(_width(size, text) + height * 0.9)
    left = round(x - width if right else x)
    _over(image, (left, round(y)), fill, _round_mask((width, height), height // 2))
    _text(image, (left + width / 2, y + height / 2), text, size, color, align="center", middle=True)
    return width


def _gradient_text(
    image: Image.Image, x: float, y: float, text: str, size: int, colors: Sequence[Color], *, right: bool = False,
    vertical: bool = False, edge: Color | None = None,
) -> None:
    """그라데이션 글자. `edge`를 주면 테두리를 두른다."""
    width, pad = math.ceil(_width(size, text)), 8
    left = round(x - width if right else x)
    box = (width + 2 * pad, round(size * 1.3))
    origin = (left - pad, round(y - size))
    font = _load(0, size)
    if edge is not None:
        outline = Image.new("L", box, 0)
        ImageDraw.Draw(outline).text((pad, size), text, font=font, fill=255, anchor="ls", stroke_width=3, stroke_fill=255)
        _over(image, origin, edge, outline)
    mask = Image.new("L", box, 0)
    ImageDraw.Draw(mask).text((pad, size), text, font=font, fill=255, anchor="ls")
    image.paste(_gradient(box, colors, vertical=vertical), origin, mask)


def _rank(image: Image.Image, x: float, y: float, rank: str, size: int, *, right: bool = False, edge: bool = False) -> None:
    if rank.startswith("SSS") or rank in ("EX+", "EX"):
        colors = _RANK_GEM
    elif rank.startswith(("SS", "AA")):
        colors = _RANK_GOLD
    else:
        colors = _RANK_PLAIN
    _gradient_text(
        image, x, y, rank, size, colors, right=right, vertical=colors is not _RANK_GEM, edge=_RANK_EDGE if edge else None
    )


def _medal(image: Image.Image, cx: int, cy: int, radius: int, lamp: str) -> None:
    """램프 표시: 둥근 칩."""
    color = _LAMPS[lamp]
    shade: Color = (0, 80, 60) if lamp == "FC" else (120, 40, 20)
    for inset, fill in ((0, color), (3, _WHITE), (5, _mix(color, shade, 0.12))):
        r = radius - inset
        _over(image, (cx - r, cy - r), fill, _round_mask((2 * r, 2 * r), r))
    _text(image, (cx, cy), lamp, round(radius * (0.62 if len(lamp) == 3 else 0.82)), _INK, align="center", middle=True)


# ---------------------------------------------------------------- 재킷·아이콘

@lru_cache(maxsize=1)
def _default_jacket() -> Image.Image:
    """재킷이 없을 때의 그림: 파스텔 바탕에 모서리가 둥근 흰 음표 하나."""
    size, k = 480, 2
    image = _gradient((size, size), ((124, 116, 232), (176, 132, 232), (240, 156, 206)), vertical=True)
    mask = Image.new("L", (size * k, size * k), 0)
    draw = ImageDraw.Draw(mask)
    left, right, top, slope, thick = 190, 334, 150, 26, 26  # 기둥 두 개의 가운데 x, 왼쪽 기둥 위 끝, 오른쪽이 높은 정도

    def bar(x0: float, y0: float, x1: float, y1: float, width: float) -> None:
        draw.line((x0 * k, y0 * k, x1 * k, y1 * k), fill=255, width=round(width * k))
        for x, y in ((x0, y0), (x1, y1)):
            r = width / 2 - 0.5
            draw.ellipse(((x - r) * k, (y - r) * k, (x + r) * k, (y + r) * k), fill=255)

    bar(left, top, left, 330, thick)
    bar(right, top - slope, right, 330 - slope, thick)
    for offset in (0, 12, 24):
        bar(left, top + offset, right, top - slope + offset, thick)
    for x, y in ((left, 330), (right, 330 - slope)):
        draw.ellipse(((x + thick / 2 - 88) * k, (y - 34) * k, (x + thick / 2) * k, (y + 38) * k), fill=255)
    _over(image, (0, 0), _WHITE, mask.resize((size, size), Image.Resampling.LANCZOS))
    return image


def _cover(source: Image.Image | None, size: int) -> Image.Image:
    """정사각형 재킷. 없거나 받지 못했으면 기본 재킷."""
    if source is not None:
        k = max(size / source.width, size / source.height)
        scaled = source.resize((max(size, round(source.width * k)), max(size, round(source.height * k))), Image.Resampling.LANCZOS)
        x, y = (scaled.width - size) // 2, (scaled.height - size) // 2
        square = Image.new("RGB", (size, size), _NIGHT)
        square.paste(scaled.crop((x, y, x + size, y + size)), (0, 0), scaled.getchannel("A").crop((x, y, x + size, y + size)))
        return square
    return _default_jacket().resize((size, size), Image.Resampling.LANCZOS)


def _cover_scale(layer: Image.Image, mask: Image.Image) -> float:
    """그림의 투명한 모서리가 칸(mask) 안에 보이지 않게 되는 확대 배율. 칸을 못 채우면 상한에서 멈춘다."""
    alpha, inside = layer.getchannel("A"), mask.point([0] * 250 + [255] * 6)
    scale = 1.0
    while scale < 2.2:
        size = (round(mask.width * scale), round(mask.height * scale))
        x, y = (size[0] - mask.width) // 2, (size[1] - mask.height) // 2
        shown = alpha.resize(size).crop((x, y, x + mask.width, y + mask.height))
        holes = ImageChops.multiply(inside, ImageChops.invert(shown)).point([0] * 40 + [255] * 216)
        if holes.getbbox() is None:
            break
        scale += 0.02
    return scale


def _avatar(image: Image.Image, cx: float, cy: float, size: int, head: Head) -> None:
    """플레이어 아이콘: 흰 테 안에 틀 그림 위로 캐릭터. 둘 다 없으면 별.
    Arcaea 파트너는 마름모 그림이라 칸이 가득 차게 키운다(2026-12-27 사용자 결정)."""
    if head.character is None and head.frame is None:
        _sparkle(image, cx, cy, size * 0.47, _WHITE)
        _sparkle(image, cx, cy, size * 0.28, (190, 220, 255))
        return
    face = _gradient((size, size), ((120, 130, 230), (196, 150, 230)), vertical=True)
    mask = _round_mask((size, size), 30)
    for layer, inset in ((head.frame, 0), (head.character, round(size * 0.05) if head.frame is not None else 0)):
        if layer is None:
            continue
        room = size - 2 * inset
        k = min(room / layer.width, room / layer.height)
        if head.game == "arcaea" and layer.mode == "RGBA":
            k *= _cover_scale(layer, mask)
        fitted = layer.resize((max(1, round(layer.width * k)), max(1, round(layer.height * k))), Image.Resampling.LANCZOS)
        face.paste(fitted, ((size - fitted.width) // 2, (size - fitted.height) // 2), fitted)
    outer = size + 18
    _over(image, (round(cx - outer / 2), round(cy - outer / 2)), _WHITE, _round_mask((outer, outer), 39))
    image.paste(face, (round(cx - size / 2), round(cy - size / 2)), mask)


# ---------------------------------------------------------------- 바탕과 레이팅 판

def _background(width: int, height: int) -> Image.Image:
    image = _gradient((width, height), ((26, 20, 70), (20, 26, 76), (16, 32, 72), (18, 24, 62)), vertical=True)
    _curtain(image, round(height * 0.30), _BEST.bars, 2, 0.07, 120)
    lattice = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(lattice)
    q = 46
    for j in range(height // q + 2):
        for i in range(width // q // 2 + 2):
            cx, cy = i * 2 * q + (j % 2) * q, j * q
            draw.polygon([(cx, cy - q + 5), (cx + q - 5, cy), (cx, cy + q - 5), (cx - q + 5, cy)], fill=9)
    _over(image, (0, 0), (150, 170, 255), lattice)
    return image


def _hues(size: tuple[int, int], saturation: float, *, vertical: bool = False) -> Image.Image:
    colors: list[Color] = []
    for i in range(48):
        red, green, blue = colorsys.hsv_to_rgb(0.92 * i / 47, saturation, 1.0)
        colors.append((round(red * 255), round(green * 255), round(blue * 255)))
    return _gradient(size, colors, vertical=vertical)


def _rating_plate(image: Image.Image, cx: float, y: int, size: tuple[int, int], rating: str, game: str, big: int, small: int) -> None:
    """최종 레이팅 판. 무지개는 파스텔 테와 글자, 극무지개는 짙은 두 겹 테와 세로로 짙은 글자, 나머지는 단계 단색.
    Arcaea의 빛나는 단계는 판 바깥에 같은 색의 옅은 빛을 두른다."""
    w, h = size
    x = round(cx - w / 2)
    tier = look.rating_tier(rating, game)
    name, color = tier if tier is not None else ("", _WHITE)
    extreme, rainbow = name == "극무지개", name.endswith("무지개")

    def rim(box: tuple[int, int]) -> Image.Image:
        return _hues(box, 0.62 if extreme else 0.36) if rainbow else Image.new("RGB", box, color)

    if look.rating_glows(rating, game):
        for spread, strength in ((13, 0.26), (7, 0.38)):
            box = (w + 2 * spread, h + 2 * spread)
            _over(image, (x - spread, y - spread), _mix((26, 28, 78), color, strength), _round_mask(box, 26 + spread))
    if extreme:
        box = (w + 18, h + 18)
        image.paste(rim(box), (x - 9, y - 9), _scale(_round_mask(box, 34), 0.45))
    image.paste(rim(size), (x, y), _round_mask(size, 26))
    edge = 8 if extreme else 5
    _over(image, (x + edge, y + edge), (14, 16, 44), _round_mask((w - 2 * edge, h - 2 * edge), 26 - edge))

    main, tail = look.split_rating(rating)
    tail_w = _width(small, tail) + 4 if tail else 0
    big = _shrink((big, big - 8, big - 16, big - 24, big - 32), main, w - 40 - tail_w)
    main_w = _width(big, main)
    left, base = cx - (main_w + tail_w) / 2, round(y + h / 2 + big * 0.355)
    mask = Image.new("L", (math.ceil(main_w) + 16, round(big * 1.3)), 0)
    ImageDraw.Draw(mask).text((8, big), main, font=_load(0, big), fill=255, anchor="ls")
    if extreme:
        cap = round(big * 0.75)
        fill = Image.new("RGB", mask.size, (255, 150, 150))
        fill.paste(_hues((mask.width, cap), 0.60, vertical=True), (0, big - cap))
        fill = Image.blend(fill, Image.new("RGB", mask.size, _WHITE), 0.12)
    else:
        fill = rim(mask.size)
    image.paste(fill, (round(left) - 8, base - big), mask)
    if tail:
        _text(image, (left + main_w + 4, base), tail, small, (200, 208, 240))


# ---------------------------------------------------------------- 카드

def _difficulty(code: str | None) -> tuple[Color, Color, str]:
    if code is None:
        return _NO_DIFFICULTY
    return _DIFFICULTIES.get(code, (*_NO_DIFFICULTY[:2], code))


def _panel(card: Card) -> Color:
    panel = _difficulty(card.code)[0]
    return _mix(panel, _NIGHT, 0.6) if card.no_record is not None else panel


def _code_text(card: Card) -> str:
    return f"{card.kind} {card.code}" if card.kind and card.code else card.code or ""


def _jacket_marks(image: Image.Image, card: Card, *, inset: int, bottom: int, size: int, height: int) -> None:
    """재킷 왼쪽 아래에 채보 종류와 "가정" 표시."""
    x = inset
    if card.kind:
        x += _pill(image, x, bottom - height, card.kind, size, height, _KINDS.get(card.kind, _SUB), _WHITE) + 4
    if card.assumed:
        _pill(image, x, bottom - height, "가정", size, height, _ASSUMED, _INK)


def _number_pills(image: Image.Image, card: Card, x: int, y: int, size: int, height: int, small: int, small_h: int) -> None:
    dim = card.no_record is not None
    width = _pill(image, x, y, str(card.number), size, height, (190, 194, 220) if dim else _WHITE, _NAVY)
    if card.table_number != card.number:
        _pill(image, x + width + 4, y + (height - small_h) / 2, str(card.table_number), small, small_h, _NAVY, _SOFT if dim else _WHITE)


def _extras_height(fields: Fields) -> int:
    return 8 + _EXTRA_LINE * fields.extras if fields.extras else 0


def _card_height(width: int, fields: Fields) -> int:
    base = width + _TITLE_H + (31 if fields.chart else 0) + (31 if fields.score else 0) + 12
    return base + _extras_height(fields)


def _score_size(card: Card, room: float, rank_size: int) -> int:
    """점수 글자 크기. 그 게임에서 가장 긴 점수와 랭크가 들어가는 크기라 표 안에서 모두 같다."""
    score = card.score or ""
    if "%" in score:
        widest, rank = "100.0000%", "SSS+"
    elif card.code in ("PST", "PRS", "FTR", "BYD", "ETR", "INS"):
        widest, rank = "10,000,000", "EX+"
    else:
        widest, rank = "1,010,000", "SSS+"
    return _shrink((19, 18, 17, 16, 15, 14), widest, room - _width(rank_size, rank) - 10)


def _small_card(card: Card, width: int, fields: Fields) -> Image.Image:
    """세로 카드: 큰 재킷, 남색 제목 띠, 난이도·상수와 곡 레이팅, 점수와 랭크, 범용 칸 한 줄씩."""
    panel, tint = _panel(card), _difficulty(card.code)[1]
    dim = card.no_record is not None
    image = Image.new("RGB", (width, _card_height(width, fields)), panel)
    side = width - 10
    cover = _cover(card.jacket, side)
    if dim:
        cover = Image.blend(cover, Image.new("RGB", cover.size, _NIGHT), 0.58)
    image.paste(cover, (5, 5), _round_mask((side, side), 11))
    _number_pills(image, card, 11, 11, 18, 28, 13, 22)
    if card.lamp is not None:
        _medal(image, width - 30, 30, 21, card.lamp)
    _jacket_marks(image, card, inset=11, bottom=side, size=17, height=27)

    _over(image, (5, width), _NAVY, _round_mask((side, _TITLE_H), 8))
    lines = _wrap(16, card.title, side - 14)
    for i, line in enumerate(lines):
        y = width + _TITLE_H / 2 + (i - (len(lines) - 1) / 2) * 19
        _text(image, (width / 2, y), line, 16, (176, 182, 214) if dim else _WHITE, align="center", middle=True)

    left, right, y = 11, width - 11, width + _TITLE_H - 1
    if fields.chart:
        y += 31
        if fields.rating:
            code = card.code or ""
            _text(image, (left, y), code, 17, _SUB if dim else tint)
            if card.const:
                _text(image, (left + (_width(17, code) + 5 if code else 0), y), card.const, 17, _SOFT if dim else _WHITE)
            if card.rating:
                _text(image, (right, y), card.rating, 29, align="right")
        else:  # 곡 레이팅이 없는 표는 상수를 크게 쓴다
            const_w = _width(25, card.const) + 8 if card.const else 0
            name = _difficulty(card.code)[2]
            _text(image, (left, y), name, _shrink((17, 16, 15, 14), name, right - left - const_w), _SUB if dim else tint)
            if card.const:
                _text(image, (right, y), card.const, 25, _SOFT if dim else _WHITE, align="right")
    if fields.score:
        y += 31
        rank_size = 21 if width >= 200 and "%" not in (card.score or "") else 18
        if card.no_record is not None:
            _text(image, (left, y), card.no_record, 18, _SUB)
        elif card.score:
            _text(image, (left, y), card.score, _score_size(card, right - left, rank_size), _SCORE)
        if card.rank and not dim:
            _rank(image, right, y, card.rank, rank_size, right=True)
    if card.extras:
        ImageDraw.Draw(image).line((left, y + 11, right - 1, y + 11), fill=_mix(panel, _WHITE, 0.28), width=2)
        for i, (label, value) in enumerate(card.extras):
            _pair(image, left, right, y + 35 + i * _EXTRA_LINE, label, value, (16, 18), tint)
    return image


def _pair(image: Image.Image, left: float, right: float, y: float, label: str, value: str, sizes: tuple[int, int], tint: Color) -> None:
    """범용 칸 하나: 이름은 왼쪽, 값은 오른쪽. 이름은 폭 절반까지, 넘치는 값은 끝을 줄인다. 이름이 없으면 값만 왼쪽에."""
    small, big = sizes
    if not label:
        _text(image, (left, y), _fit(big, value, right - left), big)
        return
    label = _fit(small, label, (right - left) / 2)
    _text(image, (left, y), label, small, tint)
    _text(image, (right, y), _fit(big, value, right - left - _width(small, label) - 8), big, align="right")


def _hero_extra_columns(width: int, extras: int) -> int:
    return min(extras, 4) if width > 800 else 2


def _hero_extra_height(width: int, extras: int) -> int:
    return 14 + 30 * -(-extras // _hero_extra_columns(width, extras)) if extras else 0


def _hero(card: Card, width: int, height: int, extra_h: int) -> Image.Image:
    """큰 카드: 왼쪽에 재킷, 오른쪽에 난이도·제목 띠·곡 레이팅·랭크·점수, 아래에 범용 칸."""
    panel, tint, name = _panel(card), *_difficulty(card.code)[1:]
    narrow, wide = width <= _HERO_NARROW, width > 700
    image = Image.new("RGB", (width, height + extra_h), panel)
    side = height - 28
    image.paste(_cover(card.jacket, side), (14, 14), _round_mask((side, side), 10))
    _number_pills(image, card, 24, 24, 23, 36, 15, 26)
    _jacket_marks(image, card, inset=24, bottom=height - 22, size=20, height=32)
    left, right = side + 32, width - 18

    const_size, const_h, name_y = (21, 34, 43) if narrow else (25, 38, 45)
    const_w = 0
    if card.const:
        const_w = _pill(image, right, name_y - const_h / 2 - 9, card.const, const_size, const_h, _mix(panel, _WHITE, 0.86), panel, right=True)
    # 좁은 카드는 가장 긴 이름(Re:MASTER)에 맞춘 크기로 통일한다.
    name_size = _shrink((22, 21, 20, 19, 18), "Re:MASTER", right - left - const_w - 8) if narrow else 26
    _text(image, (left, name_y), name, name_size, tint)
    if not narrow:
        x = left + _width(name_size, name) + 10
        _chevrons(image, x, 27, max(0, min(12 if wide else 5, int((right - const_w - 12 - x) // 13))), tint, 17)

    strip = 70 if narrow else 62
    _over(image, (left, 66), _NAVY, _round_mask((right - left, strip), 10))
    room = right - left - 24
    size = 27 if wide else _shrink((20, 19, 18, 17, 20), card.title, room)
    lines = [_fit(size, card.title, room)] if wide else _wrap(size, card.title, room)
    for i, line in enumerate(lines):
        _text(image, (left + 12, 66 + strip / 2 + (i - (len(lines) - 1) / 2) * (size + 4)), line, size, middle=True)

    rating_y, score_y = height - (86 if narrow else 80), height - 23
    rating_size = 58 if narrow else 62
    if card.rating:
        _text(image, (right, rating_y), card.rating, rating_size, align="right")
    if card.lamp is not None:
        if narrow:
            _medal(image, side - 20, 48, 28, card.lamp)
        else:
            x = right - _width(rating_size, card.rating or "") - 44 if wide else left + 30
            _medal(image, round(x), rating_y - 22, 28, card.lamp)
    if card.rank:
        if narrow:
            _rank(image, left + 3, rating_y, card.rank, 24, edge=True)
        else:
            _rank(image, left + 3, score_y, card.rank, 38, edge=True)
    if card.score:
        _gradient_text(image, right, score_y, card.score, 34 if narrow else 30, _RANK_GOLD, right=True, vertical=True)
    elif card.no_record:
        _text(image, (right, score_y), card.no_record, 24, _SUB, align="right")

    if card.extras:
        columns = _hero_extra_columns(width, len(card.extras))
        ImageDraw.Draw(image).line((14, height - 1, width - 15, height - 1), fill=_mix(panel, _WHITE, 0.28), width=2)
        cell = (width - 28 - 28 * (columns - 1)) // columns
        step = (extra_h - 4) / -(-len(card.extras) // columns)
        for i, (label, value) in enumerate(card.extras):
            x = 14 + i % columns * (cell + 28)
            _pair(image, x, x + cell, round(height + step * (i // columns) + step / 2 + 8), label, value, (18, 21), tint)
    return image


def _edge(image: Image.Image, box: tuple[int, int, int, int], radius: int, lamp: str) -> None:
    """램프 테두리. 카드 바깥 4px, 안쪽 3px이고 안쪽 끝은 흰 선이다."""
    colors, ornament = _EDGES[lamp]
    x, y, w, h = box
    size = (w + 8, h + 8)
    period = (size[0] + size[1]) / (8 if len(colors) > 4 else 10)
    stripe: list[Color] = []
    for i in range(sum(size)):
        t = i / period % len(colors)
        stripe.append(_mix(colors[int(t)], colors[(int(t) + 1) % len(colors)], t - int(t)))
    band = Image.new("RGB", (len(stripe), 1))
    band.putdata(stripe)
    flow = band.resize((len(stripe), size[1])).transform(size, Image.Transform.AFFINE, (1, 1, 0, 0, 1, 0), Image.Resampling.BILINEAR)
    image.paste(flow, (x - 4, y - 4), _ring_mask(size, radius + 4, 0, 7))
    _over(image, (x - 4, y - 4), _WHITE, _scale(_ring_mask(size, radius + 4, 5, 7), 0.85))
    if not ornament:
        return
    large = w > 400
    bright, deep = colors[1], _mix(colors[0], (0, 0, 0), 0.12)
    gems = ((0, 11), (-17, 6), (17, 6)) if large else ((0, 7), (-11, 4), (11, 4))
    for gem_y in (y + h + 1,) if ornament == 1 else (y - 1, y + h + 1):
        for dx, r in gems:
            _diamond(image, x + w / 2 + dx, gem_y, r + (3 if large else 2), _WHITE)
            _diamond(image, x + w / 2 + dx, gem_y, r, bright if dx == 0 else deep)
    if ornament == 2:
        r = 17 if large else 14
        for star_x in (x + 1, x + w - 1):
            _sparkle(image, star_x, y + h - 1, r, _WHITE)
            _sparkle(image, star_x, y + h - 1, r * 0.65, (255, 214, 96))


class _Board:
    """카드를 붙이는 판. 장식이 옆 카드에 가리지 않게 테두리는 마지막에 한꺼번에 그린다."""

    def __init__(self, image: Image.Image) -> None:
        self.image = image
        self._edges: list[tuple[tuple[int, int, int, int], int, str | None]] = []

    def put(self, face: Image.Image, x: int, y: int, radius: int, card: Card, *, lamp_edge: bool = True) -> None:
        self.image.paste(face, (x, y), _round_mask(face.size, radius))
        box = (x, y, *face.size)
        if card.assumed:  # 가정한 채보는 램프보다 청록 테두리가 먼저다
            self._edges.append((box, radius, None))
        elif lamp_edge and card.lamp is not None:
            self._edges.append((box, radius, card.lamp))

    def empty(self, x: int, y: int, size: tuple[int, int]) -> None:
        """기록이 모자란 레이팅표 자리: 점선 테두리와 "기록 없음"."""
        stripes = Image.new("L", size, 0)
        draw = ImageDraw.Draw(stripes)
        for i in range(-size[1], size[0], 26):
            draw.line((i, 0, i + size[1], size[1]), fill=150, width=10)
        _over(self.image, (x, y), (150, 160, 220), _scale(_round_mask(size, 15), 0.07))
        _over(self.image, (x, y), (170, 180, 236), ImageChops.multiply(stripes, _ring_mask(size, 15, 0, 3)))
        _text(self.image, (x + size[0] / 2, y + size[1] / 2), "기록 없음", 20, (130, 138, 186), align="center", middle=True)

    def finish(self) -> Image.Image:
        for box, radius, lamp in self._edges:
            if lamp is None:
                _over(self.image, box[:2], _ASSUMED, _ring_mask(box[2:], radius, 0, 5))
            else:
                _edge(self.image, box, radius, lamp)
        return self.image


# ---------------------------------------------------------------- 머리말

def _nickname(head: Head) -> str:
    """전각 글자로 쓴 닉네임은 보통 폭으로 바꾼다."""
    return unicodedata.normalize("NFKC", head.nickname or "")


def _identity(head: Head) -> str:
    return " ".join(part for part in (_nickname(head), head.level) if part)


def _sync_note(head: Head) -> tuple[str, Color] | None:
    if head.stale:
        return "동기화 전 값", _STALE
    return (f"{head.synced_on.isoformat()} 동기화", _SUB) if head.synced_on is not None else None


def _band(width: int, height: int, dark: float) -> Image.Image:
    """머리말 띠의 바탕."""
    image = _gradient((width, height), _HEAD_SKY)
    _curtain(image, round(height * 0.85), _BEST.bars, _BEST.seed, 0.24, 70)
    _over(image, (0, 0), (18, 18, 54), _fade_mask((width, height), lambda y: dark * (y - height * 0.35) / (height * 0.65)))
    return image


_GAME_NAMES = {"chunithm": "CHUNITHM", "maimai": "maimai", "arcaea": "Arcaea"}


def _draw_head(image: Image.Image, head: Head) -> int:
    """보통 표의 머리말: 표 이름, 게임과 조건, 개수, 누구의 자료인지. 아래 끝 y를 돌려준다."""
    width = image.width - 2 * _MARGIN
    band = _band(width, _HEAD_H, 0.67)
    _rainbow_arc(band, 150, 150, 120, 6, 150)
    _avatar(band, 150, 136, 116, head)
    roomy = width > 1200
    rng = random.Random(5)
    for u, v, r in ((0.02, 0.2, 8), (0.60, 0.12, 7), (0.985, 0.12, 7)):
        _diamond(band, width * u, _HEAD_H * v, r, rng.choice(_RAINBOW))
    if roomy:
        _meteor(band, width - 250, 20, 5, _BEST.bars[1], 1)
        _sparkle(band, width - 60, 178, 15, _WHITE)
        _sparkle(band, width - 300, 64, 10, _WHITE)
    left, right = 306, width - (280 if roomy else 34)
    size = _shrink((56, 50, 44, 38, 34), head.title, right - left)
    _text(band, (left, 100), _fit(size, head.title, right - left), size)
    pills = [(_GAME_NAMES.get(head.game, head.game), _WHITE, _NAVY)]
    if head.stale:
        pills.append(("동기화 전 값", _STALE, _INK))
    if head.pages > 1:
        pills.append((f"{head.page}/{head.pages}쪽", _NAVY, _WHITE))
    x = left
    for text, fill, color in pills:
        x += _pill(band, x, 126, text, 25, 44, fill, color) + 10
    note = " · ".join((head.count, *head.steps))
    _text(band, (x + 8, 157), _fit(25, note, width - 34 - x - 8), 25, _SOFT)
    owner = " · ".join(part for part in (_identity(head), *head.summary) if part)
    _text(band, (left + 2, 206), _fit(21, owner, width - 34 - left), 21, _SUB)
    image.paste(band, (_MARGIN, _MARGIN), _round_mask(band.size, 26))
    return _MARGIN + _HEAD_H + 24


# ---------------------------------------------------------------- 보통 카드 표

def card_columns(rows: int) -> int:
    """카드 한 줄의 장수. 표 전체 크기로 정해서 쪽마다 폭이 같다."""
    return 10 if rows > _FEW_CARDS else 6


def _grouped(sections: Sequence[Section]) -> bool:
    return any(section.title is not None for section in sections) or len(sections) > 1


def _group_panel(section: Section, height: int, index: int) -> Image.Image:
    """묶음 이름·개수·요약을 적은 왼쪽 판."""
    color = _GROUP_COLORS[index % len(_GROUP_COLORS)]
    image = _gradient((_GROUP_W, height), (_mix(color, (40, 30, 110), 0.62), (22, 24, 72)), vertical=True)
    _curtain(image, round(height * 0.55), (color, _WHITE), index + 3, 0.16, 34)
    title = section.title or "그 밖"
    size = _shrink((66, 56, 48, 40, 34, 28, 24), title, _GROUP_W - 24)
    lines = _wrap(size, title, _GROUP_W - 24)
    y = 96
    for line in lines:
        _text(image, (_GROUP_W / 2, y), line, size, align="center")
        y += size + 6
    y += 20 - size - 6
    _over(image, (_GROUP_W // 2 - 24, y), color, _round_mask((48, 6), 3))
    notes = [f"{section.total}개", *(["이어서"] if section.continued else []), *(f"{k} {v}" for k, v in section.summary.items())]
    for note in notes:
        y += 40
        if y > height - 12:
            break
        size = _shrink((24, 21, 18, 16), note, _GROUP_W - 20)
        _text(image, (_GROUP_W / 2, y), _fit(size, note, _GROUP_W - 20), size, (224, 228, 250), align="center")
    return image


def draw_cards(head: Head, sections: Sequence[Section], fields: Fields, rows: int) -> Image.Image:
    columns, grouped = card_columns(rows), _grouped(sections)
    height = _card_height(_CARD_W, fields)
    left = _MARGIN + (_GROUP_W + 14 if grouped else 0)
    width = left + columns * (_CARD_W + _GAP) - _GAP + _MARGIN
    heights = [-(-len(section.cards) // columns) * (height + _GAP) - _GAP for section in sections]
    total = 2 * _MARGIN + _HEAD_H + 24 + sum(heights) + (_GAP + 18) * (len(sections) - 1)
    image = _background(width, total)
    y = _draw_head(image, head)
    board = _Board(image)
    for index, (section, block) in enumerate(zip(sections, heights, strict=True)):
        if grouped:
            image.paste(_group_panel(section, block, index), (_MARGIN, y), _round_mask((_GROUP_W, block), 20))
        for i, card in enumerate(section.cards):
            x = left + i % columns * (_CARD_W + _GAP)
            board.put(_small_card(card, _CARD_W, fields), x, y + i // columns * (height + _GAP), 15, card)
        y += block + _GAP + 18
    return board.finish()


# ---------------------------------------------------------------- 레이팅표

_SECTION_NAMES = {"베스트": "BEST", "구곡": "BEST", "신곡": "NEW"}


def _section_name(section: Section) -> tuple[str, str]:
    """"베스트 30" → ("BEST", "30"). 틀보다 곡이 적으면 개수는 "28/30"이다."""
    name = (section.title or "").rstrip("0123456789").strip()
    count = f"{section.total}/{section.slots}" if section.slots > section.total else str(section.total)
    return _SECTION_NAMES.get(name, name), count


def _palette(index: int) -> _Palette:
    return _BEST if index == 0 else _NEW


def _notes(head: Head, sections: Sequence[Section]) -> list[str]:
    """레이팅표 판에 덧붙이는 글: 보통 레이팅표가 아니면(가정·이전 버전 기준) 무슨 표인지, 그리고 나머지 요약."""
    plain = head.title == " · ".join(section.title or "" for section in sections) or not head.steps
    return [*([] if plain else [head.title]), *head.summary]


def _side_panel(palette: _Palette, height: int, arc_y: int, solid: int) -> Image.Image:
    image = _gradient((_SIDE, height), palette.sky, vertical=True)
    _curtain(image, round(solid * 0.80), palette.bars, palette.seed, 0.34, 46)
    _over(image, (0, 0), (18, 18, 54), _scale(_fade_mask(image.size, lambda y: (y - solid * 0.55) / (solid * 0.5)), 0.90))
    if arc_y >= 280:
        _meteor(image, _SIDE * 0.03, arc_y + 128, 3, _WHITE, 0.62)
    _meteor(image, _SIDE * 0.70, 8, 3, palette.bars[1], 0.75)
    _rainbow_arc(image, _SIDE // 2, arc_y, round(_SIDE * 0.44), 9, round(_SIDE * 0.60))
    rng = random.Random(3)
    for u, v, r in ((0.10, 0.12, 9), (0.88, 0.62, 8), (0.16, 0.80, 6), (0.93, 0.30, 6), (0.30, 0.06, 6), (0.80, 1.02, 7)):
        y, color = arc_y * 2 * v * 0.95, rng.choice(_RAINBOW)
        if y < height - 120:
            _diamond(image, _SIDE * u, y, r, color)
    _sparkle(image, _SIDE * 0.84, min(arc_y * (1.2 if arc_y < 230 else 1.62), height - 150), 17, _WHITE)
    _sparkle(image, _SIDE * 0.12, arc_y * 0.62, 13, (255, 240, 190))
    return image


def _average(section: Section) -> tuple[str, str] | None:
    return next(iter(section.summary.items()), None)


def _panel_foot(image: Image.Image, section: Section, palette: _Palette) -> None:
    name, count = _section_name(section)
    average = _average(section)
    y, right = image.height - 34, _SIDE - 30
    room = _SIDE - 76 - (_width(33, average[1]) if average else 0)
    size = _shrink((44, 40, 36, 32, 28), f"{name} {count}", room)
    _text(image, (30, y), name, size)
    _text(image, (40 + _width(size, name), y), count, size, palette.accent)
    if average is not None:
        _text(image, (right, y), average[1], 33, align="right")
        _text(image, (right, y - 40), average[0], 20, _SUB, align="right")


_FULL_PANEL = 1130  # 이 높이부터 레이팅표 첫 판을 넉넉하게 그린다
_COMPACT_PANEL = 700
_NOTE_LINE = 28


def _profile_panel(head: Head, sections: Sequence[Section], height: int, label: str) -> Image.Image:
    """첫 판: 플레이어·최종 레이팅·버전·동기화 날짜. 낮으면 아이콘을 줄이고 줄을 합친다."""
    notes = _notes(head, sections)
    cx = _SIDE / 2
    full = height >= _FULL_PANEL + _NOTE_LINE * len(notes)
    image = _side_panel(_BEST, height, 300 if full else 206, 560 if full else 410)
    sync = _sync_note(head)
    nickname = _nickname(head)
    name_size = _shrink((74, 66, 58, 50, 44, 38, 32), nickname, _SIDE - 44)
    nickname = _fit(name_size, nickname, _SIDE - 44)

    def centered(y: int, text: str | None, sizes: Sequence[int], color: Color) -> None:
        if text:
            size = _shrink(sizes, text, _SIDE - 40)
            _text(image, (cx, y), _fit(size, text, _SIDE - 40), size, color, align="center")

    if full:
        _avatar(image, cx, 318, 222, head)
        stars_y, plate_y, plate_h, label_y, y = 700, 716, 132, 884, 980
        _text(image, (cx, 572), nickname, name_size, align="center")
        centered(616, head.level, (28,), _SOFT)
        centered(980, head.version, (25, 22, 19), _SOFT)
        if sync is not None:
            centered(1016, sync[0], (21,), sync[1])
        y = 1024
    else:
        _avatar(image, cx, 178, 190, head)
        stars_y, plate_y, plate_h, label_y, y = 446, 460, 124, 612, 616
        _text(image, (cx, 352), nickname, name_size, align="center")
        details = " · ".join(part for part in (head.level, sync[0] if sync else None) if part)
        centered(390, details, (21, 19, 17, 15), sync[1] if head.stale and sync else _SUB)
    if head.rating is not None:
        _text(image, (cx, stars_y), "★" * look.rating_stars(head.rating, head.game), 28, _STAR, align="center")
        _rating_plate(image, cx, plate_y, (_SIDE - 52, plate_h), head.rating, head.game, 92, 36)
        centered(label_y, label, (23,), _SUB)
    for note in notes:
        y += _NOTE_LINE
        centered(y, note, (20, 18, 16, 14), _SOFT)
    _panel_foot(image, sections[0], _BEST)
    return image


# 두 번째 판의 무지개 안에 넣는 게임 로고(각 게임 공식 사이트). CHUNITHM·maimai 로고에는 버전 이름이 그려져 있어 그 버전일
# 때만 쓴다 — 버전이 바뀌면 새 로고를 `logos/`에 넣고 여기에 적는다(그전까지는 별을 그린다).
_LOGOS = {("chunithm", "Mate"): "chunithm-mate", ("maimai", "CiRCLE PLUS"): "maimai-circle-plus"}
_PLAIN_LOGOS = {"arcaea": "arcaea"}  # 버전이 안 적힌 로고. 아래에 버전을 작게 적는다


@lru_cache(maxsize=8)
def _logo(name: str) -> Image.Image:
    with Image.open(Path(__file__).parent / "logos" / f"{name}.webp") as image:
        return image.convert("RGBA")


def _draw_logo(image: Image.Image, cy: int, head: Head) -> bool:
    plain = _PLAIN_LOGOS.get(head.game)
    name = plain or _LOGOS.get((head.game, head.version or ""))
    if name is None:
        return False
    source = _logo(name)
    k = min((_SIDE - 40) / source.width, 180 / source.height)
    logo = source.resize((round(source.width * k), round(source.height * k)), Image.Resampling.LANCZOS)
    image.paste(logo, ((_SIDE - logo.width) // 2, cy - logo.height // 2), logo)
    if plain is not None and head.version:
        _text(image, (_SIDE / 2, cy + logo.height / 2 + 30), f"Ver. {head.version}", 22, _SOFT, align="center")
    return True


def _second_panel(section: Section, height: int, head: Head) -> Image.Image:
    arc_y = min(330, round(height * 0.44))
    image = _side_panel(_NEW, height, arc_y, max(200, min(620, height - 70)))
    if not _draw_logo(image, arc_y - 6, head):
        r = 104 if arc_y > 300 else 84
        _sparkle(image, _SIDE / 2, arc_y - 12, r, _WHITE)
        _sparkle(image, _SIDE / 2, arc_y - 12, r * 0.6, (255, 190, 224))
    _panel_foot(image, section, _NEW)
    return image


class _Slot(NamedTuple):
    x: int
    y: int
    w: int
    h: int
    hero: bool


def _slots(frame: _Frame, layout: _RatingLayout, count: int, fields: Fields) -> list[_Slot]:
    """묶음 안에서 카드가 놓일 자리(왼쪽 위가 0, 0)."""
    card_w, columns = layout.card_w, layout.columns
    step, height = card_w + _GAP, _card_height(card_w, fields)
    slots: list[_Slot] = []
    y = 0
    if frame.heroes:
        span = (columns - frame.beside) * step  # 큰 카드들이 나눠 쓰는 폭(마지막 틈 포함)
        edges = [round(i * span / frame.heroes) for i in range(frame.heroes + 1)]
        widths = [b - a - _GAP for a, b in pairwise(edges)]
        hero_h = frame.hero_h + _hero_extra_height(widths[0], fields.extras) if frame.hero_h else height
        slots += [_Slot(x, 0, w, hero_h, True) for x, w in zip(edges, widths, strict=False)]
        slots += [_Slot(span + i * step, 0, card_w, height, False) for i in range(frame.beside)]
        y = hero_h + _GAP
    for i in range(max(0, count - len(slots))):
        slots.append(_Slot(i % columns * step, y + i // columns * (height + _GAP), card_w, height, False))
    return slots[:count]


def _numbered(card: Card, layout: _RatingLayout) -> Card:
    return replace(card, number=card.table_number) if layout.continuous else card


def draw_rating_cards(head: Head, sections: Sequence[Section], fields: Fields, rows: int) -> Image.Image:
    """레이팅표 카드형: 왼쪽에 플레이어와 묶음 판, 오른쪽에 큰 카드와 세로 카드."""
    del rows
    layout = _layout_for(head.game)
    blocks: list[tuple[Section, _Frame, list[_Slot], int]] = []
    for index, section in enumerate(sections):
        second = index > 0 or (len(sections) == 1 and _section_name(section)[0] == "NEW")
        frame = layout.frames[1 if second else 0]
        slots = _slots(frame, layout, max(section.slots, len(section.cards)), fields)
        height = max(slot.y + slot.h for slot in slots)
        if index == 0:
            height = max(height, _COMPACT_PANEL + _NOTE_LINE * len(_notes(head, sections)))
        blocks.append((section, frame, slots, height))
    left = _MARGIN + _SIDE + _SIDE_GAP
    width = left + layout.columns * (layout.card_w + _GAP) - _GAP + _MARGIN
    image = _background(width, 2 * _MARGIN + sum(b[3] for b in blocks) + _SECTION_GAP * (len(blocks) - 1))
    board = _Board(image)
    y = _MARGIN
    for index, (section, frame, slots, height) in enumerate(blocks):
        panel = _profile_panel(head, sections, height, layout.label) if index == 0 else _second_panel(section, height, head)
        image.paste(panel, (_MARGIN, y), _round_mask(panel.size, 26))
        for i, slot in enumerate(slots):
            at = (left + slot.x, y + slot.y)
            if i >= len(section.cards):
                board.empty(*at, (slot.w, slot.h))
                continue
            card = _numbered(section.cards[i], layout)
            if slot.hero:
                extra_h = slot.h - (frame.hero_h or _card_height(layout.card_w, fields) - _extras_height(fields))
                board.put(_hero(card, slot.w, slot.h - extra_h, extra_h), *at, 18, card)
            else:
                board.put(_small_card(card, slot.w, fields), *at, 15, card)
        y += height + _SECTION_GAP
    return board.finish()


# ---------------------------------------------------------------- 목록

def list_columns(rows: int, extras: int) -> int:
    """목록의 단 수. 범용 칸이 있거나 곡이 적으면 한 단."""
    return 2 if rows > _ONE_COLUMN_ROWS and not extras else 1


_LIST_EXTRA_W = 166


def _list_row(card: Card, width: int, fields: Fields) -> Image.Image:
    """목록 한 줄: 번호·재킷·제목(아래에 난이도·상수), 범용 칸, 점수·랭크·램프·곡 레이팅."""
    tint = _difficulty(card.code)[1]
    dim = card.no_record is not None
    image = Image.new("RGB", (width, _ROW_H), _panel(card))
    mid, main = _ROW_H / 2, _SUB if dim else _WHITE
    if card.table_number == card.number:
        _text(image, (34, mid), str(card.number), 24, main, align="center", middle=True)
    else:
        _text(image, (34, mid - 10), str(card.number), 24, main, align="center", middle=True)
        _text(image, (34, mid + 17), str(card.table_number), 15, tint, align="center", middle=True)
    side = _ROW_H - 12
    cover = _cover(card.jacket, side)
    if dim:
        cover = Image.blend(cover, Image.new("RGB", cover.size, _NIGHT), 0.5)
    image.paste(cover, (66, 6), _round_mask((side, side), 9))

    left, right, base = 66 + side + 16, width - 24, round(mid + 13)
    plain = not fields.rating and not fields.score  # 점수가 없는 표는 상수를 오른쪽에 크게 쓴다
    if dim and card.no_record:
        _text(image, (right, base - 3), card.no_record, 24, _SUB, align="right")
    elif plain and card.const:
        _text(image, (right, base), card.const, 37, align="right")
    if card.rating and not dim:
        _text(image, (right, base), card.rating, 37, align="right")
    edge = right - (142 if fields.rating else 0)
    if card.lamp is not None:
        _medal(image, edge - (0 if fields.rating else 24), round(mid), 24, card.lamp)
    if fields.score:
        edge -= 50
        if card.rank and not dim:
            _rank(image, edge, base - 2, card.rank, 27, right=True)
        edge -= 96
        if card.score:
            _text(image, (edge, base - 2), card.score, 28, _SCORE, align="right")
        edge -= 182
    elif plain:
        edge -= 100
    else:
        edge -= 40
    edge -= _LIST_EXTRA_W * len(card.extras)
    for i, (label, value) in enumerate(card.extras):
        cx = edge + _LIST_EXTRA_W * (i + 0.5)
        if label:
            _text(image, (cx, mid - 9), _fit(16, label, _LIST_EXTRA_W - 12), 16, tint, align="center")
        size = _shrink((25, 21, 18, 16), value, _LIST_EXTRA_W - 12)
        _text(image, (cx, mid + (24 if label else 9)), _fit(size, value, _LIST_EXTRA_W - 12), size, align="center")
    _text(image, (left, mid - 5), _fit(24, card.title, edge - left - 16), 24, (190, 194, 220) if dim else _WHITE)
    code = _code_text(card)
    _text(image, (left, mid + 27), code, 18, tint)
    x = left + (_width(18, code) + 10 if code else 0)
    if card.const and not plain:
        _text(image, (x, mid + 27), card.const, 18)
        x += _width(18, card.const) + 12
    if card.assumed:
        _pill(image, x, mid + 9, "가정", 16, 24, _ASSUMED, _INK)
    return image


def _section_line(image: Image.Image, y: int, name: str, count: str, note: str, color: Color) -> None:
    """목록에서 묶음 이름을 적는 줄: 이름, 개수, »» 무늬, 요약."""
    x = _MARGIN + 6
    _text(image, (x, y + 58), name, 38)
    x += _width(38, name) + 10
    _text(image, (x, y + 58), count, 38, color)
    x += _width(38, count) + 18
    _chevrons(image, x, y + 34, 14, color, 22)
    if note:
        _text(image, (x + 14 * 13 + 20, y + 56), note, 25, _SOFT)


_SECTION_LINE_H = 78


def _draw_rows(board: _Board, section: Section, fields: Fields, y: int, width: int, columns: int) -> int:
    """행을 단마다 위에서 아래로 채우고 아래 끝 y를 돌려준다."""
    lines = -(-len(section.cards) // columns)
    for i, card in enumerate(section.cards):
        x = _MARGIN + i // lines * (width + 20)
        board.put(_list_row(card, width, fields), x, y + i % lines * _ROW_STEP, 14, card, lamp_edge=False)
    return y + lines * _ROW_STEP


def draw_list(head: Head, sections: Sequence[Section], fields: Fields, rows: int) -> Image.Image:
    columns, grouped = list_columns(rows, fields.extras), _grouped(sections)
    row_w = _TWO_COLUMN_W if columns == 2 else _LIST_W
    lines = sum(-(-len(section.cards) // columns) for section in sections)
    height = (
        2 * _MARGIN + _HEAD_H + 24 + lines * _ROW_STEP - (_ROW_STEP - _ROW_H)
        + (len(sections) * _SECTION_LINE_H + (len(sections) - 1) * 16 if grouped else 0)
    )
    image = _background(2 * _MARGIN + columns * row_w + (columns - 1) * 20, height)
    y = _draw_head(image, head)
    board = _Board(image)
    for index, section in enumerate(sections):
        if grouped:
            title = (section.title or "그 밖") + (" (이어서)" if section.continued else "")
            note = " · ".join(f"{key} {value}" for key, value in section.summary.items())
            _section_line(image, y - 12, title, str(section.total), note, _GROUP_COLORS[index % len(_GROUP_COLORS)])
            y += _SECTION_LINE_H
        y = _draw_rows(board, section, fields, y, row_w, columns) + 16
    return board.finish()


_RATING_HEAD_H = 320


def draw_rating_list(head: Head, sections: Sequence[Section], fields: Fields, rows: int) -> Image.Image:
    """레이팅표 목록형: 공통 머리말 하나, 묶음마다 제목 줄, 두 단."""
    del rows
    layout = _layout_for(head.game)
    row_w = _TWO_COLUMN_W + _LIST_EXTRA_W * fields.extras
    width = 2 * _MARGIN + 2 * row_w + 20
    lines = sum(-(-len(section.cards) // 2) for section in sections)
    image = _background(
        width, 2 * _MARGIN + _RATING_HEAD_H + len(sections) * (_SECTION_LINE_H + 16) - 16 + lines * _ROW_STEP - (_ROW_STEP - _ROW_H)
    )
    band = _band(width - 2 * _MARGIN, _RATING_HEAD_H, 0.78)
    _rainbow_arc(band, 220, 196, 176, 8, 220)
    _avatar(band, 220, 190, 176, head)
    _meteor(band, 366, 16, 3, _WHITE, 0.7)
    rng = random.Random(5)
    for u, v, r in ((0.02, 0.2, 8), (0.165, 0.9, 7), (0.30, 0.10, 8), (0.47, 0.08, 6), (0.72, 0.12, 7), (0.985, 0.14, 8)):
        _diamond(band, band.width * u, _RATING_HEAD_H * v, r, rng.choice(_RAINBOW))
    _sparkle(band, 392, 250, 14, _WHITE)
    x, room = 440, 490
    level_w = _width(30, head.level) + 16 if head.level else 0
    nickname = _nickname(head)
    size = _shrink((78, 68, 58, 50, 42, 36), nickname, room - level_w)
    nickname = _fit(size, nickname, room - level_w)
    _text(band, (x, 130), nickname, size)
    if head.level:
        _text(band, (x + _width(size, nickname) + 16, 130), head.level, 30, _SOFT)
    y = 146
    if head.version:
        y += 38
        _text(band, (x + 2, y), head.version, 26, _SOFT)
    if (sync := _sync_note(head)) is not None:
        y += 38
        _text(band, (x + 2, y), sync[0], 23, sync[1])
    if notes := _notes(head, sections):
        text = " · ".join(notes)
        size = _shrink((20, 18, 16), text, room * 2)
        for line in _wrap(size, text, room):
            y += 28
            _text(band, (x + 2, y), line, size, _SOFT)
    for index, section in enumerate(sections):
        name, count = _section_name(section)
        left = 964 + index * 350
        _text(band, (left, 100), name, 34)
        _text(band, (left + _width(34, name) + 9, 100), count, 34, _palette(index).accent)
        if (average := _average(section)) is not None:
            _text(band, (left, 196), average[1], 62)
            _text(band, (left, 232), average[0], 22, _SUB)
    if head.rating is not None:
        plate_w = 528
        cx = band.width - 34 - plate_w / 2
        _text(band, (cx - plate_w / 2 + 6, 76), layout.label, 26, _SOFT)
        _text(band, (cx + plate_w / 2 - 6, 76), "★" * look.rating_stars(head.rating, head.game), 28, _STAR, align="right")
        _rating_plate(band, cx, 94, (plate_w, 160), head.rating, head.game, 126, 48)
    image.paste(band, (_MARGIN, _MARGIN), _round_mask(band.size, 26))

    board = _Board(image)
    y = _MARGIN + _RATING_HEAD_H
    for index, section in enumerate(sections):
        name, count = _section_name(section)
        _section_line(image, y, name, count, "", _palette(index).accent)
        section = replace(section, cards=tuple(_numbered(card, layout) for card in section.cards))
        y = _draw_rows(board, section, fields, y + _SECTION_LINE_H, row_w, 2) + 16
    return board.finish()
