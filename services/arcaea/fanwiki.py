# services/arcaea/fanwiki.py
"""Arcaea 영문 팬 위키(arcaea.miraheze.org, CC BY-SA)의 곡 목록과 곡 문서를 읽는다.

두 곡 자료(`songdb`·`tachi`)가 새 버전을 따라오지 못해 새 곡의 상수가 비었다(2026-12-12 사용자 지적). 목록 문서로 빠진 곡을
알아내고 그 곡 문서만 읽는다. robots가 `/w/`(API)를 막으므로 일반 문서(`/wiki/`)만 받는다. 합치는 일은 `songdb`가 한다."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

from selectolax.lexbor import LexborHTMLParser, LexborNode

from services.game.songdb import ChartRecord

_BASE = "https://arcaea.miraheze.org"
SONG_LIST_URL = f"{_BASE}/wiki/Song_list"

# 목록 문서의 레벨 칸 순서. BYD 칸에는 INS 채보도 들어 있다(게임에서 같은 자리를 쓴다).
LIST_COLUMNS = ("PST", "PRS", "FTR", "ETR", "BYD")
_FIRST_LEVEL_CELL = 5
_DIFFICULTY_CODES = {
    "[Past]": "PST", "[Present]": "PRS", "[Future]": "FTR", "[Eternal]": "ETR", "[Beyond]": "BYD", "[Inscribed]": "INS",
}
_VERSION = re.compile(r"v(\d+(?:\.\d+)+)")


@dataclass(slots=True, kw_only=True, frozen=True)
class ListedSong:
    title: str
    artist: str
    url: str
    levels: dict[str, str]  # 레벨이 숫자인 칸만("10+"). 없는 난이도·만우절 레벨("?")은 뺀다.


@dataclass(slots=True, kw_only=True, frozen=True)
class WikiSong:
    title: str
    artist: str
    pack: str | None
    version: str | None  # "7.3.0"
    jacket: str | None
    charts: tuple[ChartRecord, ...]
    copies: int = 1  # 목록에서 같은 제목을 쓰는 곡 문서 수("Renegade"는 두 곡이다)

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> WikiSong:
        return cls(
            title=data["title"], artist=data["artist"], pack=data["pack"], version=data["version"], jacket=data["jacket"],
            charts=tuple(ChartRecord(**chart) for chart in data["charts"]), copies=data["copies"],
        )


def _text(node: LexborNode) -> str:
    return " ".join(node.text(separator=" ", strip=True).split()).replace(" ,", ",")


def parse_list(html: str) -> list[ListedSong]:
    """곡 목록 문서 → 곡들. 하나도 못 읽으면 ValueError(문서 모양이 바뀐 것)."""
    songs: list[ListedSong] = []
    for row in LexborHTMLParser(html).css("table.wikitable tr"):
        cells = row.css("td")
        if len(cells) < _FIRST_LEVEL_CELL + len(LIST_COLUMNS):
            continue
        link = cells[0].css_first("a")
        href = link.attributes.get("href") if link is not None else None
        if link is None or not href or not href.startswith("/wiki/"):
            continue
        levels = {
            code: text for code, cell in zip(LIST_COLUMNS, cells[_FIRST_LEVEL_CELL:], strict=False)
            if (text := _text(cell)).rstrip("+").isdigit()
        }
        songs.append(ListedSong(title=_text(link), artist=_text(cells[2]), url=f"{_BASE}{href}", levels=levels))
    if not songs:
        raise ValueError("팬 위키 곡 목록에서 곡을 찾지 못했다")
    return songs


def _values(label: LexborNode) -> list[str]:
    """곡 문서 정보 상자의 이름 칸 뒤에 이어지는 값 칸들(마지막 칸은 `data-last`)."""
    values: list[str] = []
    node = label.next
    while node is not None:
        if node.tag == "div":
            classes = (node.attributes.get("class") or "").split()
            if "data" not in classes:
                break
            values.append(_text(node))
            if "data-last" in classes:
                break
        node = node.next
    return values


def _constant(text: str) -> float | None:
    try:
        value = float(text)
    except ValueError:
        return None
    return value if value > 0 else None


def parse_song(html: str) -> WikiSong:
    """곡 문서 → 곡. 제목이나 채보 정보가 없으면 ValueError."""
    doc = LexborHTMLParser(html)
    heading = doc.css_first("h1")
    fields: dict[str, list[str]] = {}
    for label in doc.css("div.label"):
        fields.setdefault(_text(label), _values(label))
    levels, constants, notes = (fields.get(name, []) for name in ("Level", "Constant", "Notes"))
    charts: list[ChartRecord] = []
    for index, name in enumerate(fields.get("Difficulty", [])):
        code = _DIFFICULTY_CODES.get(name)
        if code is None:  # 한 곡만의 난이도 이름("[Moment]")은 기본 자료가 갖고 있다
            continue
        const = _constant(constants[index]) if index < len(constants) else None
        count = notes[index] if index < len(notes) else ""
        charts.append(ChartRecord(
            difficulty=code, const=const, is_const_unknown=const is None,
            note_count=int(count) if count.isdigit() else None,
            level=levels[index] if index < len(levels) else None,
        ))
    if heading is None or not charts:
        raise ValueError("팬 위키 곡 문서에서 채보 정보를 찾지 못했다")
    pack = " ".join(fields.get("Pack", [])).removeprefix("Mobile ").split(" Switch ")[0].strip()
    version = _VERSION.search(" ".join(fields.get("Version (Date)", [])))
    jacket = next(
        (src for image in doc.css("img") if "/Songs_" in (src := image.attributes.get("src") or "")), None
    )
    return WikiSong(
        title=_text(heading), artist=" ".join(fields.get("Artist", [])), pack=pack or None,
        version=version.group(1) if version else None,
        jacket=f"https:{jacket}" if jacket and jacket.startswith("//") else jacket, charts=tuple(charts),
    )
