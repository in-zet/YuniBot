# skills/report/tests/test_chunithm_report.py
from __future__ import annotations

import importlib.util
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from chuni_penguin.adapters.errors import AuthenticationError
from chuni_penguin.types import Chart, Difficulty, Song
from chuni_penguin.types.lamp import ClearLamp, ComboLamp
from chuni_penguin.types.score import Judgements, RecentScore

from core.events import Section
from core.tables import TableBuilder, WorkTable, render_text
from core.tool_types import Display, ToolContext, ToolResult
from services.common.players import Player
from services.game import table_columns as tc
from services.game.chart_ref import ResolvedChart
from services.game.records import (
    AsOfFrames,
    CandidateHit,
    ChartUpdate,
    FrameExit,
    FrameMetrics,
    PbRow,
    PlayerProfile,
    RatingDeltas,
    SessionInfo,
    SyncDiff,
    SyncLogSummary,
    UnchangedPlay,
    WhatIfChart,
    WhatIfResult,
)
from services.game.songdb import ChartRecord, SongRecord
from services.game.terms import TermsService

_SKILL_PY = Path(__file__).parent.parent / "skill.py"
_JST = ZoneInfo("Asia/Tokyo")


def _load_skill() -> ModuleType:
    spec = importlib.util.spec_from_file_location("_chunithm_report_skill_under_test", _SKILL_PY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def skill() -> ModuleType:
    return _load_skill()


# ---------------------------------------------------------------- 가짜 서비스


def _player(player_id: str, *, public: bool = True) -> Player:
    return Player(
        id=player_id, primary_discord_id=None, records_public=public, memos_public=False,
        goals_public=False, arcade_public=False, reviews_public=False, sync_report_public=True,
        first_seen_at="2026-10-01T00:00:00+00:00",
    )


class _FakePlayers:
    def __init__(self, players: list[Player]) -> None:
        self._players = {p.id: p for p in players}

    async def get_player(self, player_id: str) -> Player | None:
        return self._players.get(player_id)


def _pb(title: str, difficulty: str, score: int, rank: str, const: float | None, rating: str | None) -> PbRow:
    return PbRow(
        song_title=title, difficulty=difficulty, score=score, rank=rank, clear_lamp="CLEAR",
        combo_lamp="FULL COMBO", chain_lamp="NONE", const=const,
        rating=Decimal(rating) if rating is not None else None, session_id=None,
        updated_at="2026-10-16T12:00:00+00:00",
    )


_DELTAS_FIRST = RatingDeltas(
    computed_rating=Decimal("16.94"), best30_average=Decimal("17.02"), new20_average=Decimal("16.83"),
    has_previous=False, previous_computed_rating=None, previous_best30_average=None,
    previous_new20_average=None,
)
_DELTAS_SECOND = RatingDeltas(
    computed_rating=Decimal("16.94"), best30_average=Decimal("17.02"), new20_average=Decimal("16.83"),
    has_previous=True, previous_computed_rating=Decimal("16.90"), previous_best30_average=Decimal("17.00"),
    previous_new20_average=Decimal("16.83"),
)

_SUMMARY = SyncLogSummary(
    nickname="펭귄", computed_rating=Decimal("16.94"), best30_average=Decimal("17.02"),
    new20_average=Decimal("16.83"), last_synced_at="2026-10-17T03:00:00+00:00",
)


@dataclass(slots=True, kw_only=True)
class _FakeRecords:
    summaries: dict[str, SyncLogSummary] = field(default_factory=dict)
    deltas: dict[str, RatingDeltas] = field(default_factory=dict)
    pbs: dict[str, list[PbRow]] = field(default_factory=dict)
    frames: dict[str, tuple[list[PbRow], list[PbRow]]] = field(default_factory=dict)
    hits: list[CandidateHit] = field(default_factory=list)
    diffs: dict[str, SyncDiff] = field(default_factory=dict)
    candidate_calls: list[dict[str, Any]] = field(default_factory=list)
    profiles: dict[str, PlayerProfile] = field(default_factory=dict)
    what_if_result: WhatIfResult | None = None
    what_if_calls: list[list[tuple[tuple[str, str, str], int, str | None]]] = field(default_factory=list)
    as_of: AsOfFrames | None = None
    as_of_calls: list[str] = field(default_factory=list)

    async def frames_as_of(self, player_id: str, version: str) -> AsOfFrames:
        self.as_of_calls.append(version)
        assert self.as_of is not None
        return self.as_of

    async def what_if(self, player_id: str, assumed: list[tuple[tuple[str, str, str], int, str | None]]) -> WhatIfResult:
        self.what_if_calls.append(list(assumed))
        assert self.what_if_result is not None
        return self.what_if_result

    async def player_profile(self, player_id: str) -> PlayerProfile | None:
        return self.profiles.get(player_id)

    async def pb_rows_for(self, player_id: str, keys: list[tuple[str, str]]) -> dict[tuple[str, str], PbRow]:
        wanted = set(keys)
        return {
            (r.song_title, r.difficulty): r
            for r in self.pbs.get(player_id, [])
            if (r.song_title, r.difficulty) in wanted
        }

    async def latest_sync_summary(self, player_id: str) -> SyncLogSummary | None:
        return self.summaries.get(player_id)

    async def rating_deltas(self, player_id: str) -> RatingDeltas | None:
        return self.deltas.get(player_id)

    async def pb_row(self, player_id: str, *, song_title: str, difficulty: str, chart_type: str = "") -> PbRow | None:
        for row in self.pbs.get(player_id, []):
            if (row.song_title, row.difficulty) == (song_title, difficulty):
                return row
        return None

    async def all_pb_rows(self, player_id: str) -> list[PbRow]:
        return list(self.pbs.get(player_id, []))

    async def current_frames(self, player_id: str) -> tuple[list[PbRow], list[PbRow]]:
        return self.frames.get(player_id, ([], []))

    async def candidates(
        self, player_id: str, *, min_const: float | None, max_const: float | None, count: int,
        charts: Any = None,
    ) -> list[CandidateHit]:
        self.candidate_calls.append(
            {"player_id": player_id, "min_const": min_const, "max_const": max_const, "count": count, "charts": charts}
        )
        return self.hits[:count]

    async def sync_diff(self, sync_id: str) -> SyncDiff | None:
        return self.diffs.get(sync_id)


class _FakeSongDb:
    def __init__(self, consts: dict[tuple[str, str], float] | None = None) -> None:
        self._consts = consts or {}

    def const_for(self, title: str, difficulty: str, chart_type: str = "") -> float | None:
        return self._consts.get((title, difficulty))


def _recent(title: str, score: int, *, detailed: bool = False) -> RecentScore:
    return RecentScore(
        song=Song(id=0, title=title),
        chart=Chart(difficulty=Difficulty("MAS")),
        score=score,
        clear_lamp=ClearLamp.clear,
        combo_lamp=ComboLamp.none,
        achieved_at=datetime(2026, 10, 16, 20, 0, tzinfo=_JST),
        judgements=(
            Judgements(justice_critical=1990, justice=8, attack=2, miss=0) if detailed else None
        ),
    )


class _FakeChunithmNet:
    def __init__(self, scores: list[RecentScore], *, error: Exception | None = None) -> None:
        self._scores = scores
        self._error = error
        self.enrich_calls: list[tuple[str, int, int]] = []  # (player_id, 넘긴 개수, limit)
        self.ctx_passed: list[ToolContext | None] = []  # 만료 처리를 위해 ctx를 넘겼는지

    async def get_recent_scores(self, player_id: str, *, ctx: ToolContext | None = None) -> list[RecentScore]:
        self.ctx_passed.append(ctx)
        if self._error is not None:
            raise self._error
        return list(self._scores)

    async def enrich_recent_with_detail(
        self, player_id: str, scores: list[RecentScore], *, limit: int, ctx: ToolContext | None = None
    ) -> list[RecentScore]:
        self.ctx_passed.append(ctx)
        self.enrich_calls.append((player_id, len(scores), limit))
        detailed = [_recent(s.song.title, s.score, detailed=True) for s in scores[:limit]]
        return detailed + scores[limit:]


@dataclass(slots=True, kw_only=True)
class _Fakes:
    ctx: ToolContext
    records: _FakeRecords
    net: _FakeChunithmNet


def _ctx(
    *,
    records: _FakeRecords | None = None,
    players: list[Player] | None = None,
    net: _FakeChunithmNet | None = None,
    consts: dict[tuple[str, str], float] | None = None,
    songdb: Any = None,
) -> _Fakes:
    records = records or _FakeRecords()
    net = net or _FakeChunithmNet([])
    ctx = ToolContext(
        player_id="me",
        tags=frozenset({"chunithm-synced"}),
        services={
            "records": records,
            "songdb": songdb if songdb is not None else _FakeSongDb(consts),
            "players": _FakePlayers(players or [_player("me", public=False)]),
            "chunithm_net": net,
            "terms": TermsService(),
        },
    )
    return _Fakes(ctx=ctx, records=records, net=net)


def _content(result: ToolResult) -> str:
    assert result.display is not None
    return result.display.content or ""


def _chart(title: str = "Chronomia", difficulty: str = "MAS") -> ResolvedChart:
    song = SongRecord(title=title, aliases=(), artist="테스터", id=1)
    return ResolvedChart(song=song, chart=ChartRecord(difficulty=difficulty, const=14.8, note_count=2000))


# ---------------------------------------------------------------- profile


async def test_profile_self_ignores_privacy_setting(skill: ModuleType) -> None:
    f = _ctx(records=_FakeRecords(summaries={"me": _SUMMARY}, deltas={"me": _DELTAS_SECOND}), players=[_player("me", public=False)])

    result = await skill.profile(f.ctx)

    assert result.error is None
    assert result.display_mode == "optional"
    assert result.data["computed_rating"] == "16.9400"
    assert result.data["best30_average"] == "17.0200"
    assert result.data["new20_average"] == "16.8300"
    assert result.data["nickname"] == "펭귄"
    content = _content(result)
    assert "16.94" in content and "17.02" in content and "16.83" in content and "펭귄" in content


async def test_profile_self_resolved_explicitly_also_ignores_privacy(skill: ModuleType) -> None:
    me = _player("me", public=False)
    f = _ctx(records=_FakeRecords(summaries={"me": _SUMMARY}, deltas={"me": _DELTAS_SECOND}), players=[me])

    result = await skill.profile(f.ctx, player=me)

    assert result.error is None


async def test_profile_of_private_other_player_is_refused(skill: ModuleType) -> None:
    other = _player("other", public=False)
    f = _ctx(records=_FakeRecords(summaries={"other": _SUMMARY}, deltas={"other": _DELTAS_SECOND}), players=[_player("me"), other])

    result = await skill.profile(f.ctx, player=other)

    assert result.error is not None and "비공개" in result.error
    assert result.data == {}


async def test_profile_of_public_other_player(skill: ModuleType) -> None:
    other = _player("other", public=True)
    f = _ctx(records=_FakeRecords(summaries={"other": _SUMMARY}, deltas={"other": _DELTAS_SECOND}), players=[_player("me"), other])

    result = await skill.profile(f.ctx, player=other)

    assert result.error is None
    assert result.data["player_id"] == "other"


async def test_profile_does_not_show_change_since_previous_sync(skill: ModuleType) -> None:
    """변화량은 동기화 리포트 전용이다(사용자 확인 2026-10-18) — 프로필은 지금 값만 낸다."""
    f = _ctx(records=_FakeRecords(summaries={"me": _SUMMARY}, deltas={"me": _DELTAS_SECOND}))

    result = await skill.profile(f.ctx)

    assert "change" not in result.data
    assert "previous" not in result.data
    assert "has_previous" not in result.data
    content = _content(result)
    assert "16.94" in content and "17.02" in content and "16.83" in content
    assert "+0.04" not in content and "비교할 직전 기록 없음" not in content


async def test_profile_says_total_plays_are_unknown_when_the_sync_did_not_store_them(skill: ModuleType) -> None:
    f = _ctx(records=_FakeRecords(summaries={"me": _SUMMARY}))

    result = await skill.profile(f.ctx)

    assert result.data["total_plays"] == {"label": "크레딧", "current": "아직 모름"}
    assert "크레딧" not in _content(result)


async def test_profile_never_synced(skill: ModuleType) -> None:
    f = _ctx()

    result = await skill.profile(f.ctx)

    assert result.error is not None and "동기화" in result.error


# ---------------------------------------------------------------- best


def _frames() -> tuple[list[PbRow], list[PbRow]]:
    best = [_pb("곡 A", "MAS", 1_007_620, "SSS", 15.3, "17.31"), _pb("곡 B", "MAS", 1_008_700, "SSS", 14.9, "17.02")]
    new = [_pb("신곡 C", "EXP", 1_009_000, "SSS+", 14.0, "16.15")]
    return best, new


async def test_best_never_synced(skill: ModuleType) -> None:
    f = _ctx()

    result = await skill.best(f.ctx)

    assert result.error is not None and "동기화" in result.error


def _titles_of(table: WorkTable | None) -> list[str]:
    assert table is not None
    return [str(row.cell(tc.SONG).raw) for row in table.rows]


async def test_best_both_returns_table_with_groups_and_contribution(skill: ModuleType) -> None:
    f = _ctx(records=_FakeRecords(frames={"me": _frames()}, summaries={"me": _SUMMARY}, deltas={"me": _DELTAS_SECOND}))

    result = await skill.best(f.ctx)

    assert result.error is None and result.display is None
    table = result.table
    assert table is not None
    assert table.subject == "me" and table.unit == "채보"
    assert [g.title for g in table.groups] == ["베스트 30", "신곡 20"]
    assert [g.summary["평균"] for g in table.groups] == ["17.0200", "16.8300"]
    assert _titles_of(table) == ["곡 A", "곡 B", "신곡 C"]
    assert table.summary["닉네임"] == "펭귄" and table.summary["레이팅"] == "16.9400"
    assert "레벨" not in table.summary
    first = table.rows[0]
    assert first.ref.kind == tc.CHART and tc.chart_key(first.ref) == ("곡 A", "", "MAS")
    assert first.cell("기여").text == "0.3462"
    assert first.cell(tc.SCORE).raw == 1_007_620
    assert first.cell(tc.RANK).raw == 1_007_500  # 랭크 칸의 원래 값은 기준 점수
    assert first.cell(tc.DIFFICULTY).raw == "MASTER" and first.cell(tc.DIFFICULTY).text == "MAS"
    assert first.cell(tc.LAMP).raw == "FULL COMBO"
    assert first.cell(tc.RATING).raw == 17.31


async def test_best_text_line_shows_lamp_and_hides_contribution_until_asked(skill: ModuleType) -> None:
    f = _ctx(records=_FakeRecords(frames={"me": _frames()}, summaries={"me": _SUMMARY}, deltas={"me": _DELTAS_SECOND}))

    result = await skill.best(f.ctx)

    assert result.table is not None
    text = render_text(result.table).content
    # 그림이 보이는 칸을 따르므로(2026-10-22) 램프는 보이고, 그림에 없는 기여는 물을 때만 `columns`로 보인다.
    assert "1. 곡 A MAS 15.3  1,007,620 SSS  곡 레이팅 17.31  램프 FULL COMBO" in text
    assert "기여" not in text
    contribution = result.table.column_by_label("기여")
    assert contribution is not None and contribution.hidden_in_text
    assert "── 베스트 30 · 2채보 · 평균 17.0200 ──" in text
    assert "닉네임 펭귄 · 레이팅 16.94" in text


async def test_best_shows_level_when_profile_was_saved(skill: ModuleType) -> None:
    profile = PlayerProfile(
        level=62, reincarnation_stars=None, character_image_url=None, character_frame_url=None,
        updated_at="2026-10-17",
    )
    f = _ctx(records=_FakeRecords(frames={"me": _frames()}, summaries={"me": _SUMMARY}, profiles={"me": profile}))

    result = await skill.best(f.ctx)

    assert result.table is not None and result.table.summary["레벨"] == "62"


async def test_best_does_not_show_average_changes(skill: ModuleType) -> None:
    """변화량은 동기화 리포트 전용이다(사용자 확인 2026-10-18) — 베스트도 지금 값만 낸다."""
    f = _ctx(records=_FakeRecords(frames={"me": _frames()}, summaries={"me": _SUMMARY}, deltas={"me": _DELTAS_SECOND}))

    result = await skill.best(f.ctx)

    assert result.table is not None
    text = render_text(result.table).content
    assert "+0.04" not in text and "비교할 직전 기록 없음" not in text


async def test_best_kind_new_only(skill: ModuleType) -> None:
    f = _ctx(records=_FakeRecords(frames={"me": _frames()}, summaries={"me": _SUMMARY}, deltas={"me": _DELTAS_SECOND}))

    result = await skill.best(f.ctx, kind="new")

    assert result.table is not None
    assert [g.title for g in result.table.groups] == ["신곡 20"]
    assert _titles_of(result.table) == ["신곡 C"]


async def test_best_as_of_version_uses_old_frames_and_shows_current_rating(skill: ModuleType) -> None:
    best_rows, new_rows = _frames()
    as_of = AsOfFrames(
        best=[*best_rows, *new_rows], new=[],
        metrics=FrameMetrics(computed_rating=Decimal("16.5000"), best30_average=Decimal("16.8267"), new20_average=None),
        current=FrameMetrics(
            computed_rating=Decimal("16.9400"), best30_average=Decimal("17.0200"), new20_average=Decimal("16.8300")
        ),
        excluded=3,
    )
    records = _FakeRecords(frames={"me": _frames()}, summaries={"me": _SUMMARY}, as_of=as_of)
    f = _ctx(records=records)

    result = await skill.best(f.ctx, version="X-VERSE")

    assert result.error is None and records.as_of_calls == ["X-VERSE"]
    table = result.table
    assert table is not None
    assert _titles_of(table) == ["곡 A", "곡 B", "신곡 C"]
    assert table.summary["기준 버전"] == "X-VERSE"
    assert table.summary["레이팅"] == "16.5000" and table.summary["지금 레이팅"] == "16.9400"
    assert table.summary["그때 없던 곡이라 뺀 기록"] == "3채보"
    assert table.steps[0].startswith("X-VERSE 기준 레이팅표")
    assert result.data["version"] == "X-VERSE" and result.data["excluded_records"] == 3


async def test_best_unknown_version_is_error(skill: ModuleType) -> None:
    f = _ctx(records=_FakeRecords(frames={"me": _frames()}, summaries={"me": _SUMMARY}))

    result = await skill.best(f.ctx, version="엑스버스")

    assert result.error is not None and "X-VERSE" in result.error


async def test_best_invalid_kind_is_error(skill: ModuleType) -> None:
    f = _ctx(records=_FakeRecords(frames={"me": _frames()}, summaries={"me": _SUMMARY}, deltas={"me": _DELTAS_SECOND}))

    result = await skill.best(f.ctx, kind="전부")

    assert result.error is not None


async def test_best_of_private_other_is_refused(skill: ModuleType) -> None:
    other = _player("other", public=False)
    f = _ctx(records=_FakeRecords(frames={"other": _frames()}, deltas={"other": _DELTAS_SECOND}), players=[_player("me"), other])

    result = await skill.best(f.ctx, player=other)

    assert result.error is not None and "비공개" in result.error


# ---------------------------------------------------------------- add_scores


def _chart_table(*charts: tuple[str | None, str | None]) -> WorkTable:
    """(곡 정식 제목 또는 None, 난이도 코드 또는 None)마다 한 행. 곡 없는 행·곡 단위 행도 만들 수 있다."""
    builder = TableBuilder(subject=None, unit="채보")
    tc.add_columns(builder, tc.SONG, tc.DIFFICULTY)
    builder.step("테스트 표")
    for title, difficulty in charts:
        ref = tc.song_ref(title) if difficulty is None and title else tc.chart_ref(title or "", difficulty or "")
        builder.row(ref, {tc.SONG: tc.song_cell(title), tc.DIFFICULTY: tc.difficulty_cell(difficulty)})
    return builder.build()


def _records_with_pbs() -> _FakeRecords:
    return _FakeRecords(
        pbs={"me": [_pb("곡 A", "MAS", 1_007_620, "SSS", 15.3, "17.31")], "other": [_pb("곡 B", "MAS", 990_000, "S+", 14.9, "14.90")]},
        summaries={"other": SyncLogSummary(
            nickname="상대", computed_rating=Decimal("15.00"), best30_average=None, new20_average=None,
            last_synced_at="2026-10-17T03:00:00+00:00",
        )},
    )


async def test_add_scores_adds_pb_columns_and_marks_missing_records(skill: ModuleType) -> None:
    f = _ctx(records=_records_with_pbs())

    result = await skill.add_scores(f.ctx, table=_chart_table(("곡 A", "MAS"), ("곡 B", "MAS")))

    assert result.error is None
    table = result.table
    assert table is not None
    assert [c.name for c in table.columns] == [tc.SONG, tc.DIFFICULTY, tc.SCORE, tc.RANK, tc.LAMP, tc.RATING]
    assert table.subject == "me" and table.steps == ("테스트 표", "내 점수")
    have, missing = table.rows
    assert have.cell(tc.SCORE).raw == 1_007_620 and have.cell(tc.RANK).text == "SSS"
    assert missing.cell(tc.SCORE).raw is None and missing.cell(tc.SCORE).text == "기록 없음"
    assert missing.cell(tc.LAMP).raw is None
    assert result.data["with_record"] == 1


async def test_add_scores_only_played_keeps_records_ordered_by_const_then_score(skill: ModuleType) -> None:
    records = _FakeRecords(pbs={"me": [
        _pb("곡 A", "MAS", 1_000_000, "SS", 14.5, "15.50"),
        _pb("곡 B", "MAS", 1_007_000, "SSS", 14.5, "16.50"),
        _pb("곡 C", "MAS", 990_000, "S+", 15.0, "15.00"),
    ]})
    f = _ctx(records=records)
    builder = TableBuilder(subject=None, unit="채보")
    tc.add_columns(builder, tc.SONG, tc.DIFFICULTY, tc.CONST)
    for title, const in (("곡 A", 14.5), ("곡 D", 15.5), ("곡 B", 14.5), ("곡 C", 15.0)):
        builder.row(tc.chart_ref(title, "MAS"), {
            tc.SONG: tc.song_cell(title), tc.DIFFICULTY: tc.difficulty_cell("MAS"), tc.CONST: tc.const_cell(const),
        })

    result = await skill.add_scores(f.ctx, table=builder.build(), only_played=True)

    assert result.table is not None
    assert [row.cell(tc.SONG).raw for row in result.table.rows] == ["곡 C", "곡 B", "곡 A"]  # 기록 없는 곡 D는 빠진다
    assert result.data["count"] == 3 and "점수 있는 것만" in result.table.steps[-1]

    none = await skill.add_scores(f.ctx, table=_chart_table(("곡 Z", "MAS")), only_played=True)
    assert none.data["count"] == 0 and none.display is not None


async def test_add_scores_keeps_original_rows_and_refs(skill: ModuleType) -> None:
    f = _ctx(records=_records_with_pbs())
    source = _chart_table(("곡 A", "MAS"))

    result = await skill.add_scores(f.ctx, table=source)

    assert result.table is not None
    assert result.table.rows[0].ref == source.rows[0].ref
    assert source.column_by_name(tc.SCORE) is None  # 원래 표는 바뀌지 않는다


async def test_add_scores_uses_the_other_players_records_when_public(skill: ModuleType) -> None:
    other = _player("other", public=True)
    f = _ctx(records=_records_with_pbs(), players=[_player("me"), other])

    result = await skill.add_scores(f.ctx, table=_chart_table(("곡 A", "MAS"), ("곡 B", "MAS")), player=other)

    assert result.table is not None
    assert result.table.subject == "other"
    assert result.table.steps[-1] == "상대 점수"
    assert [r.cell(tc.SCORE).raw for r in result.table.rows] == [None, 990_000]


async def test_add_scores_refuses_private_other(skill: ModuleType) -> None:
    other = _player("other", public=False)
    f = _ctx(records=_records_with_pbs(), players=[_player("me"), other])

    result = await skill.add_scores(f.ctx, table=_chart_table(("곡 A", "MAS")), player=other)

    assert result.error is not None and "비공개" in result.error
    assert result.table is None


async def test_add_scores_twice_overwrites_instead_of_duplicating_columns(skill: ModuleType) -> None:
    f = _ctx(records=_records_with_pbs())
    first = await skill.add_scores(f.ctx, table=_chart_table(("곡 A", "MAS")))
    assert first.table is not None

    second = await skill.add_scores(f.ctx, table=first.table)

    assert second.table is not None
    assert [c.name for c in second.table.columns].count(tc.SCORE) == 1


def test_add_scores_declares_song_and_difficulty_needs() -> None:
    from core.schema import build_arg_schema

    skill = _load_skill()
    table_arg = next(a for a in build_arg_schema(skill.add_scores).args if a.name == "table")
    assert table_arg.table_needs is not None
    assert table_arg.table_needs.nonempty == (tc.SONG, tc.DIFFICULTY)


# ---------------------------------------------------------------- recent


async def test_recent_enriches_only_first_twenty_with_judgements(skill: ModuleType) -> None:
    scores = [_recent(f"곡{i}", 1_000_000 + i) for i in range(25)]
    f = _ctx(net=_FakeChunithmNet(scores))

    result = await skill.recent(f.ctx, count=25)

    assert result.error is None
    assert f.net.enrich_calls == [("me", 25, 20)]
    table = result.table
    assert table is not None and table.row_count == 25 and table.subject == "me"
    assert [c.label for c in table.columns] == ["곡", "난이도", "점수", "랭크", "JC", "J", "A", "M", "플레이 시각"]
    rows = table.rows
    assert all(r.cell("JC").filled for r in rows[:20])
    assert not any(r.cell("JC").filled for r in rows[20:])
    assert [rows[0].cell(n).raw for n in ("JC", "J", "A", "M")] == [1990, 8, 2, 0]
    assert table.summary["판정 수"] == "앞 20개에만 있음"
    assert result.data["detail_limit"] == 20
    assert "plays" not in result.data
    # 두 호출 모두 ctx를 넘긴다 — 서비스가 인증 실패 때 만료 처리(태그 해제·이벤트)를 할 수 있게.
    assert f.net.ctx_passed == [f.ctx, f.ctx]


async def test_recent_rows_keep_the_old_line_shape(skill: ModuleType) -> None:
    f = _ctx(net=_FakeChunithmNet([_recent("곡0", 1_007_500), _recent("곡1", 1_000_000)]))

    result = await skill.recent(f.ctx, count=1)
    assert result.table is not None
    assert render_text(result.table).content.splitlines()[-1] == "1. 곡0 MAS  1,007,500 SSS  JC 1990 / J 8 / A 2 / M 0"

    f = _ctx(net=_FakeChunithmNet([_recent("곡0", 1_007_500)] * 25))
    result = await skill.recent(f.ctx, count=25)
    assert result.table is not None
    lines = render_text(result.table)
    assert lines.file is not None
    body = lines.file[1].decode()
    assert "21. 곡0 MAS  1,007,500 SSS" in body and "21. 곡0 MAS  1,007,500 SSS  JC" not in body
    assert "플레이 시각" not in body and "10/16" not in body  # 플레이 시각은 글자 출력에서 숨긴다


async def test_recent_same_chart_can_repeat_with_distinct_refs(skill: ModuleType) -> None:
    f = _ctx(net=_FakeChunithmNet([_recent("곡", 1_000_000), _recent("곡", 1_000_000)]))

    result = await skill.recent(f.ctx, count=2)

    assert result.table is not None
    keys = [r.ref.key for r in result.table.rows]
    assert len(set(keys)) == 2 and all(r.ref.kind == "report.play" for r in result.table.rows)
    assert result.table.rows[0].cell("플레이 시각").text == "10/16 20:00"


async def test_recent_empty(skill: ModuleType) -> None:
    f = _ctx(net=_FakeChunithmNet([]))

    result = await skill.recent(f.ctx, count=5)

    assert result.error is None and result.table is None
    assert "없" in _content(result)


async def test_recent_count_limits_shown_plays(skill: ModuleType) -> None:
    scores = [_recent(f"곡{i}", 1_000_000 + i) for i in range(30)]
    f = _ctx(net=_FakeChunithmNet(scores))

    result = await skill.recent(f.ctx, count=5)

    assert result.table is not None and result.table.row_count == 5
    # 보여 줄 5개만 넘긴다 — 상세 판정 요청(네트워크)을 쓸데없이 20번 하지 않는다.
    assert f.net.enrich_calls == [("me", 5, 20)]


async def test_recent_login_expired(skill: ModuleType) -> None:
    f = _ctx(net=_FakeChunithmNet([], error=AuthenticationError("expired")))

    result = await skill.recent(f.ctx, count=5)

    assert result.error is not None and "/로그인" in result.error


async def test_recent_of_private_other_is_refused_before_network(skill: ModuleType) -> None:
    other = _player("other", public=False)
    f = _ctx(net=_FakeChunithmNet([_recent("곡", 1_000_000)]), players=[_player("me"), other])

    result = await skill.recent(f.ctx, player=other, count=5)

    assert result.error is not None and "비공개" in result.error
    assert f.net.enrich_calls == []


# ---------------------------------------------------------------- record


async def test_record_not_played(skill: ModuleType) -> None:
    f = _ctx()

    result = await skill.record(f.ctx, chart=_chart())

    assert result.error is not None and "기록" in result.error


async def test_record_found(skill: ModuleType) -> None:
    row = _pb("Chronomia", "MAS", 1_007_620, "SSS", 14.8, "16.80")
    f = _ctx(records=_FakeRecords(pbs={"me": [row]}))

    result = await skill.record(f.ctx, chart=_chart())

    assert result.error is None
    assert result.display_mode == "optional"
    assert result.data["score"] == 1_007_620
    assert result.data["rank"] == "SSS"
    assert result.data["rating"] == "16.80"
    assert "1,007,620" in _content(result)


async def test_record_of_private_other_is_refused(skill: ModuleType) -> None:
    other = _player("other", public=False)
    row = _pb("Chronomia", "MAS", 1_007_620, "SSS", 14.8, "16.80")
    f = _ctx(records=_FakeRecords(pbs={"other": [row]}), players=[_player("me"), other])

    result = await skill.record(f.ctx, chart=_chart(), player=other)

    assert result.error is not None and "비공개" in result.error


# ---------------------------------------------------------------- analyze


def _analyze_rows() -> list[PbRow]:
    return [
        _pb("a", "MAS", 1_007_000, "SS+", 15.3, "17.00"),
        _pb("b", "MAS", 1_009_000, "SSS+", 15.9, "18.05"),
        _pb("c", "MAS", 1_000_000, "SS", 14.2, "15.20"),
        _pb("d", "EXP", 990_001, "S+", 14.0, "14.60"),
        _pb("e", "MAS", 1_002_000, "SS", None, None),
    ]


async def test_analyze_never_synced(skill: ModuleType) -> None:
    f = _ctx()

    result = await skill.analyze(f.ctx)

    assert result.error is not None and "동기화" in result.error


async def test_analyze_groups_by_integer_const_band(skill: ModuleType) -> None:
    f = _ctx(records=_FakeRecords(pbs={"me": _analyze_rows()}))

    result = await skill.analyze(f.ctx)

    assert result.error is None
    table = result.table
    assert table is not None and table.subject == "me" and table.unit == "상수대"
    bands = {int(r.cell("상수대").raw): r for r in table.rows}
    assert list(bands) == [15, 14]  # 높은 상수대부터
    assert bands[15].cell("채보 수").raw == 2
    assert bands[15].cell("평균 점수").raw == 1_008_000
    assert bands[15].cell("랭크 분포").text == "SSS+ 1, SS+ 1"
    assert bands[14].cell("평균 점수").raw == 995_000  # (1,000,000 + 990,001) // 2
    assert bands[14].cell("랭크 분포").text == "SS 1, S+ 1"
    assert table.summary["상수를 몰라 묶지 못한 채보"] == "1개"
    assert result.data["unknown_const_count"] == 1
    assert render_text(table).content.splitlines()[-2:] == [
        "1. 15대  2채보  평균 1,008,000  (SSS+ 1, SS+ 1)",
        "2. 14대  2채보  평균 995,000  (SS 1, S+ 1)",
    ]
    assert "attack" not in str(result.data).lower()  # 어택·미스 비중은 없다(report.md "분석")


async def test_analyze_const_range_filter(skill: ModuleType) -> None:
    f = _ctx(records=_FakeRecords(pbs={"me": _analyze_rows()}))

    result = await skill.analyze(f.ctx, min_const=15.0, max_const=15.5)

    table = result.table
    assert table is not None
    assert [r.cell("상수대").raw for r in table.rows] == [15]
    assert table.rows[0].cell("채보 수").raw == 1
    assert table.rows[0].cell("평균 점수").raw == 1_007_000
    assert "15.0~15.5" in table.steps[0]
    assert "상수를 몰라 묶지 못한 채보" not in table.summary  # 범위를 주면 모르는 상수는 세지 않는다


async def test_analyze_with_table_uses_only_that_tables_charts(skill: ModuleType) -> None:
    f = _ctx(records=_FakeRecords(pbs={"me": _analyze_rows()}))
    source = _chart_table(("a", "MAS"), ("c", "MAS"), ("d", "EXP"), ("기록 없는 곡", "MAS"))

    result = await skill.analyze(f.ctx, table=source)

    assert result.error is None and result.table is not None
    bands = {int(r.cell("상수대").raw): r for r in result.table.rows}
    assert list(bands) == [15, 14]
    assert bands[15].cell("채보 수").raw == 1 and bands[15].cell("평균 점수").raw == 1_007_000
    assert bands[14].cell("채보 수").raw == 2
    assert result.table.steps[-1] == "표의 4채보 중 기록 있는 3채보만"
    assert "상수를 몰라 묶지 못한 채보" not in result.table.summary


async def test_analyze_with_table_errors_when_no_chart_has_a_record(skill: ModuleType) -> None:
    f = _ctx(records=_FakeRecords(pbs={"me": _analyze_rows()}))

    result = await skill.analyze(f.ctx, table=_chart_table(("기록 없는 곡", "MAS")))

    assert result.table is None and result.error is not None and "기록" in result.error


async def test_analyze_empty_range_is_a_message(skill: ModuleType) -> None:
    f = _ctx(records=_FakeRecords(pbs={"me": _analyze_rows()}))

    result = await skill.analyze(f.ctx, min_const=17.0)

    assert result.table is None
    assert "없" in _content(result)


async def test_analyze_of_private_other_is_refused(skill: ModuleType) -> None:
    other = _player("other", public=False)
    f = _ctx(records=_FakeRecords(pbs={"other": _analyze_rows()}), players=[_player("me"), other])

    result = await skill.analyze(f.ctx, player=other)

    assert result.error is not None and "비공개" in result.error


# ---------------------------------------------------------------- candidates


def _hit(title: str, upside: str, *, remaining: int | None = 7_500) -> CandidateHit:
    return CandidateHit(
        song_title=title, difficulty="MAS", const=15.0, upside=Decimal(upside), current_score=1_000_000,
        remaining_score=remaining,
    )


async def test_candidates_passes_range_and_count_for_self(skill: ModuleType) -> None:
    hits = [_hit("곡 A", "0.50"), _hit("곡 B", "0.30", remaining=None)]
    f = _ctx(records=_FakeRecords(hits=hits))

    result = await skill.candidates(f.ctx, min_const=14.5, max_const=15.5, count=5)

    assert f.records.candidate_calls == [{"player_id": "me", "min_const": 14.5, "max_const": 15.5, "count": 5, "charts": None}]
    table = result.table
    assert table is not None and table.subject == "me"
    assert [r.cell("곡").raw for r in table.rows] == ["곡 A", "곡 B"]  # 순서는 상승폭 큰 순 그대로
    assert [r.cell("상승폭").text for r in table.rows] == ["0.50", "0.30"]
    assert table.rows[0].cell("SSS까지 남은 점수").raw == 7_500
    assert table.rows[1].cell("SSS까지 남은 점수").raw is None
    assert "14.5~15.5" in table.steps[0]
    assert table.summary["SSS까지 남은 점수"] == "1채보는 계산 불가"
    assert render_text(table).content.splitlines()[-2:] == [
        "1. 곡 A MAS 15.0  현재 1,000,000  SSS까지 7,500점  상승폭 +0.50",
        "2. 곡 B MAS 15.0  현재 1,000,000  상승폭 +0.30",
    ]
    assert result.data["count"] == 2 and "candidates" not in result.data


async def test_candidates_passes_the_charts_of_a_given_table(skill: ModuleType) -> None:
    """2026-11-07: 신곡·레벨 같은 조건은 find_songs가 거른 표로 받아, 그 표의 채보만 후보 계산에 넘긴다."""
    songdb = _real_songdb()
    hits = songdb.find_songs(min_const=15.0, max_const=15.0, difficulty="MAS")[:2]
    assert len(hits) == 2
    f = _ctx(records=_FakeRecords(hits=[_hit("곡 A", "0.50")]), songdb=songdb)

    result = await skill.candidates(f.ctx, table=_plain_table(hits, "chunithm"))

    assert f.records.candidate_calls[0]["charts"] == {(h.song.title, h.chart.chart_type, "MAS") for h in hits}
    assert result.table is not None and "받은 표의 채보 안에서" in result.table.steps


async def test_candidates_empty(skill: ModuleType) -> None:
    f = _ctx()

    result = await skill.candidates(f.ctx)

    assert result.error is None
    # 빈 표라도 돌려줘야 턴의 마지막 표가 앞서 만든 검색 표로 남지 않는다.
    assert result.table is not None and result.table.row_count == 0
    assert result.data["count"] == 0
    assert "없" in _content(result)


# ---------------------------------------------------------------- 가정 레이팅표


def _metrics(rating: str, best: str, new: str) -> FrameMetrics:
    return FrameMetrics(computed_rating=Decimal(rating), best30_average=Decimal(best), new20_average=Decimal(new))


def _what_if_result() -> WhatIfResult:
    raised = replace(_pb("Chronomia", "MAS", 1_009_000, "", 14.8, "16.95"), combo_lamp="ALL JUSTICE")
    return WhatIfResult(
        best=[raised, _pb("곡 B", "MAS", 1_009_500, "SSS+", 14.8, "16.95")],
        new=[_pb("곡 N", "MAS", 1_007_500, "SSS", 15.0, "17.00")],
        assumed_keys=frozenset({("Chronomia", "", "MAS")}),
        charts=[
            WhatIfChart(song_title="Chronomia", difficulty="MAS", current_score=1_000_000, assumed_score=1_009_000,
                        assumed_lamp="ALL JUSTICE", applied=True, frame="best"),
            WhatIfChart(song_title="곡 B", difficulty="MAS", current_score=1_009_500, assumed_score=1_005_000,
                        assumed_lamp=None, applied=False, frame="best"),
            WhatIfChart(song_title="곡 C", difficulty="MAS", current_score=None, assumed_score=900_000,
                        assumed_lamp=None, applied=True, frame=None),
        ],
        before=_metrics("16.9480", "17.0216", "16.8375"),
        after=_metrics("16.9510", "17.0266", "16.8375"),
    )


async def test_what_if_draws_the_whole_frame_table_with_assumed_marks(skill: ModuleType) -> None:
    """2026-11-21: 가정 레이팅표는 가정한 곡만이 아니라 베스트·신곡 프레임 전체다. 가정으로 바뀐 채보에만 "가정" 표시."""
    f = _ctx(records=_FakeRecords(summaries={"me": _SUMMARY}, what_if_result=_what_if_result()))

    result = await skill.what_if(
        f.ctx, charts=[_chart(), _chart("곡 B"), _chart("곡 C")], scores=[1_009_000, 1_005_000, 900_000],
        lamps=["올저", "", ""],
    )

    assert f.records.what_if_calls == [[
        (("Chronomia", "", "MAS"), 1_009_000, "ALL JUSTICE"),
        (("곡 B", "", "MAS"), 1_005_000, None),
        (("곡 C", "", "MAS"), 900_000, None),
    ]]
    table = result.table
    assert table is not None and table.row_count == 3
    assert table.summary["레이팅"] == "16.9510"
    assert table.summary["지금 레이팅"] == "16.9480 (+0.0030)"
    assert table.summary["프레임 밖 가정"] == "1채보"
    assert table.summary["지금 기록이 더 좋아 그대로"] == "1채보"
    first, second, _ = table.rows
    assert first.cell("가정").text == "가정 ALL JUSTICE" and not second.cell("가정").filled
    assert first.cell("랭크").text == "SSS+"  # 가정 점수로 정한 랭크
    lines = render_text(table).content.splitlines()
    assert any("곡 레이팅 16.95  (가정 ALL JUSTICE)" in line and "Chronomia" in line for line in lines)
    assert any("곡 B" in line and "가정" not in line for line in lines)
    assert result.data["change"]["computed_rating"] == "+0.0030"


async def test_what_if_rejects_a_lamp_that_is_not_a_combo_lamp(skill: ModuleType) -> None:
    f = _ctx(records=_FakeRecords(summaries={"me": _SUMMARY}, what_if_result=_what_if_result()))

    result = await skill.what_if(f.ctx, charts=[_chart()], scores=[1_009_000], lamps=["클리어"])

    assert result.error is not None and f.records.what_if_calls == []


async def test_what_if_needs_as_many_scores_as_charts(skill: ModuleType) -> None:
    f = _ctx(records=_FakeRecords(summaries={"me": _SUMMARY}))

    result = await skill.what_if(f.ctx, charts=[_chart(), _chart("곡 B"), _chart("곡 C")], scores=[1_009_000, 1_005_000])

    assert result.error is not None and "짝" in result.error
    assert f.records.what_if_calls == []


async def test_what_if_one_score_and_lamp_apply_to_every_chart(skill: ModuleType) -> None:
    """2026-11-21: 50채보를 늘어놓다 개수를 틀려 상한에 걸렸다 — 하나만 주면 모든 채보에 적용한다."""
    f = _ctx(records=_FakeRecords(summaries={"me": _SUMMARY}, what_if_result=_what_if_result()))

    result = await skill.what_if(f.ctx, charts=[_chart(), _chart("곡 B")], scores=[1_009_000], lamps=["올저"])

    assert result.error is None
    assert f.records.what_if_calls == [[
        (("Chronomia", "", "MAS"), 1_009_000, "ALL JUSTICE"), (("곡 B", "", "MAS"), 1_009_000, "ALL JUSTICE"),
    ]]


async def test_what_if_takes_every_chart_of_a_table_and_ajc_needs_no_score(skill: ModuleType) -> None:
    """"지금 레이팅표 전부 AJC": 표를 통째로 받고, 점수가 정해진 램프(AJC = 1010000)는 점수를 따로 안 받는다."""
    records = _FakeRecords(frames={"me": _frames()}, summaries={"me": _SUMMARY}, what_if_result=_what_if_result())
    f = _ctx(records=records)
    frame_table = (await skill.best(f.ctx)).table

    result = await skill.what_if(f.ctx, table=frame_table, lamps=["AJC"])

    assert result.error is None
    assert records.what_if_calls == [[
        (("곡 A", "", "MAS"), 1_010_000, "AJC"), (("곡 B", "", "MAS"), 1_010_000, "AJC"),
        (("신곡 C", "", "EXP"), 1_010_000, "AJC"),
    ]]


async def test_what_if_lamp_without_a_fixed_score_needs_scores(skill: ModuleType) -> None:
    f = _ctx(records=_FakeRecords(summaries={"me": _SUMMARY}, what_if_result=_what_if_result()))

    result = await skill.what_if(f.ctx, charts=[_chart()], lamps=["올저"])

    assert result.error is not None and "점수" in result.error and f.records.what_if_calls == []


async def test_what_if_needs_a_sync(skill: ModuleType) -> None:
    f = _ctx()

    result = await skill.what_if(f.ctx, charts=[_chart()], scores=[1_009_000])

    assert result.error is not None and "동기화" in result.error


# ---------------------------------------------------------------- 동기화 리포트 조각

_S1 = SessionInfo(id="s1", play_date="2026-10-15", estimated=False)
_S2 = SessionInfo(id="s2", play_date="2026-10-16", estimated=True)


def _update(
    title: str, *, old: int | None, new: int, old_rank: str | None, new_rank: str,
    old_rating: str | None, new_rating: str, session: str = "s1", estimated: bool = False,
    entered: bool = False,
) -> ChartUpdate:
    return ChartUpdate(
        song_title=title, difficulty="MAS", old_score=old, new_score=new, old_rank=old_rank,
        new_rank=new_rank, old_rating=Decimal(old_rating) if old_rating is not None else None,
        new_rating=Decimal(new_rating), session_id=session, estimated_session=estimated,
        entered_frame=entered,
    )


def _sync_diff(
    *,
    sessions: list[SessionInfo] | None = None,
    updates: list[ChartUpdate] | None = None,
    unchanged: list[UnchangedPlay] | None = None,
    exits: list[FrameExit] | None = None,
    start: RatingDeltas | None = None,
) -> SyncDiff:
    # 새 플레이 리포트의 이전 값은 그날 시작 값(diff)이다. 기본은 직전 동기화와 같다(그날 첫 동기화).
    start = start or _DELTAS_SECOND
    return SyncDiff(
        sync_id="sync-1",
        sessions=sessions if sessions is not None else [_S1],
        chart_updates=updates or [],
        unchanged_plays=unchanged or [],
        frame_exits=exits or [],
        previous_computed_rating=start.previous_computed_rating,
        previous_best30_average=start.previous_best30_average,
        previous_new20_average=start.previous_new20_average,
        previous_total_plays=start.previous_total_plays,
    )


def _in_frame(*titles: str) -> tuple[list[PbRow], list[PbRow]]:
    """갱신 목록에 보일 채보(지금 프레임 안). 리포트는 프레임 안 갱신만 줄로 보인다."""
    return [_pb(t, "MAS", 1_000_000, "SS", 15.0, "16.00") for t in titles], []


def _payload(*, has_new_plays: bool, focus: list[dict[str, str]] | None = None) -> dict[str, Any]:
    return {
        "player_id": "me",
        "sync_id": "sync-1",
        "sessions": [{"id": "s1", "play_date": "2026-10-15", "estimated": False}],
        "has_new_plays": has_new_plays,
        "is_first_sync": False,
        "focus": focus,
        "previous_synced_at": "2026-10-14T12:00:00+00:00",
        "arcade_id": None,
    }


def _section_content(section: Section) -> str:
    assert isinstance(section.display, Display)
    return section.display.content or ""


async def test_sync_report_no_change_shows_current_values_with_change(skill: ModuleType) -> None:
    diff = _sync_diff(sessions=[])
    f = _ctx(records=_FakeRecords(diffs={"sync-1": diff}, summaries={"me": _SUMMARY}, deltas={"me": _DELTAS_SECOND}))

    section = await skill.on_sync_completed(f.ctx, _payload(has_new_plays=False))

    assert isinstance(section, Section)
    assert section.order == 10
    assert section.stage is None
    assert section.hint is None
    content = _section_content(section)
    assert "변화 없음" in content
    assert "세션 요약" not in content and "갱신" not in content
    assert "16.94" in content and "17.02" in content and "16.83" in content
    # 지표는 현재값과 변화량을 함께
    assert "+0.04" in content and "+0.02" in content and "+0.00" in content
    assert section.data["has_new_plays"] is False
    assert section.data["current"]["computed_rating"] == "16.9400"
    assert section.data["change"]["computed_rating"] == "+0.0400"


async def test_sync_report_shows_credits_played_since_the_last_sync(skill: ModuleType) -> None:
    """전체 크레딧과 직전 동기화 뒤로 친 크레딧(2026-12-01 사용자 요청)."""
    deltas = replace(_DELTAS_SECOND, total_plays=1240, previous_total_plays=1234)
    f = _ctx(records=_FakeRecords(diffs={"sync-1": _sync_diff(sessions=[])}, deltas={"me": deltas}))

    section = await skill.on_sync_completed(f.ctx, _payload(has_new_plays=False))

    assert "크레딧" in _section_content(section) and "1,234 → 1,240  (+6)" in _section_content(section)
    assert section.data["total_plays"] == {"label": "크레딧", "current": 1240, "previous": 1234, "change": 6}


async def test_sync_report_shows_only_the_current_credits_without_a_previous_count(skill: ModuleType) -> None:
    """열이 생기기 전 동기화와 비교하면 직전 크레딧이 없다 — 지금 값만. 모르면 줄이 없다."""
    f = _ctx(records=_FakeRecords(diffs={"sync-1": _sync_diff(sessions=[])},
                                  deltas={"me": replace(_DELTAS_SECOND, total_plays=1240)}))
    content = _section_content(await skill.on_sync_completed(f.ctx, _payload(has_new_plays=False)))
    assert "크레딧" in content and "1,240" in content and "→ 1,240" not in content

    f = _ctx(records=_FakeRecords(diffs={"sync-1": _sync_diff(sessions=[])}, deltas={"me": _DELTAS_SECOND}))
    assert "크레딧" not in _section_content(await skill.on_sync_completed(f.ctx, _payload(has_new_plays=False)))


async def test_sync_report_with_new_plays_compares_against_the_start_of_the_day(skill: ModuleType) -> None:
    """같은 날 두 번째 동기화: 네 숫자 모두 직전 동기화가 아니라 그날 첫 동기화 직전 값과 비교한다(2026-12-10)."""
    latest = replace(_DELTAS_SECOND, total_plays=1240, previous_total_plays=1237)
    morning = replace(
        _DELTAS_SECOND, previous_computed_rating=Decimal("16.80"), previous_best30_average=Decimal("16.90"),
        previous_new20_average=Decimal("16.70"), previous_total_plays=1230,
    )
    f = _ctx(records=_FakeRecords(diffs={"sync-1": _sync_diff(start=morning)}, deltas={"me": latest}))

    section = await skill.on_sync_completed(f.ctx, _payload(has_new_plays=True))

    content = _section_content(section)
    assert "16.8000 → 16.9400" in content and "1,230 → 1,240  (+10)" in content
    assert section.data["previous"]["new20_average"] == "16.7000"
    assert section.data["total_plays"]["change"] == 10


async def test_sync_report_with_updates_has_summary_list_and_great_stage(skill: ModuleType) -> None:
    updates = [
        _update("곡 A", old=1_006_800, new=1_007_620, old_rank="SS+", new_rank="SSS",
                old_rating="17.16", new_rating="17.31", entered=True),
        _update("곡 B", old=1_008_100, new=1_008_700, old_rank="SSS", new_rank="SSS",
                old_rating="16.96", new_rating="17.02"),
        _update("곡 N", old=None, new=1_000_000, old_rank=None, new_rank="SS",
                old_rating=None, new_rating="15.50", estimated=True),
    ]
    diff = _sync_diff(updates=updates, exits=[FrameExit(song_title="곡 X", difficulty="MAS", old_rating=Decimal("16.50"))])
    f = _ctx(
        records=_FakeRecords(
            diffs={"sync-1": diff}, summaries={"me": _SUMMARY}, deltas={"me": _DELTAS_SECOND},
            frames={"me": _in_frame("곡 A", "곡 B", "곡 N")},
        ),
        consts={("곡 A", "MAS"): 15.3, ("곡 B", "MAS"): 14.9},
    )

    section = await skill.on_sync_completed(f.ctx, _payload(has_new_plays=True))

    assert section.order == 10
    assert section.stage == "great"
    assert section.hint is not None and "SSS" in section.hint and "프레임 진입 1개" in section.hint
    content = _section_content(section)
    assert "세션 요약" in content and "10/15" in content
    assert "16.9000 → 16.9400" in content and "(+0.0400)" in content
    assert "갱신 3채보" in content
    assert "곡 A MAS 15.3" in content and "1,006,800 → 1,007,620" in content and "SS+ → SSS" in content
    assert "17.16 → 17.31" in content
    assert "SSS 유지" in content
    assert "신규" in content
    assert "프레임 진입" in content
    assert "곡 X" in content  # 프레임 이탈
    assert [u["song_title"] for u in section.data["chart_updates"]] == ["곡 A", "곡 B", "곡 N"]
    assert section.data["chart_updates"][0]["new_rating"] == "17.31"
    assert section.data["stage"] == "great"


async def test_sync_report_good_stage_without_sss(skill: ModuleType) -> None:
    diff = _sync_diff(updates=[
        _update("곡 A", old=1_000_000, new=1_003_000, old_rank="SS", new_rank="SS",
                old_rating="16.00", new_rating="16.20"),
    ])
    f = _ctx(records=_FakeRecords(diffs={"sync-1": diff}, summaries={"me": _SUMMARY}, deltas={"me": _DELTAS_SECOND}))

    section = await skill.on_sync_completed(f.ctx, _payload(has_new_plays=True))

    assert section.stage == "good"
    assert section.hint is None


async def test_sync_report_close_stage_when_played_without_update(skill: ModuleType) -> None:
    diff = _sync_diff(unchanged=[
        UnchangedPlay(song_title="곡 A", difficulty="MAS", play_count=3, current_score=1_005_000, session_id="s1"),
    ])
    f = _ctx(records=_FakeRecords(diffs={"sync-1": diff}, summaries={"me": _SUMMARY}, deltas={"me": _DELTAS_SECOND}))

    section = await skill.on_sync_completed(f.ctx, _payload(has_new_plays=True))

    assert section.stage == "close"
    assert "갱신 0채보" in _section_content(section)


async def test_sync_report_splits_update_list_by_date(skill: ModuleType) -> None:
    diff = _sync_diff(
        sessions=[_S1, _S2],
        updates=[
            _update("곡 A", old=1_000_000, new=1_003_000, old_rank="SS", new_rank="SS",
                    old_rating="16.00", new_rating="16.20", session="s1"),
            _update("곡 B", old=1_000_000, new=1_004_000, old_rank="SS", new_rank="SS",
                    old_rating="16.00", new_rating="16.30", session="s2", estimated=True),
        ],
    )
    f = _ctx(records=_FakeRecords(diffs={"sync-1": diff}, summaries={"me": _SUMMARY}, deltas={"me": _DELTAS_SECOND},
                             frames={"me": _in_frame("곡 A", "곡 B")}))

    section = await skill.on_sync_completed(f.ctx, _payload(has_new_plays=True))

    content = _section_content(section)
    # 레이팅 숫자는 동기화 전체 기준으로 한 번만, 갱신 목록은 날짜별로 나눈다.
    assert content.count("16.9000 → 16.9400") == 1
    first, second = content.index("갱신  10/15"), content.index("갱신  10/16 (추정)")
    assert first < content.index("곡 A") < second < content.index("곡 B")
    assert [s["updated_count"] for s in section.data["sessions"]] == [1, 1]


async def test_sync_report_focus_filters_update_list_but_keeps_summary(skill: ModuleType) -> None:
    updates = [
        _update("곡 A", old=1_006_800, new=1_007_620, old_rank="SS+", new_rank="SSS",
                old_rating="17.16", new_rating="17.31"),
        _update("Chronomia", old=1_000_000, new=1_003_000, old_rank="SS", new_rank="SS",
                old_rating="16.00", new_rating="16.20"),
    ]
    diff = _sync_diff(updates=updates)
    f = _ctx(records=_FakeRecords(diffs={"sync-1": diff}, summaries={"me": _SUMMARY}, deltas={"me": _DELTAS_SECOND}))

    section = await skill.on_sync_completed(
        f.ctx, _payload(has_new_plays=True, focus=[{"song_title": "Chronomia", "difficulty": "MAS"}])
    )

    content = _section_content(section)
    assert "Chronomia" in content
    assert "곡 A" not in content
    assert "갱신 2채보" in content  # 세션 요약은 그대로
    assert "16.9000 → 16.9400" in content
    assert [u["song_title"] for u in section.data["chart_updates"]] == ["Chronomia"]
    assert section.data["chart_updates_total"] == 2


async def test_sync_report_lists_only_updates_inside_the_current_frame(skill: ModuleType) -> None:
    """2026-11-29 사용자 결정: 갱신 목록은 프레임 진입·프레임 안 변동만 보이고, 프레임 밖 갱신은 개수만 남긴다."""
    updates = [
        _update("곡 A", old=1_006_800, new=1_007_620, old_rank="SS+", new_rank="SSS",
                old_rating="17.16", new_rating="17.31"),
        _update("곡 E", old=990_000, new=1_001_000, old_rank="S+", new_rank="SS",
                old_rating="15.00", new_rating="16.90", entered=True),
        _update("곡 밖1", old=970_000, new=980_000, old_rank="S", new_rank="S",
                old_rating="12.00", new_rating="12.40"),
        _update("곡 밖2", old=None, new=950_000, old_rank=None, new_rank="AAA",
                old_rating=None, new_rating="11.00"),
    ]
    diff = _sync_diff(updates=updates)
    f = _ctx(records=_FakeRecords(
        diffs={"sync-1": diff}, summaries={"me": _SUMMARY}, deltas={"me": _DELTAS_SECOND},
        frames={"me": _in_frame("곡 A", "곡 E")},
    ))

    section = await skill.on_sync_completed(f.ctx, _payload(has_new_plays=True))

    content = _section_content(section)
    assert "갱신 4채보 (프레임 밖 2채보 생략)" in content
    assert "곡 A MAS" in content and "곡 E MAS" in content and "프레임 진입" in content
    assert "곡 밖1" not in content and "곡 밖2" not in content
    assert [u["song_title"] for u in section.data["chart_updates"]] == ["곡 A", "곡 E"]
    assert section.data["chart_updates_total"] == 4
    assert section.data["chart_updates_outside_frame"] == 2


async def test_sync_report_without_frame_updates_shows_only_the_summary(skill: ModuleType) -> None:
    diff = _sync_diff(updates=[
        _update("곡 밖", old=970_000, new=980_000, old_rank="S", new_rank="S", old_rating="12.00", new_rating="12.40"),
    ])
    f = _ctx(records=_FakeRecords(diffs={"sync-1": diff}, summaries={"me": _SUMMARY}, deltas={"me": _DELTAS_SECOND}))

    section = await skill.on_sync_completed(f.ctx, _payload(has_new_plays=True))

    content = _section_content(section)
    assert "갱신 1채보 (프레임 밖 1채보 생략)" in content
    assert "곡 밖" not in content.replace("프레임 밖", "")
    assert section.stage == "good"  # 반응 단계는 전체 갱신 기준 그대로


async def test_sync_report_focus_shows_the_chosen_chart_even_outside_the_frame(skill: ModuleType) -> None:
    diff = _sync_diff(updates=[
        _update("곡 밖", old=970_000, new=980_000, old_rank="S", new_rank="S", old_rating="12.00", new_rating="12.40"),
    ])
    f = _ctx(records=_FakeRecords(diffs={"sync-1": diff}, summaries={"me": _SUMMARY}, deltas={"me": _DELTAS_SECOND}))

    section = await skill.on_sync_completed(
        f.ctx, _payload(has_new_plays=True, focus=[{"song_title": "곡 밖", "difficulty": "MAS"}])
    )

    content = _section_content(section)
    assert "곡 밖 MAS" in content and "970,000 → 980,000" in content
    assert "생략" not in content


async def test_sync_report_without_diff_falls_back_to_current_values(skill: ModuleType) -> None:
    f = _ctx(records=_FakeRecords(summaries={"me": _SUMMARY}, deltas={"me": _DELTAS_SECOND}))

    section = await skill.on_sync_completed(f.ctx, _payload(has_new_plays=True))

    assert section.order == 10
    assert section.stage is None
    content = _section_content(section)
    assert "16.94" in content
    assert "갱신" not in content


async def test_sync_report_metrics_match_rating_deltas_exactly(skill: ModuleType) -> None:
    """리포트의 세 지표 현재값은 /프로필·/베스트와 같은 rating_deltas(동기화 시점 스냅샷)에서
    온다 — 재계산 쪽(latest_sync_summary)과 달라도 rating_deltas를 따른다
    (예: Chunimaru 덧씌우기 전이라 재계산 신곡20이 비어 있는 경우)."""
    deltas = RatingDeltas(
        computed_rating=Decimal("16.94"), best30_average=Decimal("17.02"), new20_average=Decimal("16.83"),
        has_previous=True, previous_computed_rating=Decimal("16.90"),
        previous_best30_average=Decimal("17.00"), previous_new20_average=Decimal("16.79"),
    )
    recomputed = SyncLogSummary(
        nickname="펭귄", computed_rating=Decimal("16.94"), best30_average=Decimal("17.02"),
        new20_average=None, last_synced_at="2026-10-17T03:00:00+00:00",
    )
    diff = _sync_diff(start=deltas, updates=[
        _update("곡 A", old=1_000_000, new=1_003_000, old_rank="SS", new_rank="SS",
                old_rating="16.00", new_rating="16.20"),
    ])
    f = _ctx(records=_FakeRecords(diffs={"sync-1": diff}, summaries={"me": recomputed}, deltas={"me": deltas}))

    for has_new_plays in (True, False):
        section = await skill.on_sync_completed(f.ctx, _payload(has_new_plays=has_new_plays))
        assert section.data["current"] == {
            "computed_rating": "16.9400", "best30_average": "17.0200", "new20_average": "16.8300",
        }
        assert section.data["previous"] == {
            "computed_rating": "16.9000", "best30_average": "17.0000", "new20_average": "16.7900",
        }
        assert section.data["change"] == {
            "computed_rating": "+0.0400", "best30_average": "+0.0200", "new20_average": "+0.0400",
        }
        content = _section_content(section)
        assert "16.7900 → 16.8300" in content
        assert "15.20" not in content and "계산 불가" not in content


async def test_sync_report_shows_pb_missing_from_recent_history_as_estimated(skill: ModuleType) -> None:
    """크레딧 직후 동기화로 최근 이력엔 안 보이지만 PB가 오른 경우: records가 has_new_plays=True로
    올려 주므로 리포트는 "변화 없음"으로 숨지 않고 추정 세션의 갱신으로 보여 준다."""
    estimated_today = SessionInfo(id="s-est", play_date="2026-10-17", estimated=True)
    diff = _sync_diff(
        sessions=[estimated_today],
        updates=[
            _update("곡 A", old=1_000_000, new=1_003_000, old_rank="SS", new_rank="SS",
                    old_rating="16.00", new_rating="16.20", session="s-est", estimated=True),
        ],
    )
    f = _ctx(records=_FakeRecords(diffs={"sync-1": diff}, summaries={"me": _SUMMARY}, deltas={"me": _DELTAS_SECOND},
                             frames={"me": _in_frame("곡 A")}))

    section = await skill.on_sync_completed(f.ctx, _payload(has_new_plays=True))

    content = _section_content(section)
    assert "변화 없음" not in content
    assert "세션 요약  10/17 (추정)" in content
    assert "갱신 1채보" in content
    assert "곡 A MAS" in content and "1,000,000 → 1,003,000" in content
    assert section.stage == "good"
    assert section.data["has_new_plays"] is True
    assert section.data["chart_updates"][0]["estimated_session"] is True
    assert section.data["sessions"][0]["estimated"] is True


# ---------------------------------------------------------------- const_table


def _real_songdb() -> Any:
    from services.chunithm.songdb import SongDbService

    return SongDbService()


def _diff(canonical: str) -> Any:
    from services.game.terms import ResolvedDifficulty

    return ResolvedDifficulty(canonical=canonical)


def _scored(hit: Any, score: int) -> PbRow:
    return _pb(hit.song.title, hit.chart.difficulty, score, "SS", hit.chart.const, "16.00")


def _row_keys(table: WorkTable) -> list[tuple[str, str]]:
    return [(str(r.cell(tc.SONG).raw), str(r.cell(tc.DIFFICULTY).text)) for r in table.rows]


async def test_const_table_groups_by_const_desc_then_difficulty_desc_then_score_desc(skill: ModuleType) -> None:
    songdb = _real_songdb()
    hits = songdb.find_songs(min_const=15.0, max_const=15.0)
    mas = [h for h in hits if h.chart.difficulty == "MAS"]
    ult = [h for h in hits if h.chart.difficulty == "ULT"]
    assert len(mas) >= 3 and ult
    pbs = [_scored(mas[0], 1_000_000), _scored(mas[1], 1_005_000), _scored(mas[2], 990_000), _scored(ult[0], 980_000)]
    f = _ctx(records=_FakeRecords(pbs={"me": pbs}), songdb=songdb)

    result = await skill.const_table(f.ctx, min_const=15.0, max_const=15.0)

    table = result.table
    assert result.error is None and table is not None
    assert [g.title for g in table.groups] == ["15.0"]
    keys = _row_keys(table)
    assert [d for _, d in keys] == sorted((d for _, d in keys), key=lambda d: -tc.DIFFICULTY_ORDER.index(tc.SHORT_TO_LONG_DIFFICULTY[d]))
    ult_rows = [k for k in keys if k[1] == "ULT"]
    assert keys[: len(ult_rows)] == ult_rows and (ult[0].song.title, "ULT") == ult_rows[0]  # ULT 안에서는 점수 있는 곡이 먼저
    mas_keys = [k for k in keys if k[1] == "MAS"]
    assert mas_keys[:3] == [(mas[1].song.title, "MAS"), (mas[0].song.title, "MAS"), (mas[2].song.title, "MAS")]  # 점수 내림차순, 기록 없음은 뒤
    assert table.steps == ("15.0~15.0 상수", "내 점수")
    assert [c.label for c in table.columns] == ["곡", "난이도", "상수", "점수", "랭크", "램프", "곡 레이팅"]


async def test_const_table_groups_come_biggest_const_first_and_include_unplayed_by_default(skill: ModuleType) -> None:
    f = _ctx(records=_FakeRecords(), songdb=_real_songdb())

    result = await skill.const_table(f.ctx, min_const=14.9, max_const=15.1)

    table = result.table
    assert table is not None
    assert [g.title for g in table.groups] == ["15.1", "15.0", "14.9"]
    assert all(r.cell(tc.SCORE).text == "기록 없음" for r in table.rows)
    assert result.data["with_record"] == 0


def _plain_table(hits: list[Any], game: str) -> WorkTable:
    """find_songs가 돌려주는 모양의, 묶음·정렬·점수가 없는 맨 검색 결과 표(테스트용)."""
    identity = tc.identity_columns(game)
    builder = TableBuilder(unit="채보")
    tc.add_columns(builder, *identity, game=game)
    for hit in hits:
        builder.row(tc.chart_ref(hit.song.title, hit.chart.difficulty, hit.chart.chart_type), tc.chart_cells(hit.song, hit.chart, identity))
    return builder.build()


async def test_const_table_takes_a_table_from_another_tool(skill: ModuleType) -> None:
    """2026-11-05: 레벨처럼 const_table엔 없는 조건으로 find_songs가 먼저 찾은(묶음·정렬 없는) 표를 줘도,
    const_table이 상수→난이도→점수로 다시 묶고 정렬하고 점수를 붙인다 — 조건을 const_table에 추가로 안 베껴도 된다."""
    songdb = _real_songdb()
    hits = songdb.find_songs(level="15")
    mas = [h for h in hits if h.chart.difficulty == "MAS"]
    assert len(mas) >= 2
    pbs = [_scored(mas[0], 1_000_000), _scored(mas[1], 990_000)]
    found = _plain_table(hits, "chunithm")
    f = _ctx(records=_FakeRecords(pbs={"me": pbs}), songdb=songdb)

    result = await skill.const_table(f.ctx, table=found)

    table = result.table
    assert result.error is None and table is not None
    expected = {(h.song.title, h.chart.difficulty) for h in hits if h.chart.const is not None}
    assert set(_row_keys(table)) == expected
    # 상수별로 묶였다 — find_songs가 준 표는 묶음이 없었다.
    assert len(table.groups) > 1 or len({h.chart.const for h in hits if h.chart.const is not None}) <= 1


async def test_const_table_applies_const_range_to_a_given_table_too(skill: ModuleType) -> None:
    """2026-11-07: table과 상수 범위를 같이 주면 둘 다 적용한다 — 상수 범위를 const_table에 넣어도 조용히 빠지지 않는다."""
    songdb = _real_songdb()
    hits = songdb.find_songs(min_const=14.9, max_const=15.1, difficulty="MAS")
    assert {h.chart.const for h in hits} >= {14.9, 15.0, 15.1}
    f = _ctx(records=_FakeRecords(), songdb=songdb)

    result = await skill.const_table(f.ctx, table=_plain_table(hits, "chunithm"), min_const=15.0, max_const=15.0)

    table = result.table
    assert table is not None
    assert set(_row_keys(table)) == {(h.song.title, "MAS") for h in hits if h.chart.const == 15.0}
    assert table.steps[0] == "15.0~15.0 상수"


async def test_const_table_keeps_new_song_and_two_difficulty_filters_from_the_table(skill: ModuleType) -> None:
    """2026-11-06: 신곡·난이도 둘 같은 조건은 const_table 인자가 아니라 find_songs가 거른 표로 받는다 — 표의 채보만 나온다."""
    songdb = _real_songdb()
    new_hit = next(h for h in songdb.find_songs(min_const=15.0, max_const=15.0) if h.chart.difficulty == "MAS")
    new_hit.song.is_new = True
    found = _plain_table(songdb.find_songs(new_only=True, difficulty=["MAS", "ULT"]), "chunithm")
    f = _ctx(records=_FakeRecords(), songdb=songdb)

    result = await skill.const_table(f.ctx, table=found)

    table = result.table
    assert result.error is None and table is not None
    assert _row_keys(table) == [(new_hit.song.title, "MAS")]


async def test_const_table_only_played_difficulty_and_open_ended_range(skill: ModuleType) -> None:
    songdb = _real_songdb()
    hit = next(h for h in songdb.find_songs(min_const=15.5, difficulty="MAS"))
    f = _ctx(records=_FakeRecords(pbs={"me": [_scored(hit, 1_000_000)]}), songdb=songdb)

    played = await skill.const_table(f.ctx, min_const=15.5, difficulty=_diff("MASTER"), only_played=True)

    assert played.table is not None
    assert _row_keys(played.table) == [(hit.song.title, "MAS")]
    assert played.table.steps == ("15.5 이상 상수 MAS", "내 점수", "점수 있는 것만")
    empty = await skill.const_table(_ctx(records=_FakeRecords(), songdb=songdb).ctx, min_const=15.5, only_played=True)
    # 0채보라도 빈 표를 돌려줘야 턴의 마지막 표가 앞서 만든 검색 표로 남지 않는다.
    assert empty.table is not None and empty.table.row_count == 0 and "점수가 있는 채보가 없어" in _content(empty)
    nothing = await skill.const_table(f.ctx, min_const=99.0)
    assert nothing.table is not None and nothing.table.row_count == 0
    assert "해당 범위의 채보가 없어" in _content(nothing)


async def test_const_table_other_player_needs_public_records(skill: ModuleType) -> None:
    other = _player("other", public=True)
    private = _player("hidden", public=False)
    f = _ctx(records=_records_with_pbs(), players=[_player("me", public=False), other, private], songdb=_real_songdb())

    ok = await skill.const_table(f.ctx, min_const=15.5, max_const=15.5, player=other)
    refused = await skill.const_table(f.ctx, min_const=15.5, max_const=15.5, player=private)

    assert ok.table is not None and ok.table.subject == "other" and ok.table.steps[1] == "상대 점수"
    assert refused.error == "그 사람은 기록을 비공개로 해 놨어."
