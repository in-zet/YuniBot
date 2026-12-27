from __future__ import annotations

import importlib.util
import io
import sys
from dataclasses import replace
from datetime import date
from itertools import pairwise
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from PIL import Image

from core.tables import (
    EMPTY_CELL,
    Cell,
    TableBuilder,
    TableError,
    WorkTable,
    cell,
)
from services.game import table_columns as tc
from services.game.registry import profile_for

_RENDER_PY = Path(__file__).parent.parent / "render.py"


def _load_render() -> ModuleType:
    spec = importlib.util.spec_from_file_location("_chunithm_image_render_under_test", _RENDER_PY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


render = _load_render()
style = render.STYLES["maimai"]
yuni = render.STYLES["yuni"]
arcaea = render.STYLES["arcaea"]
look = style.look


def _png(color: str = "red", size: tuple[int, int] = (190, 190)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def _chart_table(count: int, *, groups: tuple[int, ...] | None = None, scores: bool = True) -> WorkTable:
    names = [tc.SONG, tc.DIFFICULTY, tc.CONST]
    if scores:
        names += [tc.SCORE, tc.RANK, tc.LAMP, tc.RATING]
    builder = TableBuilder(subject=None, unit="채보")
    tc.add_columns(builder, *names)
    builder.step("테스트 표")
    sizes = groups or (count,)
    index = 0
    for group_index, size in enumerate(sizes):
        if groups:
            builder.group(f"묶음{group_index + 1}", summary={"평균": "15.00"})
        for _ in range(size):
            cells: dict[str, Cell] = {
                tc.SONG: tc.song_cell(f"곡 {index}"),
                tc.DIFFICULTY: tc.difficulty_cell("MAS"),
                tc.CONST: tc.const_cell(15.0),
            }
            if scores:
                cells[tc.SCORE] = tc.score_cell(1_007_500)
                cells[tc.RANK] = tc.rank_cell("SSS", {"SSS": 1_007_500})
                cells[tc.LAMP] = tc.lamp_cell("ALL JUSTICE")
                cells[tc.RATING] = cell(16.0, "16.00")
            builder.row(tc.chart_ref(f"곡 {index}", "MAS"), cells)
            index += 1
    return builder.build()


def _size(png: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(png)) as image:
        assert image.format == "PNG"
        return image.size


def _numbers(table: WorkTable, pages: list[list[Any]]) -> list[list[int]]:
    return [[number for segment in page for number, _ in segment.rows] for page in pages]


def test_split_pages_cuts_at_group_boundaries() -> None:
    table = _chart_table(0, groups=(30, 30, 10))

    pages = render.split_pages(table, 50)

    assert [[(s.title, len(s.rows)) for s in page] for page in pages] == [
        [("묶음1", 30)],
        [("묶음2", 30), ("묶음3", 10)],
    ]


def test_split_pages_cuts_inside_group_larger_than_limit() -> None:
    table = _chart_table(120)

    pages = render.split_pages(table, 50)

    assert [sum(len(s.rows) for s in page) for page in pages] == [50, 50, 20]
    assert [page[0].continued for page in pages] == [False, True, True]
    assert _numbers(table, pages) == [list(range(1, 51)), list(range(51, 101)), list(range(101, 121))]


def test_split_pages_numbers_match_table_numbers() -> None:
    table = _chart_table(0, groups=(5, 5))
    pages = render.split_pages(table, 5)
    assert _numbers(table, pages) == [[1, 2, 3, 4, 5], [6, 7, 8, 9, 10]]
    assert [n for n, _ in table.numbered_rows()] == list(range(1, 11))


def test_split_pages_counts_grid_lines_not_cards() -> None:
    table = _chart_table(0, groups=(10, 3))  # 8열: 묶음1 2줄, 묶음2 1줄

    assert [[len(s.rows) for s in page] for page in render.split_pages(table, 2, 8)] == [[10], [3]]
    assert [[len(s.rows) for s in page] for page in render.split_pages(table, 3, 8)] == [[10, 3]]


def test_split_pages_cuts_big_group_by_lines() -> None:
    pages = render.split_pages(_chart_table(200), 8, 10)

    assert [sum(len(s.rows) for s in page) for page in pages] == [80, 80, 40]


def test_missing_and_broken_jackets_draw_placeholders() -> None:
    table = _chart_table(3)
    jackets = {"곡 0": None, "곡 1": b"not an image"}  # 곡 2는 아예 없다

    for layout in ("card", "list"):
        files = render.render_pages(table, layout=layout, jackets=jackets)
        assert len(files) == 1


def test_song_level_rows_draw_title_only() -> None:
    builder = TableBuilder(subject=None, unit="곡")
    tc.add_columns(builder, tc.SONG, tc.DIFFICULTY, tc.ARTIST, tc.VERSION)
    builder.row(
        tc.song_ref("곡 A"),
        {tc.SONG: tc.song_cell("곡 A"), tc.DIFFICULTY: EMPTY_CELL,
         tc.ARTIST: tc.text_cell("누군가"), tc.VERSION: tc.text_cell("LUMINOUS")},
    )
    table = builder.build()

    for layout in ("card", "list"):
        files = render.render_pages(table, layout=layout, jackets={"곡 A": _png()})
        assert len(files) == 1


@pytest.mark.parametrize("layout", ["card", "list"])
def test_table_without_score_columns_renders(layout: str) -> None:
    files = render.render_pages(_chart_table(5, scores=False), layout=layout, jackets={})
    assert len(files) == 1


def test_local_number_restarts_per_group_and_keeps_table_number() -> None:
    table = _chart_table(0, groups=(3, 2))

    pages = render.split_pages(table, 50)

    segments = [segment for page in pages for segment in page]
    assert [segment.first_number for segment in segments] == [1, 4]
    assert [[segment.local_number(number) for number, _ in segment.rows] for segment in segments] == [[1, 2, 3], [1, 2]]
    assert [[number for number, _ in segment.rows] for segment in segments] == [[1, 2, 3], [4, 5]]


def test_local_number_continues_in_split_chunk_of_one_group() -> None:
    table = _chart_table(0, groups=(5, 4))

    segments = [segment for page in render.split_pages(table, 3) for segment in page]

    second_group = [segment for segment in segments if segment.title == "묶음2"]
    assert [[segment.local_number(number) for number, _ in segment.rows] for segment in second_group] == [[1, 2, 3], [4]]
    assert all(segment.first_number == 6 for segment in second_group)


@pytest.mark.parametrize("layout", ["card", "list"])
def test_grouped_table_renders_with_local_numbers(layout: str) -> None:
    files = render.render_pages(_chart_table(0, groups=(3, 2)), layout=layout, jackets={})
    assert len(files) == 1


@pytest.mark.parametrize(
    "rating,name",
    [("0.00", "초록"), ("3.99", "초록"), ("4.00", "주황"), ("6.99", "주황"), ("7.00", "빨강"), ("10.00", "자주"),
     ("11.99", "자주"), ("12.00", "동"), ("13.24", "동"), ("13.25", "은"), ("14.49", "은"), ("14.50", "금"),
     ("15.24", "금"), ("15.25", "백금"), ("15.99", "백금"), ("16.00", "무지개"), ("16.99", "무지개"),
     ("17.00", "극무지개"), ("17.0024", "극무지개")],
)
def test_rating_tier_names_follow_chunithm_table(rating: str, name: str) -> None:
    tier = look.rating_tier(rating)

    assert tier is not None and tier[0] == name
    assert (tier[1] is None) == name.endswith("무지개")


def test_rating_tier_is_none_for_non_numbers() -> None:
    assert look.rating_tier("-") is None
    assert look.rating_tier("") is None


@pytest.mark.parametrize(
    "rating,name",
    [("0", "하양"), ("999", "하양"), ("1000", "파랑"), ("2000", "초록"), ("4000", "노랑"), ("7000", "빨강"),
     ("8564", "빨강"), ("10000", "보라"), ("12000", "동"), ("13000", "은"), ("14000", "금"), ("14499", "금"),
     ("14500", "백금"), ("14999", "백금"), ("15000", "무지개"), ("15999", "무지개"), ("16000", "극무지개"),
     ("16750", "극무지개")],
)
def test_maimai_rating_tier_names(rating: str, name: str) -> None:
    tier = look.rating_tier(rating, "maimai")

    assert tier is not None and tier[0] == name
    assert (tier[1] is None) == name.endswith("무지개")


def test_rating_tier_is_none_for_a_game_without_a_known_table() -> None:
    assert look.rating_tier("8564", "unknown") is None


@pytest.mark.parametrize(
    "rating,expected",
    [("17.0024", ("17.00", "24")), ("16.52", ("16.52", "")), ("16.5", ("16.5", "")), ("17.001", ("17.001", "")),
     ("17", ("17", "")), ("-", ("-", "")), ("1.2x34", ("1.2x34", ""))],
)
def test_split_rating_cuts_after_two_decimals(rating: str, expected: tuple[str, str]) -> None:
    assert look.split_rating(rating) == expected


# ---------------------------------------------------------------- 그릴 칸(보이는 칸을 따른다, 2026-10-22)

_NOTES = "노트 수"
_ARTIST = "작곡가"


def _extras_table(
    names: tuple[str, ...], *, hidden: tuple[str, ...] = (), count: int = 2, values: dict[str, str] | None = None
) -> WorkTable:
    """곡·난이도·상수 + `names`(공통 칸 이름)를 가진 표. `hidden`은 글자 출력에서 숨긴다."""
    columns = (tc.SONG, tc.DIFFICULTY, tc.CONST, *names)
    builder = TableBuilder(subject=None, unit="채보")
    tc.add_columns(builder, *columns, hidden_in_text=hidden)
    values = values or {}
    for index in range(count):
        cells: dict[str, Cell] = {
            tc.SONG: tc.song_cell(f"곡 {index}"),
            tc.DIFFICULTY: tc.difficulty_cell("MAS"),
            tc.CONST: tc.const_cell(15.0),
            tc.NOTE_COUNT: tc.note_count_cell(1519),
            tc.ARTIST: tc.text_cell(values.get(tc.ARTIST, "작곡가 A")),
            tc.VERSION: tc.text_cell("LUMINOUS"),
            tc.LEVEL: tc.level_cell("15"),
            tc.SCORE: tc.score_cell(1_007_500),
            tc.RANK: tc.rank_cell("SSS", {"SSS": 1_007_500}),
            tc.LAMP: tc.lamp_cell("ALL JUSTICE"),
            tc.RATING: cell(16.0, "16.00"),
            tc.SONG_RAW_NAME: tc.text_cell(values.get(tc.SONG_RAW_NAME, "원문 A")),
        }
        builder.row(tc.chart_ref(f"곡 {index}", "MAS"), {name: cells.get(name, EMPTY_CELL) for name in columns})
    return builder.build()


def _height(table: WorkTable, layout: str) -> int:
    ((_, data),) = render.render_pages(table, layout=layout, jackets={})
    return _size(data)[1]


def test_shown_columns_follow_visible_columns_and_always_keep_song() -> None:
    table = _extras_table((_NOTES, _ARTIST, tc.LAMP), hidden=(tc.SONG, tc.LAMP, _ARTIST))

    shown = render.shown_columns(table)

    assert tc.SONG in shown.names  # 곡은 숨겨도 그린다(카드의 틀)
    assert tc.LAMP not in shown.names
    assert [column.label for column in shown.extras] == [_NOTES]
    assert render.drawn_labels(table) == ["곡", "난이도", "상수", "노트 수"]


def test_extras_keep_table_column_order() -> None:
    table = _extras_table((_ARTIST, _NOTES))

    assert [column.label for column in render.shown_columns(table).extras] == [_ARTIST, _NOTES]


def test_extra_column_with_no_text_in_any_row_is_not_drawn() -> None:
    table = _extras_table((_NOTES, tc.SONG_RAW_NAME))
    blank = replace(
        table,
        groups=tuple(
            replace(g, rows=tuple(replace(r, cells={**r.cells, tc.SONG_RAW_NAME: EMPTY_CELL}) for r in g.rows))
            for g in table.groups
        ),
    )

    assert [column.label for column in render.shown_columns(blank).extras] == [_NOTES]
    assert tc.SONG_RAW_NAME not in render.drawn_labels(blank)
    assert _height(blank, "card") == _height(_extras_table((_NOTES,)), "card")
    assert len(render.shown_columns(table).extras) == 2  # 값이 있으면 그린다


def test_hidden_extras_do_not_change_the_picture_size() -> None:
    base = _height(_extras_table(()), "card")
    hidden = _height(_extras_table((_NOTES, _ARTIST), hidden=(_NOTES, _ARTIST)), "card")

    assert hidden == base


def test_card_with_more_than_four_extras_is_an_error_that_names_the_columns() -> None:
    table = _extras_table((_NOTES, _ARTIST, tc.VERSION, tc.LEVEL, tc.SONG_RAW_NAME))

    with pytest.raises(TableError, match="노트 수·작곡가·버전·레벨·곡 이름\\(원문\\).*table_query"):
        render.render_pages(table, layout="card", jackets={})


def test_artist_label_is_shortened_only_in_the_picture() -> None:
    table = _extras_table((_ARTIST,))
    (column,) = render.shown_columns(table).extras

    assert render._short_label(column) == "作"
    assert column.label == "작곡가"
    assert render.drawn_labels(table)[-1] == "작곡가"  # 도구 결과·글자 출력의 이름은 그대로


def _maimai_table(*, chart_types: bool = True) -> WorkTable:
    names = [*tc.identity_columns("maimai"), tc.CONST, tc.SCORE, tc.RANK, tc.LAMP, tc.RATING]
    if not chart_types:
        names.remove(tc.CHART_TYPE)
    builder = TableBuilder(subject=None, unit="채보")
    tc.add_columns(builder, *names, game="maimai")
    builder.step("maimai 표")
    for index, (kind, code) in enumerate([("STD", "MAS"), ("DX", "REM"), ("STD", "UTA")]):
        cells: dict[str, Cell] = {
            tc.SONG: tc.song_cell(f"곡 {index}"),
            tc.CHART_TYPE: tc.text_cell(kind),
            tc.DIFFICULTY: tc.difficulty_cell(code),
            tc.CONST: tc.const_cell(13.7),
            tc.SCORE: tc.score_cell(1_005_000, percent=True),
            tc.RANK: tc.rank_cell("SSS+", {"SSS+": 1_005_000}),
            tc.LAMP: tc.lamp_cell("AP+"),
            tc.RATING: cell(315.0, "315"),
        }
        if not chart_types:
            del cells[tc.CHART_TYPE]
        builder.row(tc.chart_ref(f"곡 {index}", code, kind), cells)
    return builder.build()


@pytest.mark.parametrize("layout", ["card", "list"])
def test_maimai_table_renders_with_type_chips_and_new_codes(layout: str) -> None:
    table = _maimai_table()
    jackets = {f"곡 {i}": _png() for i in range(3)}

    files = render.render_pages(table, layout=layout, jackets=jackets)

    assert len(files) == 1 and files[0][1].startswith(b"\x89PNG")


def test_chart_type_column_is_a_slot_column_not_an_extra() -> None:
    shown = render.shown_columns(_maimai_table())

    assert tc.CHART_TYPE not in {column.name for column in shown.extras}


@pytest.mark.parametrize(
    ("game", "rating", "stars"),
    [("chunithm", "15.2499", 0), ("chunithm", "15.2500", 1), ("chunithm", "16.7500", 4), ("chunithm", "17.5512", 3),
     ("maimai", "13999", 0), ("maimai", "14250", 2), ("maimai", "15750", 4), ("maimai", "16000", 1),
     ("arcaea", "11.999", 0), ("arcaea", "12.000", 1), ("arcaea", "12.500", 2), ("arcaea", "13.020", 3)],
)
def test_rating_stars_follow_the_tables_the_user_gave(game: str, rating: str, stars: int) -> None:
    """2026-11-28 사용자 제공 표: CHUNITHM 백금부터, maimai 금부터, Arcaea 12.00부터 별."""
    assert look.rating_stars(rating, game) == stars


def test_arcaea_potential_glows_from_ten() -> None:
    assert not look.rating_glows("9.999", "arcaea")
    assert look.rating_glows("10.000", "arcaea")
    assert look.rating_tier("11.366", "arcaea") is not None


# ---------------------------------------------------------------- 스타일(2026-12-27)

_USED = {"style": "yuni"}  # `_image`가 그릴 스타일

# 아르케아 스타일은 그림이 스스로 붙이는 말을 영어로 적는다
_ENGLISH = {
    "2026-12-26 동기화": "SYNCED 2026-12-26", "상위": "TOP", "하위": "NEXT", "기록 없음": "NO RECORD", "가정": "ASSUMED",
    "동기화 전 값": "NOT SYNCED YET", "1/2쪽": "1 / 2", "2/2쪽": "2 / 2",
}


def _said(text: str) -> str:
    return _ENGLISH.get(text, text) if _USED["style"] == "arcaea" else text


@pytest.fixture(params=["yuni", "maimai", "arcaea"])
def texts(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """그림에 쓴 글자를 순서대로 모은다. 이 고정물을 쓰는 시험은 스타일마다 한 번씩 돈다."""
    drawn: list[str] = []
    module = render.STYLES[request.param]
    monkeypatch.setitem(_USED, "style", request.param)
    real_text, real_gradient = module._text, module._gradient_text

    def text(image: Any, xy: Any, value: str, *args: Any, **kwargs: Any) -> Any:
        drawn.append(value)
        return real_text(image, xy, value, *args, **kwargs)

    def gradient(image: Any, x: Any, y: Any, value: str, *args: Any, **kwargs: Any) -> Any:
        drawn.append(value)
        return real_gradient(image, x, y, value, *args, **kwargs)

    monkeypatch.setattr(module, "_text", text)
    monkeypatch.setattr(module, "_gradient_text", gradient)
    return drawn


def _image(table: WorkTable, layout: str = "card", **kwargs: Any) -> Image.Image:
    ((_, data),) = render.render_pages(table, layout=layout, jackets={}, **{"style": _USED["style"], **kwargs})
    return Image.open(io.BytesIO(data)).convert("RGB")


def _rating_table(
    sizes: dict[str, tuple[int, int]], *, game: str = "chunithm", rating: str = "16.7734", difficulty: str = "MAS",
    lamp: str = "ALL JUSTICE", score: int = 1_007_500, assumed: int | None = None, extras: tuple[str, ...] = (),
) -> WorkTable:
    """레이팅표. `sizes`는 묶음 이름("베스트") → (틀 크기, 실제 곡 수)."""
    builder = TableBuilder(subject="p1", unit="채보")
    tc.add_columns(builder, tc.SONG, tc.DIFFICULTY, tc.CONST, tc.SCORE, tc.RANK, tc.LAMP, tc.RATING, *extras)
    if assumed is not None:
        builder.column(tc.ASSUMED)
    builder.step(" · ".join(f"{name} {frame}" for name, (frame, _) in sizes.items()))
    builder.summary({"닉네임": "ＹＵＮＩ", "레벨": "77", "포텐셜" if game == "arcaea" else "레이팅": rating})
    number = 0
    for name, (frame, count) in sizes.items():
        builder.group(f"{name} {frame}", {"평균": "15.0000"})
        for _ in range(count):
            number += 1
            cells: dict[str, Cell] = {
                tc.SONG: tc.song_cell(f"곡 {number}"), tc.DIFFICULTY: tc.difficulty_cell(difficulty),
                tc.CONST: tc.const_cell(15.0), tc.SCORE: tc.score_cell(score), tc.RANK: tc.rank_cell("SSS", {"SSS": 1}),
                tc.LAMP: tc.lamp_cell(lamp), tc.RATING: cell(16.0, "16.00"),
                tc.NOTE_COUNT: tc.note_count_cell(1519), tc.VERSION: tc.text_cell("LUMINOUS"),
            }
            if assumed is not None:
                cells[tc.ASSUMED] = cell("가정" if number == assumed else None)
            builder.row(tc.chart_ref(f"곡 {number}", difficulty), {
                key: value for key, value in cells.items() if key not in (tc.NOTE_COUNT, tc.VERSION) or key in extras
            })
    return replace(builder.build(), game=game)


_FRAMES = {
    "chunithm": {"베스트": (30, 30), "신곡": (20, 20)},
    "maimai": {"구곡": (35, 35), "신곡": (15, 15)},
    "arcaea": {"상위": (10, 10), "하위": (40, 40)},
}


@pytest.mark.parametrize("game", list(_FRAMES))
def test_full_rating_table_leaves_no_empty_place(game: str) -> None:
    layout = style._layout_for(game)
    width = layout.columns * (layout.card_w + style._GAP) - style._GAP
    fields = render.view.Fields(chart=True, rating=True, score=True, extras=0)

    for frame, (size, _) in zip(layout.frames, _FRAMES[game].values(), strict=True):
        lines: dict[int, list[Any]] = {}
        for slot in style._slots(frame, layout, size, fields):
            lines.setdefault(slot.y, []).append(slot)
        for line in lines.values():
            assert line[0].x == 0
            assert line[-1].x + line[-1].w == width
            assert all(b.x - a.x - a.w == style._GAP for a, b in pairwise(line))
            assert len({slot.h for slot in line}) == 1


def test_rating_table_draws_panels_and_both_numbers(texts: list[str]) -> None:
    profile = render.HeaderProfile(version="Mate", synced_on=date(2026, 12, 26))

    _image(_rating_table(_FRAMES["chunithm"]), profile=profile)

    assert {"YUNI", "Lv.77", "34", _said("2026-12-26 동기화"), "BEST", "30", "NEW", "20"} <= set(texts)
    assert {"31", "50"} <= set(texts)  # 신곡 묶음의 표 번호


def test_arcaea_numbers_continue_and_version_is_not_written(texts: list[str]) -> None:
    table = _rating_table(_FRAMES["arcaea"], game="arcaea", rating="12.004", difficulty="FTR", score=9_900_000)

    _image(table, profile=render.HeaderProfile(version="7.0"))

    assert texts.count("11") == 1  # 하위 40의 첫 곡은 11번 하나만 적는다
    assert {_said("상위"), _said("하위")} <= set(texts)
    assert not any("7.0" in text for text in texts)


@pytest.mark.parametrize("name", ["yuni", "arcaea"])
def test_grid_rating_places_line_up_without_empty_ones(name: str) -> None:
    page, grid = render.STYLES[name]._PAGE, render.STYLES[name].grid
    fields = render.view.Fields(chart=True, rating=True, score=True, extras=2)
    for game, frames in _FRAMES.items():
        layout = grid.layout_for(game)
        for frame, (size, _) in zip(layout.frames, frames.values(), strict=True):
            lines: dict[float, list[Any]] = {}
            for slot in page.slots(frame, layout.columns, size, fields):
                lines.setdefault(slot.y, []).append(slot)
            for line in lines.values():
                assert line[0].x == 0
                assert line[-1].x + line[-1].w == pytest.approx(grid.WIDTH - 2 * grid.MARGIN)
                assert all(b.x - a.x - a.w == pytest.approx(grid.GAP) for a, b in pairwise(line))
                assert len({slot.h for slot in line}) == 1


def test_version_without_its_own_logo_is_written_as_text(texts: list[str]) -> None:
    table = _rating_table({"베스트": (30, 3)})
    _image(table, profile=render.HeaderProfile(version="Mate"))
    assert ("Mate" in texts) == (_USED["style"] == "maimai")  # 유니·아르케아 스타일은 로고가 있으면 글자로 또 적지 않는다

    _image(table, profile=render.HeaderProfile(version="다음 버전"))
    assert "다음 버전" in texts


def test_logo_is_only_drawn_for_the_version_written_in_it() -> None:
    def head(game: str, version: str) -> Any:
        return render.view.Head(game=game, title="", steps=(), count="", summary=(), version=version)

    canvas = Image.new("RGB", (430, 600))
    assert style._draw_logo(canvas, 300, head("chunithm", "Mate"))
    assert style._draw_logo(canvas, 300, head("maimai", "CiRCLE PLUS"))
    assert style._draw_logo(canvas, 300, head("arcaea", "8.0"))
    assert not style._draw_logo(canvas, 300, head("chunithm", "다음 버전"))


@pytest.mark.parametrize("layout", ["card", "list"])
def test_short_rating_table_fills_the_frame_with_empty_places(layout: str, texts: list[str]) -> None:
    _image(_rating_table({"베스트": (30, 28), "신곡": (20, 1)}), layout)

    assert {"28/30", "1/20"} <= set(texts)
    assert texts.count(_said("기록 없음")) == (21 if layout == "card" else 0)


def test_filtered_or_many_grouped_rating_table_uses_the_ordinary_layout() -> None:
    table = _rating_table(_FRAMES["chunithm"])

    assert render.is_rating_layout(table)
    assert not render.is_rating_layout(replace(table, summary={}))
    assert not render.is_rating_layout(replace(table, groups=table.groups + table.groups))


def test_rating_table_note_tells_what_kind_of_table_it_is(texts: list[str]) -> None:
    table = _rating_table(_FRAMES["chunithm"])

    _image(replace(table, steps=("점수를 가정한 레이팅표", *table.steps), summary={**table.summary, "지금 레이팅": "16.7000"}))

    assert all(any(note in text for text in texts) for note in ("점수를 가정한 레이팅표", "지금 레이팅 16.7000"))


@pytest.mark.parametrize("layout", ["card", "list"])
@pytest.mark.parametrize("game", list(_FRAMES))
def test_rating_table_with_extras_draws_them(game: str, layout: str, texts: list[str]) -> None:
    table = _rating_table({name: (frame, min(count, 6)) for name, (frame, count) in _FRAMES[game].items()}, game=game,
                          extras=(tc.NOTE_COUNT, tc.VERSION))

    _image(table, layout)

    assert "노트 수" in texts
    assert "LUMINOUS" in texts
    assert "버전" not in texts  # 이름 없는 칸은 값만


def test_header_moves_nickname_level_and_rating_out_of_the_summary() -> None:
    table = replace(_rating_table(_FRAMES["chunithm"]), summary={"닉네임": "유니", "레벨": "5", "레이팅": "16.00", "기타": "값"})
    profile = render.HeaderProfile(nickname="다른 이름", level=9, version="Mate", synced_on=date(2026, 12, 26))

    head = render._head(table, profile, stale=False, page=1, pages=1)

    assert (head.nickname, head.level, head.rating, head.summary) == ("유니", "Lv.9", "16.00", ("기타 값",))
    assert (head.version, head.synced_on) == ("Mate", date(2026, 12, 26))
    plain = render._head(_chart_table(3), profile, stale=False, page=1, pages=1)
    assert (plain.nickname, plain.version, plain.synced_on, plain.rating) == ("다른 이름", None, None, None)


@pytest.mark.parametrize("layout", ["card", "list"])
def test_stale_table_says_so(layout: str, texts: list[str]) -> None:
    _image(_chart_table(3), layout, stale=True)
    _image(_rating_table(_FRAMES["chunithm"]), layout, stale=True)

    assert sum(_said("동기화 전 값") in text for text in texts) == 2


@pytest.mark.parametrize(
    ("name", "game", "rows", "columns"),
    [("maimai", "chunithm", 18, 6), ("maimai", "arcaea", 19, 10), ("yuni", "chunithm", 1, 6), ("yuni", "arcaea", 18, 6),
     ("yuni", "chunithm", 19, 9), ("yuni", "maimai", 200, 9), ("yuni", "arcaea", 19, 8), ("arcaea", "chunithm", 19, 9), ("arcaea", "arcaea", 19, 8)],
)
def test_ordinary_card_columns(name: str, game: str, rows: int, columns: int) -> None:
    assert render.STYLES[name].card_columns(rows, game) == columns


@pytest.mark.parametrize(("rows", "extras", "columns"), [(20, 0, 1), (21, 0, 2), (21, 1, 1)])
def test_ordinary_list_columns(rows: int, extras: int, columns: int) -> None:
    assert all(module.list_columns(rows, extras) == columns for module in render.STYLES.values())


def test_single_page_is_png_and_many_pages_are_numbered_jpegs(texts: list[str]) -> None:
    name = _USED["style"]
    module = render.STYLES[name]
    columns = module.card_columns(80, "chunithm")
    card_w, gap = (style._CARD_W, style._GAP) if name == "maimai" else (yuni.grid.CARD_W_DEFAULT, yuni.grid.GAP)
    ((file, data),) = render.render_pages(_chart_table(8 * columns), layout="card", jackets={}, style=name)
    assert file.endswith(".png")
    assert _size(data)[0] == 2 * module._MARGIN + columns * (card_w + gap) - gap

    files = render.render_pages(_chart_table(8 * columns + 1), layout="card", jackets={}, style=name)
    assert [file.rsplit("_", 1)[-1] for file, _ in files] == ["1.jpg", "2.jpg"]
    assert all(data.startswith(b"\xff\xd8") for _, data in files)
    assert {_said("1/2쪽"), _said("2/2쪽")} <= set(texts)
    assert len(render._split(_chart_table(121), "list", name)) == 3  # 두 단이라 한 장에 60곡


@pytest.mark.parametrize(("name", "most"), [("yuni", 648), ("maimai", 720), ("arcaea", 648)])
def test_picture_over_nine_pages_is_an_error_before_drawing(name: str, most: int) -> None:
    render.check_pages(_chart_table(most), "card", name)
    with pytest.raises(TableError):
        render.check_pages(_chart_table(most + 1), "card", name)


def test_card_height_grows_with_the_shown_columns() -> None:
    base = _height(_extras_table(()), "card")
    one, two = (_height(_extras_table(names), "card") for names in ((_NOTES,), (_NOTES, _ARTIST)))

    assert base < one < two
    assert two - one == yuni._EXTRA_LINE
    assert _height(_extras_table((tc.SCORE,)), "card") > base
    assert _height(_extras_table((tc.SCORE,), hidden=(tc.SCORE,)), "card") == base


@pytest.mark.parametrize("layout", ["card", "list"])
def test_extras_keep_short_labels_and_empty_values_are_dashes(layout: str, texts: list[str]) -> None:
    table = _extras_table((_ARTIST, tc.VERSION))
    first = table.groups[0].rows[0]
    emptied = replace(first, cells={**first.cells, _ARTIST: EMPTY_CELL})

    _image(replace(table, groups=(replace(table.groups[0], rows=(emptied, *table.groups[0].rows[1:])),)), layout)

    assert {"作", "-", "작곡가 A", "LUMINOUS"} <= set(texts)
    assert "버전" not in texts


@pytest.mark.parametrize("layout", ["card", "list"])
def test_hidden_columns_are_not_drawn(layout: str, texts: list[str]) -> None:
    names = (tc.SCORE, tc.RANK, tc.LAMP, tc.RATING)
    _image(_extras_table(names), layout)
    assert {"MAS", "15.0", "1,007,500", "SSS", "AJ", "16.00"} <= set(texts)
    texts.clear()

    _image(_extras_table(names, hidden=(tc.DIFFICULTY, tc.CONST, tc.LAMP, tc.SCORE)), layout)
    assert not {"MAS", "15.0", "1,007,500", "AJ"} & set(texts)
    assert {"SSS", "16.00"} <= set(texts)


@pytest.mark.parametrize("text", ["FC", "FC+", "AP", "AP+", "FULL COMBO", "ALL JUSTICE", "AJC", "PURE MEMORY", "FULL RECALL"])
def test_every_combo_lamp_has_a_chip_color_and_an_edge(text: str) -> None:
    label = render._LAMP_LABELS[text]

    assert label in style._LAMPS
    assert label in style._EDGES
    assert label in yuni._LAMPS
    assert label in arcaea._LAMPS


def test_every_difficulty_of_every_game_has_a_color() -> None:
    codes = {code for game in _FRAMES for code in profile_for(game).long_to_short.values()}

    assert codes <= set(style._DIFFICULTIES)
    assert codes <= set(yuni._DIFFICULTIES)
    assert codes <= set(arcaea._DIFFICULTIES)
    assert codes <= set(style.common.DIFFICULTY_NAMES)


def test_max_score_mark_replaces_the_lamp_only_for_the_given_rows(texts: list[str]) -> None:
    table = _rating_table({"상위": (10, 3)}, game="arcaea", rating="12.004", lamp="PURE MEMORY", difficulty="FTR")

    _image(table, maxed={2})

    # 유니·아르케아 스타일의 큰 카드는 램프 이름을 풀어 쓴다
    assert (texts.count("MAX") + texts.count("MAX PURE MEMORY"), texts.count("PM") + texts.count("PURE MEMORY")) == (1, 2)


def _edge_pixel(table: WorkTable, layout: str = "card") -> tuple[int, int, int]:
    """첫 카드 왼쪽 테두리 가운데의 색."""
    image = _image(table, layout, style="maimai")
    pixel = image.getpixel((style._MARGIN + 1, style._MARGIN + style._HEAD_H + 24 + 44))
    assert isinstance(pixel, tuple)
    return pixel[0], pixel[1], pixel[2]


def test_lamp_edge_is_on_cards_but_not_on_list_rows() -> None:
    lamp = (tc.LAMP,)
    plain = _edge_pixel(_extras_table(()))

    assert _edge_pixel(_extras_table(lamp)) != plain
    assert _edge_pixel(_extras_table(lamp), "list") == _edge_pixel(_extras_table(()), "list")


def test_assumed_row_is_marked_and_gets_teal_edge_over_the_lamp(texts: list[str]) -> None:
    table = replace(_rating_table({"베스트": (30, 3)}, assumed=1), summary={}, game="chunithm")
    ungrouped = replace(table, groups=(replace(table.groups[0], title=None),))

    for layout in ("card", "list"):
        texts.clear()
        _image(ungrouped, layout)
        assert texts.count(_said("가정")) == 1
        assert _edge_pixel(ungrouped, layout) == style._ASSUMED


def test_missing_const_draws_a_dash_instead_of_a_long_text(texts: list[str]) -> None:
    table = _chart_table(1)
    row = table.groups[0].rows[0]
    unknown = replace(row, cells={**row.cells, tc.CONST: tc.const_cell(None), tc.RATING: tc.rating_cell(None)})

    _image(replace(table, groups=(replace(table.groups[0], rows=(unknown,)),)))

    assert "—" in texts
    assert "계산 불가" not in texts


def test_combining_marks_are_dropped_and_every_char_has_a_font() -> None:
    assert style.common.clean("\u035f\u2161\u0301") == "Ⅱ"
    assert style._font_index("A") == style._font_index("あ") == 0
    assert style._font_index("가") == style._KOREAN_FONT


def test_long_titles_wrap_at_spaces_and_are_cut_at_the_second_line() -> None:
    lines = style._wrap(16, "Garakuta Doll Play (sasakure.UK clutter remix) and more words", 180)

    assert len(lines) == 2
    assert not lines[0].endswith(" ")
    assert lines[1].endswith("…")
    assert all(style._width(16, line) <= 180 for line in lines)


@pytest.mark.parametrize(("game", "rating"), [
    ("chunithm", "3.00"), ("chunithm", "16.0000"), ("chunithm", "17.5512"), ("maimai", "16000"), ("arcaea", "13.020"),
])
def test_rating_plate_shows_the_tier(game: str, rating: str) -> None:
    canvas = Image.new("RGB", (460, 200))
    style._rating_plate(canvas, 230, 40, (378, 120), rating, game, 92, 36)
    tier = look.rating_tier(rating, game)
    assert tier is not None

    rim = canvas.getpixel((230, 41))
    if tier[1] is not None:
        assert rim == tier[1]
    glow = canvas.getpixel((230, 40 - 5))
    assert (glow != (0, 0, 0)) == (look.rating_glows(rating, game) or tier[0] == "극무지개")


def test_diamond_partner_fills_the_avatar_box() -> None:
    icon = Image.new("RGBA", (170, 170), (0, 0, 0, 0))
    for y in range(170):
        half = 85 - abs(y - 85)
        if half > 0:
            icon.paste((250, 0, 0, 255), (85 - half, y, 85 + half, y + 1))
    corners: dict[str, Any] = {}
    for game in ("arcaea", "maimai"):
        head = render.view.Head(game=game, title="표", steps=(), count="1채보", summary=(), character=icon)
        image = Image.new("RGB", (300, 300))
        style._avatar(image, 150, 150, 180, head)
        corners[game] = image.getpixel((72, 72))
    assert corners["arcaea"] == (250, 0, 0)
    assert corners["maimai"] != (250, 0, 0)  # 다른 게임 그림은 키우지 않는다


def test_every_script_gets_its_own_font() -> None:
    def font(face: Any, char: str, weight: int = 800) -> int:
        ((index, _),) = face.runs(char, weight)
        return index

    face = yuni._FACE
    assert font(face, "カ") == font(face, "漢")
    assert len({font(face, "A"), font(face, "カ"), font(face, "가"), font(face, "가", yuni._PLAIN)}) == 4  # 한글은 굵기마다 다른 파일
    for face in (arcaea._SANS, arcaea._SERIF):
        assert len({font(face, "A"), font(face, "カ"), font(face, "가")}) == 3


@pytest.mark.parametrize("game", list(_FRAMES))
def test_yuni_has_a_color_for_every_rating_tier(game: str) -> None:
    top = 18_000 if game == "maimai" else 1_800
    names = {look.rating_tier(str(n) if game == "maimai" else f"{n / 100:.2f}", game)[0] for n in range(0, top, 5)}

    assert names - {"무지개", "극무지개"} <= set(yuni._TIERS)


def test_arcaea_has_a_color_for_every_potential_tier() -> None:
    names = {look.rating_tier(f"{n / 100:.2f}", "arcaea")[0] for n in range(0, 1_400, 5)}

    assert names <= set(arcaea._POTENTIALS)
