# skills/image/render.py
"""작업 표를 Pillow로 그림(PNG)으로 그린다. 입출력(그림 받기·DB)은 하지 않는다 — skill.py가 받아 둔 그림 바이트를 넘긴다.

그림 도구는 배치만 고른다: 묶음·표지·정렬·요약은 표가 가진 그대로 그리고, 행 번호는 글자 출력과 같은 번호를 찍는다.
그릴 칸은 글자 출력에 보이는 칸과 같다(`visible_columns`). 곡 칸만 숨겨도 그린다(카드의 틀). 상수·곡 레이팅·점수·랭크·난이도·램프는
정해진 자리에, 그 밖의 보이는 칸(노트 수·작곡가·어택 수 등)은 범용 칸으로 그린다. 글자는 셀의 보일 글자를 그대로 쓴다."""

from __future__ import annotations

import colorsys
import io
import logging
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from typing import Literal

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from core.message_split import MAX_ATTACHMENTS
from core.tables import (
    Column,
    Row,
    TableError,
    WorkTable,
    table_file_name,
    visible_columns,
)
from core.tool_types import DEFAULT_GAME
from services.arcaea.rating_tier import tier_for as arcaea_tier_for
from services.chunithm.rating_tier import stars_for, tier_for
from services.game import table_columns as tc
from services.maimai.rating_tier import stars_for as maimai_stars_for
from services.maimai.rating_tier import tier_for as maimai_tier_for

logger = logging.getLogger(__name__)

Layout = Literal["card", "list"]

CARD_PAGE_ROWS = 8  # 카드 그림 한 장의 최대 줄 수(개수가 아니라 줄로 센다, 2026-10-21 결정)
CARD_OUTPUT_SCALE = 1.0  # 카드 그림을 저장할 때 줄이는 비율 — 크면 디스코드 미리보기가 화질을 깎는다(2026-10-21 실기)
LIST_PAGE_LIMIT = 30

_MARGIN = 24
_BAND_H = 46  # 묶음 표지 띠 높이

# --- 글꼴. 기본은 이 스킬에 넣은 Pretendard JP Bold(한글·영문·숫자·가나·한자를 한 파일이 다 가졌다, 2026-10-21 결정).
# 못 찾으면 Docker 이미지의 fonts-noto-cjk. `YUNI_FONT_REGULAR`/`YUNI_FONT_BOLD`로 글꼴 파일을 직접 줄 수도 있다(개발 PC용).
_BUNDLED_FONT = Path(__file__).parent / "fonts" / "PretendardJP-Bold.otf"
_NOTO_REGULAR = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
_NOTO_BOLD = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
_FALLBACK_FONTS = (
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
)
_KOREAN_FACE = 1  # NotoSansCJK.ttc 안의 얼굴 번호: 0 JP, 1 KR, 2 SC, 3 TC, 4 HK
FONT_SCALE = 1.5  # 글자 크기 배율(2026-10-21 실기: 너무 작아 1.5배). 이 모듈의 글자 크기 숫자는 배율 적용 전 값이다.

# --- 색(우리 배치용 팔레트)
_BG = (22, 25, 36)
_PANEL = (36, 40, 58)
_BAND = (52, 58, 84)
_TEXT = (240, 242, 250)
_MUTED = (150, 158, 184)
_STALE = (255, 170, 80)
_PLACEHOLDER = (58, 63, 88)
_DEFAULT_JACKET_NOTE = (104, 112, 146)  # 기본 재킷에 그리는 음표(바탕보다 한 단계 밝은 회청색)

_DIFFICULTY_COLORS = {
    "BAS": (46, 160, 90),
    "ADV": (226, 150, 40),
    "EXP": (214, 66, 66),
    "MAS": (150, 80, 200),
    "ULT": (60, 60, 70),
    "WE": (210, 100, 170),
    # maimai: Re:MASTER는 MASTER보다 옅은 보라, 宴은 WE와 같은 취급이라 같은 색.
    "REM": (190, 170, 225),
    "UTA": (210, 100, 170),
    # Arcaea(2026-11-28 사용자 요청: 게임 화면 색) PAST 하늘·PRESENT 초록·FUTURE 보라·BEYOND 빨강·ETERNAL 연보라.
    "PST": (70, 170, 220),
    "PRS": (120, 180, 60),
    "FTR": (150, 70, 170),
    "BYD": (210, 50, 70),
    "ETR": (160, 140, 210),
    "INS": (41, 56, 133),  # 남색(ArcaeaOffline의 INSCRIBED 색 #293885)
}
_LAMP_LABELS = {
    "AJC": "AJC", "ALL JUSTICE": "AJ", "FULL COMBO": "FC",
    "AP+": "AP+", "AP": "AP", "FC+": "FC+", "FC": "FC",  # maimai 콤보 램프(조회 키가 비면 FC만 칩이 빠진다)
    "PURE MEMORY": "PM", "FULL RECALL": "FR",  # Arcaea
}
# 가정 레이팅표에서 가정으로 바뀐 채보(2026-11-21 사용자 결정: 재킷은 그대로, 청록 테두리 + 난이도 밑 "가정" 칩).
_ASSUMED_OUTLINE = (40, 220, 210)
_ASSUMED_CHIP = (20, 160, 150)
_LAMP_COLORS = {
    "AJC": (255, 215, 70), "AJ": (255, 140, 60), "FC": (70, 200, 110),
    "AP+": (255, 215, 70), "AP": (255, 140, 60), "FC+": (70, 200, 110),
    "PM": (120, 220, 255), "FR": (210, 120, 255),
}

# 난이도별 카드 바탕색(2026-10-21): 섞지 않고 채도 있는 짙은 색을 그대로 쓴다. ULT는 검붉은색.
_DIFFICULTY_PANELS = {
    "BAS": (14, 66, 44),
    "ADV": (104, 64, 12),
    "EXP": (104, 26, 34),
    "MAS": (66, 34, 108),
    "ULT": (40, 10, 14),
    "WE": (104, 42, 86),
    "REM": (92, 80, 128),
    "UTA": (104, 42, 86),
    "PST": (14, 58, 84),
    "PRS": (36, 70, 20),
    "FTR": (70, 28, 84),
    "BYD": (90, 14, 26),
    "ETR": (66, 56, 104),
    "INS": (24, 32, 78),
}
_CARD_SUBTEXT = (177, 183, 196)  # 카드 위 보조 글자(상수·점수 없음)
_CARD_DIVIDER = (255, 255, 255, 80)  # 재킷이 끝나는 곳에 긋는 얇은 선(양쪽을 글자 여백만큼 비운다)
_CARD_OUTLINE = (112, 118, 142)  # 램프가 없는 카드의 기본 외곽선(회색)
_LAMP_BORDER = 4

# 랭크 글자색(2026-10-21 결정): 기본은 흰색. 트리플(SSS)은 하늘색, 트플플(SSS+)은 거기에 초록을 반 섞은 민트색,
# AAA 이하(S 미만)는 회색. 모든 값은 시제품을 보며 사용자가 고른 것이다.
_RANK_WHITE = _TEXT
_RANK_COLORS = {
    "SSS+": (138, 242, 202), "SSS": (176, 230, 255),
    "SS+": _RANK_WHITE, "SS": _RANK_WHITE, "S+": _RANK_WHITE, "S": _RANK_WHITE,
    **dict.fromkeys(("AAA", "AA", "A", "BBB", "BB", "B", "C", "D"), (156, 164, 184)),
}


def _rank_color(rank: str) -> tuple[int, int, int]:
    return _RANK_COLORS.get(rank, _MUTED)


def _tinted_panel(code: str | None) -> tuple[int, int, int]:
    return _DIFFICULTY_PANELS.get(code or "", _PANEL)


# ---------------------------------------------------------------- 글꼴·글자

def _fs(size: int) -> int:
    """배율을 적용한 글자 크기(높이 계산용)."""
    return round(size * FONT_SCALE)


@lru_cache(maxsize=64)
def _font(size: int, bold: bool) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    size = _fs(size)
    override = os.environ.get("YUNI_FONT_BOLD" if bold else "YUNI_FONT_REGULAR")
    primary = _NOTO_BOLD if bold else _NOTO_REGULAR
    candidates = [(str(_BUNDLED_FONT), (0,)), (primary, (_KOREAN_FACE, 0)), *((p, (0,)) for p in _FALLBACK_FONTS)]
    if override:
        candidates.insert(0, (override, (0,)))
    for path, faces in candidates:
        if not Path(path).is_file():
            continue
        for face in faces:
            try:
                return ImageFont.truetype(path, size, index=face)
            except OSError:
                continue
    logger.warning("CJK 글꼴을 찾지 못해 기본 글꼴로 그린다(한글이 깨질 수 있다)")
    return ImageFont.load_default(size)


def _width(font: ImageFont.FreeTypeFont | ImageFont.ImageFont, text: str) -> int:
    return round(font.getlength(text))


def _ellipsize(font: ImageFont.FreeTypeFont | ImageFont.ImageFont, text: str, max_width: int) -> str:
    if _width(font, text) <= max_width:
        return text
    while text and _width(font, text + "…") > max_width:
        text = text[:-1]
    return text + "…"


def _wrap_two(font: ImageFont.FreeTypeFont | ImageFont.ImageFont, text: str, max_width: int) -> list[str]:
    """두 줄까지 나눈다. 한글·일본어는 띄어쓰기가 없어 글자 단위로 끊고, 영문 단어 가운데서 넘치면
    앞 공백에서 끊는다(공백이 없으면 글자 단위). 넘치면 둘째 줄 끝을 줄인다."""
    first = ""
    for index, char in enumerate(text):
        if _width(font, first + char) > max_width:
            if char != " " and first and first[-1].isascii() and not first[-1].isspace() and char.isascii():
                space = first.rfind(" ")
                if space > 0:
                    index, first = space + 1, first[:space]
            return [first.rstrip(), _ellipsize(font, text[index:].lstrip(), max_width)]
        first += char
    return [first]


# ---------------------------------------------------------------- 그림 다루기

def _open(data: bytes | None) -> Image.Image | None:
    if data is None:
        return None
    try:
        with Image.open(io.BytesIO(data)) as image:
            return image.convert("RGBA")
    except (OSError, ValueError):
        return None


def _paste_fit(canvas: Image.Image, image: Image.Image | None, box: tuple[int, int, int, int]) -> None:
    """`box` 안에 비율을 지켜 맞춰 붙인다. 그림이 없으면(받기 실패) 빈 사각형."""
    x0, y0, x1, y1 = box
    if image is None:
        ImageDraw.Draw(canvas).rounded_rectangle(box, radius=6, fill=_PLACEHOLDER)
        return
    scale = min((x1 - x0) / image.width, (y1 - y0) / image.height)
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    resized = image.resize(size, Image.Resampling.LANCZOS)
    canvas.alpha_composite(resized, (x0 + (x1 - x0 - size[0]) // 2, y0 + (y1 - y0 - size[1]) // 2))


def _paste_jacket(canvas: Image.Image, image: Image.Image | None, box: tuple[int, int, int, int]) -> None:
    """재킷을 `box`에 붙인다. 재킷이 없거나 받지 못했으면 기본 재킷(바탕에 음표 하나)을 그린다."""
    if image is not None:
        _paste_fit(canvas, image, box)
        return
    x0, y0, x1, y1 = box
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle(box, radius=6, fill=_PLACEHOLDER)
    w, h = x1 - x0, y1 - y0
    head_w, head_h = w * 0.17, h * 0.12
    stem_w = max(2.0, w * 0.035)
    heads = ((x0 + w * 0.26, y0 + h * 0.66), (x0 + w * 0.60, y0 + h * 0.58))  # 음표 머리 왼쪽 위 모서리
    for hx, hy in heads:
        draw.ellipse((hx, hy, hx + head_w, hy + head_h), fill=_DEFAULT_JACKET_NOTE)
    stems = [(hx + head_w - stem_w, hy + head_h * 0.5) for hx, hy in heads]
    top = y0 + h * 0.26
    for sx, sy in stems:
        draw.rectangle((sx, top, sx + stem_w, sy), fill=_DEFAULT_JACKET_NOTE)
    beam_h = h * 0.07
    draw.polygon(
        [
            (stems[0][0], top), (stems[1][0] + stem_w, top - h * 0.04),
            (stems[1][0] + stem_w, top - h * 0.04 + beam_h), (stems[0][0], top + beam_h),
        ],
        fill=_DEFAULT_JACKET_NOTE,
    )


_ICON_FRAME_INSET = 0.05  # 틀 테두리 안쪽에 캐릭터를 앉히는 여백(상자 한 변에 대한 비율)


def _draw_icon(canvas: Image.Image, box: tuple[int, int, int, int], character: bytes | None, frame: bytes | None) -> None:
    """플레이어 아이콘. CHUNITHM-NET처럼 틀 그림이 배경판(투명한 데가 없다)이고 캐릭터가 그 위에 얹힌다."""
    ImageDraw.Draw(canvas).rounded_rectangle(box, radius=10, fill=_PANEL)
    frame_image = _open(frame)
    character_image = _open(character)
    if frame_image is not None:
        _paste_fit(canvas, frame_image, box)
    if character_image is None and frame_image is not None:
        return  # 틀만 있고 캐릭터를 못 받았으면 빈 사각형을 얹지 않는다
    inset = round((box[2] - box[0]) * _ICON_FRAME_INSET) if frame_image is not None else 0
    _paste_fit(canvas, character_image, (box[0] + inset, box[1] + inset, box[2] - inset, box[3] - inset))


def _chip_width(text: str, size: int) -> int:
    return _width(_font(size, True), text) + _fs(10)


def _chip(
    draw: ImageDraw.ImageDraw, xy: tuple[int, int], text: str, fill: tuple[int, int, int], *, size: int = 12,
    right_aligned: bool = False,
) -> int:
    """둥근 칩을 그리고 오른쪽 끝 x를 돌려준다. `right_aligned`면 `xy`의 x를 오른쪽 끝으로 본다."""
    font = _font(size, True)
    width = _chip_width(text, size)
    x, y = xy
    if right_aligned:
        x -= width
    draw.rounded_rectangle((x, y, x + width, y + _fs(size) + _fs(6)), radius=_fs(5), fill=fill)
    draw.text((x + _fs(5), y + _fs(2)), text, font=font, fill=(255, 255, 255))
    return x + width


def _number_badge(draw: ImageDraw.ImageDraw, xy: tuple[int, int], number: int, table_number: int | None = None) -> int:
    """순서 번호 띠를 그리고 오른쪽 끝 x를 돌려준다. 묶음 안 번호(`number`)와 표 번호가 다르면 뒤에 작게 `(표 번호)`."""
    font = _font(11, True)
    text = f"#{number}"
    extra = f"({table_number})" if table_number is not None and table_number != number else ""
    extra_font = _font(9, False)
    x, y = xy
    width = _width(font, text) + (_width(extra_font, extra) + _fs(4) if extra else 0) + _fs(8)
    draw.rounded_rectangle((x, y, x + width, y + _fs(17)), radius=_fs(4), fill=(0, 0, 0, 170))
    draw.text((x + _fs(4), y + _fs(2)), text, font=font, fill=(255, 255, 255))
    if extra:
        draw.text((x + _fs(4) + _width(font, text) + _fs(4), y + _fs(5)), extra, font=extra_font, fill=(200, 205, 225))
    return x + width


# ---------------------------------------------------------------- 쪽 나누기

@dataclass(frozen=True, slots=True)
class Segment:
    """한 쪽에 들어가는 묶음 조각. `rows`는 (표 전체 번호, 행)."""

    title: str | None
    total: int
    summary: Mapping[str, str]
    rows: tuple[tuple[int, Row], ...]
    continued: bool = False
    first_number: int = 1  # 이 묶음 첫 행의 표 번호 — 묶음 안 번호는 `표 번호 - first_number + 1`

    def local_number(self, number: int) -> int:
        """그림에 크게 찍는 번호. 묶음마다 1부터 다시 센다(표 번호는 괄호로 병기)."""
        return number - self.first_number + 1


def split_pages(table: WorkTable, limit: int, columns: int = 1) -> list[list[Segment]]:
    """한 쪽에 `limit`줄까지(한 줄에 `columns`행). 묶음마다 새 줄에서 시작한다. 묶음 경계에서 자르고,
    묶음 하나가 `limit`줄보다 크면 그 안에서 자른다."""
    numbered = iter(table.numbered_rows())
    per_page = limit * columns
    units: list[Segment] = []
    for group in table.groups:
        rows = tuple(next(numbered) for _ in group.rows)
        first_number = rows[0][0] if rows else 1
        for start in range(0, max(len(rows), 1), per_page):
            chunk = rows[start : start + per_page]
            if chunk:
                units.append(
                    Segment(group.title, len(rows), group.summary, chunk, continued=start > 0, first_number=first_number)
                )
    pages: list[list[Segment]] = []
    used = 0
    for unit in units:
        lines = -(-len(unit.rows) // columns)
        if not pages or used + lines > limit:
            pages.append([])
            used = 0
        pages[-1].append(unit)
        used += lines
    return pages


# ---------------------------------------------------------------- 머리말

@dataclass(frozen=True, slots=True)
class HeaderProfile:
    """머리말에 그릴 플레이어 정보. 모르는 것은 None. `version`은 표를 만든 때의 가동 버전(레이팅표에만 쓴다)."""

    nickname: str | None = None
    level: int | None = None
    character: bytes | None = None
    frame: bytes | None = None
    version: str | None = None


_NICKNAME_KEY = "닉네임"
_LEVEL_KEY = "레벨"
_RATING_KEY = "레이팅"
_RATING_KEYS = (_RATING_KEY, "포텐셜")  # 요약에서 최종 값을 담는 칸 이름(Arcaea는 포텐셜)
_ICON = 120
_HEADER_PROBE_H = 600  # 머리말 높이를 재려고 그려 보는 임시 도화지


def header_rating(table: WorkTable) -> str | None:
    """표 요약의 최종 레이팅 — 레이팅표(요약에 `레이팅`이 있는 표)에서만 머리말 오른쪽 끝에 크게 그린다."""
    return next((value for key in _RATING_KEYS if (value := table.summary.get(key)) is not None), None)


def _header_lines(table: WorkTable, profile: HeaderProfile | None) -> tuple[str | None, list[str], str | None]:
    """(큰 글자 줄, 작은 글자 줄들, 과정 줄). 닉네임·레벨은 큰 글자 줄로 올리고, 레이팅표의 최종 레이팅은
    따로 크게 그리므로 뺀다. 레이팅표면 가동 버전을 작은 줄 맨 앞에 둔다."""
    summary = dict(table.summary)
    nickname = summary.pop(_NICKNAME_KEY, None) or (profile.nickname if profile else None)
    level = profile.level if profile is not None and profile.level is not None else None
    level_text = f"Lv.{level}" if level is not None else summary.get(_LEVEL_KEY)
    summary.pop(_LEVEL_KEY, None)
    rating = next((value for key in _RATING_KEYS if (value := summary.pop(key, None)) is not None), None)
    title = " ".join(part for part in (nickname, level_text) if part) or None
    details = [" · ".join(f"{key} {value}" for key, value in summary.items())] if summary else []
    if rating is not None and profile is not None and profile.version:
        details.insert(0, profile.version)
    steps = " → ".join(table.steps) if table.steps else None
    return title, details, steps


# 플레이어 레이팅 색 단계의 색(2026-10-21 사용자 제공 그림). 단계 경계와 이름은 `rating_tier`(서비스)가 정하고, 색값은 그림을 눈으로 옮긴 것.
# 무지개 계열은 단색이 아니라 None(그라데이션으로 그린다).
_TIER_COLORS: dict[str, tuple[int, int, int] | None] = {
    "극무지개": None,
    "무지개": None,
    "백금": (250, 240, 200),
    "금": (250, 206, 58),
    "은": (190, 226, 242),
    "동": (226, 132, 42),
    "자주": (234, 92, 204),
    "빨강": (238, 86, 96),
    "주황": (250, 184, 36),
    "초록": (112, 232, 52),
}
_RATING_OUTLINE = (28, 22, 20)  # 게임 숫자처럼 모든 단계의 글자에 두르는 어두운 테두리


# maimai DX 레이팅 색 단계의 색(2026-11-01 사용자 제공 단계표 그림을 눈으로 옮긴 것). 경계와 이름은 `services/maimai/rating_tier.py`.
# 무지개 계열은 단색이 아니라 None(그라데이션으로 그린다).
_MAIMAI_TIER_COLORS: dict[str, tuple[int, int, int] | None] = {
    "극무지개": None,
    "무지개": None,
    "백금": (250, 240, 180),
    "금": (250, 208, 56),
    "은": (176, 208, 236),
    "동": (214, 120, 72),
    "보라": (190, 132, 240),
    "빨강": (240, 100, 112),
    "노랑": (250, 196, 48),
    "초록": (120, 222, 70),
    "파랑": (82, 168, 242),
    "하양": (226, 236, 250),
}


# Arcaea 포텐셜 단계의 색(2026-11-28 사용자 제공 아이콘 표를 눈으로 옮긴 것). 경계·빛·별은 `services/arcaea/rating_tier.py`.
_ARCAEA_TIER_COLORS: dict[str, tuple[int, int, int]] = {
    "하늘": (90, 200, 220),
    "초록": (110, 210, 80),
    "보라": (205, 150, 240),  # 7 구간: 10 구간보다 살짝 연한 보라(2026-11-28 사용자 지적)
    "빛나는 보라": (185, 95, 230),
    "빛나는 빨강": (240, 60, 90),
    "빨강 1성": (242, 66, 112),  # 12 이상: 빨강에 핑크를 살짝 섞는다
    "빨강 2성": (244, 70, 120),
    "3성": (250, 110, 170),
}


def _decimal(rating: str) -> Decimal | None:
    try:
        return Decimal(rating)
    except InvalidOperation:
        return None


def rating_stars(rating: str, game: str = DEFAULT_GAME) -> int:
    """머리말 레이팅·포텐셜에 붙일 별 개수(2026-11-28 사용자 제공 표: CHUNITHM 백금부터, maimai 금부터, Arcaea 12.00부터)."""
    value = _decimal(rating)
    if value is None:
        return 0
    if game == "maimai":
        return maimai_stars_for(value)
    if game == "arcaea":
        tier = arcaea_tier_for(value)
        return tier.stars if tier is not None else 0
    return stars_for(value) if game in ("", DEFAULT_GAME) else 0


def rating_glows(rating: str, game: str = DEFAULT_GAME) -> bool:
    """글자 뒤에 빛을 두르는 단계인가(Arcaea 10.00부터)."""
    value = _decimal(rating)
    tier = arcaea_tier_for(value) if game == "arcaea" and value is not None else None
    return tier is not None and tier.glow


def rating_tier(rating: str, game: str = DEFAULT_GAME) -> tuple[str, tuple[int, int, int] | None] | None:
    """레이팅 글자("17.0024", maimai는 "8564", Arcaea 포텐셜 "11.366")의 색 단계 이름과 단색(무지개 계열은 None).
    숫자가 아니거나 단계 기준을 모르는 게임이면 None."""
    try:
        value = Decimal(rating)
    except InvalidOperation:
        return None
    if game == "arcaea":
        arcaea_tier = arcaea_tier_for(value)
        return None if arcaea_tier is None else (arcaea_tier.name, _ARCAEA_TIER_COLORS[arcaea_tier.name])
    if game == "maimai":
        maimai_tier = maimai_tier_for(value)
        return None if maimai_tier is None else (maimai_tier.name, _MAIMAI_TIER_COLORS[maimai_tier.name])
    if game not in ("", DEFAULT_GAME):
        return None
    tier = tier_for(value)
    return None if tier is None else (tier.name, _TIER_COLORS[tier.name])


_RAINBOW_PASTEL = (0.38, 1.0)  # 무지개(16.xx): 채도, 밝기 — 파스텔
_RAINBOW_EXTREME = (0.72, 0.9)  # 극무지개(17.xx): 채도, 밝기 — 원색보다 한 단계 눅인 짙은 무지개
_EXTREME_HIGHLIGHT = 95  # 극무지개 글자 윗부분에 섞는 흰색의 최대 세기(0~255), 가독성용
_EXTREME_HIGHLIGHT_SPAN = 0.55  # 흰색이 사라지는 지점(글자 높이에 대한 비율)


def _rainbow(
    size: tuple[int, int], box: tuple[int, int, int, int], *, saturation: float, value: float, vertical: bool
) -> Image.Image:
    """`box`(글자 영역) 안에서 빨강 → 보라로 이어지는 무지개. 무지개는 사선, 극은 수직."""
    width, height = size
    x0, y0, x1, y1 = box
    box_width, box_height = max(x1 - x0, 1), max(y1 - y0, 1)
    image = Image.new("RGB", size)
    pixels = image.load()
    assert pixels is not None
    for x in range(width):
        for y in range(height):
            if vertical:
                fraction = (y - y0) / box_height
            else:
                fraction = ((x - x0) + (y - y0) * 0.6) / (box_width + box_height * 0.6)
            hue = 0.92 * min(max(fraction, 0.0), 1.0)
            red, green, blue = colorsys.hsv_to_rgb(hue, saturation, value)
            pixels[x, y] = (round(red * 255), round(green * 255), round(blue * 255))
    return image


def _highlight_top(fill: Image.Image, box: tuple[int, int, int, int]) -> Image.Image:
    """글자 윗부분에 흰색을 살짝 섞는다(위로 갈수록 세게)."""
    _, y0, _, y1 = box
    span = max((y1 - y0) * _EXTREME_HIGHLIGHT_SPAN, 1)
    ramp = Image.new("L", fill.size, 0)
    drawing = ImageDraw.Draw(ramp)
    for y in range(fill.height):
        strength = _EXTREME_HIGHLIGHT if y < y0 else round(_EXTREME_HIGHLIGHT * max(0.0, 1 - (y - y0) / span))
        drawing.line((0, y, fill.width, y), fill=strength)
    return Image.composite(Image.new("RGB", fill.size, (255, 255, 255)), fill, ramp)


def _draw_rating_value(
    canvas: Image.Image, xy: tuple[int, int], text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    *, game: str = DEFAULT_GAME,
) -> None:
    """레이팅 숫자를 단계 색으로 그린다. 모든 단계에 어두운 테두리, 무지개는 파스텔 사선 그라데이션 글자,
    극무지개는 짙은 수직 그라데이션에 윗부분을 살짝 밝힌 글자(번짐 없음)."""
    tier = rating_tier(text, game)
    x, y = xy
    if tier is None:
        ImageDraw.Draw(canvas).text(xy, text, font=font, fill=_TEXT)
        return
    if tier[1] is not None:
        if rating_glows(text, game):
            _draw_glow(canvas, xy, text, font, tier[1])
        ImageDraw.Draw(canvas).text(xy, text, font=font, fill=tier[1], stroke_width=2, stroke_fill=_RATING_OUTLINE)
        return
    extreme = tier[0] == "극무지개"
    pad = 14
    size = (_width(font, text) + 2 * pad, _fs(40) + 12 + 2 * pad)
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).text((pad, pad), text, font=font, fill=255)
    box = mask.getbbox() or (0, 0, *size)
    outline = Image.new("L", size, 0)
    ImageDraw.Draw(outline).text((pad, pad), text, font=font, fill=255, stroke_width=2, stroke_fill=255)
    canvas.paste(Image.new("RGB", size, _RATING_OUTLINE), (x - pad, y - pad), outline)
    saturation, value = _RAINBOW_EXTREME if extreme else _RAINBOW_PASTEL
    fill = _rainbow(size, box, saturation=saturation, value=value, vertical=extreme)
    canvas.paste(_highlight_top(fill, box) if extreme else fill, (x - pad, y - pad), mask)


_GLOW_RADIUS = 5  # Arcaea 빛: 글자 모양을 흐린 것(2026-11-28 사용자 요청으로 훨씬 약하게)
_GLOW_ALPHA = 90


def _draw_glow(
    canvas: Image.Image, xy: tuple[int, int], text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    color: tuple[int, int, int],
) -> None:
    """글자 뒤에 같은 색의 번진 빛을 깐다(Arcaea 포텐셜 10.00부터)."""
    pad = _GLOW_RADIUS * 3
    size = (_width(font, text) + 2 * pad, _fs(40) + 12 + 2 * pad)
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).text((pad, pad), text, font=font, fill=_GLOW_ALPHA, stroke_width=2, stroke_fill=_GLOW_ALPHA)
    mask = mask.filter(ImageFilter.GaussianBlur(_GLOW_RADIUS))
    canvas.paste(Image.new("RGB", size, color), (xy[0] - pad, xy[1] - pad), mask)


def _draw_stars(
    canvas: Image.Image, right: int, y: int, count: int, color: tuple[int, int, int] | None, *, extreme: bool = False
) -> int:
    """오른쪽 끝을 `right`에 맞춰 ★을 `count`개 그리고 왼쪽 끝 x를 돌려준다. 색은 레이팅 숫자를 따른다(2026-11-28
    사용자 요청) — 단색 단계는 그 색, 무지개 계열(`color`가 None)은 숫자와 같은 무지개 그라데이션."""
    font = _font(13, True)
    text = "★" * count
    left = right - _width(font, text)
    draw = ImageDraw.Draw(canvas)
    if color is not None:
        draw.text((left, y), text, font=font, fill=color, stroke_width=1, stroke_fill=_RATING_OUTLINE)
        return left
    pad = 4
    size = (_width(font, text) + 2 * pad, _fs(13) + 2 * pad + 4)
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).text((pad, pad), text, font=font, fill=255)
    outline = Image.new("L", size, 0)
    ImageDraw.Draw(outline).text((pad, pad), text, font=font, fill=255, stroke_width=1, stroke_fill=255)
    canvas.paste(Image.new("RGB", size, _RATING_OUTLINE), (left - pad, y - pad), outline)
    box = mask.getbbox() or (0, 0, *size)
    saturation, value = _RAINBOW_EXTREME if extreme else _RAINBOW_PASTEL
    canvas.paste(_rainbow(size, box, saturation=saturation, value=value, vertical=False), (left - pad, y - pad), mask)
    return left


# 머리말의 최종 값 이름(Arcaea는 포텐셜).
_RATING_CAPTIONS = {"arcaea": "POTENTIAL"}
_RATING_TAIL_SCALE = 0.5  # 소수점 아래 셋째·넷째 자리의 글자 크기(둘째 자리까지의 큰 글자에 대한 비율)
_RATING_TAIL_COLOR = (200, 205, 218)  # 같은 자리의 밝은 회색


def split_rating(rating: str) -> tuple[str, str]:
    """"17.0024" → ("17.00", "24"). 소수점 아래 셋째 자리부터가 뒷부분이고, 그런 자리가 없으면 뒷부분은 빈 글자."""
    whole, dot, fraction = rating.partition(".")
    # 셋째 자리까지인 값(Arcaea 포텐셜 "11.366")은 나누지 않고 다 크게 쓴다.
    if not dot or len(fraction) <= 3 or not fraction.isdigit():
        return rating, ""
    return f"{whole}.{fraction[:2]}", fraction[2:]


def _ascent(font: ImageFont.FreeTypeFont | ImageFont.ImageFont) -> int:
    return font.getmetrics()[0] if isinstance(font, ImageFont.FreeTypeFont) else 0


def _draw_final_rating(
    canvas: Image.Image, width: int, rating: str, y: int, *, game: str = DEFAULT_GAME
) -> tuple[int, int]:
    """머리말 오른쪽 끝에 최종 레이팅을 크게 그린다. 소수점 아래 셋째·넷째 자리는 밝은 회색으로 작게 붙인다.
    (왼쪽 끝 x, 아래 끝 y)를 돌려준다."""
    draw = ImageDraw.Draw(canvas)
    label_font, font = _font(13, False), _font(40, True)
    main, tail = split_rating(rating)
    tail_font = _font(round(40 * _RATING_TAIL_SCALE), True)
    tail_width = _width(tail_font, tail) if tail else 0
    value_width = _width(font, main) + tail_width
    right = width - _MARGIN
    caption = _RATING_CAPTIONS.get(game, "RATING")
    caption_left = right - _width(label_font, caption)
    draw.text((caption_left, y), caption, font=label_font, fill=_MUTED)
    stars = rating_stars(rating, game)
    if stars:
        tier = rating_tier(rating, game)
        color = tier[1] if tier is not None else _TEXT
        extreme = tier is not None and tier[0] == "극무지개"
        caption_left = _draw_stars(canvas, caption_left - 6, y, stars, color, extreme=extreme)
    value_y = y + _fs(13) + 4
    _draw_rating_value(canvas, (right - value_width, value_y), main, font, game=game)
    if tail:  # 큰 글자와 바닥선을 맞춘다
        draw.text(
            (right - tail_width, value_y + _ascent(font) - _ascent(tail_font)), tail, font=tail_font, fill=_RATING_TAIL_COLOR
        )
    return min(right - value_width, caption_left), value_y + _fs(40) + 8


def _draw_header(
    canvas: Image.Image, width: int, table: WorkTable, profile: HeaderProfile | None, *, stale: bool,
    page: int, pages: int,
) -> int:
    """머리말을 그리고 그 높이를 돌려준다. 첫 쪽만 전체, 나머지 쪽은 과정 줄과 쪽 번호만."""
    draw = ImageDraw.Draw(canvas)
    margin = _MARGIN
    title, details, steps = _header_lines(table, profile)
    y = 20
    x = margin
    notes: list[str] = []
    if stale:
        notes.append("동기화 전 값")
    if pages > 1:
        notes.append(f"{page}/{pages}쪽")
    notes_bottom = y
    if notes:
        font = _font(14, True)
        text = " · ".join(notes)
        draw.text((width - margin - _width(font, text), y), text, font=font, fill=_STALE if stale else _MUTED)
        notes_bottom = y + _fs(14) + 8
    if page == 1:
        rating = header_rating(table)
        reserved = 0  # 오른쪽 끝에 크게 그린 레이팅이 차지하는 폭 — 왼쪽 글줄은 이 안으로 안 들어간다.
        rating_bottom = y
        if rating is not None:
            left, rating_bottom = _draw_final_rating(canvas, width, rating, notes_bottom, game=table.game or DEFAULT_GAME)
            reserved = width - left + 16
        has_icon = profile is not None and (profile.character is not None or profile.frame is not None)
        if has_icon:
            assert profile is not None
            _draw_icon(canvas, (margin, y, margin + _ICON, y + _ICON), profile.character, profile.frame)
            x = margin + _ICON + 16
        room = width - x - margin - reserved
        text_y = y
        if title:
            draw.text((x, text_y), _ellipsize(_font(30, True), title, room), font=_font(30, True), fill=_TEXT)
            text_y += _fs(30) + 12
        for line in details:
            draw.text((x, text_y), _ellipsize(_font(18, False), line, room), font=_font(18, False), fill=_TEXT)
            text_y += _fs(18) + 10
        if steps:
            draw.text((x, text_y), _ellipsize(_font(15, False), steps, room), font=_font(15, False), fill=_MUTED)
            text_y += _fs(15) + 8
        y = max(text_y, y + (_ICON if has_icon else 0), rating_bottom) + 6
    elif steps:
        room = width - 2 * margin - (_width(_font(14, True), " · ".join(notes)) + 16 if notes else 0)
        draw.text((margin, y), _ellipsize(_font(15, False), steps, room), font=_font(15, False), fill=_MUTED)
        y += _fs(15) + 10
    y = max(y, notes_bottom)
    return y + 8


def _draw_band(draw: ImageDraw.ImageDraw, width: int, y: int, segment: Segment, unit: str) -> int:
    """묶음 표지 띠. 제목·개수·요약."""
    title = segment.title or ""
    if segment.continued:
        title = f"{title} (이어서)" if title else "(이어서)"
    parts = [title] if title else []
    parts.append(f"{segment.total}{unit}")
    parts.extend(f"{key} {value}" for key, value in segment.summary.items())
    text = " · ".join(parts)
    draw.rounded_rectangle((_MARGIN, y, width - _MARGIN, y + _BAND_H), radius=10, fill=_BAND)
    draw.text((_MARGIN + 16, y + 8), _ellipsize(_font(18, True), text, width - 2 * _MARGIN - 32), font=_font(18, True), fill=_TEXT)
    return y + _BAND_H + 12


# ---------------------------------------------------------------- 그릴 칸

# 전용 자리와 서식이 있는 칸. 이 밖에 보이는 칸은 범용 칸이다.
_SLOT_COLUMNS = frozenset(
    {tc.SONG, tc.CHART_TYPE, tc.DIFFICULTY, tc.LAMP, tc.CONST, tc.RATING, tc.SCORE, tc.RANK, tc.ASSUMED}
)
CARD_EXTRA_MAX = 4  # 카드 한 장에 더할 수 있는 범용 칸 줄 수(2026-10-22 결정)
LIST_EXTRA_MAX = 4  # 목록 한 줄에 더할 수 있는 범용 칸 수. 정해진 칸이 자리를 차지하면 이보다 적다
# 그림에서만 줄여 쓰는 범용 칸 라벨(2026-10-22). 글자 출력과 `table_query columns`의 칸 이름은 그대로다.
_SHORT_LABELS = {tc.ARTIST: "作"}
_EXTRA_EMPTY = "-"  # 범용 칸의 값이 없을 때 — 빈칸이면 "없는 건지 안 그린 건지" 헷갈린다


@dataclass(frozen=True, slots=True)
class Shown:
    """그릴 칸. `names`는 정해진 칸 중 그릴 것(곡은 늘 든다), `extras`는 값이 하나라도 있는 범용 칸(표의 칸 순서)."""

    names: frozenset[str]
    extras: tuple[Column, ...]


def _blank_extra(table: WorkTable, column: Column) -> bool:
    """모든 행에서 글자가 없는 범용 칸. 그리면 카드마다 "-" 한 줄이 찍힐 뿐이라 뺀다(2026-12-10 사용자 지적: 즐겨찾기
    표의 `곡 이름(원문)`은 곡 DB에 없는 곡에만 값이 있고, 그 행은 그림에서 빠진다). "기록 없음"처럼 글자가 있으면 그린다."""
    return column.name not in _SLOT_COLUMNS and not any(row.cell(column.name).text for row in table.rows)


def shown_columns(table: WorkTable) -> Shown:
    visible = visible_columns(table)
    return Shown(
        names=frozenset({tc.SONG, *(column.name for column in visible)}),
        extras=tuple(c for c in visible if c.name not in _SLOT_COLUMNS and not _blank_extra(table, c)),
    )


def drawn_labels(table: WorkTable) -> list[str]:
    """그림에 그려지는 칸의 보이는 이름. 곡이 숨겨져 있어도 들어간다."""
    labels = [column.label for column in visible_columns(table) if not _blank_extra(table, column)]
    song = table.column_by_name(tc.SONG)
    if song is not None and song.label not in labels:
        labels.insert(0, song.label)
    return labels


def check_extras(table: WorkTable, layout: Layout) -> None:
    """범용 칸이 그 모양에 다 안 들어가면 말없이 자르지 않고 오류로 돌려준다."""
    shown = shown_columns(table)
    limit = CARD_EXTRA_MAX if layout == "card" else _list_extra_limit(shown.names)
    if len(shown.extras) <= limit:
        return
    labels = "·".join(column.label for column in shown.extras)
    raise TableError(
        f"그림에 넣을 수 있는 칸이 모자라다. {'카드' if layout == 'card' else '목록'}은 곡·난이도·상수·점수 같은 정해진 칸 외에 "
        f"{limit}칸까지 그릴 수 있는데 지금 {len(shown.extras)}칸({labels})이다. "
        "`table_query`의 `columns`로 보일 칸을 줄인 뒤 다시 그려라."
    )


def _split(table: WorkTable, layout: Layout) -> list[list[Segment]]:
    return split_pages(table, CARD_PAGE_ROWS, card_columns(table)) if layout == "card" else split_pages(table, LIST_PAGE_LIMIT)


def check_pages(table: WorkTable, layout: Layout) -> None:
    """그림이 한 메시지에 붙일 수 있는 장 수(`MAX_ATTACHMENTS`)를 넘으면 그리기 전에 오류로 돌려준다.
    넘는 채로 보내면 디스코드가 답을 통째로 거절한다(실기 2026-10-24: 402행 목록 14장)."""
    count = len(_split(table, layout))
    if count <= MAX_ATTACHMENTS:
        return
    raise TableError(
        f"{'카드' if layout == 'card' else '목록'} 그림이 {count}장 나온다. 한 번에 {MAX_ATTACHMENTS}장까지만 보낼 수 있다. "
        "`table_query`로 표를 거르거나 나눠서 불러라. 모두 보여 달라는 말이면 그림 대신 글자 표(첨부 파일)로 주겠다고 말해라."
    )


# ---------------------------------------------------------------- 카드

_CARD_W = 206
_JACKET = _CARD_W  # 재킷은 카드 윗부분을 여백 없이 가득 채운다(재킷 원본은 190이라 조금 키운다)
_CARD_PAD = 14  # 카드 가장자리에서 글자까지의 여백
_CHIP_INSET = 8  # 카드 가장자리에서 재킷 위 칩까지의 여백
_CARD_RADIUS = 12
_GAP = 12
_INFO_TOP = _JACKET + 8
_CARD_BOTTOM_PAD = 6
_INFO_LINE = 34
_TITLE_LINE = 26  # 재킷 안 곡명 줄 높이
_CARD_VALUE_SIZES = (17, 16, 15, 14)  # 상수·곡 레이팅·점수·랭크가 함께 쓰는 글자 크기 후보(큰 것부터)
_CARD_VALUE_MIN_SIZE = 13
_GRADIENT_MAX_ALPHA = 220
_GRADIENT_EXTRA = 80  # 곡명 줄 위로 더 깔리는 높이(2026-10-21: 22 → 80 → 40)
_MAX_COLUMNS = 10  # 한 줄 카드 수 상한
_FIVE_COLUMNS = 5  # 카드가 적을 때의 한 줄 장수
_FIVE_COLUMN_MAX_ROWS = 40  # 이 수 이하면 _FIVE_COLUMNS로 그린다


@dataclass(frozen=True, slots=True)
class _CardLines:
    """재킷 아래 줄: 첫 줄은 상수(왼쪽)·곡 레이팅(오른쪽 끝), 둘째 줄은 점수(왼쪽)·랭크(오른쪽 끝),
    그 아래는 범용 칸이 한 줄씩. 줄 수는 표 전체에서 같다(카드 높이가 같아야 한다)."""

    shown: Shown

    @property
    def const_rating(self) -> bool:
        return bool(self.shown.names & {tc.CONST, tc.RATING})

    @property
    def score_rank(self) -> bool:
        return bool(self.shown.names & {tc.SCORE, tc.RANK})

    @property
    def count(self) -> int:
        return int(self.const_rating) + int(self.score_rank) + len(self.shown.extras)

    @property
    def height(self) -> int:
        return _INFO_TOP + self.count * _INFO_LINE + _CARD_BOTTOM_PAD


def _card_lines(table: WorkTable) -> _CardLines:
    return _CardLines(shown_columns(table))


def _difficulty_label(row: Row, names: frozenset[str]) -> str:
    """난이도 칩에 쓰는 글자: "MAS", 채보 종류 칸이 보이면 "DX MAS"."""
    code = row.cell(tc.DIFFICULTY).text
    kind = row.cell(tc.CHART_TYPE) if tc.CHART_TYPE in names and tc.CHART_TYPE in row.cells else None
    return f"{kind.text} {code}" if kind is not None and kind.filled else code


def _draw_difficulty(
    draw: ImageDraw.ImageDraw, right_top: tuple[int, int], row: Row, names: frozenset[str]
) -> None:
    code = row.cell(tc.DIFFICULTY)
    if code.filled:
        _chip(
            draw, right_top, _difficulty_label(row, names), _DIFFICULTY_COLORS.get(code.text, (90, 90, 110)),
            right_aligned=True,
        )


def _is_assumed(row: Row, names: frozenset[str]) -> bool:
    return tc.ASSUMED in names and tc.ASSUMED in row.cells and row.cell(tc.ASSUMED).filled


def _outline_color(row: Row, names: frozenset[str]) -> tuple[int, int, int]:
    """카드·목록 외곽선 색. 가정한 채보는 청록, 아니면 램프 색(없으면 회색)."""
    if _is_assumed(row, names):
        return _ASSUMED_OUTLINE
    lamp = _LAMP_LABELS.get(row.cell(tc.LAMP).text) if tc.LAMP in names and row.cell(tc.LAMP).filled else None
    return _LAMP_COLORS[lamp] if lamp is not None else _CARD_OUTLINE


def _draw_lamp(draw: ImageDraw.ImageDraw, xy: tuple[int, int], row: Row) -> int | None:
    lamp = row.cell(tc.LAMP)
    label = _LAMP_LABELS.get(lamp.text) if lamp.filled else None
    if label is None:
        return None
    return _chip(draw, xy, label, _LAMP_COLORS[label], size=11)


def _draw_title_over_jacket(
    canvas: Image.Image, box: tuple[int, int, int, int], title: str, background: Image.Image
) -> None:
    """재킷 아래쪽에 카드 바탕(무늬 포함)으로 사라지는 그라데이션을 깔고 흰 글씨로 곡명을 넣는다(두 줄까지).
    `background`는 카드 전체 크기의 바탕 그림이다."""
    x0, y0, x1, y1 = box
    font = _font(14, True)
    lines = _wrap_two(font, title, x1 - x0 - 2 * _CARD_PAD)
    height = min(len(lines) * _TITLE_LINE + _GRADIENT_EXTRA, y1 - y0)
    gradient = background.crop((x0, y1 - height, x1, y1))
    ramp = Image.new("L", gradient.size, 0)
    pixels = ImageDraw.Draw(ramp)
    for row in range(height):
        pixels.line((0, row, x1 - x0, row), fill=round(255 * row / (height - 1)))
    gradient.putalpha(ramp)
    canvas.alpha_composite(gradient, (x0, y1 - height))
    draw = ImageDraw.Draw(canvas)
    top = y1 - 8 - len(lines) * _TITLE_LINE
    for index, line in enumerate(lines):
        draw.text((x0 + _CARD_PAD, top + index * _TITLE_LINE), line, font=font, fill=(255, 255, 255))


_PATTERN_SCALE = 4  # 사선을 매끈하게 그리려고 크게 그려 줄인다
_PATTERN_LIGHTEN = 0.05  # 사선 오른쪽 면이 밝아지는 정도
_PATTERN_EDGE = 0.10  # 사선 위의 밝은 선


@lru_cache(maxsize=16)
def _pattern_background(
    panel: tuple[int, int, int], width: int, height: int, line_x: float, line_y: float
) -> Image.Image:
    """바탕색 위에 사선 하나를 긋고 그 오른쪽을 살짝 밝게 한다(츄니즘 카드의 사선 무늬). 사선은 (line_x, line_y)를
    지나 아래로 갈수록 45도로 왼쪽으로 기운다. 카드와 목록 줄이 같이 쓴다."""
    base = Image.new("RGBA", (width, height), (*panel, 255))
    k = _PATTERN_SCALE
    slope = 1.0
    y_top, y_bottom = 0, height
    left_top = line_x - slope * (y_top - line_y)
    left_bottom = line_x - slope * (y_bottom - line_y)
    face = Image.new("L", (width * k, height * k), 0)
    ImageDraw.Draw(face).polygon(
        [(left_top * k, y_top * k), (width * k, y_top * k), (width * k, y_bottom * k), (left_bottom * k, y_bottom * k)],
        fill=round(255 * _PATTERN_LIGHTEN),
    )
    edge = Image.new("L", face.size, 0)
    ImageDraw.Draw(edge).line(
        [(left_top * k, y_top * k), (left_bottom * k, y_bottom * k)], fill=round(255 * _PATTERN_EDGE), width=2 * k
    )
    for layer in (face, edge):
        base = Image.alpha_composite(base, _white_layer(layer.resize(base.size, Image.Resampling.LANCZOS)))
    return base


def _card_background(panel: tuple[int, int, int], height: int) -> Image.Image:
    # 사선: 재킷 아랫줄(y=_JACKET)에서 카드 폭의 78% 지점.
    return _pattern_background(panel, _CARD_W, height, _CARD_W * 0.78, _JACKET)


def _white_layer(alpha: Image.Image) -> Image.Image:
    """`alpha`만큼 불투명한 흰색 층."""
    layer = Image.new("RGBA", alpha.size, (255, 255, 255, 0))
    layer.putalpha(alpha)
    return layer


@lru_cache(maxsize=1)
def _card_value_size() -> int:
    """상수·곡 레이팅·점수·랭크가 모두 쓰는 글자 크기(2026-10-21 결정: 점수 크기로 통일).
    가장 긴 점수+랭크 줄과 상수+곡 레이팅 줄이 카드 폭에 들어가는 가장 큰 크기."""
    for size in _CARD_VALUE_SIZES:
        bold, plain = _font(size, True), _font(size, False)
        score_line = _width(bold, "1,010,000") + _width(bold, "SSS+") + 10
        const_line = _width(plain, "상수 15.5") + _width(bold, "17.00") + 10
        if max(score_line, const_line) <= _CARD_W - 2 * _CARD_PAD:
            return size
    return _CARD_VALUE_MIN_SIZE


def _short_label(column: Column) -> str:
    return column.short_label or _SHORT_LABELS.get(column.name, column.label)


def _draw_card_extra(draw: ImageDraw.ImageDraw, span: tuple[int, int, int], label: str, value: str, size: int) -> None:
    """범용 칸 한 줄: 왼쪽에 `라벨`(회색), 이어서 `값`(흰색 굵게). 넘치면 값 끝을 `…`로 줄인다(라벨은 폭 절반까지)."""
    left, right, y = span
    label_font, value_font = _font(size, False), _font(size, True)
    prefix = _ellipsize(label_font, label, (right - left) // 2) + " " if label else ""
    prefix_w = _width(label_font, prefix)
    draw.text((left, y), prefix, font=label_font, fill=_CARD_SUBTEXT)
    draw.text((left + prefix_w, y), _ellipsize(value_font, value or _EXTRA_EMPTY, right - left - prefix_w), font=value_font, fill=_TEXT)


def _draw_card(
    canvas: Image.Image, origin: tuple[int, int], number: int, table_number: int, row: Row,
    jacket: Image.Image | None, lines: _CardLines,
) -> None:
    x, y = origin
    names = lines.shown.names
    panel = _tinted_panel(row.cell(tc.DIFFICULTY).text if tc.DIFFICULTY in names else None)
    # 카드를 따로 그려 둥근 모서리로 오려 붙인다 — 재킷이 윗모서리까지 닿는다.
    background = _card_background(panel, lines.height)
    card = background.copy()
    box = (0, 0, _CARD_W, _JACKET)
    _paste_jacket(card, jacket, box)
    _draw_title_over_jacket(card, box, row.cell(tc.SONG).text, background)
    ImageDraw.Draw(card, "RGBA").line((_CARD_PAD, _JACKET, _CARD_W - 1 - _CARD_PAD, _JACKET), fill=_CARD_DIVIDER, width=2)
    mask = Image.new("L", card.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, card.width - 1, card.height - 1), radius=_CARD_RADIUS, fill=255)
    card.putalpha(ImageChops.multiply(card.getchannel("A"), mask))
    canvas.alpha_composite(card, (x, y))

    draw = ImageDraw.Draw(canvas, "RGBA")
    draw.rounded_rectangle(
        (x, y, x + _CARD_W - 1, y + lines.height - 1), radius=_CARD_RADIUS,
        outline=_outline_color(row, names), width=_LAMP_BORDER,
    )
    badge_end = _number_badge(draw, (x + _CHIP_INSET, y + _CHIP_INSET), number, table_number)
    if tc.LAMP in names:
        _draw_lamp(draw, (badge_end + 4, y + _CHIP_INSET), row)
    if tc.DIFFICULTY in names:
        _draw_difficulty(draw, (x + _CARD_W - _CHIP_INSET, y + _CHIP_INSET), row, names)
    if _is_assumed(row, names):
        _chip(draw, (x + _CARD_W - _CHIP_INSET, y + _CHIP_INSET + _fs(24)), tc.ASSUMED, _ASSUMED_CHIP, size=11, right_aligned=True)

    left, right = x + _CARD_PAD, x + _CARD_W - _CARD_PAD
    cy = y + _INFO_TOP
    value_size = _card_value_size()
    if lines.const_rating:
        const = row.cell(tc.CONST)
        if tc.CONST in names and const.text:
            draw.text((left, cy), f"상수 {const.text}", font=_font(value_size, False), fill=_CARD_SUBTEXT)
        rating = row.cell(tc.RATING)
        if tc.RATING in names and rating.filled:
            font = _font(value_size, True)
            draw.text((right - _width(font, rating.text), cy), rating.text, font=font, fill=_TEXT)
        cy += _INFO_LINE
    if lines.score_rank:
        score, rank = row.cell(tc.SCORE), row.cell(tc.RANK)
        rank_text = rank.text if tc.RANK in names and rank.filled else None
        if tc.SCORE in names and score.filled:
            draw.text((left, cy), score.text, font=_font(value_size, True), fill=_TEXT)
        elif tc.SCORE in names and score.text:
            draw.text((left, cy), score.text, font=_font(value_size, False), fill=_CARD_SUBTEXT)
        if rank_text:
            font = _font(value_size, True)
            draw.text((right - _width(font, rank_text), cy), rank_text, font=font, fill=_rank_color(rank_text))
        cy += _INFO_LINE
    for column in lines.shown.extras:
        # 이름 없이 값만 적는 칸(버전)은 카드에서도 값만 — 칸 이름이 자리를 먹어 값이 잘리지 않게.
        label = "" if column.bare else _short_label(column)
        _draw_card_extra(draw, (left, right, cy), label, row.cell(column.name).text, value_size)
        cy += _INFO_LINE


def card_columns(table: WorkTable) -> int:
    """카드 한 줄의 장수. 표 전체 크기로 정해서 쪽마다 폭이 같다. 40장 이하면 한 줄에 5장(2026-10-21 결정)."""
    if table.row_count <= _FIVE_COLUMN_MAX_ROWS:
        return min(_FIVE_COLUMNS, max(3, table.row_count))
    return min(_MAX_COLUMNS, max(3, table.row_count))


def _draw_cards(
    segments: Sequence[Segment], table: WorkTable, jackets: Mapping[str, Image.Image | None],
    profile: HeaderProfile | None, *, stale: bool, page: int, pages: int,
) -> Image.Image:
    lines = _card_lines(table)
    columns = card_columns(table)
    width = _MARGIN * 2 + columns * _CARD_W + (columns - 1) * _GAP
    bare = len(table.groups) == 1 and table.groups[0].title is None

    # 높이를 먼저 센다.
    probe = Image.new("RGBA", (width, _HEADER_PROBE_H))
    header_height = _draw_header(probe, width, table, profile, stale=stale, page=page, pages=pages)
    height = header_height
    for segment in segments:
        if not bare:
            height += _BAND_H + 12
        rows = -(-len(segment.rows) // columns)
        height += rows * (lines.height + _GAP) + 8
    height += _MARGIN - 8

    canvas = Image.new("RGBA", (width, height), _BG)
    y = _draw_header(canvas, width, table, profile, stale=stale, page=page, pages=pages)
    draw = ImageDraw.Draw(canvas)
    for segment in segments:
        if not bare:
            y = _draw_band(draw, width, y, segment, table.unit)
        for index, (number, row) in enumerate(segment.rows):
            col, line = index % columns, index // columns
            origin = (_MARGIN + col * (_CARD_W + _GAP), y + line * (lines.height + _GAP))
            _draw_card(
                canvas, origin, segment.local_number(number), number, row,
                jackets.get(row.cell(tc.SONG).text), lines,
            )
        y += -(-len(segment.rows) // columns) * (lines.height + _GAP) + 8
    return canvas


# ---------------------------------------------------------------- 목록

_LIST_W = 1240
_LIST_ROW_H = 90
_LIST_JACKET = 72  # 외곽선(4px) 안쪽에 들어가게 카드 쪽보다 조금 작다
_LIST_RADIUS = _CARD_RADIUS
_LIST_EXTRA_W = 112  # 범용 칸 하나의 너비
_LIST_TEXT_X = _MARGIN + 80 + _LIST_JACKET + 20  # 곡명이 시작하는 x
_LIST_TITLE_MIN = 260  # 곡명에 남겨야 하는 최소 너비
_LIST_STACK = ((tc.RATING, 114), (tc.LAMP, 86), (tc.RANK, 100), (tc.SCORE, 200))  # 오른쪽 끝부터 정해진 칸이 차지하는 너비


def _list_stack_left(names: frozenset[str]) -> int:
    """정해진 칸들이 오른쪽 끝에서부터 차지하고 남긴 경계 x."""
    return _LIST_W - _MARGIN - 18 - sum(width for name, width in _LIST_STACK if name in names)


def _list_extra_limit(names: frozenset[str]) -> int:
    room = _list_stack_left(names) - _LIST_TEXT_X - _LIST_TITLE_MIN
    return max(0, min(LIST_EXTRA_MAX, room // _LIST_EXTRA_W))


def _draw_list_extras(draw: ImageDraw.ImageDraw, x: int, y: int, extras: Sequence[Column], row: Row) -> None:
    """범용 칸마다 칸 하나: 위에 작은 `라벨`(회색), 아래에 `값`."""
    label_font, value_font = _font(11, False), _font(15, True)
    inner = _LIST_EXTRA_W - 14
    for index, column in enumerate(extras):
        left = x + index * _LIST_EXTRA_W
        draw.text((left, y + 16), _ellipsize(label_font, _short_label(column), inner), font=label_font, fill=_MUTED)
        value = row.cell(column.name).text or _EXTRA_EMPTY
        draw.text((left, y + 38), _ellipsize(value_font, value, inner), font=value_font, fill=_TEXT)


def _draw_list_row(
    canvas: Image.Image, y: int, number: int, table_number: int, row: Row, jacket: Image.Image | None,
    shown: Shown,
) -> None:
    names = shown.names
    # 카드와 같은 바탕(난이도 색 + 사선 무늬)을 둥근 모서리로 오려 붙이고, 램프 색(없으면 회색) 외곽선을 두른다.
    row_w, row_h = _LIST_W - 2 * _MARGIN, _LIST_ROW_H - 6
    panel = _tinted_panel(row.cell(tc.DIFFICULTY).text if tc.DIFFICULTY in names else None)
    background = _pattern_background(panel, row_w, row_h, row_w * 0.80, row_h / 2).copy()
    mask = Image.new("L", background.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, row_w - 1, row_h - 1), radius=_LIST_RADIUS, fill=255)
    background.putalpha(ImageChops.multiply(background.getchannel("A"), mask))
    canvas.alpha_composite(background, (_MARGIN, y))
    draw = ImageDraw.Draw(canvas, "RGBA")
    draw.rounded_rectangle(
        (_MARGIN, y, _MARGIN + row_w - 1, y + row_h - 1), radius=_LIST_RADIUS,
        outline=_outline_color(row, names), width=_LAMP_BORDER,
    )
    if table_number == number:
        draw.text((_MARGIN + 14, y + 26), f"#{number}", font=_font(13, True), fill=_MUTED)
    else:  # 묶음 안 번호가 크게, 표 번호는 그 아래 작게(행을 가리킬 때 쓰는 번호)
        draw.text((_MARGIN + 14, y + 14), f"#{number}", font=_font(13, True), fill=_MUTED)
        draw.text((_MARGIN + 14, y + 46), f"({table_number})", font=_font(10, False), fill=_MUTED)
    jx = _MARGIN + 80
    _paste_jacket(canvas, jacket, (jx, y + 6, jx + _LIST_JACKET, y + 6 + _LIST_JACKET))

    # 오른쪽부터 채운다: 곡 레이팅 · 램프 · 랭크 · 점수.
    right = _LIST_W - _MARGIN - 18
    if tc.RATING in names:
        rating = row.cell(tc.RATING)
        if rating.text:
            font = _font(19, True)
            draw.text((right - _width(font, rating.text), y + 20), rating.text, font=font, fill=_TEXT)
        right -= 114
    if tc.LAMP in names:
        _draw_lamp(draw, (right - 64, y + 26), row)
        right -= 86
    if tc.RANK in names:
        rank = row.cell(tc.RANK)
        if rank.filled:
            font = _font(17, True)
            draw.text((right - _width(font, rank.text), y + 22), rank.text, font=font, fill=_rank_color(rank.text))
        right -= 100
    if tc.SCORE in names:
        score = row.cell(tc.SCORE)
        font = _font(18, True) if score.filled else _font(14, False)
        if score.text:
            draw.text((right - _width(font, score.text), y + 22), score.text, font=font, fill=_TEXT if score.filled else _MUTED)
        right -= 200

    right -= len(shown.extras) * _LIST_EXTRA_W
    _draw_list_extras(draw, right, y, shown.extras, row)
    text_x = jx + _LIST_JACKET + 20
    title_font = _font(17, True)
    draw.text((text_x, y + 10), _ellipsize(title_font, row.cell(tc.SONG).text, right - text_x), font=title_font, fill=_TEXT)
    cursor = text_x
    code = row.cell(tc.DIFFICULTY)
    if tc.DIFFICULTY in names and code.filled:
        cursor = _chip(
            draw, (cursor, y + 48), _difficulty_label(row, names), _DIFFICULTY_COLORS.get(code.text, (90, 90, 110))
        ) + 10
    if _is_assumed(row, names):
        cursor = _chip(draw, (cursor, y + 48), tc.ASSUMED, _ASSUMED_CHIP) + 10
    if tc.CONST in names and row.cell(tc.CONST).text:
        draw.text((cursor, y + 51), f"상수 {row.cell(tc.CONST).text}", font=_font(13, False), fill=_MUTED)


def _draw_list(
    segments: Sequence[Segment], table: WorkTable, jackets: Mapping[str, Image.Image | None],
    profile: HeaderProfile | None, *, stale: bool, page: int, pages: int,
) -> Image.Image:
    shown = shown_columns(table)
    bare = len(table.groups) == 1 and table.groups[0].title is None
    probe = Image.new("RGBA", (_LIST_W, _HEADER_PROBE_H))
    header_height = _draw_header(probe, _LIST_W, table, profile, stale=stale, page=page, pages=pages)
    height = header_height + _MARGIN
    for segment in segments:
        height += (0 if bare else _BAND_H + 12) + len(segment.rows) * _LIST_ROW_H + 8

    canvas = Image.new("RGBA", (_LIST_W, height), _BG)
    y = _draw_header(canvas, _LIST_W, table, profile, stale=stale, page=page, pages=pages)
    draw = ImageDraw.Draw(canvas)
    for segment in segments:
        if not bare:
            y = _draw_band(draw, _LIST_W, y, segment, table.unit)
        for number, row in segment.rows:
            _draw_list_row(
                canvas, y, segment.local_number(number), number, row, jackets.get(row.cell(tc.SONG).text), shown
            )
            y += _LIST_ROW_H
        y += 8
    return canvas


# ---------------------------------------------------------------- 공개 함수

def render_pages(
    table: WorkTable,
    *,
    layout: Layout,
    jackets: Mapping[str, bytes | None],
    profile: HeaderProfile | None = None,
    stale: bool = False,
) -> list[tuple[str, bytes]]:
    """표를 그림으로 그려 (파일 이름, PNG 바이트) 목록으로 돌려준다. 쪽 상한을 넘으면 여러 장이다.
    `jackets`는 곡 제목 → 재킷 그림 바이트(받기 실패·없음은 None 또는 빠짐 → 빈 사각형)."""
    check_extras(table, layout)
    check_pages(table, layout)
    pages = _split(table, layout)
    opened = {title: _open(data) for title, data in jackets.items()}
    draw_page = _draw_cards if layout == "card" else _draw_list
    stem = table_file_name(table).removesuffix(".txt")
    files: list[tuple[str, bytes]] = []
    for index, segments in enumerate(pages, start=1):
        image = draw_page(segments, table, opened, profile, stale=stale, page=index, pages=len(pages))
        buffer = io.BytesIO()
        final = image.convert("RGB")
        if layout == "card" and CARD_OUTPUT_SCALE != 1:
            final = final.resize(
                (round(final.width * CARD_OUTPUT_SCALE), round(final.height * CARD_OUTPUT_SCALE)), Image.Resampling.LANCZOS
            )
        final.save(buffer, format="PNG", optimize=True)
        name = f"{stem}.png" if len(pages) == 1 else f"{stem}_{index}.png"
        files.append((name, buffer.getvalue()))
    return files
