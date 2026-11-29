# skills/song/skill.py
from __future__ import annotations

import contextlib
from collections.abc import Sequence
from dataclasses import replace
from types import MappingProxyType
from typing import Annotated, Any

from core.decorators import tool
from core.events import Section
from core.fuzzy import similar_names
from core.resolvers import ResolutionError
from core.tables import (
    Cell,
    Column,
    Row,
    TableBuilder,
    TableNeeds,
    WorkTable,
    cell,
    expand_rows,
    extend_table,
)
from core.tool_types import (
    ChartRef,
    DifficultyRef,
    Display,
    GameRef,
    SongQuery,
    TableRef,
    ToolContext,
    ToolResult,
)
from services.game import table_columns as tc
from services.game.chart_ref import ResolvedChart
from services.game.registry import profile_for
from services.game.songdb import ChartRecord, ConstRangeHit, SongRecord, chart_key


def _charts_in_display_order(song: SongRecord, game: str) -> list[ChartRecord]:
    """곡의 채보를 보여 줄 순서로: 채보 종류(프로필 순) 안에서 쉬운 난이도부터. 삭제·미수록 채보는 뺀다."""
    profile = profile_for(game)
    return sorted(
        (chart for chart in song.charts.values() if chart.is_available),
        key=lambda c: (profile.chart_types.index(c.chart_type), profile.chart_codes.index(c.difficulty)),
    )


def _top_const_chart(song: SongRecord, game: str) -> ChartRecord | None:
    """곡에서 상수가 가장 높은 채보 하나("최고 난이도만", 2026-11-27 사용자 결정). 상수를 모르는 채보(WORLD'S END·宴
    등)는 비교하지 않고, 상수가 같으면 높은 난이도를 고른다. 상수를 아는 채보가 없으면 None."""
    codes = profile_for(game).chart_codes
    known = [c for c in _charts_in_display_order(song, game) if c.const is not None]
    return max(known, key=lambda c: (c.const or 0.0, codes.index(c.difficulty)), default=None)


def _chart_label(chart: ChartRecord) -> str:
    """"MAS"(종류 없는 게임) 또는 "DX MAS"."""
    return f"{chart.chart_type} {chart.difficulty}" if chart.chart_type else chart.difficulty


def _with_sections(head: str, sections: list[Section]) -> str:
    """곡 조회 조각(chunithm.song.viewed 모으기 결과, order순)을 본문 뒤에 빈 줄로 나눠 붙인다.
    sync가 동기화 리포트 조각을 붙이는 것과 같은 방식이다."""
    parts = [head, *(s.display.content for s in sections if s.display is not None and s.display.content)]
    return "\n\n".join(parts)


def _const_text(const: object) -> str:
    """상수를 모르는 채보(CHUNITHM WE, maimai 宴, 상수 칸이 빈 채보)는 'None'이 아니라 계산 불가로 쓴다."""
    return "계산 불가" if const is None else str(const)


@tool()
async def info(ctx: ToolContext, song: SongQuery, game: GameRef | None = None) -> ToolResult:
    """곡 정보와 난이도별 채보(상수, 노트 수)를 보여준다."""
    assert isinstance(song, SongRecord)
    lines = [f"{song.title} — {song.artist}".rstrip(" —")]
    if song.bpm is not None:
        lines.append(f"BPM {song.bpm}")
    if song.version is not None:
        lines.append(f"수록 버전: {song.version}")
    if song.pack:
        lines.append(f"수록 팩: {song.pack}")
    for chart in _charts_in_display_order(song, ctx.game):
        const_suffix = "(추정)" if chart.is_const_unknown else ""
        note_text = f"{chart.note_count}노트" if chart.note_count is not None else "노트 수 알 수 없음"
        lines.append(f"{_chart_label(chart)} Lv.{chart.level or '?'} 상수 {_const_text(chart.const)}{const_suffix} — {note_text}")

    # difficulty None = 곡 전체 보기. 받는 스킬은 그 곡의 모든 난이도에 걸친 것을 보여준다.
    sections = await ctx.emit_gather(
        f"{ctx.game}.song.viewed",
        {"player_id": ctx.player_id, "song_title": song.title, "difficulty": None, "chart_type": None},
    )

    return ToolResult(
        data={"title": song.title, "artist": song.artist, "is_new": song.is_new},
        display=Display(content=_with_sections("\n".join(lines), sections)),
    )


@tool()
async def chart(ctx: ToolContext, chart: ChartRef, game: GameRef | None = None) -> ToolResult:
    """채보 하나의 상수와 노트 수를 돌려준다(내 To-Do·메모가 있으면 함께 보여준다)."""
    assert isinstance(chart, ResolvedChart)
    note_text = f"{chart.chart.note_count}노트" if chart.chart.note_count is not None else "계산 불가"
    sections = await ctx.emit_gather(
        f"{ctx.game}.song.viewed",
        {
            "player_id": ctx.player_id, "song_title": chart.song.title, "difficulty": chart.chart.difficulty,
            "chart_type": chart.chart.chart_type,
        },
    )
    head = f"{chart.song.title} {_chart_label(chart.chart)} 상수 {_const_text(chart.chart.const)} ({note_text})"
    return ToolResult(
        data={
            "song": chart.song.title, "difficulty": chart.chart.difficulty, "chart_type": chart.chart.chart_type,
            "const": chart.chart.const, "note_count": chart.chart.note_count,
            "is_const_unknown": chart.chart.is_const_unknown,
        },
        display=Display(content=_with_sections(head, sections)),
        display_mode="optional",
    )


def _search_columns(game: str) -> tuple[str, ...]:
    return (*tc.identity_columns(game), tc.LEVEL, tc.CONST, tc.NOTE_COUNT, tc.VERSION, tc.FRAME)


# 검색 결과 표의 기본 칸은 곡·난이도·상수다. 나머지는 표에 있어도 글자 출력과 그림에서 숨기고, 물었을 때만
# `table_query`의 `columns`로 보인다(2026-10-22 결정).
_SEARCH_HIDDEN = (tc.LEVEL, tc.NOTE_COUNT, tc.VERSION, tc.ARTIST, tc.FRAME)


def _none_found(**data: Any) -> ToolResult:
    """결과가 없을 때. 유니가 `count: 0`을 보고 직접 말한다 — 안내 문장을 표시물로 붙이면 유니의 말 뒤에
    엉뚱한 문장이 덧붙는다(실기 2026-10-30)."""
    return ToolResult(data={"count": 0, **data})


def _note_range_text(min_notes: int | None, max_notes: int | None) -> str | None:
    if min_notes is None and max_notes is None:
        return None
    if max_notes is None:
        return f"노트 {min_notes}개 이상"
    if min_notes is None:
        return f"노트 {max_notes}개 이하"
    return f"노트 {min_notes}~{max_notes}개"


def _chart_table(hits: list[ConstRangeHit], conditions: list[str | None], game: str) -> WorkTable:
    """채보 검색 결과를 표로. 순서는 서비스가 정한 그대로(상수 내림차순)다."""
    columns = _search_columns(game)
    builder = TableBuilder(unit="채보")
    tc.add_columns(builder, *columns, hidden_in_text=_SEARCH_HIDDEN, game=game)
    builder.step(" ".join(c for c in conditions if c))
    for hit in hits:
        builder.row(
            tc.chart_ref(hit.song.title, hit.chart.difficulty, hit.chart.chart_type),
            tc.chart_cells(hit.song, hit.chart, columns),
        )
    return builder.build()


@tool(games=["chunithm"])
async def find_linked_verse(
    ctx: ToolContext, gate: str | None = None, difficulty: DifficultyRef | None = None
) -> ToolResult:
    """Linked VERSE(링크드 버스, 링버)의 해금곡 채보를 게이트별 묶음 표로 찾는다. Linked VERSE는 수록 버전이 아니라
    X-VERSE에서 시작한 해금 시스템이라 `find_songs`의 version으로는 찾을 수 없다. gate를 비우면 전부(ORIGIN, AIR, STAR,
    AMAZON, CRYSTAL, PARADISE, NEW, SUN, LUMINOUS, VERSE, 전도 악곡, UNIVERSE, ENDING), 난이도를 안 주면 곡마다 모든
    난이도다. 상수표나 그림을 달라고 하면 난이도를 MAS로 준다."""
    short_code = tc.difficulty_code(difficulty)
    try:
        hits = ctx.songdb.find_linked_verse(gate=gate, difficulty=short_code)
    except ValueError:
        return ToolResult(error=f"그런 게이트는 없어. 게이트: {', '.join(ctx.songdb.linked_verse_gates())}")
    if not hits:
        return _none_found()
    builder = TableBuilder(unit="채보")
    columns = _search_columns(ctx.game)
    tc.add_columns(builder, *columns, hidden_in_text=_SEARCH_HIDDEN, game=ctx.game)
    builder.step(" ".join(c for c in ["Linked VERSE", gate, short_code] if c))
    current: str | None = None
    for hit in hits:
        if hit.gate != current:
            builder.group(hit.gate)
            current = hit.gate
        builder.row(
            tc.chart_ref(hit.song.title, hit.chart.difficulty),
            tc.chart_cells(hit.song, hit.chart, columns),
        )
    return ToolResult(data={"count": len(hits), "songs": len({h.song.title for h in hits})}, table=builder.build())


async def _games_with_title(ctx: ToolContext, title: str) -> list[str]:
    """이 게임 말고 곡명 글자(또는 곡 별명)에 맞는 곡이 있는 게임."""
    found: list[str] = []
    for game in ctx.game_services:
        if game == ctx.game:
            continue
        other = ctx.for_game(game)
        matches: list[str] = []
        with contextlib.suppress(ResolutionError):
            matches.append((await other.songdb.resolve(title, other)).title)
        if other.songdb.find_songs(title=title, title_matches=matches):
            found.append(game)
    return found


@tool()
async def find_songs(
    ctx: ToolContext,
    min_const: float | None = None,
    max_const: float | None = None,
    level: str | None = None,
    version: str | None = None,
    difficulty: DifficultyRef | None = None,
    other_difficulty: DifficultyRef | None = None,
    min_difficulty: DifficultyRef | None = None,
    max_difficulty: DifficultyRef | None = None,
    min_note_count: int | None = None,
    max_note_count: int | None = None,
    new_only: bool = False,
    title: str | None = None,
    exclude_title: str | None = None,
    pack: str | None = None,
    game: GameRef | None = None,
) -> ToolResult:
    """상수 범위·레벨·수록 버전·난이도·노트 수 범위·신곡 여부·곡명 글자·수록 팩(Arcaea)으로 채보를 찾는 검색 입구다. 조건이 하나여도
    이걸 쓰고, 여러 개면 한 번에 겹쳐 준다. 단 "상수표"(상수별로 묶고 내 점수를 붙인 표)는 이 도구가 아니라 report의
    const_table이다 — 조건이 상수 범위·난이도 하나뿐이면 const_table을 바로 부른다(2026-11-28 실기: 상수표를 달라는데 이
    표만 그렸다). 말하지 않은 조건은 비운다 — "14.7 이상"처럼 위쪽 한계를 말하지 않았으면
    max_const를 비운다(지어내지 않는다). 플레이어가 신곡을 말했을 때만 new_only를 켠다.
    version은 곡 DB의 버전 이름(VERSE, X-VERSE, X-VERSE-X 등)이어야 하고, 버전만 주고 난이도를 안 주면 그 버전의
    모든 채보다. Linked VERSE(링버) 같은 해금 시스템·모드 이름은 version에 넣지 않는다.
    title은 곡명에 들어 있는 글자(부분 일치), exclude_title은 곡명에 없어야 하는 글자다. 둘 다 전각·반각, 대소문자, 공백, 가운뎃점(・) 차이를
    무시한다. 한글로 들은 곡 이름은 먼저 들은 그대로 넣는다 — 곡 별명("칼레이도" 등)이면 그 곡이 나온다. 그대로 넣어 0곡일 때만
    원제 글자로 바꿔 다시 찾는다("플랑드르"면 "フランドール", "최종귀축"이면 "最終鬼畜").
    "마스터나 울티마"처럼 난이도를 둘 말했으면 difficulty와 other_difficulty에 하나씩 준다(둘 중 어느 쪽이든 맞는 채보).
    난이도가 셋 이상이거나 "익스퍼트 이상", "마스터까지"처럼 범위면 min_difficulty/max_difficulty를 준다(BASIC<ADVANCED<EXPERT<MASTER<ULTIMA).
    조건을 하나도 안 줬으면 범위가 너무 넓으니 바로 에러를 돌려주고, 조건을 더 물어본다.
    pack은 Arcaea 수록 팩 이름의 일부(영어, "Memory Archive"·"Lanota")다 — 한글로 들은 팩 이름은 영어로 바꿔 준다.
    결과는 상수 큰 것부터인 표다. 다른 순서가 필요하면 표에 `table_query`를 쓴다."""
    if not new_only and all(
        v is None
        for v in (
            min_const, max_const, level, version, difficulty, other_difficulty, min_difficulty, max_difficulty,
            min_note_count, max_note_count, title, exclude_title, pack,
        )
    ):
        return ToolResult(error="조건을 하나는 줘야 해(상수 범위, 레벨, 버전, 난이도, 노트 수, 신곡, 곡명 글자, 팩 중)")

    codes = [code for code in (tc.difficulty_code(difficulty), tc.difficulty_code(other_difficulty)) if code is not None]
    low, high = tc.difficulty_code(min_difficulty), tc.difficulty_code(max_difficulty)
    # 곡명 글자가 곡 이름(정식 제목·별칭·서버 별칭)으로 바로 풀리면 그 곡도 맞는 곡이다 — 한글 별칭은 제목 글자에 없다.
    title_matches: list[str] = []
    if title is not None:
        with contextlib.suppress(ResolutionError):
            title_matches.append((await ctx.songdb.resolve(title, ctx)).title)
    try:
        hits = ctx.songdb.find_songs(
            min_const=min_const, max_const=max_const, level=level, version=version,
            difficulty=codes or None, min_difficulty=low, max_difficulty=high,
            min_note_count=min_note_count, max_note_count=max_note_count, new_only=new_only,
            title=title, exclude_title=exclude_title, pack=pack, title_matches=title_matches,
        )
    except ValueError as exc:
        return ToolResult(error=str(exc))
    if not hits:
        versions = profile_for(ctx.game).version_order
        if version is not None and version not in versions:
            return ToolResult(error=f"'{version}'은 곡 DB의 버전 이름이 아니야. 버전 이름: {', '.join(versions)}")
        title_here = title is not None and bool(ctx.songdb.find_songs(title=title, title_matches=title_matches))
        if title is not None and not title_here and (elsewhere := await _games_with_title(ctx, title)):
            # 게임을 짐작했으면 실행기가 그 게임 하나로 다시 찾는다(2026-11-29 실기: 앞 대화가 마이마이라 츄니즘 곡을 마이마이에서 찾았다).
            where = ", ".join(profile_for(game).label for game in elsewhere)
            return ToolResult(
                error=f"{profile_for(ctx.game).label}에는 '{title}'에 맞는 곡이 없어. {where}에 있어.", found_in_games=elsewhere,
            )
        return _none_found()
    conditions = [
        tc.const_range_text(min_const, max_const),
        f"레벨 {level}" if level else None,
        f"{version} 버전" if version else None,
        "·".join(dict.fromkeys(codes)) or None,
        tc.difficulty_range_text(low, high),
        _note_range_text(min_note_count, max_note_count),
        "신곡만" if new_only else None,
        f"곡에 {title} 포함" if title else None,
        f"곡에 {exclude_title} 없음" if exclude_title else None,
        f"{pack} 팩" if pack else None,
    ]
    return ToolResult(data={"count": len(hits)}, table=_chart_table(hits, conditions, ctx.game))


@tool()
async def find_by_artist(
    ctx: ToolContext, artist: str, difficulty: DifficultyRef | None = None, game: GameRef | None = None
) -> ToolResult:
    """작곡가(아티스트) 이름으로 국제판 수록곡을 찾는다. 사용자가 난이도를 말했을 때만 difficulty를 주고,
    말하지 않았으면 비운다(곡 단위 행으로 나온다)."""
    artist = ctx.terms.artist_alias(artist) or artist  # 확인받아 저장된 작곡가 별칭이면 곡 DB 표기로
    songs = ctx.songdb.find_by_artist(name=artist)
    short_code = tc.difficulty_code(difficulty)
    condition = f"{artist} 작곡"
    if not songs:
        similar = similar_names(artist, ctx.songdb.all_artists(), limit=3, cutoff=0.6)
        if similar:
            return _none_found(similar_artists=similar)

    identity = tc.identity_columns(ctx.game)
    if short_code is None:
        columns = (*identity, tc.ARTIST, tc.VERSION)
        if not songs:
            return _none_found()
        builder = TableBuilder(unit="곡")
        tc.add_columns(builder, *columns, hidden_in_text=_SEARCH_HIDDEN, game=ctx.game).step(condition)
        for song in songs:
            builder.row(tc.song_ref(song.title), tc.song_cells(song, columns))
        return ToolResult(data={"count": len(songs)}, table=builder.build())

    columns = (*identity, tc.LEVEL, tc.CONST, tc.ARTIST, tc.VERSION)
    charts = [
        (song, chart_record)
        for song in songs
        for chart_record in _charts_in_display_order(song, ctx.game)
        if chart_record.difficulty == short_code
    ]
    if not charts:
        return _none_found()
    builder = TableBuilder(unit="채보")
    tc.add_columns(builder, *columns, hidden_in_text=_SEARCH_HIDDEN, game=ctx.game).step(f"{condition} {short_code}")
    for song, chart_record in charts:
        builder.row(
            tc.chart_ref(song.title, short_code, chart_record.chart_type), tc.chart_cells(song, chart_record, columns)
        )
    return ToolResult(data={"count": len(charts)}, table=builder.build())


def _expand_columns(game: str) -> tuple[str, ...]:
    return (*tc.identity_columns(game)[1:], tc.LEVEL, tc.CONST, tc.NOTE_COUNT)


_DEFAULT_EXPAND = "MAS"


@tool()
async def charts_of(
    ctx: ToolContext,
    table: Annotated[TableRef, TableNeeds(nonempty=[tc.SONG])],
    difficulty: DifficultyRef | None = None,
    highest: bool = False,
) -> ToolResult:
    """곡 표의 곡 단위 행(난이도 없음)을 그 곡의 채보 행으로 바꾼 새 표를 돌려준다. 난이도를 안 주면 MAS다
    (모든 난이도로 펼치지 않는다). 그 난이도가 없는 곡은 빠진다. 이미 채보인 행은 그대로 둔다.
    highest=True면 difficulty 대신 곡마다 상수가 가장 높은 채보 하나로 펼친다("최고 난이도로", "제일 어려운 채보로").
    점수·보더·채보 링크처럼 난이도가 필요한 도구에 곡 표를 넘기기 전에 쓴다."""
    assert isinstance(table, WorkTable)
    code = tc.difficulty_code(difficulty) or _DEFAULT_EXPAND
    label = "곡마다 상수가 가장 높은 채보" if highest else code
    columns = _expand_columns(ctx.game)
    missing = 0
    expanded = 0

    def charts_for(song: SongRecord) -> list[ChartRecord]:
        if highest:
            top = _top_const_chart(song, ctx.game)
            return [] if top is None else [top]
        # 채보 종류가 둘이면(maimai STD/DX) 그 난이도의 채보가 둘 다 행이 된다.
        return [c for c in _charts_in_display_order(song, ctx.game) if c.difficulty == code]

    def expand(row: Row) -> Sequence[Row] | None:
        nonlocal missing, expanded
        if row.cell(tc.DIFFICULTY).filled:
            return None
        song = ctx.songdb.song_by_title(str(row.cell(tc.SONG).raw))
        found = [] if song is None else charts_for(song)
        if song is None or not found:
            missing += 1
            return []
        expanded += 1
        return [
            Row(
                tc.chart_ref(song.title, chart_record.difficulty, chart_record.chart_type),
                MappingProxyType({**row.cells, **tc.chart_cells(song, chart_record, columns)}),
            )
            for chart_record in found
        ]

    result = expand_rows(
        table, expand, tc.common_columns(*columns, hidden_in_text=_SEARCH_HIDDEN, game=ctx.game)
    )
    steps = [f"{label}로 펼침"] if expanded else ["펼칠 곡 단위 행 없음"]
    if missing:
        steps.append(f"{'상수를 아는 채보' if highest else code} 없는 곡 {missing}개 뺌")
    result = replace(result, steps=(*result.steps, *steps), unit="채보" if expanded else result.unit)
    if result.row_count == 0:
        return ToolResult(error=f"{'상수를 아는' if highest else code} 채보가 있는 곡이 없어(곡 {missing}개 뺌)")
    data: dict[str, Any] = {"count": result.row_count, "difficulty": None if highest else code, "expanded": expanded}
    return ToolResult(data=data, table=result)


@tool()
async def highest_charts(
    ctx: ToolContext, table: Annotated[TableRef, TableNeeds(nonempty=[tc.SONG, tc.DIFFICULTY])]
) -> ToolResult:
    """채보 표에서 곡마다 상수가 가장 높은 채보 행 하나만 남긴 새 표를 돌려준다("최고 난이도만", "곡마다 제일 어려운
    것만"). 상수는 표의 칸이 아니라 곡 DB에서 읽으므로 상수 칸이 없는 표(베스트·폴더 등)에도 쓴다. 상수를 모르는 채보는
    상수를 아는 채보가 같은 곡에 있으면 빠진다. 행 순서는 그대로다. 곡 단위 행만 있는 표는 charts_of(highest=True)를 쓴다."""
    assert isinstance(table, WorkTable)
    codes = profile_for(ctx.game).chart_codes
    # 곡 → ((상수, 난이도 순서), 행 위치). 상수를 모르면 -1로 둬 아는 채보에 진다. 완전히 같으면 앞 행을 남긴다.
    best: dict[str, tuple[tuple[float, int], int]] = {}
    for position, row in enumerate(table.rows):
        title, chart_type, difficulty = tc.row_chart_key(row)
        song = ctx.songdb.song_by_title(title)
        chart = None if song is None else song.charts.get(chart_key(chart_type, difficulty))
        const = chart.const if chart is not None and chart.const is not None else -1.0
        score = (const, codes.index(difficulty) if difficulty in codes else -1)
        if title not in best or score > best[title][0]:
            best[title] = (score, position)
    keep = {position for _, position in best.values()}
    dropped = table.row_count - len(keep)
    rows_by_identity = {id(row): position for position, row in enumerate(table.rows)}

    result = expand_rows(table, lambda row: None if rows_by_identity[id(row)] in keep else [])
    result = replace(result, steps=(*result.steps, f"곡마다 상수가 가장 높은 채보만 ({dropped}개 뺌)"))
    return ToolResult(data={"count": result.row_count, "dropped": dropped}, table=result)


# 곡 단위 행에 남기는 칸. 나머지(난이도·레벨·상수·노트 수·점수·링크 등)는 채보마다 달라서 곡 단위에서는 비운다.
_SONG_LEVEL_COLUMNS = (tc.SONG, tc.VERSION, tc.ARTIST, tc.SONG_RAW_NAME)


@tool()
async def songs_of(ctx: ToolContext, table: Annotated[TableRef, TableNeeds(nonempty=[tc.SONG])]) -> ToolResult:
    """표의 채보 행을 곡 단위 행으로 합친 새 표를 돌려준다(`charts_of`의 반대). 같은 곡의 채보가 여럿이면 곡 하나로
    줄고, 난이도·레벨·상수·노트 수·점수처럼 채보마다 다른 칸은 빈다. 곡은 표에서 처음 나온 자리에 놓인다.
    "곡 이름만 한 번씩"처럼 곡이 중복되면 안 되는 요청에 쓴다. 곡 단위 행은 점수·보더·링크에 넘기려면 `charts_of`가 필요하다."""
    assert isinstance(table, WorkTable)
    seen: set[str] = set()
    merged = 0

    def to_song(row: Row) -> Sequence[Row] | None:
        nonlocal merged
        title = str(row.cell(tc.SONG).raw)
        if title in seen:
            merged += 1
            return []
        seen.add(title)
        cells = {name: row.cell(name) for name in _SONG_LEVEL_COLUMNS if name in row.cells}
        return [Row(tc.song_ref(title), MappingProxyType(cells))]

    result = expand_rows(table, to_song)
    steps = ["곡 단위로 합침"] + ([f"겹친 채보 {merged}개 합침"] if merged else [])
    result = replace(result, steps=(*result.steps, *steps), unit="곡")
    return ToolResult(data={"count": result.row_count, "merged": merged}, table=result)


@tool(games=["chunithm"])
async def chart_link(ctx: ToolContext, chart: ChartRef) -> ToolResult:
    """채보 뷰어 링크(sdvx.in, 없으면 유튜브 검색)를 돌려준다."""
    assert isinstance(chart, ResolvedChart)
    link = ctx.songdb.chart_link(chart.song, chart.chart)
    return ToolResult(
        data={"url": link.url, "has_mapping": link.has_mapping},
        display=Display(content=link.url),
        display_mode="optional",
    )


_LINK = "채보 링크"


@tool(games=["chunithm"])
async def add_links(
    ctx: ToolContext, table: Annotated[TableRef, TableNeeds(nonempty=[tc.SONG, tc.DIFFICULTY])]
) -> ToolResult:
    """채보 표에 "채보 링크" 칸을 더한 새 표를 돌려준다. 규칙은 chart_link와 같다(sdvx.in, 없으면 유튜브 검색)."""
    assert isinstance(table, WorkTable)
    mapped = 0

    def cells_for(row: Row) -> dict[str, Cell]:
        nonlocal mapped
        title, code = _row_key(row)
        song = ctx.songdb.song_by_title(title)
        chart_record = None if song is None else song.charts.get(code)
        if song is None or chart_record is None:
            return {_LINK: cell(None, "링크 없음")}
        link = ctx.songdb.chart_link(song, chart_record)
        mapped += int(link.has_mapping)
        return {_LINK: cell(link.url)}

    extended = extend_table(table, [Column(name=_LINK, label=_LINK)], cells_for, steps=["채보 링크"])
    return ToolResult(data={"count": extended.row_count, "with_mapping": mapped}, table=extended)


def _row_key(row: Row) -> tuple[str, str]:
    title, _chart_type, code = tc.row_chart_key(row)
    return title, code


# 어떤 표에든 붙일 수 있는 곡 정보 칸(2026-11-28 사용자 요청 "표에 버전 추가해줘"). 팩은 팩이 있는 게임만.
_SONG_INFO_COLUMNS = (tc.VERSION, tc.PACK, tc.ARTIST, tc.LEVEL, tc.NOTE_COUNT)


@tool()
async def add_song_info(
    ctx: ToolContext,
    table: Annotated[TableRef, TableNeeds(nonempty=[tc.SONG])],
    columns: list[str],
) -> ToolResult:
    """표에 곡 정보 칸(버전·작곡가·레벨·노트 수, Arcaea는 팩)을 더해 보이게 한 새 표를 돌려준다. 레이팅표(best)·상수표·
    폴더·점수 붙인 표처럼 곡 칸이 있는 표면 무엇이든 받고, 행 순서·묶음·머리말(최종 레이팅)은 그대로다.
    "레이팅표에 버전 넣어서 그려줘"는 best → add_song_info(columns=["버전"]) → table_image다. 표에 이미 있는 칸이면
    보이게만 한다. 레벨·노트 수는 채보 행에서만 찬다."""
    assert isinstance(table, WorkTable)
    allowed = tuple(name for name in _SONG_INFO_COLUMNS if name != tc.PACK or profile_for(ctx.game).has_packs)
    unknown = [name for name in columns if name not in allowed]
    if not columns or unknown:
        got = f" (받은 것: {'·'.join(unknown)})" if unknown else ""
        return ToolResult(error=f"더할 수 있는 칸은 {'·'.join(allowed)}이다{got}")
    wanted = tuple(dict.fromkeys(columns))

    def cells_for(row: Row) -> dict[str, Cell]:
        title, chart_type, code = tc.row_chart_key(row)
        song = ctx.songdb.song_by_title(title)
        if song is None:
            return {name: tc.text_cell(None) for name in wanted}
        chart_record = ctx.songdb.chart_for(title, code, chart_type) if row.cell(tc.DIFFICULTY).filled else None
        cells = tc.song_cells(song, wanted) if chart_record is None else tc.chart_cells(song, chart_record, wanted)
        return {name: cells.get(name, tc.text_cell(None)) for name in wanted}

    extended = extend_table(
        table, tc.common_columns(*wanted, game=ctx.game), cells_for, steps=["·".join(wanted)], keep_summary=True
    )
    # 이미 있던 칸(검색 표의 숨은 버전 칸 등)도 보이게 한다.
    shown = replace(
        extended,
        columns=tuple(replace(c, hidden_in_text=False) if c.name in wanted else c for c in extended.columns),
    )
    return ToolResult(data={"count": shown.row_count, "columns": list(wanted)}, table=shown)


@tool(mutates=True)
async def alias_add(ctx: ToolContext, song: SongQuery, alias: str, game: GameRef | None = None) -> ToolResult:
    """곡 별칭을 봇 전역으로 등록한다(모든 서버·모든 플레이어에게 적용). 사용자가 그 곡이 맞다고 확인한 뒤에만 부른다."""
    assert isinstance(song, SongRecord)
    try:
        await ctx.songdb.add_alias(alias=alias, song_title=song.title, added_by=ctx.player_id)
    except ValueError as exc:
        return ToolResult(error=str(exc))
    return ToolResult(
        data={"alias": alias, "song": song.title},
        display=Display(content=f"'{alias}' → {song.title}로 등록했어."),
        display_mode="optional",
    )


@tool(mutates=True)
async def alias_remove(ctx: ToolContext, alias: str, game: GameRef | None = None) -> ToolResult:
    """별칭을 지운다. 추가한 사람이나 admin만 할 수 있다."""
    row = await ctx.songdb.get_alias(alias=alias)
    if row is None:
        return ToolResult(error="그런 별칭이 없어")
    if row.added_by != ctx.player_id and "admin" not in ctx.tags:
        return ToolResult(error="추가한 사람이나 admin만 지울 수 있어")
    await ctx.songdb.remove_alias(alias=alias, removed_by=ctx.player_id)
    return ToolResult(data={"alias": alias}, display=Display(content=f"'{alias}' 별칭을 지웠어."), display_mode="optional")
