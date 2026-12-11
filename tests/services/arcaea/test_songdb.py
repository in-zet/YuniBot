# tests/services/arcaea/test_songdb.py
"""Arcaea 곡 DB(DoriTran 곡 자료 캐시 + Tachi 보충). 자료는 실제 모양을 줄인 가짜다."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from services.arcaea import fanwiki, tachi
from services.arcaea.profile import ARCAEA
from services.arcaea.songdb import SONGS_URL, ArcaeaSongDbService

_DATA: dict[str, Any] = {
    "source": "JP Arcaea Wiki",
    "songs": [
        {"id": "x", "title": "[X]", "artist": "Blacklolita", "bpm": 162, "version": "4.3.0", "charts": [
            {"difficulty": "PST", "level": "4", "constant": 4.5, "notes": 594},
            {"difficulty": "FTR", "level": "10", "constant": 10.6, "charter": "東星", "notes": 1190},
        ]},
        {"id": "genesis", "title": "Genesis", "artist": "Iris", "bpm": 120, "version": "1.0.0", "charts": [
            {"difficulty": "FTR", "level": "8", "constant": 8.2, "notes": 600},
        ]},
        {"id": "genesis-chunithm", "title": "Genesis", "artist": "Morrigan feat.Lily", "version": "3.0.0", "charts": [
            {"difficulty": "FTR", "level": "9+", "constant": 9.8},
        ]},
        {"id": "overdead", "title": "overdead.", "artist": "?", "bpm": 213.5, "version": "7.0.1", "charts": [
            {"difficulty": "FTR", "level": "?"},
            {"difficulty": "ZZZ", "level": "1", "constant": 1},
        ]},
    ],
}


def _tachi_song(song_id: str, title: str, artist: str, *, alt: tuple[str, ...] = (), search: tuple[str, ...] = ()) -> Any:
    return {"id": song_id, "title": title, "artist": artist, "altTitles": list(alt), "searchTerms": list(search),
            "data": {"songPack": "Divine Oblivion"}}


def _tachi_chart(song_id: str, difficulty: str, level: str, number: float, game_id: str) -> Any:
    return {"songID": song_id, "difficulty": difficulty, "level": level, "levelNum": number, "versions": ["mobile"],
            "data": {"inGameStrID": game_id, "notecount": 1000, "displayVersion": "7.0"}}


_TACHI_SONGS = [
    _tachi_song("x", "[X]", "Blacklolita", search=("엑스", "Genesis")),
    _tachi_song("t", "Extradimensional", "TAKIO", alt=("多次元宇宙融合論",), search=("다차원", "같은말")),
    _tachi_song("a", "Axium Crisis", "ak+q", search=("같은말",)),
    _tachi_song("ad", "Axium Divergence", "ak+q", search=("억시움",)),
    _tachi_song("new", "Parallax", "Sound Souler", search=("패럴렉스",)),
]
_TACHI_CHARTS = [
    _tachi_chart("x", "Future", "10", 9.9, "x"),
    _tachi_chart("x", "Inscribed", "11", 11.4, "x"),
    _tachi_chart("t", "Eternal", "11", 11.3, "tajigen"),
    _tachi_chart("a", "Future", "10+", 10.6, "axiumcrisis"),
    _tachi_chart("ad", "Beyond", "11", 11.3, "axiumcrisis"),
    _tachi_chart("new", "Eternal", "11", 11.3, "parallax"),
    {**_tachi_chart("new", "Past", "5", 5.5, "parallax"), "versions": []},
]


class _Http:
    def __init__(self, data: Any = None, error: Exception | None = None) -> None:
        self.data, self.error, self.urls = data, error, []

    async def get_json(self, url: str) -> Any:
        self.urls.append(url)
        if self.error is not None:
            raise self.error
        return {tachi.SONGS_URL: _TACHI_SONGS, tachi.CHARTS_URL: _TACHI_CHARTS}.get(url, self.data)

    async def get(self, url: str, *, use_cache: bool = True) -> httpx.Response:
        raise self.error or OSError(url)


@pytest.fixture
def cache(tmp_path: Path) -> Path:
    path = tmp_path / "arcaea" / "songs.json"
    path.parent.mkdir()
    path.write_text(json.dumps(_DATA), encoding="utf-8")
    return path


def test_profile_covers_every_chart_code() -> None:
    assert set(ARCAEA.long_to_short.values()) == set(ARCAEA.chart_codes)
    assert ARCAEA.long_to_short[ARCAEA.default_difficulty_long] == ARCAEA.default_difficulty_code


def test_charts_carry_const_level_notes_and_charter(cache: Path) -> None:
    db = ArcaeaSongDbService(cache)

    song = db.song_by_title("[X]")
    assert song is not None and song.version == "4.0" and song.bpm == 162
    chart = song.charts["FTR"]
    assert (chart.const, chart.level, chart.note_count, chart.designer) == (10.6, "10", 1190, "東星")
    assert db.const_for("[X]", "PST") == 4.5


def test_same_title_songs_are_told_apart_by_artist(cache: Path) -> None:
    db = ArcaeaSongDbService(cache)

    assert db.song_by_title("Genesis") is None
    assert db.const_for("Genesis (Iris)", "FTR") == 8.2
    assert db.const_for("Genesis (Morrigan feat.Lily)", "FTR") == 9.8


def test_charts_without_const_are_kept_as_unknown_and_odd_codes_are_skipped(cache: Path) -> None:
    db = ArcaeaSongDbService(cache)

    song = db.song_by_title("overdead.")
    assert song is not None and set(song.charts) == {"FTR"}
    assert song.charts["FTR"].const is None and song.charts["FTR"].is_const_unknown
    assert db.current_version() == "7.0"


async def test_refresh_replaces_songs_and_writes_the_cache(tmp_path: Path) -> None:
    path = tmp_path / "arcaea" / "songs.json"
    db = ArcaeaSongDbService(path)
    assert db.song_by_title("[X]") is None

    http = _Http(_DATA)
    assert await db.refresh_from_source(http)

    assert http.urls == [SONGS_URL, tachi.SONGS_URL, tachi.CHARTS_URL]
    for loaded in (db, ArcaeaSongDbService(path)):  # 두 자료 모두 캐시에서 다시 읽는다
        assert loaded.const_for("[X]", "INS") == 11.4


@pytest.mark.parametrize("bad", [{"songs": []}, [], {"songs": [{"artist": "no title"}]}])
async def test_bad_data_or_network_error_keeps_the_previous_state(cache: Path, bad: Any) -> None:
    db = ArcaeaSongDbService(cache)
    before = cache.read_text(encoding="utf-8")

    assert not await db.refresh_from_source(_Http(bad))
    assert not await db.refresh_from_source(_Http(error=OSError("down")))

    assert db.song_by_title("[X]") is not None
    assert cache.read_text(encoding="utf-8") == before


async def test_refresh_if_due_waits_a_day_after_success_and_an_hour_after_failure(cache: Path) -> None:
    db = ArcaeaSongDbService(cache)
    ok, broken = _Http(_DATA), _Http(error=OSError("down"))

    assert await db.refresh_if_due(ok, now=1000.0)
    assert not await db.refresh_if_due(ok, now=1000.0 + 23 * 3600)
    assert len(ok.urls) == 3

    assert not await db.refresh_if_due(broken, now=1000.0 + 24 * 3600)
    assert not await db.refresh_if_due(broken, now=1000.0 + 24 * 3600 + 1800)
    assert len(broken.urls) == 2  # 기본 자료와 보충 자료를 한 번씩


def test_titles_match_across_wave_dash_shapes(cache: Path) -> None:
    """Arcaea Online은 U+301C(〜), 곡 자료는 U+FF5E(～)로 적은 곡이 있다(2026-11-28 실기)."""
    data = {"songs": [{"title": "キャラメルポップコーンたべたいよ～", "artist": "A", "version": "6.0.0", "charts": []}]}
    cache.write_text(json.dumps(data), encoding="utf-8")
    db = ArcaeaSongDbService(cache)

    assert db.title_for(["キャラメルポップコーンたべたいよ〜"], "A") == "キャラメルポップコーンたべたいよ～"


def test_songs_carry_their_pack_and_can_be_searched_by_part_of_it(cache: Path) -> None:
    data = {"songs": [
        {"title": "[X]", "artist": "B", "version": "4.3.0", "pack": "maimai Collaboration(Collaboration Chapter 2)",
         "charts": [{"difficulty": "FTR", "constant": 10.6}]},
        {"title": "Twilight", "artist": "S", "version": "5.7.0", "pack": "Memory Archive",
         "charts": [{"difficulty": "FTR", "constant": 9.7}]},
    ]}
    cache.write_text(json.dumps(data), encoding="utf-8")
    db = ArcaeaSongDbService(cache)

    song = db.song_by_title("[X]")
    assert song is not None and song.pack == "maimai Collaboration(Collaboration Chapter 2)"
    assert [h.song.title for h in db.find_songs(pack="memory archive")] == ["Twilight"]
    assert [h.song.title for h in db.find_songs(pack="Collaboration Chapter 2", min_const=10)] == ["[X]"]


def _supplemented(cache: Path) -> ArcaeaSongDbService:
    data = {"songs": [
        *_DATA["songs"],
        {"title": "多次元宇宙融合論", "artist": "TAKIO", "version": "6.0.0", "charts": []},
        {"title": "Axium Crisis", "artist": "ak+q", "version": "3.0.0", "charts": [{"difficulty": "FTR", "constant": 10.6}]},
    ]}
    cache.write_text(json.dumps(data), encoding="utf-8")
    cache.with_name("tachi.json").write_text(
        json.dumps({"songs": _TACHI_SONGS, "charts": _TACHI_CHARTS}), encoding="utf-8"
    )
    return ArcaeaSongDbService(cache)


def test_supplement_adds_missing_songs_and_charts_without_changing_existing_values(cache: Path) -> None:
    db = _supplemented(cache)

    assert db.const_for("[X]", "FTR") == 10.6  # 기본 자료의 값이 그대로다
    assert db.const_for("[X]", "INS") == 11.4
    assert db.const_for("多次元宇宙融合論", "ETR") == 11.3
    new = db.song_by_title("Parallax")
    assert new is not None and set(new.charts) == {"ETR"}  # 내려간 채보는 뺀다
    assert (new.version, new.pack) == ("7.0", "Divine Oblivion")


async def test_songs_are_found_by_other_language_titles_and_readings(cache: Path) -> None:
    db = _supplemented(cache)

    assert [h.song.title for h in db.find_songs(title="extradimen")] == ["多次元宇宙融合論"]
    assert (await db.resolve("Extradimensional", None)).title == "多次元宇宙融合論"  # pyright: ignore[reportArgumentType]
    assert (await db.resolve("다차원", None)).title == "多次元宇宙融合論"  # pyright: ignore[reportArgumentType]
    assert db.title_for(["Extradimensional"], "TAKIO") == "多次元宇宙融合論"


def test_a_title_used_only_by_the_beyond_chart_points_at_the_original_song(cache: Path) -> None:
    db = _supplemented(cache)

    assert db.song_by_title("Axium Divergence") is None
    song = db.song_by_title("Axium Crisis")
    assert song is not None and set(song.charts) == {"FTR", "BYD"}
    assert song.alias_difficulty == {"axiumdivergence": "BYD"}


def test_readings_shared_by_two_songs_or_equal_to_another_title_are_dropped(cache: Path) -> None:
    db = _supplemented(cache)

    x, axium = db.song_by_title("[X]"), db.song_by_title("Axium Crisis")
    assert x is not None and x.aliases == ("엑스",)  # "Genesis"는 다른 곡의 제목이다
    assert axium is not None and "같은말" not in axium.aliases


async def test_official_jacket_comes_first_and_beyond_art_only_fills_gaps(cache: Path) -> None:
    data = {"songs": [{"title": "Fracture Ray", "artist": "S", "version": "1.0.0", "jacket": "https://wiki/wrong.webp",
                       "charts": []}]}
    cache.write_text(json.dumps(data), encoding="utf-8")
    db = ArcaeaSongDbService(cache)

    await db.learn_art({}, other={"Fracture Ray": "byd"})
    assert db.jacket_for("Fracture Ray") == "https://webassets.lowiro.com/byd.jpg"
    await db.learn_art({"Fracture Ray": "base"}, other={"Fracture Ray": "byd"})
    await db.learn_art({}, other={"Fracture Ray": "byd"})

    assert db.jacket_for("Fracture Ray") == "https://webassets.lowiro.com/base.jpg"
    assert db.jacket_fallback_for("Fracture Ray") == "https://wiki/wrong.webp"


def _row(title: str, artist: str, levels: tuple[str, str, str, str, str]) -> str:
    cells = "".join(f"<td>{level}</td>" for level in levels)
    return (f'<tr><td><a href="/wiki/{title}">{title}</a></td><td></td><td>{artist}</td><td>1</td><td>?</td>'
            f"{cells}<td>pack</td><td>7.3.0</td></tr>")


def _page(title: str, artist: str, difficulties: list[tuple[str, str, str, str]]) -> str:
    def block(name: str, values: list[str]) -> str:
        last = len(values) - 1
        cells = "".join(f'<div class="data{" data-last" if i == last else ""}">{v}</div>\n' for i, v in enumerate(values))
        return f'<div class="label">{name}</div>\n{cells}'

    labels, levels, constants, notes = (list(column) for column in zip(*difficulties, strict=True))
    return (f'<h1>{title}</h1><img src="//static.example/thumb/Songs_{title}.jpg"><div>'
            + block("Artist", [artist]) + block("Pack", ["Mobile Collab Switch Other"])
            + block("Difficulty", labels) + block("Level", levels) + block("Constant", constants) + block("Notes", notes)
            + block("Version (Date)", ["Mobile v7.3.0 (2026-11-17)"]) + "</div>")


_LIST = "<table class='wikitable'>" + "".join([
    _row("Radiant", "Mary", ("3", "6", "8+", "10", "-")),
    _row("[X]", "Blacklolita", ("4", "-", "10", "-", "-")),  # 다 있지만 재킷이 없다
    _row("Genesis", "Somebody else", ("-", "-", "8", "-", "-")),
]) + "</table>"
_PAGES = {
    "Radiant": _page("Radiant", "Mary", [("[Past]", "3", "3.5", "706"), ("[Eternal]", "10", "?", "1325")]),
    "[X]": _page("[X]", "Blacklolita", [("[Future]", "10", "1.0", "1")]),
    "Genesis": _page("Genesis", "Somebody else", [("[Future]", "8", "8.0", "1")]),
}


class _Wiki:
    def __init__(self) -> None:
        self.urls: list[str] = []

    async def get_json(self, url: str) -> Any:
        raise AssertionError(url)

    async def get(self, url: str, *, use_cache: bool = True) -> httpx.Response:
        self.urls.append(url.rsplit("/", 1)[1])
        text = _LIST if url == fanwiki.SONG_LIST_URL else _PAGES[url.rsplit("/", 1)[1]]
        return httpx.Response(200, text=text, request=httpx.Request("GET", url))


async def test_fan_wiki_fills_new_songs_and_jackets_and_reads_only_what_is_missing(cache: Path) -> None:
    db, wiki = ArcaeaSongDbService(cache), _Wiki()

    assert await db.refresh_wiki(wiki)

    # Genesis는 우리에게 두 곡인데 작곡가가 어느 쪽과도 안 맞아 못 가린다 — 새 곡을 만들지 않는다.
    assert wiki.urls == ["Song_list", "Radiant", "[X]", "Genesis"]
    assert db.song_by_title("Genesis") is None
    for loaded in (db, ArcaeaSongDbService(cache)):  # 캐시에서도 다시 읽는다
        radiant = loaded.song_by_title("Radiant")
        assert radiant is not None and (radiant.pack, radiant.version) == ("Collab", "7.0")
        assert loaded.const_for("Radiant", "PST") == 3.5 and loaded.const_for("Radiant", "ETR") is None
        assert radiant.jacket == "https://static.example/thumb/Songs_Radiant.jpg"
        assert loaded.const_for("[X]", "FTR") == 10.6  # 있는 값은 안 바꾼다
        assert loaded.jacket_for("[X]") == "https://static.example/thumb/Songs_[X].jpg"

    wiki.urls.clear()
    assert await db.refresh_wiki(wiki)
    assert wiki.urls == ["Song_list", "Radiant", "Genesis"]  # 상수가 아직 빈 곡은 또 본다


async def test_fan_wiki_runs_in_the_periodic_refresh_not_at_startup(cache: Path) -> None:
    db = ArcaeaSongDbService(cache)
    http = _Http(_DATA)
    await db.refresh_on_startup(http)
    assert fanwiki.SONG_LIST_URL not in http.urls

    assert not await db.refresh_wiki_if_due(_Http(error=OSError("down")), now=10.0)
    assert not await db.refresh_wiki_if_due(_Wiki(), now=11.0)  # 실패하면 한 시간 뒤
    assert await db.refresh_wiki_if_due(_Wiki(), now=10.0 + 3600)


async def test_fan_wiki_keeps_two_songs_of_the_same_title_apart_and_uses_the_listed_title(cache: Path) -> None:
    listed = "<table class='wikitable'>" + "".join([
        _row("Genesis [x]", "Crywolf", ("-", "-", "8", "-", "-")).replace("/wiki/Genesis [x]", "/wiki/Genesis_(x)"),
        _row("[X]", "Blacklolita", ("4", "-", "10", "-", "-")),
        _row("[X]", "Other", ("-", "-", "-", "9", "-")).replace('/wiki/[X]"', '/wiki/X_(Other)"'),
    ]) + "</table>"
    pages = {
        "Genesis_(x)": _page("Genesis (x)", "Crywolf", [("[Future]", "8", "8.0", "1")]),
        "[X]": _page("[X]", "Blacklolita", [("[Future]", "10", "10.6", "1")]),
        "X_(Other)": _page("[X] (Other)", "Other", [("[Eternal]", "9", "9.0", "1")]),
    }

    class _Two(_Wiki):
        async def get(self, url: str, *, use_cache: bool = True) -> httpx.Response:
            name = url.rsplit("/", 1)[1]
            return httpx.Response(200, text=listed if name == "Song_list" else pages[name],
                                  request=httpx.Request("GET", url))

    db = ArcaeaSongDbService(cache)
    assert await db.refresh_wiki(_Two())

    assert db.song_by_title("Genesis [x]") is not None
    original = db.song_by_title("[X]")
    assert original is not None and "ETR" not in original.charts  # 다른 곡의 채보가 붙지 않는다
    assert db.const_for("[X] (Other)", "ETR") == 9.0
    assert db.title_for(["[X]"], "Other") == "[X] (Other)"
    assert db.title_for(["[X]"], "Blacklolita") == "[X]"
