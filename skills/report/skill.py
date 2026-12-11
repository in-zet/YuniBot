# skills/report/skill.py
from __future__ import annotations

import json
import logging
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import replace
from decimal import ROUND_DOWN, Decimal
from enum import StrEnum
from typing import Annotated, Any, NamedTuple

from chuni_penguin.adapters.errors import AuthenticationError, MaintenanceError
from chuni_penguin.types.score import RecentScore

from core.decorators import on, tool
from core.events import Section, Stage
from core.resolvers import ResolutionError
from core.tables import (
    EMPTY_CELL,
    Cell,
    Column,
    Group,
    Row,
    RowRef,
    TableBuilder,
    TableNeeds,
    WorkTable,
    cell,
    derive_table,
    extend_table,
)
from core.tool_types import (
    ChartRef,
    DifficultyRef,
    Display,
    GameRef,
    PlayerRef,
    ScoreRef,
    TableRef,
    ToolContext,
    ToolResult,
)
from services.common.players import Player, target_player
from services.game import table_columns as tc
from services.game.chart_ref import ResolvedChart
from services.game.play_counts import PlayCountState
from services.game.profile import GameProfile
from services.game.rating_format import (
    rating_delta_text,
    rating_text,
    score_text,
    song_rating_text,
    to_four_places,
)
from services.game.records import (
    ChartKey,
    ChartUpdate,
    FrameMetrics,
    PbRow,
    RatingDeltas,
    SyncDiff,
)
from services.game.records_calc import average_rating
from services.game.registry import profile_for
from services.game.songdb import ConstRangeHit

logger = logging.getLogger(__name__)

# 판정 수(상세 판정)는 CHUNITHM-NET 플레이 상세 페이지를 한 곡씩 따로 열어야 붙는다.
# 설계서가 고정한 상한이다 — 바꾸지 않는다.
_DETAIL_LIMIT = 20
_UNKNOWN = "계산 불가"
_SSS_TIER = frozenset({"SSS", "SSS+"})
# analyze의 랭크 분포를 높은 랭크부터 보여 주는 순서.
_RANK_ORDER: tuple[str, ...] = (
    "SSS+", "SSS", "SS+", "SS", "S+", "S", "AAA", "AA", "A", "BBB", "BB", "B", "C", "D",
)
_NOT_SYNCED_ERROR = "아직 동기화한 기록이 없어. /동기화를 먼저 해 줘."
_REPORT_ORDER = 10


class BestKind(StrEnum):
    BEST = "best"
    NEW = "new"
    BOTH = "both"


# ---------------------------------------------------------------- 공통 도우미


async def _target_player(ctx: ToolContext, player: PlayerRef | None) -> Player | ToolResult:
    return await target_player(ctx, player)


def _profile(ctx: ToolContext) -> GameProfile:
    return profile_for(ctx.game)


def _song_rating(value: Decimal | None, profile: GameProfile) -> str:
    return song_rating_text(value, unknown=_UNKNOWN, places=profile.song_rating_places)


def _overall(value: Decimal | None, profile: GameProfile) -> str:
    """플레이어 전체 레이팅(CHUNITHM 소수 넷째 자리, maimai 정수)."""
    return rating_text(value, unknown=_UNKNOWN, places=profile.overall_places)


def _average(value: Decimal | None) -> str:
    """프레임 평균(곡 레이팅의 평균이라 두 게임 모두 소수 넷째 자리)."""
    return rating_text(value, unknown=_UNKNOWN)


def _delta(current: Decimal | None, previous: Decimal | None, *, places: int | None = None) -> str:
    if current is None or previous is None:
        return _UNKNOWN
    return rating_delta_text(current, previous) if places is None else rating_delta_text(current, previous, places=places)


def _score(value: int, profile: GameProfile) -> str:
    return score_text(value, percent=profile.score_is_percent)


def _const_text(const: float | None) -> str:
    return "" if const is None else f" {const}"


def _short_date(iso_date: str) -> str:
    """"2026-10-08" → "10/08"."""
    return f"{iso_date[5:7]}/{iso_date[8:10]}"


def _contribution(rating: Decimal | None, profile: GameProfile) -> str:
    # 전체 레이팅 = 프레임 곡 레이팅 합 / rating_divisor(CHUNITHM 50). 곡 레이팅이 둘째 자리 값이라 /50은
    # 넷째 자리에서 정확히 끝난다(반올림이 필요 없다). maimai는 나누지 않아 곡 레이팅 그대로다.
    if rating is None:
        return _UNKNOWN
    share = to_four_places(rating) / profile.rating_divisor
    # Arcaea(÷60)는 나눗셈이 안 끝난다 — 그때만 다섯째 자리에서 버린다(CHUNITHM ÷50·maimai ÷1은 그대로 끝난다).
    cut = share.quantize(Decimal("0.00001"), rounding=ROUND_DOWN)
    return str(share if cut == share else cut)


def _const_range_texts(min_const: float | None, max_const: float | None) -> list[str]:
    """표의 과정(steps)에 적는 상수 범위."""
    if min_const is None and max_const is None:
        return []
    low = "" if min_const is None else f"{min_const:.1f}"
    high = "" if max_const is None else f"{max_const:.1f}"
    return [f"상수 {low}~{high}"]


def _pb_data(row: PbRow, profile: GameProfile) -> dict[str, Any]:
    data: dict[str, Any] = {
        "song_title": row.song_title, "difficulty": row.difficulty, "score": row.score, "rank": row.rank,
        "clear_lamp": row.clear_lamp, "combo_lamp": row.combo_lamp, "chain_lamp": row.chain_lamp,
        "const": row.const, "rating": _song_rating(row.rating, profile),
    }
    if row.chart_type:
        data["chart_type"] = row.chart_type
    if row.dx_score is not None:
        data["dx_score"] = row.dx_score
    return data


def _metric_labels(profile: GameProfile) -> dict[str, str]:
    """신곡 틀이 없는 게임(Arcaea)은 신곡 평균 줄을 뺀다."""
    labels = {
        "computed_rating": profile.rating_label.ljust(8),
        "best30_average": profile.best_label.ljust(8),
    }
    if profile.new_frame_size:
        labels["new20_average"] = profile.new_label.ljust(8)
    return labels


def _metric_text(key: str, value: Decimal | None, profile: GameProfile) -> str:
    return _overall(value, profile) if key == "computed_rating" else _average(value)


# ---------------------------------------------------------------- 도구


@tool()
async def profile(ctx: ToolContext, player: PlayerRef | None = None, game: GameRef | None = None) -> ToolResult:
    """닉네임, 레이팅·베스트 평균·신곡 평균(CHUNITHM은 베스트 30·신곡 20, maimai는 구곡 35·신곡 15)의 지금 값, 전체 플레이 수("몇 판 했어" — CHUNITHM·maimai는 크레딧 수, Arcaea는 scope부터의 플레이 횟수), 마지막 동기화 시각을 보여준다. player를 비우면 본인이다."""
    target = await _target_player(ctx, player)
    if isinstance(target, ToolResult):
        return target
    summary = await ctx.records.latest_sync_summary(target.id)
    if summary is None:
        return ToolResult(error=_NOT_SYNCED_ERROR)
    game_profile = _profile(ctx)
    labels = _metric_labels(game_profile)

    # 직전 동기화 대비 변화량은 여기서 안 보여준다 — 동기화 리포트(세션 맥락) 전용이다
    # (사용자 확인 2026-10-18: 단순 조회에 변화량을 같이 보여줄 근거가 없었다).
    data: dict[str, Any] = {
        "player_id": target.id,
        "nickname": summary.nickname,
        "computed_rating": _overall(summary.computed_rating, game_profile),
        "best30_average": _average(summary.best30_average),
        "new20_average": _average(summary.new20_average),
        "last_synced_at": summary.last_synced_at,
    }
    if not game_profile.new_frame_size:
        del data["new20_average"]
    lines = [
        f"{summary.nickname or '(닉네임 없음)'}",
        *(f"{label}  {data[key]}" for key, label in labels.items()),
    ]
    plays_label = game_profile.total_plays_label
    if summary.total_plays is None:
        data["total_plays"] = {"label": plays_label, "current": "아직 모름"}
    else:
        state = await ctx.play_counts.state(target.id)
        scope = _play_count_scope(state) if state is not None else ""
        data["total_plays"] = {"label": plays_label, "current": summary.total_plays, **({"scope": scope} if scope else {})}
        count = f"{scope} {summary.total_plays:,}회" if scope else f"{summary.total_plays:,}"
        lines.append(f"{plays_label.ljust(8)}  {count}")
    lines.append(f"마지막 동기화  {summary.last_synced_at}")
    return ToolResult(data=data, display=Display(content="\n".join(lines)), display_mode="optional")


_CONTRIBUTION = "기여"
_SCORE_TAIL = (tc.CONST, tc.SCORE, tc.RANK, tc.LAMP, tc.RATING)


def _best_columns(game: str) -> tuple[str, ...]:
    return (*tc.identity_columns(game), *_SCORE_TAIL)


def _best_row_format(game: str) -> str:
    # 한 줄 서식(램프는 글자 출력에서 숨긴다 — 줄 모양은 지금 베스트 줄 그대로).
    word = profile_for(game).rating_label  # Arcaea는 "곡 포텐셜"(칸 이름은 그대로 "곡 레이팅")
    return f"{tc.identity_format(game)} {{상수}}  {{점수}} {{랭크}}  곡 {word} {{곡 레이팅}}"


def _pb_row_cells(row: PbRow, rank_scores: dict[str, int], game: str, *, weight: int = 1) -> dict[str, Cell]:
    """`weight`는 그 곡을 몇 번 세는가(Arcaea 베스트 상위 10곡은 2)."""
    profile = profile_for(game)
    cells = {
        **tc.identity_cells(row.song_title, row.chart_type, row.difficulty, game),
        tc.CONST: tc.const_cell(row.const),
        **tc.pb_cells(row, rank_scores, game=game),
    }
    rating = row.rating * weight if row.rating is not None else None
    cells[_CONTRIBUTION] = (
        cell(float(rating / profile.rating_divisor), _contribution(rating, profile))
        if rating is not None
        else cell(None, _UNKNOWN)
    )
    return cells


@tool()
async def best(
    ctx: ToolContext,
    player: PlayerRef | None = None,
    kind: BestKind = BestKind.BOTH,
    version: str | None = None,
    game: GameRef | None = None,
) -> ToolResult:
    """베스트 30과 신곡 20 표(maimai는 구곡 35와 신곡 15)에 채보, 점수, 곡 레이팅, 전체 레이팅 기여도를 담아 돌려준다. kind는 best(베스트·구곡), new(신곡), both(둘 다).
    version에 곡 DB의 버전 이름(츄니즘 "X-VERSE", maimai "PRiSM" 등)을 주면 이전 버전 기준 레이팅표다 — 지금 기록·상수·레이팅
    공식 그대로, 그 버전 곡을 신곡으로, 그 전 곡을 베스트(구곡)로 나누고 그때 없던 곡은 뺀다. 표 요약에 "지금 레이팅"도 같이 있다."""
    target = await _target_player(ctx, player)
    if isinstance(target, ToolResult):
        return target
    try:
        kind = BestKind(kind)
    except ValueError:
        return ToolResult(error="kind는 best, new, both 중 하나여야 해.")
    game_profile = _profile(ctx)
    if version is not None and version not in game_profile.version_order:
        return ToolResult(error=f"'{version}'은 곡 DB의 버전 이름이 아니야. 버전 이름: {', '.join(game_profile.version_order)}")
    summary = await ctx.records.latest_sync_summary(target.id)
    if summary is None:
        return ToolResult(error=_NOT_SYNCED_ERROR)
    as_of = await ctx.records.frames_as_of(target.id, version) if version is not None else None
    if as_of is not None:
        best_rows, new_rows = as_of.best, as_of.new
        best_average, new_average = as_of.metrics.best30_average, as_of.metrics.new20_average
        rating = as_of.metrics.computed_rating
    else:
        best_rows, new_rows = await ctx.records.current_frames(target.id)
        if not best_rows and not new_rows:
            return ToolResult(error=_NOT_SYNCED_ERROR)
        best_average, new_average = summary.best30_average, summary.new20_average
        rating = summary.computed_rating
    profile_row = await ctx.records.player_profile(target.id)

    # 변화량은 여기서 안 보여준다 — profile()과 같은 이유(동기화 리포트 전용).
    frames: list[tuple[str, list[PbRow], Decimal | None]] = []
    if kind in (BestKind.BEST, BestKind.BOTH):
        frames.append((game_profile.best_label, best_rows, best_average))
    if kind in (BestKind.NEW, BestKind.BOTH) and game_profile.new_frame_size:
        frames.append((game_profile.new_label, new_rows, new_average))

    header: dict[str, str] = {"닉네임": summary.nickname or "(닉네임 없음)"}
    if profile_row is not None and profile_row.level is not None:
        header["레벨"] = str(profile_row.level)
    if version is not None:
        header["기준 버전"] = version
    header[game_profile.rating_label] = _overall(rating, game_profile)
    data: dict[str, Any] = {"player_id": target.id, "kind": kind.value, "computed_rating": _overall(rating, game_profile)}
    if as_of is not None:
        header["지금 레이팅"] = _overall(as_of.current.computed_rating, game_profile)
        if as_of.excluded:
            header["그때 없던 곡이라 뺀 기록"] = f"{as_of.excluded}채보"
    table = _frame_table(ctx, target.id, frames, header)
    if as_of is not None:
        table = replace(
            table,
            steps=(
                f"{version} 기준 {game_profile.rating_label}표 (기록·상수·{game_profile.rating_label} 공식은 지금, 나중에 추가된 채보는 못 가림)",
                *table.steps,
            ),
        )
        data |= {
            "version": version,
            "current_computed_rating": _overall(as_of.current.computed_rating, game_profile),
            "excluded_records": as_of.excluded,
        }
    return ToolResult(data=data, table=table)


_TOP_PREFIX = "상위 "


def _split_doubled(
    frames: list[tuple[str, list[PbRow], Decimal | None]], profile: GameProfile
) -> list[tuple[str, list[PbRow], Decimal | None]]:
    """두 번 세는 위쪽 곡이 있는 게임(Arcaea 상위 10곡)은 베스트 묶음을 "상위 10"·"하위 40"으로 나눈다(2026-11-28
    사용자 요청). 묶음 평균은 그 묶음 곡 포텐셜의 평균이다."""
    count = profile.best_double_count
    if not count:
        return frames
    split: list[tuple[str, list[PbRow], Decimal | None]] = []
    for title, rows, average in frames:
        if title != profile.best_label:
            split.append((title, rows, average))
            continue
        top, rest = rows[:count], rows[count:]
        split.append((f"{_TOP_PREFIX}{count}", top, average_rating([r.rating for r in top]) if top else None))
        split.append((f"하위 {profile.best_frame_size - count}", rest,
                      average_rating([r.rating for r in rest]) if rest else None))
    return split


def _frame_table(
    ctx: ToolContext, subject: str, frames: list[tuple[str, list[PbRow], Decimal | None]], header: dict[str, str],
    *, assumed: Mapping[ChartKey, str] | None = None,
) -> WorkTable:
    """베스트·신곡 프레임 표(`best`와 `what_if`가 같이 쓴다). `assumed`는 가정으로 바뀐 채보 → 가정 표시("가정 AP" 등)."""
    builder = TableBuilder(subject=subject, unit="채보")
    tc.add_columns(builder, *_best_columns(ctx.game), game=ctx.game)
    builder.column(_CONTRIBUTION, value_type="number", hidden_in_text=True)  # 물을 때만 `columns`로 보인다
    row_format = _best_row_format(ctx.game)
    if assumed is not None:
        builder.column(tc.ASSUMED)
        builder.row_formats([f"{row_format}  ({{{tc.ASSUMED}}})", row_format])
    else:
        builder.row_formats([row_format])
    builder.step(" · ".join(title for title, _, _ in _split_doubled(frames, _profile(ctx))))
    builder.summary(header)

    rank_scores = ctx.terms.rank_scores()
    game_profile = _profile(ctx)
    for title, rows, average in _split_doubled(frames, game_profile):
        doubled = title.startswith(_TOP_PREFIX)
        builder.group(title, {"평균": _average(average)})
        for r in rows:
            cells = _pb_row_cells(r, rank_scores, ctx.game, weight=2 if doubled else 1)
            if assumed is not None:
                mark = assumed.get((r.song_title, r.chart_type, r.difficulty))
                cells[tc.ASSUMED] = cell(mark) if mark else cell(None, "")
            builder.row(tc.chart_ref(r.song_title, r.difficulty, r.chart_type), cells)
    return builder.build()


_SCORE_COLUMNS = (tc.SCORE, tc.RANK, tc.LAMP, tc.RATING)


async def _owner_label(ctx: ToolContext, target: Player) -> str:
    """점수 칸을 더한 표의 `steps`에 적는 "누구 점수"."""
    if target.id == ctx.player_id:
        return "내 점수"
    other = await ctx.records.latest_sync_summary(target.id)
    return f"{other.nickname} 점수" if other is not None and other.nickname else "상대 점수"


@tool()
async def add_scores(
    ctx: ToolContext,
    table: Annotated[TableRef, TableNeeds(nonempty=[tc.SONG, tc.DIFFICULTY])],
    player: PlayerRef | None = None,
    only_played: bool = False,
) -> ToolResult:
    """채보 표에 점수·랭크·램프·곡 레이팅 칸을 더한 새 표를 돌려준다. player를 비우면 본인 기록이고, 기록이 없는 채보는 "기록 없음"이다.
    "내가 친 채보만", "점수 있는 것만"이면 only_played를 켠다 — 기록 있는 채보만 남기고 묶음 안을 상수 높은 순, 같은 상수는
    점수 높은 순으로 줄 세운다."""
    assert isinstance(table, WorkTable)
    target = await _target_player(ctx, player)
    if isinstance(target, ToolResult):
        return target

    key_of = _row_key
    pbs = await ctx.records.pb_rows_for(target.id, [key_of(row) for row in table.rows])
    rank_scores = ctx.terms.rank_scores()

    owner = await _owner_label(ctx, target)
    extended = extend_table(
        table,
        tc.common_columns(*_SCORE_COLUMNS, game=ctx.game),
        lambda row: tc.pb_cells(pbs.get(key_of(row)), rank_scores, game=ctx.game),
        steps=[owner],
    )
    if only_played:
        extended = _played_by_const_then_score(extended, lambda row: key_of(row) in pbs)
        if not extended.row_count:
            return ToolResult(
                data={"player_id": target.id, "count": 0}, table=replace(extended, subject=target.id),
                display=Display(content="점수가 있는 채보가 없어."),
            )
    return ToolResult(
        data={"player_id": target.id, "with_record": len(pbs), "count": extended.row_count},
        table=replace(extended, subject=target.id),
    )


def _played_by_const_then_score(table: WorkTable, played: Callable[[Row], bool]) -> WorkTable:
    """기록 있는 행만 남기고 묶음 안을 상수 높은 순 → 점수 높은 순으로(2026-11-28 사용자 결정). 상수를 모르면 맨 뒤."""

    def order(row: Row) -> tuple[float, int]:
        const, score = row.cell(tc.CONST).raw, row.cell(tc.SCORE).raw
        return (
            -(float(const) if isinstance(const, int | float) else float("-inf")),
            -(score if isinstance(score, int) else -1),
        )

    groups = [Group(group.title, tuple(sorted((r for r in group.rows if played(r)), key=order))) for group in table.groups]
    return derive_table(table, groups, steps=["점수 있는 것만 · 상수→점수 순"])


_CONST_TABLE_TAIL = (tc.CONST, tc.SCORE, tc.RANK, tc.LAMP, tc.RATING)


@tool()
async def const_table(
    ctx: ToolContext,
    min_const: float = 0,
    max_const: float | None = None,
    difficulty: DifficultyRef | None = None,
    only_played: bool = False,
    table: Annotated[TableRef | None, TableNeeds(nonempty=[tc.SONG, tc.DIFFICULTY])] = None,
    player: PlayerRef | None = None,
    game: GameRef | None = None,
) -> ToolResult:
    """상수표: 채보를 상수별로 묶고(큰 상수부터), 묶음 안은 난이도가 높은 순, 같은 난이도는 점수 높은 순으로
    늘어놓은 표에 점수·랭크·램프·곡 레이팅을 붙여 준다. 상수를 모르는 채보는 빠진다.
    조건이 상수 범위와 난이도 하나뿐이면 바로 찾는다(table을 비운다): 위쪽 한계를 말하지 않았으면 max_const를
    비운다("15 이상"). "15대"는 15.0~15.9다. 난이도를 말하지 않았으면 비워 모든 난이도를 보인다. 상수 범위도 다른
    조건도 안 말했으면 되묻는다(0부터 전부로 지어내지 않는다).
    그 밖의 조건(신곡, 난이도 둘 이상·범위, 레벨·버전·노트 수·곡명·Arcaea 팩)이 하나라도 있으면 먼저 find_songs로 그 조건
    전부의 표를 만들고 그 표를 table에 줘라 — find_songs+add_scores로 이어 붙이지 않는다(상수 묶음·정렬이 없어진다).
    table과 min_const/max_const를 같이 주면 둘 다 적용한다(표의 채보 중 그 상수 범위만). difficulty는 table과 같이 쓰지
    않는다 — 난이도는 find_songs에서 거른다.
    기록 없는 채보도 기본으로 넣고(기록 없음), 사람이 "점수 있는 것만"이라고 했을 때만 only_played를 켠다. 누구 기록인지 말하지 않았으면 player를
    비운다. 그림("상수표 그림으로")은 이 표를 table_image에 넘긴다."""
    target = await _target_player(ctx, player)
    if isinstance(target, ToolResult):
        return target
    code: str | None = None
    if table is not None:
        assert isinstance(table, WorkTable)
        hits = [
            hit for hit in _hits_from_table(ctx, table)
            if hit.chart.const is not None and min_const <= hit.chart.const
            and (max_const is None or hit.chart.const <= max_const)
        ]
    else:
        code = tc.difficulty_code(difficulty)
        hits = ctx.songdb.find_songs(min_const=min_const, max_const=max_const, difficulty=code)
    pbs = await ctx.records.pb_rows_for(target.id, [_hit_key(hit) for hit in hits])
    if only_played:
        hits = [hit for hit in hits if _hit_key(hit) in pbs]
    difficulty_rank = {name: index for index, name in enumerate(_profile(ctx).long_to_short)}

    def order(hit: ConstRangeHit) -> tuple[float, int, int, str, str]:
        assert hit.chart.const is not None  # min_const를 줬으니 상수를 아는 채보만 온다
        pb = pbs.get(_hit_key(hit))
        long_name = tc.SHORT_TO_LONG_DIFFICULTY.get(hit.chart.difficulty, hit.chart.difficulty)
        # 상수 → 난이도 → 점수가 모두 높은 쪽이 먼저. 기록 없는 채보는 점수 -1이라 같은 난이도 맨 뒤.
        return (
            -hit.chart.const, -difficulty_rank.get(long_name, -1), -(pb.score if pb else -1), hit.song.title,
            hit.chart.chart_type,
        )

    rank_scores = ctx.terms.rank_scores()
    identity = tc.identity_columns(ctx.game)
    builder = TableBuilder(subject=target.id, unit="채보")
    tc.add_columns(builder, *identity, *_CONST_TABLE_TAIL, game=ctx.game)
    builder.step(" ".join(
        part for part in (
            # table 경로의 min_const 기본값 0은 "범위 안 줌"이라 steps에 쓰지 않는다.
            tc.const_range_text(None if table is not None and not min_const else min_const, max_const), code,
        )
        if part
    ))
    builder.step(await _owner_label(ctx, target))
    if only_played:
        builder.step("점수 있는 것만")
    if not hits:
        # 0채보라도 표를 돌려준다. 표가 없으면 턴의 마지막 표(앞서 만든 find_songs 표)가 상수표처럼 보인다.
        return ToolResult(
            data={"count": 0},
            table=builder.build(),
            display=Display(content="점수가 있는 채보가 없어." if only_played else "해당 범위의 채보가 없어."),
        )
    current: float | None = None
    for hit in sorted(hits, key=order):
        if hit.chart.const != current:
            current = hit.chart.const
            builder.group(f"{current:.1f}")
        builder.row(
            tc.chart_ref(hit.song.title, hit.chart.difficulty, hit.chart.chart_type),
            {
                **tc.chart_cells(hit.song, hit.chart, (*identity, tc.CONST)),
                **tc.pb_cells(pbs.get(_hit_key(hit)), rank_scores, game=ctx.game),
            },
        )
    return ToolResult(
        data={"player_id": target.id, "count": len(hits), "with_record": sum(1 for h in hits if _hit_key(h) in pbs)},
        table=builder.build(),
    )


def _hit_key(hit: ConstRangeHit) -> tuple[str, ...]:
    return tc.pb_key(hit.song.title, hit.chart.chart_type, hit.chart.difficulty)


def _hits_from_table(ctx: ToolContext, table: WorkTable) -> list[ConstRangeHit]:
    """다른 도구(find_songs 등)가 만든 표를 상수표 재료로 바꾼다. 상수를 모르는 채보는 뺀다."""
    hits: list[ConstRangeHit] = []
    for row in table.rows:
        title, chart_type, code = tc.row_chart_key(row)
        song = ctx.songdb.song_by_title(title)
        chart = ctx.songdb.chart_for(title, code, chart_type)
        if song is not None and chart is not None and chart.const is not None:
            hits.append(ConstRangeHit(song=song, chart=chart))
    return hits


def _row_key(row: Row) -> tuple[str, ...]:
    return tc.pb_key(*tc.row_chart_key(row))


_CONST_BAND = "report.const_band"
_BAND = "상수대"
_BAND_COUNT = "채보 수"
_BAND_AVERAGE = "평균 점수"
_BAND_RANKS = "랭크 분포"
_ANALYZE_FORMAT = "{상수대}대  {채보 수}채보  평균 {평균 점수}  ({랭크 분포})"
_UPSIDE = "상승폭"
_PLAY = "report.play"
_PLAY_TIME = "플레이 시각"
_JUDGEMENT_COLUMNS = ("JC", "J", "A", "M")
_RECENT_FORMATS = (
    "{곡} {난이도}  {점수} {랭크}  JC {JC} / J {J} / A {A} / M {M}",
    "{곡} {난이도}  {점수} {랭크}",
)


def _judgement_cells(score: RecentScore) -> dict[str, Cell]:
    """판정 수 칸. 판정 상세를 못 받은 플레이(앞 20개 밖)는 칸을 만들지 않는다."""
    j = score.judgements
    if j is None:
        return {}
    values = (j.justice_critical, j.justice, j.attack, j.miss)
    return {name: cell(value) for name, value in zip(_JUDGEMENT_COLUMNS, values, strict=True)}


# ---------------------------------------------------------------- 플레이 횟수 (2026-11-27 사용자 요청, 2026-11-28 저장 방식)

_PLAY_COUNT = "플레이 횟수"
_NOT_COLLECTED = "플레이 횟수는 동기화할 때 같이 모아 두는데, 아직 모은 적이 없어."
_COLLECTING = "지금 플레이 횟수를 모으는 중이야. 조금 뒤에 다시 물어봐 줘."


async def _collect_play_counts(ctx: ToolContext) -> None:
    """동기화 저장 직후 배경에서 돈다(알림 이벤트 핸들러는 배경 작업이다). 실패해도 다음 동기화 때 다시 한다."""
    try:
        await ctx.play_counts.collect(ctx.player_id, ctx=ctx)
    except (MaintenanceError, AuthenticationError, ConnectionError):
        logger.warning("%s 플레이 횟수 수집을 못 했다(점검·로그인)", ctx.game, exc_info=True)
    except Exception:
        logger.exception("%s 플레이 횟수 수집 실패", ctx.game)


@on("chunithm.sync.saved")
async def on_sync_saved(ctx: ToolContext, payload: dict[str, Any]) -> None:
    await _collect_play_counts(ctx)


@on("maimai.sync.saved")
async def on_maimai_sync_saved(ctx: ToolContext, payload: dict[str, Any]) -> None:
    await _collect_play_counts(ctx)


@tool()
async def play_count(ctx: ToolContext, chart: ChartRef, game: GameRef | None = None) -> ToolResult:
    """채보 하나를 지금까지 몇 번 쳤는지(플카) 본인 저장값으로 답한다("크로노 마스 몇 번 쳤어?", "크로노 마스 플카").
    동기화 뒤 배경에서 NET 곡 상세로 모아 둔 값이다. 여러 채보면 그 채보 표를 add_play_counts에 준다."""
    assert isinstance(chart, ResolvedChart)
    label = f"{chart.song.title} {f'{chart.chart.chart_type} ' if chart.chart.chart_type else ''}{chart.chart.difficulty}"
    state = await ctx.play_counts.state(ctx.player_id)
    if state is None:
        return ToolResult(error=_COLLECTING if ctx.play_counts.collecting(ctx.player_id) else _NOT_COLLECTED)
    key = ctx.play_counts.key_for(chart.song.title, chart.chart.chart_type, chart.chart.difficulty)
    found = await ctx.play_counts.counts(ctx.player_id, [key]) if key is not None else {}
    if key is not None and key in found:
        counts = found[key]
        if counts is None:
            return ToolResult(error=f"{label} — {_profile(ctx).net_name}이 곡 상세를 막아 둔 곡이라 플레이 횟수를 몰라.")
        count = counts.get(chart.chart.difficulty, 0)
    elif state.complete:
        count = 0  # 마지막 수집이 친 곡을 모두 받았는데 없으면 안 친 곡이다
    else:
        return ToolResult(error=f"{label}의 플레이 횟수는 아직 못 받았어. 다음 동기화 때 다시 받아 둘게.")
    scope = _play_count_scope(state)
    return ToolResult(
        data={"song": chart.song.title, "chart_type": chart.chart.chart_type, "difficulty": chart.chart.difficulty,
              "play_count": count, "as_of": state.updated_at, **({"scope": scope} if scope else {})},
        display=Display(content=f"{label}  {f'{scope} ' if scope else ''}{count}회"),
        display_mode="optional",
    )


def _play_count_scope(state: PlayCountState) -> str:
    """횟수가 세는 기간. Arcaea Online은 올해 횟수만 줘서 해마다 쌓은 것이라 쌓기 시작한 해부터다("2026년부터")."""
    return f"{state.since_year}년부터" if state.since_year is not None else ""


@tool()
async def add_play_counts(
    ctx: ToolContext, table: Annotated[TableRef, TableNeeds(nonempty=[tc.SONG, tc.DIFFICULTY])]
) -> ToolResult:
    """채보 표에 "플레이 횟수"(플카) 칸을 더한 새 표를 돌려준다(본인 저장값). 숫자 칸이라
    "플카 5 이상"은 이 표에 table_query(where 플레이 횟수 >= 5)를 건다. 안 친 채보는 0회, 아직 못 받은 곡은 "모름"."""
    assert isinstance(table, WorkTable)
    state = await ctx.play_counts.state(ctx.player_id)
    if state is None:
        return ToolResult(error=_COLLECTING if ctx.play_counts.collecting(ctx.player_id) else _NOT_COLLECTED)
    keys: dict[int, Any] = {}  # 행 위치 → 저장 키
    for position, row in enumerate(table.rows):
        title, chart_type, difficulty = tc.row_chart_key(row)
        key = ctx.play_counts.key_for(title, chart_type, difficulty)
        if key is not None:
            keys[position] = key
    found = await ctx.play_counts.counts(ctx.player_id, list(keys.values()))
    positions = {id(row): position for position, row in enumerate(table.rows)}

    def cells_for(row: Row) -> dict[str, Cell]:
        key = keys.get(positions[id(row)])
        counts = found.get(key) if key is not None else None
        if counts is None:
            if key is not None and key not in found and state.complete:
                return {_PLAY_COUNT: cell(0, "0회")}
            return {_PLAY_COUNT: cell(None, "모름")}
        n = counts.get(tc.row_chart_key(row)[2], 0)
        return {_PLAY_COUNT: cell(n, f"{n}회")}

    extended = extend_table(
        table, [Column(name=_PLAY_COUNT, label=_PLAY_COUNT, value_type="number", short_label="카운트")], cells_for,
        # 기준 시점(마지막 동기화)은 `data.as_of`에만 둔다 — 표 머리에 적으면 모델이 답마다 따라 말했다(2026-11-28).
        steps=[f"플레이 횟수({scope})" if (scope := _play_count_scope(state)) else "플레이 횟수"],
    )
    unknown = sum(1 for row in extended.rows if row.cell(_PLAY_COUNT).raw is None)
    return ToolResult(
        data={"count": extended.row_count, "unknown": unknown, "as_of": state.updated_at,
              "collecting": ctx.play_counts.collecting(ctx.player_id)},
        table=extended,
    )


@tool(cost="network", games=["chunithm"])
async def recent(ctx: ToolContext, player: PlayerRef | None = None, count: int = 10) -> ToolResult:
    """CHUNITHM-NET 최근 플레이 이력을 count개 표로 보여준다. 판정 수는 앞 20개에만 붙는다."""
    target = await _target_player(ctx, player)
    if isinstance(target, ToolResult):
        return target
    count = max(1, count)
    try:
        scores = await ctx.chunithm_net.get_recent_scores(target.id, ctx=ctx)
        # 보여 줄 만큼만 넘긴다 — 상세 판정은 곡마다 따로 요청하므로, 안 보여 줄 곡까지 열지 않는다.
        scores = await ctx.chunithm_net.enrich_recent_with_detail(
            target.id, scores[:count], limit=_DETAIL_LIMIT, ctx=ctx
        )
    except MaintenanceError:
        return ToolResult(error="CHUNITHM-NET이 점검 중이야. 점검이 끝나면 다시 해 줘.")
    except (AuthenticationError, ConnectionError):
        if target.id == ctx.player_id:
            return ToolResult(error="로그인이 풀렸어. /로그인 세가로 다시 연결해 줘.")
        return ToolResult(error="그 사람은 CHUNITHM-NET 로그인이 안 돼 있어서 최근 기록을 못 가져와.")

    if not scores:
        return ToolResult(data={"player_id": target.id, "count": 0}, display=Display(content="최근 플레이가 없어."))
    builder = TableBuilder(subject=target.id, unit="플레이")
    tc.add_columns(builder, tc.SONG, tc.DIFFICULTY, tc.SCORE, tc.RANK)
    for name in _JUDGEMENT_COLUMNS:
        builder.column(name, value_type="number")
    builder.column(_PLAY_TIME, hidden_in_text=True)
    builder.row_formats(_RECENT_FORMATS)
    builder.step("최근 플레이")
    if len(scores) > _DETAIL_LIMIT:
        builder.summary({"판정 수": f"앞 {_DETAIL_LIMIT}개에만 있음"})
    rank_scores = ctx.terms.rank_scores()
    for number, score in enumerate(scores, start=1):
        difficulty = score.chart.difficulty.short()
        played = score.achieved_at.isoformat() if score.achieved_at is not None else ""
        key = json.dumps([number, played, score.song.title, difficulty], ensure_ascii=False)
        builder.row(
            RowRef(_PLAY, key),
            {
                tc.SONG: tc.song_cell(score.song.title),
                tc.DIFFICULTY: tc.difficulty_cell(difficulty),
                tc.SCORE: tc.score_cell(score.score),
                tc.RANK: tc.rank_cell(str(score.rank), rank_scores),
                **_judgement_cells(score),
                _PLAY_TIME: cell(played, f"{score.achieved_at:%m/%d %H:%M}") if played else EMPTY_CELL,
            },
        )
    return ToolResult(
        data={"player_id": target.id, "count": len(scores), "detail_limit": _DETAIL_LIMIT},
        table=builder.build(),
    )


@tool()
async def record(
    ctx: ToolContext, chart: ChartRef, player: PlayerRef | None = None, game: GameRef | None = None
) -> ToolResult:
    """채보 하나의 최고 기록(점수, 랭크, 램프, 곡 레이팅)을 보여준다. player를 비우면 본인이다."""
    assert isinstance(chart, ResolvedChart)
    target = await _target_player(ctx, player)
    if isinstance(target, ToolResult):
        return target
    row = await ctx.records.pb_row(
        target.id, song_title=chart.song.title, difficulty=chart.chart.difficulty, chart_type=chart.chart.chart_type
    )
    chart_name = " ".join(part for part in (chart.song.title, chart.chart.chart_type, chart.chart.difficulty) if part)
    if row is None:
        return ToolResult(error=f"{chart_name}는 플레이한 기록이 없어.")

    game_profile = _profile(ctx)
    # 클리어 램프가 없는 게임(maimai)은 콤보·싱크 램프를 보인다.
    lamps = (row.clear_lamp, row.combo_lamp) if game_profile.clear_lamp_order else (row.combo_lamp, row.chain_lamp)
    head = " ".join(part for part in (row.song_title, row.chart_type, row.difficulty) if part)
    dx_line = "" if row.dx_score is None else f"\nDX 점수 {row.dx_score:,}"
    content = (
        f"{head}{_const_text(row.const)}\n"
        f"{_score(row.score, game_profile)} {row.rank}  {lamps[0]} / {lamps[1]}{dx_line}\n"
        f"곡 레이팅 {_song_rating(row.rating, game_profile)}"
    )
    return ToolResult(
        data={"player_id": target.id, **_pb_data(row, game_profile)},
        display=Display(content=content),
        display_mode="optional",
    )


class ConstBand(NamedTuple):
    band: int  # 상수의 정수 부분(15.3 → 15)
    chart_count: int
    average_score: int  # 버림
    ranks: dict[str, int]  # 높은 랭크부터


def const_band_stats(
    rows: list[PbRow], *, min_const: float | None, max_const: float | None
) -> tuple[list[ConstBand], int]:
    """상수대(정수 단위)별 채보 수·평균 점수(버림)·랭크 분포. 높은 상수대부터.
    상수를 모르는 채보는 묶지 않고 개수만 따로 돌려준다(상수 범위를 줬으면 그 개수도 0으로 친다)."""
    grouped: dict[int, list[PbRow]] = {}
    unknown = 0
    for row in rows:
        if row.const is None:
            unknown += 1
            continue
        if (min_const is not None and row.const < min_const) or (max_const is not None and row.const > max_const):
            continue
        grouped.setdefault(int(row.const), []).append(row)
    if min_const is not None or max_const is not None:
        unknown = 0

    bands: list[ConstBand] = []
    for band in sorted(grouped, reverse=True):
        members = grouped[band]
        counter = Counter(r.rank for r in members)
        ranks = {rank: counter[rank] for rank in _RANK_ORDER if counter[rank]}
        ranks.update({rank: n for rank, n in counter.items() if rank not in ranks})
        bands.append(
            ConstBand(
                band=band, chart_count=len(members), average_score=sum(r.score for r in members) // len(members),
                ranks=ranks,
            )
        )
    return bands, unknown


@tool()
async def analyze(
    ctx: ToolContext,
    player: PlayerRef | None = None,
    min_const: float | None = None,
    max_const: float | None = None,
    table: Annotated[TableRef | None, TableNeeds(nonempty=[tc.SONG, tc.DIFFICULTY])] = None,
    game: GameRef | None = None,
) -> ToolResult:
    """플레이한 채보를 상수대(정수 단위)로 묶어 평균 점수와 랭크 분포를 보여준다. 기록이 없는 채보는 세지 않는다.
    조건이 상수 범위뿐이면 min_const/max_const로 바로 낸다(table을 비운다, 표 없이 쓰면 내 전체 기록).
    그 밖의 조건(신곡, 레벨, 버전, 난이도, 노트 수, 곡명)이 하나라도 있으면 먼저 find_songs로 그 조건 전부의 표를 만들고
    그 표를 table에 줘라. 폴더처럼 이미 있는 표도 table로 준다("이 폴더 랭크 분포"). table과 min_const/max_const를 같이
    주면 둘 다 적용한다."""
    assert table is None or isinstance(table, WorkTable)
    return await _analyze(ctx, player, min_const, max_const, table)


async def _analyze(
    ctx: ToolContext, player: PlayerRef | None, min_const: float | None, max_const: float | None,
    table: WorkTable | None,
) -> ToolResult:
    target = await _target_player(ctx, player)
    if isinstance(target, ToolResult):
        return target
    if table is None:
        rows = await ctx.records.all_pb_rows(target.id)
        if not rows:
            return ToolResult(error=_NOT_SYNCED_ERROR)
    else:
        found = await ctx.records.pb_rows_for(target.id, [_row_key(row) for row in table.rows])
        rows = list(found.values())
        if not rows:
            return ToolResult(error="그 표의 채보에 플레이 기록이 없어.")
    bands, unknown = const_band_stats(rows, min_const=min_const, max_const=max_const)

    unknown_text = f"상수를 몰라 묶지 못한 채보 {unknown}개"
    if not bands:
        lines = ["그 상수 범위에 플레이한 채보가 없어."]
        if unknown:
            lines.append(unknown_text)
        return ToolResult(
            data={"player_id": target.id, "min_const": min_const, "max_const": max_const, "unknown_const_count": unknown},
            display=Display(content="\n".join(lines)),
        )
    builder = TableBuilder(subject=target.id, unit="상수대")
    builder.column(_BAND, value_type="number")
    builder.column(_BAND_COUNT, value_type="number")
    builder.column(_BAND_AVERAGE, value_type="ScoreRef")
    builder.column(_BAND_RANKS)
    builder.row_formats([_ANALYZE_FORMAT])
    builder.step(" ".join(["상수대 분석", *_const_range_texts(min_const, max_const)]))
    if table is not None:
        builder.step(f"표의 {table.row_count}채보 중 기록 있는 {len(rows)}채보만")
    if unknown:
        builder.summary({"상수를 몰라 묶지 못한 채보": f"{unknown}개"})
    for b in bands:
        builder.row(
            RowRef(_CONST_BAND, str(b.band)),
            {
                _BAND: cell(b.band),
                _BAND_COUNT: cell(b.chart_count),
                _BAND_AVERAGE: tc.score_cell(b.average_score, percent=_profile(ctx).score_is_percent),
                _BAND_RANKS: cell(", ".join(f"{rank} {n}" for rank, n in b.ranks.items())),
            },
        )
    return ToolResult(
        data={"player_id": target.id, "min_const": min_const, "max_const": max_const, "unknown_const_count": unknown},
        table=builder.build(),
    )


@tool()
async def candidates(
    ctx: ToolContext,
    min_const: float | None = None,
    max_const: float | None = None,
    count: int = 10,
    table: Annotated[TableRef | None, TableNeeds(nonempty=[tc.SONG, tc.DIFFICULTY])] = None,
    game: GameRef | None = None,
) -> ToolResult:
    """내 레이팅을 올릴 후보곡을 상승폭이 큰 순으로 표로 보여준다. 기준 점수(CHUNITHM SSS, maimai SSS+)를 냈을 때 곡 레이팅이 내 프레임 3~8위 레이팅 사이가 되는 채보만 나온다. CHUNITHM은 SSS까지 남은 점수를 붙인다.
    조건이 상수 범위뿐이면 min_const/max_const로 바로 찾는다(table을 비운다).
    그 밖의 조건(신곡, 레벨, 버전, 난이도, 노트 수, 곡명)이 하나라도 있으면 먼저 find_songs로 그 조건 전부의
    표를 만들고 그 표를 table에 줘라 — 그 표의 채보 안에서만 고른다. table과 min_const/max_const를 같이 주면 둘 다
    적용한다."""
    charts = None
    if table is not None:
        assert isinstance(table, WorkTable)
        charts = {tc.row_chart_key(row) for row in table.rows}
    hits = await ctx.records.candidates(
        ctx.player_id, min_const=min_const, max_const=max_const, count=max(1, count), charts=charts
    )
    game_profile = _profile(ctx)
    # 달성률로 말하는 게임(maimai)은 "남은 점수"가 점수 차이가 아니라 노트 가중치에 달려 있어 이 칸을 두지 않는다.
    with_remaining = not game_profile.score_is_percent
    remaining_name = f"{game_profile.candidate_target_label}까지 남은 점수"
    head = tc.identity_format(ctx.game)
    formats = (
        (f"{head} {{상수}}  현재 {{점수}}  {game_profile.candidate_target_label}까지 {{{remaining_name}}}점  상승폭 +{{상승폭}}",)
        if with_remaining
        else ()
    ) + (f"{head} {{상수}}  현재 {{점수}}  상승폭 +{{상승폭}}",)
    builder = TableBuilder(subject=ctx.player_id, unit="채보")
    tc.add_columns(builder, *tc.identity_columns(ctx.game), tc.CONST, tc.SCORE, game=ctx.game)
    if with_remaining:
        builder.column(remaining_name, value_type="number")
    builder.column(_UPSIDE, value_type="number")
    builder.row_formats(formats)
    builder.step(" ".join(["레이팅 후보곡 (상승폭 큰 순)", *_const_range_texts(min_const, max_const)]))
    if table is not None:
        builder.step("받은 표의 채보 안에서")
    if not hits:
        # 0채보라도 표를 돌려준다. 표가 없으면 턴의 마지막 표(앞서 만든 find_songs 표)가 후보곡처럼 보인다.
        return ToolResult(
            data={"min_const": min_const, "max_const": max_const, "count": 0},
            table=builder.build(),
            display=Display(content="지금 조건으로는 레이팅을 올릴 후보곡이 없어."),
        )
    unknown = sum(1 for h in hits if h.remaining_score is None)
    if with_remaining and unknown:
        # 노트 수를 몰라 남은 점수를 못 구한 채보는 그 칸이 비어 줄에서 빠진다. 빠졌다는 사실은 여기서 알린다.
        builder.summary({remaining_name: f"{unknown}채보는 {_UNKNOWN}"})
    for h in hits:
        cells = {
            **tc.identity_cells(h.song_title, h.chart_type, h.difficulty, ctx.game),
            tc.CONST: tc.const_cell(h.const),
            tc.SCORE: tc.score_cell(h.current_score, percent=game_profile.score_is_percent),
            _UPSIDE: cell(float(h.upside), str(to_four_places(h.upside))),
        }
        if with_remaining:
            cells[remaining_name] = (
                cell(h.remaining_score, _score(h.remaining_score, game_profile))
                if h.remaining_score is not None else cell(None, _UNKNOWN)
            )
        builder.row(tc.chart_ref(h.song_title, h.difficulty, h.chart_type), cells)
    return ToolResult(
        data={"min_const": min_const, "max_const": max_const, "count": len(hits)},
        table=builder.build(),
    )


def _rank_for(rank_scores: Mapping[str, int], score: int) -> str:
    """그 점수가 넘은 가장 높은 랭크. 가정 점수에는 저장된 랭크가 없어 점수로 정한다."""
    reached = [(value, name) for name, value in rank_scores.items() if value <= score]
    return max(reached)[1] if reached else ""


def _change_text(key: str, before: FrameMetrics, after: FrameMetrics, profile: GameProfile) -> str:
    places = profile.overall_places if key == "computed_rating" else None
    return _delta(getattr(after, key), getattr(before, key), places=places)


@tool()
async def what_if(
    ctx: ToolContext,
    charts: list[ChartRef] | None = None,
    scores: list[ScoreRef] | None = None,
    lamps: list[str] | None = None,
    table: Annotated[TableRef | None, TableNeeds(nonempty=[tc.SONG, tc.DIFFICULTY])] = None,
    game: GameRef | None = None,
) -> ToolResult:
    """점수를 가정한 레이팅표. 채보마다 그 점수(와 콤보 램프)를 냈다고 치고 다시 짠 베스트·신곡 프레임 표 전체를
    돌려준다. 가정으로 바뀐 채보에는 "가정" 표시가 붙고, 표 요약의 레이팅은 가정 뒤 값, "지금 레이팅"과 변화량도 같이 있다.
    기록은 바꾸지 않는다. charts에 채보 이름("메기도 마스", "크로노스")을, scores에 같은 순서로 점수(또는 랭크 이름)를 준다.
    lamps는 램프도 가정할 때만 같은 순서로 준다("AP", "올퍼" 등, 램프를 안 말한 채보는 ""). maimai는 AP·AP+에 곡 레이팅 +1이 붙는다.
    여러 곡이어도 한 번에 부른다 — 곡마다 song_info·song_chart·song_rating을 따로 부르지 않는다.
    이미 있는 표의 채보 전부를 가정하려면("지금 레이팅표 전부 AJC") 채보를 늘어놓지 말고 그 표 id를 table에 준다(charts와 같이 주면 둘 다).
    scores·lamps를 하나만 주면 모든 채보에 같이 적용한다. 점수가 정해진 램프(츄니즘 AJC = 1010000)는 scores를 비워도 그 점수다."""
    assert table is None or isinstance(table, WorkTable)
    keys: list[ChartKey] = [
        (c.song.title, c.chart.chart_type, c.chart.difficulty) for c in charts or [] if isinstance(c, ResolvedChart)
    ]
    if table is not None:
        keys.extend(tc.row_chart_key(row) for row in table.rows)
    keys = list(dict.fromkeys(keys))
    if not keys:
        return ToolResult(error="가정할 채보를 하나 이상 주거나(charts) 표를 줘(table).")
    score_values = [s for s in scores or [] if isinstance(s, int)]
    lamp_texts = list(lamps or [])
    if len(score_values) == 1:
        score_values *= len(keys)
    if len(lamp_texts) == 1:
        lamp_texts *= len(keys)
    if score_values and len(score_values) != len(keys):
        return ToolResult(
            error=f"채보 {len(keys)}개에 점수 {len(score_values)}개라 짝이 안 맞아. 모두 같은 점수면 하나만, 아니면 같은 순서로 하나씩 줘."
        )
    if lamp_texts and len(lamp_texts) != len(keys):
        return ToolResult(
            error=f"채보 {len(keys)}개에 램프 {len(lamp_texts)}개라 짝이 안 맞아. 모두 같은 램프면 하나만, 아니면 같은 순서로 하나씩 줘."
        )
    summary = await ctx.records.latest_sync_summary(ctx.player_id)
    if summary is None:
        return ToolResult(error=_NOT_SYNCED_ERROR)
    game_profile = _profile(ctx)
    lamp_codes: list[str | None] = []
    lamp_scores: list[int | None] = []
    for text in lamp_texts or [""] * len(keys):
        if not text.strip():
            lamp_codes.append(None)
            lamp_scores.append(None)
            continue
        try:
            lamp = await ctx.terms.resolve_lamp(text, ctx)
        except ResolutionError:
            return ToolResult(error=f"'{text}': 모르는 램프")
        if lamp.canonical not in game_profile.combo_lamp_order:
            return ToolResult(error=f"'{text}': 콤보 램프(풀콤·올퍼펙트 같은 것)만 가정할 수 있어.")
        lamp_codes.append(lamp.canonical)
        lamp_scores.append(lamp.min_score)
    assumed: list[tuple[ChartKey, int, str | None]] = []
    for index, (key, lamp) in enumerate(zip(keys, lamp_codes, strict=True)):
        score = score_values[index] if score_values else lamp_scores[index]
        if score is None:
            return ToolResult(error=f"'{lamp or key[0]}'만으로는 점수가 안 정해져. 가정할 점수(scores)도 줘.")
        assumed.append((key, score, lamp))
    result = await ctx.records.what_if(ctx.player_id, assumed)

    rank_scores = ctx.terms.rank_scores()
    marks: dict[ChartKey, str] = {}
    for item in result.charts:
        key = (item.song_title, item.chart_type, item.difficulty)
        if item.applied:
            marks[key] = f"{tc.ASSUMED} {item.assumed_lamp}" if item.assumed_lamp else tc.ASSUMED

    def ranked(rows: list[PbRow]) -> list[PbRow]:
        return [
            replace(r, rank=_rank_for(rank_scores, r.score)) if (r.song_title, r.chart_type, r.difficulty) in result.assumed_keys else r
            for r in rows
        ]

    after, before = result.after, result.before
    frames: list[tuple[str, list[PbRow], Decimal | None]] = [
        (game_profile.best_label, ranked(result.best), after.best30_average),
    ]
    if game_profile.new_frame_size:
        frames.append((game_profile.new_label, ranked(result.new), after.new20_average))
    header: dict[str, str] = {"닉네임": summary.nickname or "(닉네임 없음)"}
    header[game_profile.rating_label] = _overall(after.computed_rating, game_profile)
    header[f"지금 {game_profile.rating_label}"] = (
        f"{_overall(before.computed_rating, game_profile)} ({_change_text('computed_rating', before, after, game_profile)})"
    )
    outside = [item for item in result.charts if item.applied and item.frame is None]
    kept = [item for item in result.charts if not item.applied]
    if outside:
        header["프레임 밖 가정"] = f"{len(outside)}채보"
    if kept:
        header["지금 기록이 더 좋아 그대로"] = f"{len(kept)}채보"
    frame_table = _frame_table(ctx, ctx.player_id, frames, header, assumed=marks)
    frame_table = replace(frame_table, steps=(f"점수를 가정한 {game_profile.rating_label}표 (기록은 그대로)", *frame_table.steps))

    labels = _metric_labels(game_profile)
    data: dict[str, Any] = {
        "player_id": ctx.player_id,
        "before": {k: _metric_text(k, getattr(before, k), game_profile) for k in labels},
        "after": {k: _metric_text(k, getattr(after, k), game_profile) for k in labels},
        "change": {k: _change_text(k, before, after, game_profile) for k in labels},
    }
    # 표 전체를 가정하면 채보가 수십 개라 data에는 개수만 둔다(채보별 값은 표에 있다).
    if len(result.charts) <= _WHAT_IF_DATA_CHARTS:
        data["charts"] = [
            {
                "song_title": item.song_title, "difficulty": item.difficulty, "current_score": item.current_score,
                "assumed_score": item.assumed_score, "assumed_lamp": item.assumed_lamp,
                "applied": item.applied, "frame": item.frame,
            }
            for item in result.charts
        ]
    else:
        data["assumed_charts"] = len(result.charts)
        data["applied_charts"] = sum(1 for item in result.charts if item.applied)
    return ToolResult(data=data, table=frame_table)


_WHAT_IF_DATA_CHARTS = 10


# ---------------------------------------------------------------- 동기화 리포트 조각


def _metric_lines(
    deltas: RatingDeltas | None, profile: GameProfile, day: SyncDiff | None = None
) -> tuple[list[str], dict[str, Any]]:
    """레이팅·베스트30 평균·신곡20 평균·전체 플레이 수의 (이전 →) 현재 (변화량) 줄과 data. 현재값은 profile·best와
    같은 records.rating_deltas(동기화 시점 스냅샷)다. 이전 값은 `day`를 주면 그날 첫 동기화 직전 값(하루치,
    2026-12-10 사용자 결정), 안 주면 직전 동기화 값이다. 여러 날이면 가장 이른 날의 시작 값 하나다."""
    current: dict[str, Decimal | None] = {
        "computed_rating": deltas.computed_rating if deltas else None,
        "best30_average": deltas.best30_average if deltas else None,
        "new20_average": deltas.new20_average if deltas else None,
    }
    start: RatingDeltas | SyncDiff | None = None
    if deltas is not None and deltas.has_previous:
        start = day if day is not None else deltas
    previous: dict[str, Decimal | None] | None = (
        {
            "computed_rating": start.previous_computed_rating,
            "best30_average": start.previous_best30_average,
            "new20_average": start.previous_new20_average,
        }
        if start is not None
        else None
    )
    lines: list[str] = []

    def change(key: str) -> str:
        assert previous is not None
        return _delta(
            current[key], previous[key], places=profile.overall_places if key == "computed_rating" else None
        )

    for key, label in _metric_labels(profile).items():
        if previous is None:
            lines.append(f"{label}  {_metric_text(key, current[key], profile)}")
        else:
            lines.append(
                f"{label}  {_metric_text(key, previous[key], profile)} → {_metric_text(key, current[key], profile)}"
                f"  ({change(key)})"
            )
    data: dict[str, Any] = {"current": {k: _metric_text(k, v, profile) for k, v in current.items()}}
    if previous is not None:
        data["previous"] = {k: _metric_text(k, v, profile) for k, v in previous.items()}
        data["change"] = {k: change(k) for k in current}
    # 전체 플레이 수(크레딧)와 그사이 친 수(2026-12-01 사용자 요청). 모르면 줄을 뺀다.
    plays = deltas.total_plays if deltas is not None else None
    if plays is not None:
        label = profile.total_plays_label.ljust(8)
        before = start.previous_total_plays if start is not None else None
        data["total_plays"] = {"label": profile.total_plays_label, "current": plays}
        if before is None:
            lines.append(f"{label}  {plays:,}")
        else:
            lines.append(f"{label}  {before:,} → {plays:,}  ({plays - before:+,})")
            data["total_plays"] |= {"previous": before, "change": plays - before}
    return lines, data


def _update_line(ctx: ToolContext, u: ChartUpdate, *, session_estimated: bool) -> str:
    profile = _profile(ctx)
    const = ctx.songdb.const_for(u.song_title, u.difficulty, u.chart_type)
    head = " ".join(part for part in (u.song_title, u.chart_type, u.difficulty) if part) + _const_text(const)
    if u.old_score is None:
        score = f"신규 {_score(u.new_score, profile)}"
        rank = u.new_rank
        rating = f"곡 레이팅 {_song_rating(u.new_rating, profile)}"
    else:
        score = f"{_score(u.old_score, profile)} → {_score(u.new_score, profile)}"
        rank = f"{u.new_rank} 유지" if u.old_rank == u.new_rank else f"{u.old_rank} → {u.new_rank}"
        rating = f"곡 레이팅 {_song_rating(u.old_rating, profile)} → {_song_rating(u.new_rating, profile)}"
    line = f"{head}  {score}  {rank}  {rating}"
    if u.entered_frame:
        line += "  프레임 진입"
    if u.estimated_session and not session_estimated:
        line += "  (날짜 추정)"
    return line


def _update_data(u: ChartUpdate, profile: GameProfile) -> dict[str, Any]:
    data: dict[str, Any] = {
        "song_title": u.song_title, "difficulty": u.difficulty,
        "old_score": u.old_score, "new_score": u.new_score, "old_rank": u.old_rank, "new_rank": u.new_rank,
        "old_rating": None if u.old_rating is None else _song_rating(u.old_rating, profile),
        "new_rating": _song_rating(u.new_rating, profile),
        "session_id": u.session_id, "estimated_session": u.estimated_session, "entered_frame": u.entered_frame,
    }
    if u.chart_type:
        data["chart_type"] = u.chart_type
    return data


def _stage(diff: SyncDiff) -> Stage | None:
    """반응 단계 축소판(SKILL.md 본문 참고). rest와 "평소 점수 수준" 기준은 다음에 정한다."""
    if any(u.new_rank in _SSS_TIER for u in diff.chart_updates):
        return "great"
    if diff.chart_updates:
        return "good"
    if diff.unchanged_plays:
        return "close"
    return None


def _hint(diff: SyncDiff) -> str | None:
    sss = sum(1 for u in diff.chart_updates if u.new_rank in _SSS_TIER)
    entered = sum(1 for u in diff.chart_updates if u.entered_frame)
    parts = ([f"SSS 이상 갱신 {sss}개"] if sss else []) + ([f"프레임 진입 {entered}개"] if entered else [])
    return ", ".join(parts) or None


def _chart_name(item: Any) -> str:
    """"곡 (종류) 난이도". 채보 종류가 없는 게임은 종류가 빠진다."""
    return " ".join(part for part in (item.song_title, item.chart_type, item.difficulty) if part)


def _focus_keys(payload: dict[str, Any]) -> set[tuple[str, str]] | None:
    focus = payload.get("focus")
    if not focus:
        return None
    return {(item["song_title"], item["difficulty"]) for item in focus}


@on("chunithm.sync.completed")
async def on_sync_completed(ctx: ToolContext, payload: dict[str, Any]) -> Section:
    """동기화 리포트의 본문 조각(order 10): 세션 요약, 갱신 목록, 반응 단계."""
    return await _sync_section(ctx, payload)


@on("maimai.sync.completed")
async def on_maimai_sync_completed(ctx: ToolContext, payload: dict[str, Any]) -> Section:
    """`on_sync_completed`의 maimai 판. 이벤트 버스가 핸들러의 `records`·`songdb`를 maimai 것으로 바꿔 준다."""
    return await _sync_section(ctx, payload)


@on("arcaea.sync.completed")
async def on_arcaea_sync_completed(ctx: ToolContext, payload: dict[str, Any]) -> Section:
    """`on_sync_completed`의 Arcaea 판(플레이 횟수는 동기화가 기록과 함께 저장해 따로 모으지 않는다)."""
    return await _sync_section(ctx, payload)


async def _sync_section(ctx: ToolContext, payload: dict[str, Any]) -> Section:
    profile = _profile(ctx)
    player_id: str = payload["player_id"]
    deltas: RatingDeltas | None = await ctx.records.rating_deltas(player_id)
    if payload.get("is_first_sync"):
        # sync는 첫 동기화에 이 이벤트를 내지 않는다. 오면 기준점만 알린다.
        return Section(
            order=_REPORT_ORDER,
            display=Display(content=f"기준점을 잡았어. 현재 레이팅 {_overall(deltas.computed_rating if deltas else None, profile)}"),
            data={"kind": "sync_report", "is_first_sync": True},
        )

    diff = await ctx.records.sync_diff(payload["sync_id"])
    if diff is None or not payload.get("has_new_plays"):
        # 변화 없음, 또는 비교 데이터가 캐시에서 밀려난 경우: 현재값(+있으면 변화량)만.
        metric_lines, metric_data = _metric_lines(deltas, profile)
        heading = "변화 없음" if not payload.get("has_new_plays") else "현재 기록"
        return Section(
            order=_REPORT_ORDER,
            display=Display(content="\n".join([heading, *metric_lines])),
            data={"kind": "sync_report", "has_new_plays": bool(payload.get("has_new_plays")), **metric_data},
        )

    # 갱신 목록은 지금 레이팅 프레임 안의 채보만 보인다 — 프레임 진입과 프레임 안 곡 레이팅 변동. 프레임 밖 갱신은
    # 개수만 남긴다(2026-11-29 사용자 결정 — 많이 친 날 갱신 수십 줄이 다 나왔다). focus로 고른 채보는 프레임 밖이어도 보인다.
    focus = _focus_keys(payload)
    frame_best, frame_new = await ctx.records.current_frames(player_id)
    frame_keys = {(r.song_title, r.chart_type, r.difficulty) for r in (*frame_best, *frame_new)}
    shown_updates = [
        u for u in diff.chart_updates
        if ((u.song_title, u.difficulty) in focus if focus is not None
            else (u.song_title, u.chart_type, u.difficulty) in frame_keys)
    ]
    outside_frame = 0 if focus is not None else len(diff.chart_updates) - len(shown_updates)
    sessions = list(diff.sessions)
    session_by_id = {s.id: s for s in sessions}

    def session_label(s_id: str) -> str:
        s = session_by_id[s_id]
        return _short_date(s.play_date) + (" (추정)" if s.estimated else "")

    metric_lines, metric_data = _metric_lines(deltas, profile, day=diff)
    dates = ", ".join(session_label(s.id) for s in sessions) or "날짜 미상"
    blocks: list[str] = [
        "\n".join([
            f"세션 요약  {dates}", *metric_lines,
            f"갱신 {len(diff.chart_updates)}채보" + (f" (프레임 밖 {outside_frame}채보 생략)" if outside_frame else ""),
        ])
    ]

    # 갱신 목록은 날짜(세션)별로 나눈다. 세션에 없는 session_id(일어나면 안 됨)는 마지막에 모은다.
    lines_by_session: dict[str | None, list[str]] = {}
    for u in shown_updates:
        key = u.session_id if u.session_id in session_by_id else None
        estimated = session_by_id[u.session_id].estimated if key is not None else False
        lines_by_session.setdefault(key, []).append(_update_line(ctx, u, session_estimated=estimated))
    multi = len(sessions) > 1
    for s in sessions:
        lines = lines_by_session.get(s.id)
        if lines:
            blocks.append("\n".join([f"갱신  {session_label(s.id)}" if multi else "갱신", *lines]))
    if None in lines_by_session:
        blocks.append("\n".join(["갱신  날짜 미상", *lines_by_session[None]]))
    if focus is not None and not shown_updates:
        blocks.append("고른 채보는 이번에 갱신이 없어.")
    if diff.frame_exits:
        blocks.append(
            "\n".join(
                ["프레임 이탈"]
                + [f"{_chart_name(e)}  곡 레이팅 {_song_rating(e.old_rating, profile)}" for e in diff.frame_exits]
            )
        )

    stage = _stage(diff)
    return Section(
        order=_REPORT_ORDER,
        display=Display(content="\n\n".join(blocks)),
        data={
            "kind": "sync_report",
            "has_new_plays": True,
            **metric_data,
            "sessions": [
                {
                    "id": s.id, "play_date": s.play_date, "estimated": s.estimated,
                    "updated_count": sum(1 for u in diff.chart_updates if u.session_id == s.id),
                    "unchanged_count": sum(1 for p in diff.unchanged_plays if p.session_id == s.id),
                }
                for s in sessions
            ],
            "focus": payload.get("focus"),
            "chart_updates": [_update_data(u, profile) for u in shown_updates],
            "chart_updates_total": len(diff.chart_updates),
            "chart_updates_outside_frame": outside_frame,
            "unchanged_plays": [
                {"song_title": p.song_title, "difficulty": p.difficulty, "play_count": p.play_count,
                 "current_score": p.current_score, "session_id": p.session_id}
                for p in diff.unchanged_plays
            ],
            "frame_exits": [
                {
                    "song_title": e.song_title, "difficulty": e.difficulty,
                    **({"chart_type": e.chart_type} if e.chart_type else {}),
                    "old_rating": _song_rating(e.old_rating, profile),
                }
                for e in diff.frame_exits
            ],
            "stage": stage,
        },
        hint=_hint(diff),
        stage=stage,
    )
