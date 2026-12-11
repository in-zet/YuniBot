# services/arcaea/songdb.py
"""Arcaea 곡 DB. 공식 곡·상수 목록이 없어 비공식 자료 DoriTran/arcaea-chart-constant-wiki(MIT, 일본 위키
wikiwiki.jp/arcaea를 긁은 것)의 `songs.json`을 `data/arcaea/`에 캐시해 두고 읽는다(저장소에는 넣지 않는다). 거기에 없는
곡·채보와 다른 언어 제목·읽는 법은 zkldi/Tachi 자료(`tachi.py`)로 보충한다 — 이미 있는 값은 바꾸지 않는다.
그래도 빠진 새 곡의 상수와 재킷은 영문 팬 위키(`fanwiki.py`)에서 하루에 한 번 채운다.

2026-11-28 Arcaea Online 베스트 50의 곡별 포텐셜과 대조해 상수가 있는 41채보 중 40개가 맞았다. 상수가 빈 채보는 대부분
만우절·숨김 곡(레벨 "-"·"?")이다. 같은 제목의 다른 곡(Genesis, Quon)은 제목 뒤에 작곡가를 붙여 가른다.

자료에 없는 새 곡·바뀐 상수는 동기화 때 Arcaea Online 베스트 50에서 거꾸로 낸 상수(`learn_consts`, 테이블
`arcaea_const_observed`)로 덮는다."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import aiosqlite
import httpx

from services.arcaea import fanwiki, tachi
from services.arcaea.profile import ARCAEA
from services.game.songdb import ChartRecord, SongDb, SongRecord, alias_key

logger = logging.getLogger(__name__)

SONGS_URL = "https://raw.githubusercontent.com/DoriTran/arcaea-chart-constant-wiki/main/public/data/songs.json"
_REFRESH_INTERVAL_SECONDS = 24 * 3600
_RETRY_INTERVAL_SECONDS = 3600
# 팬 위키에서 한 번에 받는 곡 문서 수의 상한(남은 것은 한 시간 뒤).
_MAX_WIKI_PAGES = 40


class _HttpGetJson(Protocol):
    async def get_json(self, url: str) -> Any: ...
    async def get(self, url: str, *, use_cache: bool = True) -> httpx.Response: ...


async def _get_text(http: _HttpGetJson, url: str) -> str:
    response = await http.get(url, use_cache=False)  # 읽은 결과를 스스로 캐시한다
    response.raise_for_status()
    return response.text


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _major_version(version: str) -> str | None:
    """"6.11.2" → "6.0"(곡이 들어온 큰 버전). 모르는 모양이면 None."""
    head = version.split(".", 1)[0]
    return f"{head}.0" if head.isdigit() else None


def _charts_of(entry: dict[str, Any]) -> dict[str, ChartRecord]:
    charts: dict[str, ChartRecord] = {}
    for chart in entry.get("charts") or []:
        code = _text(chart.get("difficulty")) if isinstance(chart, dict) else ""
        if code not in ARCAEA.chart_codes:
            continue
        const = _number(chart.get("constant"))
        notes = _number(chart.get("notes"))
        charts[code] = ChartRecord(
            difficulty=code,
            const=const,
            # 만우절·숨김 곡은 레벨이 "-"·"?"이고 상수가 없다. 레벨만 아는 채보도 상수 모름으로 둔다.
            is_const_unknown=const is None,
            note_count=int(notes) if notes else None,
            level=_text(chart.get("level")) or None,
            designer=_text(chart.get("charter")) or None,
        )
    return charts


def _entries_from(data: Any) -> list[dict[str, Any]]:
    songs = data.get("songs") if isinstance(data, dict) else None  # pyright: ignore[reportUnknownMemberType]
    if not isinstance(songs, list) or not songs:
        raise ValueError("Arcaea 곡 자료에 곡 목록이 없다")
    entries: list[dict[str, Any]] = []
    for item in songs:  # pyright: ignore[reportUnknownVariableType]
        if not isinstance(item, dict) or not _text(item.get("title")):  # pyright: ignore[reportUnknownMemberType]
            raise ValueError("Arcaea 곡 자료 항목에 title이 없다")
        entries.append(item)  # pyright: ignore[reportUnknownArgumentType]
    return entries


def _load(entries: list[dict[str, Any]]) -> dict[str, SongRecord]:
    """곡 자료 → 제목별 곡. 제목이 겹치는 곡은 "제목 (작곡가)"로 둘 다 바꾼다(어느 쪽이 원래 제목인지 정할 근거가 없다)."""
    repeated = {title for title, count in Counter(_text(e["title"]) for e in entries).items() if count > 1}
    songs: dict[str, SongRecord] = {}
    for index, entry in enumerate(entries, start=1):
        title = _text(entry["title"])
        artist = _text(entry.get("artist"))
        if title in repeated:
            title = f"{title} ({artist})"
        if title in songs:
            logger.warning("Arcaea 곡 자료에 같은 곡이 두 번 있다, 처음 것만 쓴다: %s", title)
            continue
        songs[title] = SongRecord(
            title=title,
            aliases=(),
            artist=artist,
            id=index,
            charts=_charts_of(entry),
            bpm=_number(entry.get("bpm")),
            version=_major_version(_text(entry.get("version"))),
            # 일본 위키의 재킷 그림 주소(사용자 결정 2026-11-28 — 곡 전부에 있다). 받은 그림은 ImageCache가 디스크에 둔다.
            jacket=_text(entry.get("jacket")) or None,
            pack=_text(entry.get("pack")) or None,
        )
    return songs


def _write_cache(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


_ASSET_BASE = "https://webassets.lowiro.com"


def official_jacket_url(bg: str) -> str:
    """Arcaea Online 공식 재킷(사이트 코드와 같은 주소, 2026-11-28 받아지는 것 확인)."""
    return f"{_ASSET_BASE}/{bg}.jpg"


def character_icon_url(icon: str) -> str:
    """Arcaea Online 프로필의 캐릭터 그림(사이트 코드의 `getCharacterDiamondImageAsset`)."""
    return f"{_ASSET_BASE}/chr/{icon}.png"


# 물결표 모양 차이(2026-11-28 실기: Arcaea Online은 「…たべたいよ〜」(U+301C), 곡 자료는 「…よ～」(U+FF5E)라 기록이 곡에
# 안 이어졌다). NFKC는 U+FF5E만 "~"로 바꾸므로 나머지도 같게 본다.
# 폭 없는 공백도 지운다(곡 자료의 "LIVHT MY WΔY"에 섞여 있다).
_WAVES = str.maketrans({"\u301c": "~", "\u3030": "~", "\u2053": "~", "\u223c": "~", "\u200b": None})


def title_key(text: str) -> str:
    """제목 비교용 글: 전각·반각(NFKC)·대소문자·띄어쓰기·물결표 모양을 무시한다."""
    return "".join(unicodedata.normalize("NFKC", text).translate(_WAVES).casefold().split())


def _base_title(song: SongRecord) -> str:
    """같은 제목 곡에 붙여 둔 작곡가를 뗀 제목."""
    return song.title.removesuffix(f" ({song.artist})") if song.artist else song.title


def _index_by_title(songs: Iterable[SongRecord]) -> dict[str, list[SongRecord]]:
    index: dict[str, list[SongRecord]] = {}
    for song in songs:
        index.setdefault(title_key(_base_title(song)), []).append(song)
    return index


def _pick(index: dict[str, list[SongRecord]], titles: Sequence[str], artist: str) -> SongRecord | None:
    """제목들 중 하나에 맞는 곡. 같은 제목 곡이 둘 이상이면 작곡가로 고르고, 못 고르면 None."""
    for title in titles:
        matches = index.get(title_key(title), [])
        if len(matches) == 1:
            return matches[0]
        same_artist = [song for song in matches if title_key(song.artist) == title_key(artist)]
        if len(same_artist) == 1:
            return same_artist[0]
    return None


def _match(
    index: dict[str, list[SongRecord]], titles: Sequence[str], artist: str, copies: int
) -> SongRecord | None:
    """다른 자료의 곡에 맞는 곡. 그 자료에 같은 제목 곡이 여럿이면(`copies`) 작곡가까지 맞아야 한다 — 우리에게 하나만
    있다고 다른 곡의 채보를 거기에 붙이지 않는다."""
    song = _pick(index, titles, artist)
    if song is not None and copies > 1 and title_key(song.artist) != title_key(artist):
        return None
    return song


def _fill_charts(song: SongRecord, charts: Iterable[ChartRecord]) -> None:
    """없는 채보를 더하고, 있는 채보는 빈 상수·노트 수·레벨만 채운다."""
    for chart in charts:
        mine = song.charts.get(chart.difficulty)
        if mine is None:
            song.charts[chart.difficulty] = replace(chart)
            continue
        const = mine.const if mine.const is not None else chart.const
        song.charts[chart.difficulty] = replace(
            mine, const=const, is_const_unknown=const is None,
            note_count=mine.note_count or chart.note_count, level=mine.level or chart.level,
        )


_JAPANESE = re.compile("[\u3040-\u30ff\u3400-\u9fff]")


def _new_song(extra: tachi.TachiSong) -> SongRecord:
    # 기본 자료처럼 원제를 쓴다: 일본어 제목이 따로 있으면 그것.
    title = next((text for text in extra.alt_titles if _JAPANESE.search(text)), extra.title)
    return SongRecord(
        title=title, aliases=(), artist=extra.artist, id=-1, pack=extra.pack,
        version=_major_version(extra.version or ""),
    )


def _supplement(songs: dict[str, SongRecord], extras: Sequence[tachi.TachiSong]) -> None:
    """Tachi 자료를 곡 목록에 합친다: 빠진 곡·채보, 다른 언어 제목(`other_titles`), 읽는 법(`aliases`)."""
    index = _index_by_title(songs.values())
    copies = Counter(title_key(extra.title) for extra in extras)
    found = [
        (extra, _match(index, (extra.title, *extra.alt_titles), extra.artist, copies[title_key(extra.title)]))
        for extra in extras
    ]
    by_game_id = {game_id: song for extra, song in found if song is not None for game_id in extra.game_ids}
    names: dict[str, list[str]] = {}  # 곡 제목 → 더할 별칭
    for extra, song in found:
        titles = (extra.title, *extra.alt_titles)
        # 못 찾았지만 게임 안의 곡 id가 같으면 BYD만 제목이 다른 곡("Axium Divergence")이라 원곡에 붙인다.
        variant_of = None if song is not None else next(
            (by_game_id[game_id] for game_id in extra.game_ids if game_id in by_game_id), None
        )
        song = song or variant_of
        if song is None:
            song = _new_song(extra)
            if song.title in songs:
                continue  # 같은 제목의 다른 곡을 작곡가로도 못 가렸다
            songs[song.title] = song
        _fill_charts(song, extra.charts)
        others = [text for text in titles if title_key(text) != title_key(_base_title(song))]
        song.other_titles = tuple(dict.fromkeys((*song.other_titles, *others)))
        if variant_of is not None and len(extra.charts) == 1:
            song.alias_difficulty |= {alias_key(text): extra.charts[0].difficulty for text in others}
        names.setdefault(song.title, []).extend((*others, *extra.search_terms))
    # 별칭은 곡 하나만 가리켜야 한다: 다른 곡의 제목이거나 두 곡에 붙는 말은 버린다(정확히 같으면 첫 곡이 바로 잡힌다).
    title_owner = {alias_key(_base_title(song)): song.title for song in songs.values()}
    owners: dict[str, set[str]] = {}
    for title, aliases in names.items():
        for alias in aliases:
            owners.setdefault(alias_key(alias), set()).add(title)
    for title, aliases in names.items():
        songs[title].aliases = tuple(dict.fromkeys(
            alias for alias in aliases
            if len(owners[alias_key(alias)]) == 1 and title_owner.get(alias_key(alias), title) == title
        ))


def _index_other_titles(songs: Iterable[SongRecord]) -> dict[str, list[SongRecord]]:
    index: dict[str, list[SongRecord]] = {}
    for song in songs:
        for title in song.other_titles:
            index.setdefault(title_key(title), []).append(song)
    return index


def _merge_wiki(songs: dict[str, SongRecord], entries: Iterable[fanwiki.WikiSong]) -> None:
    """팬 위키 곡을 합친다: 빈 곳(곡·채보·상수·노트 수·재킷)만 채운다."""
    index, others = _index_by_title(songs.values()), _index_other_titles(songs.values())
    for entry in entries:
        song = (
            _match(index, (entry.title,), entry.artist, entry.copies)
            or _match(others, (entry.title,), entry.artist, entry.copies)
        )
        if song is None:
            same = index.get(title_key(entry.title), [])
            # 같은 제목 곡이 위키만큼 이미 있으면 그중 어느 것인지 못 가린 것이다 — 새 곡으로 만들지 않는다.
            title = f"{entry.title} ({entry.artist})" if same else entry.title
            if len(same) >= entry.copies or title in songs:
                continue
            song = SongRecord(
                title=title, aliases=(), artist=entry.artist, id=-1, pack=entry.pack,
                version=_major_version(entry.version or ""),
            )
            songs[song.title] = song
        _fill_charts(song, entry.charts)
        song.jacket = song.jacket or entry.jacket


@dataclass(slots=True, kw_only=True, frozen=True)
class ObservedConst:
    """Arcaea Online이 준 곡 포텐셜에서 거꾸로 낸 상수 하나."""

    song_title: str
    difficulty: str
    const: float
    artist: str = ""


class ArcaeaSongDbService(SongDb):
    """캐시 파일이 있으면 그것으로 시작하고, 하루에 한 번 새로 받아 캐시와 메모리를 함께 바꾼다. 캐시가 없고 아직 못
    받았으면 곡이 비어 있다. Arcaea에는 신곡 틀이 없어 신곡 표시는 늘 꺼져 있다."""

    def __init__(self, cache_path: Path, *, conn: aiosqlite.Connection | None = None) -> None:
        super().__init__(conn=conn, profile=ARCAEA, songs={}, available=set())
        self._cache_path = cache_path
        self._tachi_path = cache_path.with_name("tachi.json")
        self._next_refresh_at = 0.0
        self._wiki_path = cache_path.with_name("fanwiki.json")
        self._next_wiki_at = 0.0
        self._wiki: dict[str, fanwiki.WikiSong] = {}  # 곡 문서 주소 → 읽은 곡
        self._observed: dict[tuple[str, str], ObservedConst] = {}
        self._title_index: dict[str, list[SongRecord]] = {}
        self._other_index: dict[str, list[SongRecord]] = {}  # 다른 언어 제목 → 곡
        self._art: dict[str, str] = {}  # 곡 제목 → 공식 재킷 번호(bg)
        self._entries: list[dict[str, Any]] = []
        self._extras: list[tachi.TachiSong] = []
        if cache_path.is_file():
            try:
                self._entries = _entries_from(json.loads(cache_path.read_text(encoding="utf-8")))
            except (OSError, ValueError, KeyError):
                logger.warning("Arcaea 곡 DB 캐시를 읽지 못했다, 빈 상태로 시작한다", exc_info=True)
        if self._tachi_path.is_file():
            try:
                cached = json.loads(self._tachi_path.read_text(encoding="utf-8"))
                self._extras = tachi.parse(cached["songs"], cached["charts"])
            except (OSError, ValueError, KeyError, TypeError):
                logger.warning("Arcaea 보충 자료 캐시를 읽지 못했다", exc_info=True)
        if self._wiki_path.is_file():
            try:
                cached = json.loads(self._wiki_path.read_text(encoding="utf-8"))
                self._wiki = {url: fanwiki.WikiSong.from_json(song) for url, song in cached.items()}
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                logger.warning("Arcaea 팬 위키 캐시를 읽지 못했다", exc_info=True)
        self._rebuild()

    def _rebuild(self) -> None:
        """기본 자료 → Tachi 보충 → 팬 위키 → 거꾸로 낸 상수 → 공식 재킷 순서로 곡 목록을 처음부터 다시 만든다."""
        songs = _load(self._entries)
        _supplement(songs, self._extras)
        _merge_wiki(songs, self._wiki.values())
        for observed in self._observed.values():
            song = songs.get(observed.song_title)
            if song is None:
                song = SongRecord(title=observed.song_title, aliases=(), artist=observed.artist, id=-1)
                songs[observed.song_title] = song
            chart = song.charts.get(observed.difficulty)
            song.charts[observed.difficulty] = (
                ChartRecord(difficulty=observed.difficulty, const=observed.const, note_count=None)
                if chart is None
                else replace(chart, const=observed.const, is_const_unknown=False)
            )
        for title, bg in self._art.items():
            song = songs.get(title)
            if song is None:
                continue
            # 공식 재킷이 먼저다 — 위키 주소에 곡과 다른 그림이 든 곡이 있다(2026-12-11 "Fracture Ray").
            song.jacket, song.jacket_fallback = official_jacket_url(bg), song.jacket
        self._songs = songs
        self._available_intl = set(songs)
        self._title_index = _index_by_title(songs.values())
        self._other_index = _index_other_titles(songs.values())

    async def load_observed(self) -> None:
        """저장해 둔 거꾸로 낸 상수를 읽어 덮는다(봇이 켜질 때 한 번)."""
        if self._conn is None:
            return
        cursor = await self._conn.execute("SELECT song_title, difficulty, const, artist FROM arcaea_const_observed")
        for row in await cursor.fetchall():
            self._observed[(row[0], row[1])] = ObservedConst(
                song_title=row[0], difficulty=row[1], const=row[2], artist=row[3] or ""
            )
        cursor = await self._conn.execute("SELECT song_title, bg FROM arcaea_song_art")
        self._art = {row[0]: row[1] for row in await cursor.fetchall()}
        self._rebuild()

    async def learn_art(self, art: dict[str, str], *, other: dict[str, str] | None = None) -> None:
        """동기화가 받은 곡별 공식 재킷 번호를 저장하고 곡 DB에 붙인다(바뀐 것만 저장). `art`는 PST~FTR 기록의 것이고,
        `other`(BYD 등 — 전용 그림일 수 있다)는 아직 재킷이 없는 곡에만 쓴다."""
        fill = {title: bg for title, bg in (other or {}).items() if title not in self._art}
        changed = {title: bg for title, bg in (fill | art).items() if bg and self._art.get(title) != bg}
        if not changed:
            return
        self._art.update(changed)
        if self._conn is not None:
            now = datetime.now(UTC).isoformat()
            await self._conn.executemany(
                "INSERT INTO arcaea_song_art (song_title, bg, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT (song_title) DO UPDATE SET bg = excluded.bg, updated_at = excluded.updated_at",
                [(title, bg, now) for title, bg in changed.items()],
            )
            await self._conn.commit()
        self._rebuild()

    async def learn_consts(self, observed: Sequence[ObservedConst]) -> int:
        """동기화가 거꾸로 낸 상수를 저장하고 덮는다. 곡 DB와 같은 값이면 저장하지 않는다. 바꾼 채보 수를 돌려준다."""
        changed = [
            item for item in observed
            if self.const_for(item.song_title, item.difficulty) != item.const
        ]
        if not changed:
            return 0
        for item in changed:
            logger.info(
                "Arcaea 상수 보정: %s %s %s → %s", item.song_title, item.difficulty,
                self.const_for(item.song_title, item.difficulty), item.const,
            )
            self._observed[(item.song_title, item.difficulty)] = item
        if self._conn is not None:
            now = datetime.now(UTC).isoformat()
            await self._conn.executemany(
                "INSERT INTO arcaea_const_observed (song_title, difficulty, const, artist, observed_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT (song_title, difficulty) DO UPDATE SET const = excluded.const, "
                "artist = excluded.artist, observed_at = excluded.observed_at",
                [(item.song_title, item.difficulty, item.const, item.artist, now) for item in changed],
            )
            await self._conn.commit()
        self._rebuild()
        return len(changed)

    def title_for(self, titles: Sequence[str], artist: str) -> str:
        """Arcaea Online의 제목들(일본어·영어) → 곡 DB 제목. 곡 DB 제목에 없으면 다른 언어 제목으로 찾는다. 같은 제목 곡이
        둘이면 작곡가로 고른다. 곡 DB에 없으면 앞의 제목(일본어) 그대로다 — 곡 DB(일본 위키)가 원제를 쓰기 때문이다."""
        song = _pick(self._title_index, titles, artist) or _pick(self._other_index, titles, artist)
        if song is not None:
            return song.title
        return next((title for title in titles if title), "")

    def current_version(self) -> str | None:
        versions = [song.version for song in self._songs.values() if song.version in ARCAEA.version_order]
        return max(versions, key=ARCAEA.version_order.index, default=None)

    async def refresh_on_startup(self, http: _HttpGetJson) -> None:
        _ = await self.refresh_if_due(http, now=time.time())

    async def refresh_periodic(self, http: _HttpGetJson, *, now: float) -> None:
        _ = await self.refresh_if_due(http, now=now)
        # 팬 위키는 곡 문서를 여러 번 받아 오래 걸려서 봇이 켜질 때가 아니라 여기서만 본다.
        _ = await self.refresh_wiki_if_due(http, now=now)

    async def refresh_wiki_if_due(self, http: _HttpGetJson, *, now: float) -> bool:
        if now < self._next_wiki_at:
            return False
        complete = await self.refresh_wiki(http)
        self._next_wiki_at = now + (_REFRESH_INTERVAL_SECONDS if complete else _RETRY_INTERVAL_SECONDS)
        return complete

    def _lacks(self, listed: fanwiki.ListedSong, copies: int) -> bool:
        """팬 위키 목록의 곡에 대해 곡 DB에 빠진 것(곡, 재킷, 채보의 상수)이 있는가."""
        song = (
            _match(self._title_index, (listed.title,), listed.artist, copies)
            or _match(self._other_index, (listed.title,), listed.artist, copies)
        )
        if song is None or song.jacket is None:
            return True
        for column in listed.levels:
            codes = ("BYD", "INS") if column == "BYD" else (column,)
            if not any((chart := song.charts.get(code)) is not None and chart.const is not None for code in codes):
                return True
        return False

    async def refresh_wiki(self, http: _HttpGetJson) -> bool:
        """팬 위키 곡 목록을 보고 빠진 것이 있는 곡의 문서만 받는다. 위키에 아직 값이 없는 곡은 다음에 또 받는다. 받아야 할
        것을 전부 받았으면 True."""
        try:
            listed = fanwiki.parse_list(await _get_text(http, fanwiki.SONG_LIST_URL))
        except Exception:
            logger.warning("Arcaea 팬 위키 곡 목록을 못 받았다", exc_info=True)
            return False
        pages: dict[str, fanwiki.ListedSong] = {}  # 문서 주소 → 그 문서의 첫 줄(원곡 제목)
        for row in listed:
            pages.setdefault(row.url, row)
        copies = Counter(title_key(row.title) for row in pages.values())
        wanted = list(dict.fromkeys(row.url for row in listed if self._lacks(row, copies[title_key(row.title)])))
        complete = len(wanted) <= _MAX_WIKI_PAGES
        fetched: dict[str, fanwiki.WikiSong] = {}
        for url in wanted[:_MAX_WIKI_PAGES]:
            try:
                # 제목·작곡가는 목록의 것(게임 표기)을 쓴다 — 문서 제목은 "[null set]"을 못 쓰고 "(Arknights)"가 붙는다.
                row = pages[url]
                fetched[url] = replace(
                    fanwiki.parse_song(await _get_text(http, url)), title=row.title, artist=row.artist,
                    copies=copies[title_key(row.title)],
                )
            except Exception:
                logger.warning("Arcaea 팬 위키 곡 문서를 못 읽었다: %s", url, exc_info=True)
                complete = False
        if fetched:
            self._wiki |= fetched
            await asyncio.to_thread(
                _write_cache, self._wiki_path, {url: song.to_json() for url, song in self._wiki.items()}
            )
            self._rebuild()
        logger.info("Arcaea 팬 위키: 빠진 곡 문서 %d개 중 %d개를 읽었다", len(wanted), len(fetched))
        return complete

    async def refresh_if_due(self, http: _HttpGetJson, *, now: float) -> bool:
        """받은 지 하루가 안 됐으면 아무것도 안 한다. 실패하면 한 시간 뒤에 다시 시도한다. 받았으면 True."""
        if now < self._next_refresh_at:
            return False
        refreshed = await self.refresh_from_source(http)
        self._next_refresh_at = now + (_REFRESH_INTERVAL_SECONDS if refreshed else _RETRY_INTERVAL_SECONDS)
        return refreshed

    async def refresh_from_source(self, http: _HttpGetJson) -> bool:
        """기본 자료와 보충 자료를 받아 메모리와 캐시 파일을 바꾼다. 실패한 쪽(네트워크, 형식 깨짐)은 이전 상태로 두고,
        둘 다 받았을 때만 True(아니면 한 시간 뒤 다시) — 봇 기동을 막지 않는다."""
        base = await self._refresh_base(http)
        extra = await self._refresh_tachi(http)
        if base or extra:
            self._rebuild()
        return base and extra

    async def _refresh_base(self, http: _HttpGetJson) -> bool:
        try:
            data = await http.get_json(SONGS_URL)
            entries = _entries_from(data)
            _ = _load(entries)  # 곡으로 읽히는 자료만 캐시에 남긴다
            await asyncio.to_thread(_write_cache, self._cache_path, data)
        except Exception:
            logger.warning("Arcaea 곡 자료 갱신 실패, 이전 상태를 유지한다", exc_info=True)
            return False
        self._entries = entries
        return True

    async def _refresh_tachi(self, http: _HttpGetJson) -> bool:
        try:
            songs = await http.get_json(tachi.SONGS_URL)
            charts = await http.get_json(tachi.CHARTS_URL)
            extras = tachi.parse(songs, charts)
            await asyncio.to_thread(_write_cache, self._tachi_path, {"songs": songs, "charts": charts})
        except Exception:
            logger.warning("Arcaea 보충 자료 갱신 실패, 이전 상태를 유지한다", exc_info=True)
            return False
        self._extras = extras
        return True
