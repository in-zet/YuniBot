# services/arcaea/tachi.py
"""Arcaea 곡 자료의 보충분: 점수 기록 프로젝트 zkldi/Tachi의 `db/seeds/{songs,charts}-arcaea.json`을 읽는다.

기본 자료(일본 위키)가 2026-08-26 뒤로 갱신되지 않아 새 곡·채보와 새 난이도(Inscribed)가 비었고, 원제가 일본어인 곡은
영어 제목으로 찾을 수 없었다(2026-12-11 사용자 지적). 여기서는 읽기만 하고, 기본 자료에 합치는 일은 `songdb`가 한다."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from services.game.songdb import ChartRecord

_SEEDS = "https://raw.githubusercontent.com/zkldi/Tachi/main/db/seeds"
SONGS_URL = f"{_SEEDS}/songs-arcaea.json"
CHARTS_URL = f"{_SEEDS}/charts-arcaea.json"

_DIFFICULTY_CODES = {
    "Past": "PST", "Present": "PRS", "Future": "FTR", "Eternal": "ETR", "Beyond": "BYD", "Inscribed": "INS",
}


@dataclass(slots=True, kw_only=True, frozen=True)
class TachiSong:
    title: str
    alt_titles: tuple[str, ...]
    search_terms: tuple[str, ...]  # 읽는 법·줄임말(한글 포함)
    artist: str
    pack: str | None
    version: str | None  # 가장 먼저 나온 채보의 게임 버전("7.1")
    game_ids: frozenset[str]  # 게임 안의 곡 id. BYD만 제목이 다른 곡은 원곡과 같다.
    charts: tuple[ChartRecord, ...]


def _strings(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(item.strip() for item in value if isinstance(item, str) and item.strip())  # pyright: ignore[reportUnknownVariableType]


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split(".") if part.isdigit())


def _chart(entry: dict[str, Any]) -> ChartRecord | None:
    code = _DIFFICULTY_CODES.get(str(entry.get("difficulty")))
    # 모바일판에 없는(내려간) 채보는 뺀다.
    if code is None or "mobile" not in (entry.get("versions") or ()):
        return None
    level = str(entry.get("level") or "") or None
    number = entry.get("levelNum")
    const = float(number) if isinstance(number, (int, float)) and number > 0 and level != "?" else None
    notes = (entry.get("data") or {}).get("notecount")
    return ChartRecord(
        difficulty=code, const=const, is_const_unknown=const is None,
        note_count=notes if isinstance(notes, int) and notes > 0 else None, level=level,
    )


def parse(songs: Any, charts: Any) -> list[TachiSong]:
    """두 파일 → 곡 목록. 목록이 아니면 TypeError, 곡이 하나도 안 나오면 ValueError."""
    if not isinstance(songs, list) or not isinstance(charts, list):
        raise TypeError("Tachi 자료가 목록이 아니다")
    by_song: dict[str, list[dict[str, Any]]] = {}
    for entry in charts:  # pyright: ignore[reportUnknownVariableType]
        if isinstance(entry, dict):
            by_song.setdefault(str(entry.get("songID")), []).append(entry)  # pyright: ignore[reportUnknownArgumentType, reportUnknownMemberType]
    parsed: list[TachiSong] = []
    for song in songs:  # pyright: ignore[reportUnknownVariableType]
        if not isinstance(song, dict):
            continue
        title = str(song.get("title") or "").strip()  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
        entries = [
            (entry, chart) for entry in by_song.get(str(song.get("id")), [])  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
            if (chart := _chart(entry)) is not None
        ]
        if not title or not entries:
            continue
        details = [entry.get("data") or {} for entry, _ in entries]
        versions = [str(d["displayVersion"]) for d in details if d.get("displayVersion")]
        parsed.append(TachiSong(
            title=title,
            alt_titles=_strings(song.get("altTitles")),  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
            search_terms=_strings(song.get("searchTerms")),  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
            artist=str(song.get("artist") or "").strip(),  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
            pack=str((song.get("data") or {}).get("songPack") or "") or None,  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
            version=min(versions, key=_version_key, default=None),
            game_ids=frozenset(str(d["inGameStrID"]) for d in details if d.get("inGameStrID")),
            charts=tuple(chart for _, chart in entries),
        ))
    if not parsed:
        raise ValueError("Tachi 자료에 곡이 없다")
    return parsed
