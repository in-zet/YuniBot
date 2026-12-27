# skills/image/render.py
"""작업 표를 그림으로 만든다. 입출력(그림 받기·DB)은 하지 않는다 — skill.py가 받아 둔 그림 바이트를 넘긴다.

이 파일은 표를 읽어 그릴 내용(`view.py`)으로 옮기고 쪽을 나눈다. 실제 그리기는 스타일 게임마다 파일 하나(`style_yuni.py` 등)다.
묶음·표지·정렬·요약은 표가 가진 그대로 그리고, 행 번호는 글자 출력과 같은 번호를 찍는다. 그릴 칸은 글자 출력에 보이는 칸과
같다(`visible_columns`). 곡 칸은 숨겨도 그린다(카드의 틀). 상수·곡 레이팅·점수·랭크·난이도·램프는 정해진 자리에, 그 밖의
보이는 칸(노트 수·작곡가·어택 수 등)은 범용 칸으로 그린다. 글자는 셀의 보일 글자를 그대로 쓴다."""

from __future__ import annotations

import io
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from PIL import Image

from core.message_split import MAX_ATTACHMENTS
from core.sibling import load_sibling
from core.tables import (
    Column,
    Row,
    TableError,
    WorkTable,
    table_file_name,
    visible_columns,
)
from core.tool_types import DEFAULT_GAME
from services.game import table_columns as tc

Layout = Literal["card", "list"]

view = load_sibling(__file__, "view", prefix="image")
# 스타일 게임 → 그리는 모듈. 모듈은 `draw_cards`·`draw_list`·`draw_rating_cards`·`draw_rating_list`와
# `card_columns`·`list_columns`를 갖는다. 스타일을 더하려면 파일 하나를 만들어 여기에 적는다.
DEFAULT_STYLE = "yuni"
STYLES = {name: load_sibling(__file__, f"style_{name}", prefix="image") for name in ("yuni", "maimai", "arcaea")}

CARD_PAGE_ROWS = 8  # 카드 그림 한 장의 최대 줄 수(개수가 아니라 줄로 센다, 2026-10-21 결정)
LIST_PAGE_ROWS = 30  # 목록 그림 한 장의 최대 줄 수(두 단이면 한 줄에 두 곡)

_LAMP_LABELS = {
    "AJC": "AJC", "ALL JUSTICE": "AJ", "FULL COMBO": "FC",
    "AP+": "AP+", "AP": "AP", "FC+": "FC+", "FC": "FC",  # maimai 콤보 램프(조회 키가 비면 FC만 칩이 빠진다)
    "PURE MEMORY": "PM", "FULL RECALL": "FR",  # Arcaea
}
_MAX_LAMP = "MAX"  # Arcaea 이론치(점수가 10,000,000 + 노트 수)


def _open(data: bytes | None) -> Image.Image | None:
    if data is None:
        return None
    try:
        with Image.open(io.BytesIO(data)) as image:
            return image.convert("RGBA")
    except (OSError, ValueError):
        return None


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
    """머리말에 그릴 플레이어 정보. 모르는 것은 None. `version`은 표를 만든 때의 가동 버전,
    `synced_on`은 마지막 동기화 날짜(둘 다 레이팅표에만 쓴다)."""

    nickname: str | None = None
    level: int | None = None
    character: bytes | None = None
    frame: bytes | None = None
    version: str | None = None
    synced_on: date | None = None


_NICKNAME_KEY = "닉네임"
_LEVEL_KEY = "레벨"
_RATING_KEYS = ("레이팅", "포텐셜")  # 요약에서 최종 값을 담는 칸 이름(Arcaea는 포텐셜)


def header_rating(table: WorkTable) -> str | None:
    """표 요약의 최종 레이팅 — 레이팅표(요약에 `레이팅`이 있는 표)에만 있다."""
    return next((value for key in _RATING_KEYS if (value := table.summary.get(key)) is not None), None)


def _head(table: WorkTable, profile: HeaderProfile, *, stale: bool, page: int, pages: int) -> Any:
    """닉네임·레벨·최종 레이팅은 요약에서 꺼내 따로 그리고, 나머지 요약은 그대로 남긴다."""
    summary = dict(table.summary)
    nickname = summary.pop(_NICKNAME_KEY, None) or profile.nickname
    level = summary.pop(_LEVEL_KEY, None)
    if profile.level is not None:
        level = str(profile.level)
    rating = header_rating(table)
    for key in _RATING_KEYS:
        summary.pop(key, None)
    return view.Head(
        game=table.game or DEFAULT_GAME, title=table.steps[0] if table.steps else "표", steps=table.steps[1:],
        count=f"{table.row_count}{table.unit}", summary=tuple(f"{key} {value}" for key, value in summary.items()),
        nickname=nickname, level=f"Lv.{level}" if level else None,
        character=_open(profile.character), frame=_open(profile.frame),
        version=profile.version if rating is not None else None,
        synced_on=profile.synced_on if rating is not None else None,
        rating=rating, stale=stale, page=page, pages=pages,
    )


# ---------------------------------------------------------------- 그릴 칸

# 전용 자리와 서식이 있는 칸. 이 밖에 보이는 칸은 범용 칸이다.
_SLOT_COLUMNS = frozenset(
    {tc.SONG, tc.CHART_TYPE, tc.DIFFICULTY, tc.LAMP, tc.CONST, tc.RATING, tc.SCORE, tc.RANK, tc.ASSUMED}
)
EXTRA_MAX = 4  # 카드·목록에 더할 수 있는 범용 칸 수(2026-10-22 결정)
# 그림에서만 줄여 쓰는 범용 칸 라벨(2026-10-22). 글자 출력과 `table_query columns`의 칸 이름은 그대로다.
_SHORT_LABELS = {tc.ARTIST: "作"}
_EMPTY_RATING = "—"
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
    if len(shown.extras) <= EXTRA_MAX:
        return
    labels = "·".join(column.label for column in shown.extras)
    raise TableError(
        f"그림에 넣을 수 있는 칸이 모자라다. {'카드' if layout == 'card' else '목록'}은 곡·난이도·상수·점수 같은 정해진 칸 외에 "
        f"{EXTRA_MAX}칸까지 그릴 수 있는데 지금 {len(shown.extras)}칸({labels})이다. "
        "`table_query`의 `columns`로 보일 칸을 줄인 뒤 다시 그려라."
    )


def _short_label(column: Column) -> str:
    return column.short_label or _SHORT_LABELS.get(column.name, column.label)


def _fields(shown: Shown) -> Any:
    return view.Fields(
        chart=bool(shown.names & {tc.DIFFICULTY, tc.CONST, tc.RATING}), rating=tc.RATING in shown.names,
        score=bool(shown.names & {tc.SCORE, tc.RANK}), extras=len(shown.extras),
    )


def _card(row: Row, number: int, table_number: int, shown: Shown, jacket: Image.Image | None, *, maxed: bool) -> Any:
    def filled(name: str) -> str | None:
        return row.cell(name).text if name in shown.names and name in row.cells and row.cell(name).filled else None

    no_record = None
    if tc.SCORE in shown.names and tc.SCORE in row.cells and not row.cell(tc.SCORE).filled:
        no_record = row.cell(tc.SCORE).text or None
    rating = filled(tc.RATING)
    if rating is None and tc.RATING in shown.names and no_record is None:
        rating = _EMPTY_RATING  # 상수가 없는 채보(WORLD'S END·宴)
    lamp = _LAMP_LABELS.get(filled(tc.LAMP) or "")
    return view.Card(
        number=number, table_number=table_number, title=row.cell(tc.SONG).text, jacket=jacket,
        code=filled(tc.DIFFICULTY), kind=filled(tc.CHART_TYPE), const=filled(tc.CONST), rating=rating,
        score=filled(tc.SCORE), rank=filled(tc.RANK), lamp=_MAX_LAMP if maxed and lamp is not None else lamp,
        no_record=no_record, assumed=filled(tc.ASSUMED) is not None,
        # 이름 없이 값만 적는 칸(버전)은 그림에서도 값만 — 칸 이름이 자리를 먹어 값이 잘리지 않게.
        extras=tuple(
            ("" if column.bare else _short_label(column), row.cell(column.name).text or _EXTRA_EMPTY)
            for column in shown.extras
        ),
    )


def _sections(
    segments: list[Segment], shown: Shown, jackets: Mapping[str, Image.Image | None], maxed: Collection[int],
    *, rating_table: bool,
) -> list[Any]:
    sections: list[Any] = []
    for segment in segments:
        frame = re.search(r"(\d+)$", segment.title or "") if rating_table else None
        sections.append(view.Section(
            title=segment.title, total=segment.total, summary=segment.summary, continued=segment.continued,
            slots=int(frame.group(1)) if frame is not None else 0,
            cards=tuple(
                _card(row, segment.local_number(number), number, shown, jackets.get(row.cell(tc.SONG).text), maxed=number in maxed)
                for number, row in segment.rows
            ),
        ))
    return sections


_RATING_GROUPS_MAX = 2  # 레이팅표 배치는 베스트·신곡(또는 상위·하위) 두 묶음까지
_RATING_ROWS_MAX = 60


def is_rating_layout(table: WorkTable) -> bool:
    """왼쪽 판과 큰 카드가 있는 레이팅표 배치로 그릴 표인가. 최종 레이팅이 요약에 있고 묶음이 둘까지인 표만이다
    (거르거나 묶음을 푼 표는 요약이 지워져 보통 배치가 된다)."""
    return (
        header_rating(table) is not None and 0 < len(table.groups) <= _RATING_GROUPS_MAX
        and table.row_count <= _RATING_ROWS_MAX
    )


def _split(table: WorkTable, layout: Layout, style: str) -> list[list[Segment]]:
    if is_rating_layout(table):
        return split_pages(table, _RATING_ROWS_MAX)
    module = STYLES[style]
    if layout == "card":
        return split_pages(table, CARD_PAGE_ROWS, module.card_columns(table.row_count, table.game or DEFAULT_GAME))
    return split_pages(table, LIST_PAGE_ROWS, module.list_columns(table.row_count, len(shown_columns(table).extras)))


def check_pages(table: WorkTable, layout: Layout, style: str = DEFAULT_STYLE) -> None:
    """그림이 한 메시지에 붙일 수 있는 장 수(`MAX_ATTACHMENTS`)를 넘으면 그리기 전에 오류로 돌려준다.
    넘는 채로 보내면 디스코드가 답을 통째로 거절한다(실기 2026-10-24: 402행 목록 14장)."""
    count = len(_split(table, layout, style))
    if count <= MAX_ATTACHMENTS:
        return
    raise TableError(
        f"{'카드' if layout == 'card' else '목록'} 그림이 {count}장 나온다. 한 번에 {MAX_ATTACHMENTS}장까지만 보낼 수 있다. "
        "`table_query`로 표를 거르거나 나눠서 불러라. 모두 보여 달라는 말이면 그림 대신 글자 표(첨부 파일)로 주겠다고 말해라."
    )


# ---------------------------------------------------------------- 공개 함수

def _encode(image: Image.Image, stem: str, *, many: bool) -> tuple[str, bytes]:
    """한 장이면 PNG. 여러 장이면 JPEG다 — PNG는 한 장이 5MB를 넘어, 아홉 장을 한 메시지에 붙이면 디스코드 상한에 걸린다."""
    buffer = io.BytesIO()
    if many:
        image.save(buffer, format="JPEG", quality=90, subsampling=0, optimize=True)
        return f"{stem}.jpg", buffer.getvalue()
    image.save(buffer, format="PNG")
    return f"{stem}.png", buffer.getvalue()


def render_pages(
    table: WorkTable,
    *,
    layout: Layout,
    jackets: Mapping[str, bytes | None],
    profile: HeaderProfile | None = None,
    stale: bool = False,
    style: str = DEFAULT_STYLE,
    maxed: Collection[int] = frozenset(),
) -> list[tuple[str, bytes]]:
    """표를 그림으로 그려 (파일 이름, 그림 바이트) 목록으로 돌려준다. 쪽 상한을 넘으면 여러 장이다.
    `jackets`는 곡 제목 → 재킷 그림 바이트(받기 실패·없음은 None 또는 빠짐 → 기본 재킷), `maxed`는 이론치인 행의 표 번호."""
    check_extras(table, layout)
    check_pages(table, layout, style)
    module = STYLES[style]
    pages = _split(table, layout, style)
    opened = {title: _open(data) for title, data in jackets.items()}
    shown = shown_columns(table)
    fields = _fields(shown)
    rating_table = is_rating_layout(table)
    if rating_table:
        draw = module.draw_rating_cards if layout == "card" else module.draw_rating_list
    else:
        draw = module.draw_cards if layout == "card" else module.draw_list
    stem = table_file_name(table).removesuffix(".txt")
    files: list[tuple[str, bytes]] = []
    for index, segments in enumerate(pages, start=1):
        head = _head(table, profile or HeaderProfile(), stale=stale, page=index, pages=len(pages))
        image: Image.Image = draw(head, _sections(segments, shown, opened, maxed, rating_table=rating_table), fields, table.row_count)
        files.append(_encode(image, stem if len(pages) == 1 else f"{stem}_{index}", many=len(pages) > 1))
    return files
