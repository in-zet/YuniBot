# skills/song/tests/test_maimai_song.py
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

from core.events import EventBus
from core.tables import WorkTable
from core.tool_types import ToolContext
from services.game import table_columns as tc
from services.game.chart_ref import ResolvedChart
from services.game.terms import TermsService
from services.maimai.profile import MAIMAI
from services.maimai.songdb import MaimaiSongDbService

_SKILL_PY = Path(__file__).parent.parent / "skill.py"

# 실제 항목 모양을 본뜬 만든 표본(저장소에 원본을 넣지 않는다).
_SAMPLE = [
    {
        "title": "Both", "artist": "작곡가A", "version": "20000", "image_url": "b.png", "intl": "1",
        "lev_mas": "12+", "lev_mas_i": "12.6", "lev_mas_notes": "346",
        "dx_lev_mas": "13+", "dx_lev_mas_i": "13.7", "dx_lev_mas_notes": "631",
        "dx_lev_remas": "14", "dx_lev_remas_i": "14.2", "dx_lev_remas_notes": "700",
    },
    {
        "title": "Fresh", "artist": "작곡가B", "version": "26511", "image_url": "f.png", "intl": "1",
        "dx_lev_mas": "14+", "dx_lev_mas_i": "14.9", "dx_lev_mas_notes": "900",
    },
    {
        "title": "[宴]Party", "artist": "작곡가A", "version": "24010", "image_url": "p.png", "intl": "1",
        "lev_utage": "13+?", "lev_utage_notes": "950",
    },
]


def _load_skill() -> ModuleType:
    spec = importlib.util.spec_from_file_location("_maimai_song_skill_under_test", _SKILL_PY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def songdb(tmp_path: Path) -> MaimaiSongDbService:
    path = tmp_path / "music-ex-intl.json"
    path.write_text(json.dumps(_SAMPLE, ensure_ascii=False), encoding="utf-8")
    return MaimaiSongDbService(path)


def _ctx(songdb: MaimaiSongDbService) -> ToolContext:
    terms = TermsService(MAIMAI.terms_path, game="maimai", percent_scores=True)
    return ToolContext(
        player_id="p1", tags=frozenset(), services={"songdb": songdb, "terms": terms},
        event_bus=EventBus(), game="maimai",
    )


async def _difficulty(ctx: ToolContext, raw: str):
    return await ctx.terms.resolve_difficulty(raw, ctx)


def _rows(table: WorkTable | None) -> list[tuple[object, ...]]:
    assert table is not None
    return [tc.row_chart_key(row) for row in table.rows]


async def test_info_lists_every_chart_type_in_display_order(songdb) -> None:
    skill = _load_skill()
    song = songdb.song_by_title("Both")

    result = await skill.info(_ctx(songdb), song=song)

    lines = (result.display.content or "").splitlines() if result.display else []
    charts = [line.split(" Lv.")[0] for line in lines if " Lv." in line]
    assert charts == ["STD MAS", "DX MAS", "DX REM"]


async def test_unknown_const_is_shown_as_unavailable_not_as_none(songdb) -> None:
    skill = _load_skill()
    song = songdb.song_by_title("[宴]Party")
    chart = next(iter(song.charts.values()))
    assert chart.const is None

    info = await skill.info(_ctx(songdb), song=song)
    detail = await skill.chart(_ctx(songdb), chart=ResolvedChart(song=song, chart=chart))

    assert "None" not in (info.display.content or "") and "계산 불가" in (info.display.content or "")
    assert "None" not in (detail.display.content or "") and "계산 불가" in (detail.display.content or "")


async def test_chart_names_the_chart_type_and_emits_the_games_event(songdb) -> None:
    skill = _load_skill()
    song = songdb.song_by_title("Both")
    chart = song.charts["DX:REM"]
    seen: list[tuple[str, object]] = []

    class _Bus(EventBus):
        async def emit_gather(self, event_name, payload, *, player_id, guild_id, game=None):  # type: ignore[override]
            seen.append((event_name, payload))
            return []

    ctx = _ctx(songdb)
    ctx = ToolContext(player_id="p1", tags=frozenset(), services=ctx.services, event_bus=_Bus(), game="maimai")

    result = await skill.chart(ctx, chart=ResolvedChart(song=song, chart=chart))

    assert result.data["chart_type"] == "DX" and result.data["const"] == 14.2
    assert seen == [
        ("maimai.song.viewed", {"player_id": "p1", "song_title": "Both", "difficulty": "REM", "chart_type": "DX"})
    ]
    assert result.display is not None and "DX REM" in (result.display.content or "")


async def test_find_songs_by_const_returns_typed_rows_with_a_type_column(songdb) -> None:
    skill = _load_skill()
    ctx = _ctx(songdb)

    result = await skill.find_songs(ctx, min_const=12.0, difficulty=await _difficulty(ctx, "MAS"))

    table = result.table
    assert table is not None
    assert [c.name for c in table.columns][:3] == [tc.SONG, tc.CHART_TYPE, tc.DIFFICULTY]
    assert _rows(table) == [("Fresh", "DX", "MAS"), ("Both", "DX", "MAS"), ("Both", "STD", "MAS")]  # 상수 내림차순


async def test_find_songs_handles_remaster_and_hides_utage_from_ranges(songdb) -> None:
    skill = _load_skill()
    ctx = _ctx(songdb)

    result = await skill.find_songs(ctx, min_const=14.0, difficulty=await _difficulty(ctx, "REM"))

    assert _rows(result.table) == [("Both", "DX", "REM")]


async def test_find_songs_by_version_with_unknown_version_lists_the_names(songdb) -> None:
    skill = _load_skill()

    result = await skill.find_songs(_ctx(songdb), version="NO SUCH")

    assert result.error is not None and "CiRCLE PLUS" in result.error


async def test_find_songs_by_version_finds_the_charts_of_that_version(songdb) -> None:
    skill = _load_skill()

    result = await skill.find_songs(_ctx(songdb), version="CiRCLE PLUS")

    assert _rows(result.table) == [("Fresh", "DX", "MAS")]


async def test_find_by_artist_with_difficulty_returns_both_chart_types(songdb) -> None:
    skill = _load_skill()
    ctx = _ctx(songdb)

    result = await skill.find_by_artist(ctx, artist="작곡가A", difficulty=await _difficulty(ctx, "MAS"))

    assert _rows(result.table) == [("Both", "STD", "MAS"), ("Both", "DX", "MAS")]


async def test_charts_of_expands_a_song_into_each_chart_type_of_the_difficulty(songdb) -> None:
    skill = _load_skill()
    ctx = _ctx(songdb)
    songs = await skill.find_by_artist(ctx, artist="작곡가A")  # 곡 단위 표
    assert songs.table is not None

    result = await skill.charts_of(ctx, table=songs.table)

    assert _rows(result.table) == [("Both", "STD", "MAS"), ("Both", "DX", "MAS")]  # 宴 곡은 MAS가 없어 빠진다
    assert result.data["difficulty"] == "MAS"


async def test_charts_of_with_utage_difficulty_finds_the_utage_song(songdb) -> None:
    skill = _load_skill()
    ctx = _ctx(songdb)
    songs = await skill.find_by_artist(ctx, artist="작곡가A")
    assert songs.table is not None

    result = await skill.charts_of(ctx, table=songs.table, difficulty=await _difficulty(ctx, "UTA"))

    assert _rows(result.table) == [("[宴]Party", "STD", "UTA")]



async def test_highest_picks_one_top_const_chart_across_chart_types(songdb) -> None:
    """"최고 난이도만"은 곡마다 상수가 가장 높은 채보 하나다 — STD·DX를 가리지 않는다(2026-11-27 사용자 결정)."""
    skill = _load_skill()
    ctx = _ctx(songdb)
    songs = await skill.find_by_artist(ctx, artist="작곡가A")
    assert songs.table is not None

    expanded = await skill.charts_of(ctx, table=songs.table, highest=True)
    every = await skill.charts_of(ctx, table=songs.table)  # STD MAS·DX MAS 두 행
    assert every.table is not None
    filtered = await skill.highest_charts(ctx, table=every.table)

    # Both: STD MAS 12.6 · DX MAS 13.7 · DX REM 14.2 → DX REM. 宴 곡은 상수를 몰라 빠진다.
    assert _rows(expanded.table) == [("Both", "DX", "REM")]
    assert _rows(filtered.table) == [("Both", "DX", "MAS")]


async def test_find_songs_title_only_in_another_game_says_where_it_is(songdb: MaimaiSongDbService) -> None:
    """2026-11-29 실기: 앞 대화가 마이마이라 츄니즘 곡("칼레이도")을 마이마이에서 찾아 0곡이었다 — 있는 게임을 알려
    실행기가(게임을 짐작했으면) 그 게임으로 다시 찾게 한다."""
    from services.chunithm.songdb import SongDbService

    skill = _load_skill()
    chuni = SongDbService()
    ctx = _ctx(songdb)
    ctx.game_services = {"maimai": {"songdb": songdb}, "chunithm": {"songdb": chuni}}

    result = await skill.find_songs(ctx, title="칼레이도")
    filtered = await skill.find_songs(ctx, title="Fresh", min_const=1.0, max_const=1.0)

    assert result.error is not None and "CHUNITHM에 있어" in result.error
    assert result.found_in_games == ["chunithm"]
    assert filtered.error is None and filtered.data["count"] == 0  # 이 게임에 그 곡이 있으면 다른 게임을 말하지 않는다
