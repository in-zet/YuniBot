# skills/image/common.py
"""스타일(style_*.py)이 같이 쓰는 것: 재킷과 로고, 글자 다듬기, 묶음 이름과 머리말에 적을 말."""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Sequence
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from PIL import Image, ImageChops, ImageDraw, ImageFont

if TYPE_CHECKING:
    from skills.image.view import Head, Section

Color = tuple[int, int, int]
_WHITE: Color = (255, 255, 255)
_NIGHT: Color = (20, 22, 60)

GAME_NAMES = {"chunithm": "CHUNITHM", "maimai": "maimai", "arcaea": "Arcaea"}
RATING_LABELS = {"chunithm": "RATING", "maimai": "でらっくす RATING", "arcaea": "POTENTIAL"}
DIFFICULTY_NAMES = {
    "BAS": "BASIC",
    "ADV": "ADVANCED",
    "EXP": "EXPERT",
    "MAS": "MASTER",
    "ULT": "ULTIMA",
    "WE": "WORLD'S END",
    "REM": "Re:MASTER",
    "UTA": "宴",
    "PST": "PAST",
    "PRS": "PRESENT",
    "FTR": "FUTURE",
    "BYD": "BEYOND",
    "ETR": "ETERNAL",
    "INS": "INSCRIBED",
}


def mix(a: Color, b: Color, t: float) -> Color:
    red, green, blue = (round(x + (y - x) * t) for x, y in zip(a, b, strict=True))
    return red, green, blue


def over(image: Image.Image, xy: tuple[int, int], color: Color, mask: Image.Image) -> None:
    image.paste(Image.new("RGB", mask.size, color), xy, mask)


def gradient(size: tuple[int, int], colors: Sequence[Color], *, vertical: bool = False) -> Image.Image:
    strip = Image.new("RGB", (1, len(colors)) if vertical else (len(colors), 1))
    strip.putdata(list(colors))
    return strip.resize(size, Image.Resampling.BICUBIC)


@lru_cache(maxsize=4096)
def clean(text: str) -> str:
    """앞 글자와 합쳐지지 않는 장식 기호를 뺀다(Arcaea의 "Ⅱ"에 겹쳐 찍힌 기호처럼 깨져 보인다)."""
    return "".join(c for c in unicodedata.normalize("NFC", text) if not 0x300 <= ord(c) < 0x370)


def fit(measure: Callable[[str], float], text: str, width: float) -> str:
    """`width`에 안 들어가면 뒤를 자르고 …를 붙인다. `measure`는 글자의 폭을 재는 함수."""
    text = clean(text)
    if measure(text) <= width:
        return text
    while text and measure(text + "…") > width:
        text = text[:-1]
    return text.rstrip() + "…"


def wrap(measure: Callable[[str], float], text: str, width: float) -> list[str]:
    """두 줄까지. 띄어쓰기가 뒤쪽에 있으면 거기서, 아니면 글자 단위로 끊는다."""
    text = clean(text)
    if measure(text) <= width:
        return [text]
    cut = len(text)
    while cut > 1 and measure(text[:cut]) > width:
        cut -= 1
    space = text.rfind(" ", 0, cut + 1)
    if space > cut * 0.5:
        cut = space
    return [text[:cut].strip(), fit(measure, text[cut:].strip(), width)]


_MISSING = "\U000f1234"  # 어느 글꼴에도 없는 글자


def _shape(path: str, char: str) -> bytes:
    image = Image.new("L", (80, 80))
    ImageDraw.Draw(image).text((20, 60), char, font=_probe_font(path), fill=255, anchor="ls")
    return image.tobytes()


@lru_cache(maxsize=16)
def _probe_font(path: str) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, 40)


@lru_cache(maxsize=8192)
def has_glyph(path: str, char: str) -> bool:
    """그 글꼴에 있는 글자인가. 없는 글자의 모양과 같으면 없는 것으로 본다."""
    return _shape(path, char) != _shape(path, _MISSING)


@lru_cache(maxsize=1)
def default_jacket() -> Image.Image:
    """재킷이 없을 때의 그림: 파스텔 바탕에 모서리가 둥근 흰 음표 하나."""
    size, k = 480, 2
    image = gradient((size, size), ((124, 116, 232), (176, 132, 232), (240, 156, 206)), vertical=True)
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
    over(image, (0, 0), _WHITE, mask.resize((size, size), Image.Resampling.LANCZOS))
    return image


def cover(source: Image.Image | None, size: int) -> Image.Image:
    """정사각형 재킷. 없거나 받지 못했으면 기본 재킷."""
    if source is not None:
        k = max(size / source.width, size / source.height)
        scaled = source.resize((max(size, round(source.width * k)), max(size, round(source.height * k))), Image.Resampling.LANCZOS)
        x, y = (scaled.width - size) // 2, (scaled.height - size) // 2
        square = Image.new("RGB", (size, size), _NIGHT)
        square.paste(scaled.crop((x, y, x + size, y + size)), (0, 0), scaled.getchannel("A").crop((x, y, x + size, y + size)))
        return square
    return default_jacket().resize((size, size), Image.Resampling.LANCZOS)


def cover_scale(layer: Image.Image, mask: Image.Image) -> float:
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


# 레이팅표에 넣는 게임 로고(각 게임 공식 사이트). CHUNITHM·maimai 로고에는 버전 이름이 그려져 있어 그 버전일
# 때만 쓴다 — 버전이 바뀌면 새 로고를 `logos/`에 넣고 여기에 적는다(그전까지는 로고 없이 그린다).
_LOGOS = {("chunithm", "Mate"): "chunithm-mate", ("maimai", "CiRCLE PLUS"): "maimai-circle-plus"}
_PLAIN_LOGOS = {"arcaea": "arcaea"}  # 버전이 안 적힌 로고. 옆에 버전을 작게 적는다


@lru_cache(maxsize=8)
def _open_logo(name: str) -> Image.Image:
    with Image.open(Path(__file__).parent / "logos" / f"{name}.webp") as image:
        return image.convert("RGBA")


def logo(head: Head) -> Image.Image | None:
    """그 게임·버전의 로고. 그 버전의 로고가 없으면 None."""
    name = _PLAIN_LOGOS.get(head.game) or _LOGOS.get((head.game, head.version or ""))
    return _open_logo(name) if name is not None else None


def logo_note(head: Head) -> str | None:
    """로고에 버전이 안 그려져 있어 따로 적을 버전 이름."""
    return f"Ver. {head.version}" if head.game in _PLAIN_LOGOS and head.version else None


def nickname(head: Head) -> str:
    """전각 글자로 쓴 닉네임은 보통 폭으로 바꾼다."""
    return unicodedata.normalize("NFKC", head.nickname or "")


def identity(head: Head) -> str:
    return " ".join(part for part in (nickname(head), head.level) if part)


def grouped(sections: Sequence[Section]) -> bool:
    return any(section.title is not None for section in sections) or len(sections) > 1


_SECTION_NAMES = {"베스트": "BEST", "구곡": "BEST", "신곡": "NEW"}


def section_name(section: Section) -> tuple[str, str]:
    """"베스트 30" → ("BEST", "30"). 틀보다 곡이 적으면 개수는 "28/30"이다."""
    name = (section.title or "").rstrip("0123456789").strip()
    count = f"{section.total}/{section.slots}" if section.slots > section.total else str(section.total)
    return _SECTION_NAMES.get(name, name), count


def notes(head: Head, sections: Sequence[Section]) -> list[str]:
    """레이팅표 판에 덧붙이는 글: 보통 레이팅표가 아니면(가정·이전 버전 기준) 무슨 표인지, 그리고 나머지 요약."""
    plain = head.title == " · ".join(section.title or "" for section in sections) or not head.steps
    return [*([] if plain else [head.title]), *head.summary]


def average(section: Section) -> tuple[str, str] | None:
    return next(iter(section.summary.items()), None)
