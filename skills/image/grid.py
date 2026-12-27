# skills/image/grid.py
"""유니·아르케아 스타일이 같이 쓰는 배치: 한 줄에 몇 장인지, 카드가 어디에 놓이는지, 쪽을 어떤 순서로 채우는지.

모양은 모른다. 스타일이 `Page`에 그리는 함수를 넘기면 그 자리에 부른다. 좌표는 완성 그림 기준이다."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL import Image

    from skills.image.view import Card, Fields, Head, Section

MARGIN = 48
GAP = 16
WIDTH = 2240  # 레이팅표 너비
SECTION_H = 76  # 묶음 이름 줄
HERO_H = 246
ROW_H = 84
ROW_GAP = 14
LIST_EXTRA_W = 176
CARD_W_DEFAULT = 224
_CARD_W = {"arcaea": 254}  # 소수점 아래가 긴 곡 레이팅이 들어가게 넓다
_FEW_CARDS = 18  # 이 수까지는 한 줄에 6장
_TWO_COLUMN_W = 1064
_ONE_COLUMN_W = 1384
_ONE_COLUMN_EXTRAS = 2  # 한 단에서 이 수를 넘는 범용 칸은 그만큼 줄을 넓혀 제목 자리를 지킨다
_ONE_COLUMN_ROWS = 20  # 목록이 이 수를 넘고 범용 칸이 없으면 두 단


@dataclass(frozen=True, slots=True)
class RatingLayout:
    """레이팅표 배치. `frames`는 묶음마다 (큰 카드 수, 그 줄에 같이 놓는 작은 카드 수)."""

    columns: int
    frames: tuple[tuple[int, int], tuple[int, int]]
    continuous: bool = False  # 두 묶음이 한 틀을 나눈 것이라 번호를 이어서 센다(상위 10 → 하위 40은 11번부터)


# 묶음 크기(30+20·35+15·10+40)가 빈칸 없이 떨어지게 게임마다 줄 수를 맞췄다.
_LAYOUTS = {
    "chunithm": RatingLayout(9, ((3, 0), (2, 0))),
    "maimai": RatingLayout(10, ((3, 2), (2, 3))),
    "arcaea": RatingLayout(8, ((2, 0), (0, 0)), continuous=True),
}


def layout_for(game: str) -> RatingLayout:
    return _LAYOUTS.get(game, _LAYOUTS["chunithm"])


def card_columns(rows: int, game: str) -> int:
    """카드 한 줄의 장수. 표 전체 크기로 정해서 쪽마다 폭이 같다."""
    if rows <= _FEW_CARDS:
        return 6
    return 8 if game in _CARD_W else 9


def list_columns(rows: int, extras: int) -> int:
    """목록의 단 수. 범용 칸이 있거나 곡이 적으면 한 단."""
    return 2 if rows > _ONE_COLUMN_ROWS and not extras else 1


@dataclass(frozen=True, slots=True)
class Slot:
    """레이팅표에서 카드 한 장의 자리(묶음의 왼쪽 위가 0, 0). `extra_h`는 큰 카드 아래에 붙는 범용 칸의 높이."""

    x: float
    y: float
    w: float
    h: float
    hero: bool = False
    extra_h: float = 0


def _numbered(section: Section, layout: RatingLayout) -> Section:
    if not layout.continuous:
        return section
    return replace(section, cards=tuple(replace(card, number=card.table_number) for card in section.cards))


def _has_lamps(sections: Sequence[Section]) -> bool:
    return any(card.lamp is not None for section in sections for card in section.cards)


def _grouped(sections: Sequence[Section]) -> bool:
    return any(section.title is not None for section in sections) or len(sections) > 1


def _rows_height(section: Section, columns: int) -> int:
    return -(-len(section.cards) // columns) * (ROW_H + ROW_GAP) - ROW_GAP


@dataclass(frozen=True, slots=True, kw_only=True)
class Page:
    """스타일 하나가 정하는 크기와 그리는 함수. 그리는 함수의 좌표는 왼쪽 위 (x, y)다."""

    head_h: int
    rating_head_h: int
    section_gap: int
    hero_extra_h: int  # 큰 카드에서 범용 칸을 한 줄에 나란히 적는 자리
    card_height: Callable[[float, Fields], float]
    extras_height: Callable[[int], int]
    background: Callable[[int, int, bool], Image.Image]  # (너비, 높이, 레이팅표인가)
    head: Callable[[Image.Image, Head], None]
    rating_head: Callable[[Image.Image, Head, Sequence[Section]], None]
    section: Callable[[Image.Image, float, Section, int], None]
    rating_section: Callable[[Image.Image, float, Section, int], None]
    card: Callable[[Image.Image, Card, float, float, float, Fields], None]
    hero: Callable[[Image.Image, Card, Slot, float, float, int], None]  # 마지막은 범용 칸을 나눠 적을 줄 수
    empty: Callable[[Image.Image, Slot, float, float], None]
    row: Callable[[Image.Image, Card, float, float, float, Fields, bool], None]  # 마지막은 표에 램프가 있는가
    finish: Callable[[Image.Image], Image.Image]

    def slots(self, frame: tuple[int, int], columns: int, count: int, fields: Fields) -> list[Slot]:
        heroes, beside = frame
        card_w = (WIDTH - 2 * MARGIN - GAP * (columns - 1)) / columns
        step, height = card_w + GAP, self.card_height(card_w, fields)
        slots: list[Slot] = []
        y = 0.0
        if heroes:
            # 옆에 작은 카드가 있으면 높이를 맞추고, 없으면 범용 칸을 한 줄에 나란히 쓴다
            extra_h = self.extras_height(fields.extras) if beside else self.hero_extra_h if fields.extras else 0
            hero_h = height if beside else HERO_H + extra_h
            hero_w = ((columns - beside) * step - GAP * heroes) / heroes
            slots += [Slot(i * (hero_w + GAP), 0, hero_w, hero_h, True, extra_h) for i in range(heroes)]
            slots += [Slot((columns - beside + i) * step, 0, card_w, height) for i in range(beside)]
            y = hero_h + GAP
        slots += [
            Slot(i % columns * step, y + i // columns * (height + GAP), card_w, height) for i in range(max(0, count - len(slots)))
        ]
        return slots[:count]

    def _draw_rows(
        self, image: Image.Image, section: Section, fields: Fields, y: float, width: float, columns: int, lamps: bool
    ) -> None:
        """행을 단마다 위에서 아래로 채운다."""
        lines = -(-len(section.cards) // columns)
        for i, card in enumerate(section.cards):
            x = MARGIN + i // lines * (width + GAP)
            self.row(image, card, x, y + i % lines * (ROW_H + ROW_GAP), width, fields, lamps)

    def _ordinary(
        self, head: Head, sections: Sequence[Section], width: int, block: Callable[[Section], float],
        draw: Callable[[Image.Image, Section, float], None],
    ) -> Image.Image:
        """보통 표: 머리말 아래에 묶음을 차례로. `block`은 묶음의 높이, `draw`는 그 자리에 그리는 함수."""
        line = SECTION_H if _grouped(sections) else 0
        height = 2 * MARGIN + self.head_h + sum(line + block(section) for section in sections) + self.section_gap * (len(sections) - 1)
        image = self.background(width, math.ceil(height), False)
        self.head(image, head)
        y: float = MARGIN + self.head_h
        for index, section in enumerate(sections):
            if line:
                self.section(image, y, section, index)
            draw(image, section, y + line)
            y += line + block(section) + self.section_gap
        return self.finish(image)

    def draw_cards(self, head: Head, sections: Sequence[Section], fields: Fields, rows: int) -> Image.Image:
        columns, card_w = card_columns(rows, head.game), _CARD_W.get(head.game, CARD_W_DEFAULT)
        height = self.card_height(card_w, fields)

        def draw(image: Image.Image, section: Section, y: float) -> None:
            for i, card in enumerate(section.cards):
                self.card(image, card, MARGIN + i % columns * (card_w + GAP), y + i // columns * (height + GAP), card_w, fields)

        return self._ordinary(
            head, sections, 2 * MARGIN + columns * (card_w + GAP) - GAP,
            lambda section: -(-len(section.cards) // columns) * (height + GAP) - GAP, draw,
        )

    def draw_list(self, head: Head, sections: Sequence[Section], fields: Fields, rows: int) -> Image.Image:
        columns, lamps = list_columns(rows, fields.extras), _has_lamps(sections)
        row_w = _TWO_COLUMN_W if columns == 2 else _ONE_COLUMN_W + LIST_EXTRA_W * max(0, fields.extras - _ONE_COLUMN_EXTRAS)
        return self._ordinary(
            head, sections, 2 * MARGIN + columns * (row_w + GAP) - GAP, lambda section: _rows_height(section, columns),
            lambda image, section, y: self._draw_rows(image, section, fields, y, row_w, columns, lamps),
        )

    def draw_rating_cards(self, head: Head, sections: Sequence[Section], fields: Fields, rows: int) -> Image.Image:
        """레이팅표 카드형: 묶음마다 큰 카드 몇 장과 작은 카드."""
        del rows
        layout = layout_for(head.game)
        blocks: list[tuple[Section, tuple[int, int], list[Slot], float]] = []
        for index, section in enumerate(sections):
            second = index > 0 or (len(sections) == 1 and (section.title or "").startswith("신곡"))
            frame = layout.frames[second]
            slots = self.slots(frame, layout.columns, max(section.slots, len(section.cards)), fields)
            blocks.append((_numbered(section, layout), frame, slots, max(slot.y + slot.h for slot in slots)))
        height = 2 * MARGIN + self.rating_head_h + sum(SECTION_H + block[3] for block in blocks) + self.section_gap * (len(blocks) - 1)
        image = self.background(WIDTH, math.ceil(height), True)
        self.rating_head(image, head, sections)
        y: float = MARGIN + self.rating_head_h
        for index, (section, frame, slots, block) in enumerate(blocks):
            self.rating_section(image, y, section, index)
            y += SECTION_H
            for i, slot in enumerate(slots):
                x, top = MARGIN + slot.x, y + slot.y
                if i >= len(section.cards):
                    self.empty(image, slot, x, top)
                elif slot.hero:
                    self.hero(image, section.cards[i], slot, x, top, -(-fields.extras // 2) if frame[1] else 1)
                else:
                    self.card(image, section.cards[i], x, top, slot.w, fields)
            y += block + self.section_gap
        return self.finish(image)

    def draw_rating_list(self, head: Head, sections: Sequence[Section], fields: Fields, rows: int) -> Image.Image:
        """레이팅표 목록형: 묶음마다 이름 줄과 두 단."""
        del rows
        layout, lamps = layout_for(head.game), _has_lamps(sections)
        row_w = _TWO_COLUMN_W + LIST_EXTRA_W * fields.extras
        height = (
            2 * MARGIN + self.rating_head_h + sum(SECTION_H + _rows_height(section, 2) for section in sections)
            + self.section_gap * (len(sections) - 1)
        )
        image = self.background(2 * MARGIN + 2 * row_w + GAP, height, True)
        self.rating_head(image, head, sections)
        y: float = MARGIN + self.rating_head_h
        for index, section in enumerate(sections):
            self.rating_section(image, y, section, index)
            self._draw_rows(image, _numbered(section, layout), fields, y + SECTION_H, row_w, 2, lamps)
            y += SECTION_H + _rows_height(section, 2) + self.section_gap
        return self.finish(image)
