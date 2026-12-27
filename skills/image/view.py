# skills/image/view.py
"""그림에 그릴 내용(글자와 그림)만 담은 자료. render.py가 작업 표에서 만들고, 스타일(style_*.py)이 이것만 보고 그린다."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from PIL import Image


@dataclass(frozen=True, slots=True, kw_only=True)
class Card:
    """행 하나. 보이지 않는 칸은 None이다. `number`는 묶음 안 번호, `table_number`는 행을 가리킬 때 쓰는 표 번호."""

    number: int
    table_number: int
    title: str
    jacket: Image.Image | None = None
    code: str | None = None  # 난이도 약자("MAS")
    kind: str | None = None  # 채보 종류("DX")
    const: str | None = None
    rating: str | None = None
    score: str | None = None
    rank: str | None = None
    lamp: str | None = None  # 램프 약자("AJ")
    no_record: str | None = None  # 점수 칸이 있는데 기록이 없으면 그 글자("기록 없음")
    assumed: bool = False
    extras: tuple[tuple[str, str], ...] = ()  # (이름, 값). 이름이 비면 값만 쓴다


@dataclass(frozen=True, slots=True, kw_only=True)
class Section:
    """묶음(한 쪽에 들어가는 조각). `slots`는 레이팅표 틀의 크기("베스트 30"이면 30)로, 모자라는 칸은 빈 자리로 그린다."""

    title: str | None
    total: int
    summary: Mapping[str, str]
    cards: tuple[Card, ...]
    continued: bool = False
    slots: int = 0


@dataclass(frozen=True, slots=True, kw_only=True)
class Head:
    """머리말."""

    game: str
    title: str  # 이 표가 무엇인지(과정 줄의 첫 마디)
    steps: tuple[str, ...]  # 나머지 과정
    count: str  # "14채보"
    summary: tuple[str, ...]  # 닉네임·레벨·최종 레이팅을 뺀 요약
    nickname: str | None = None
    level: str | None = None
    character: Image.Image | None = None
    frame: Image.Image | None = None
    version: str | None = None
    synced_on: date | None = None
    rating: str | None = None  # 최종 레이팅·포텐셜. 있으면 레이팅표다
    stale: bool = False
    page: int = 1
    pages: int = 1


@dataclass(frozen=True, slots=True, kw_only=True)
class Fields:
    """표 전체에서 어떤 줄이 필요한가(카드 높이가 같아야 하므로 행이 아니라 표가 정한다)."""

    chart: bool  # 난이도·상수·곡 레이팅 가운데 하나라도 보인다
    rating: bool
    score: bool  # 점수나 랭크가 보인다
    extras: int
