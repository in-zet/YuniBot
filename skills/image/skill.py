# skills/image/skill.py
from __future__ import annotations

import asyncio
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Any

from core.decorators import tool
from core.sibling import load_sibling
from core.tables import TableError, TableNeeds, WorkTable
from core.tool_types import Display, DisplayFile, TableRef, ToolContext, ToolResult
from services.arcaea.rating import is_max_score
from services.game import table_columns as tc
from services.game.image_cache import jacket_url, japan_jacket_url

# skills/image는 폴더 이름에 하이픈이 있어 보통의 패키지 import 경로로 쓸 수 없다 — 같은 폴더의 render.py를 파일 경로로 불러온다.
render = load_sibling(__file__, "render", prefix="chunithm_image")


class Layout(StrEnum):
    CARD = "card"
    LIST = "list"


class StyleGame(StrEnum):
    """그림의 디자인을 어느 게임풍으로 하는가(표의 게임과는 상관없다). 값은 `render.STYLES`의 이름과 같다."""

    YUNI = "yuni"
    MAIMAI = "maimai"
    ARCAEA = "arcaea"


_NICKNAME_KEY = "닉네임"


async def _header_profile(ctx: ToolContext, table: WorkTable) -> tuple[Any, list[str | None]]:
    """머리말에 그릴 플레이어 정보와, 받아야 할 그림 주소(캐릭터·프레임). 표에 `subject`가 없으면 None."""
    if table.subject is None:
        return None, []
    profile = await ctx.records.player_profile(table.subject)
    nickname: str | None = None
    if _NICKNAME_KEY not in table.summary:
        summary = await ctx.records.latest_sync_summary(table.subject)
        nickname = summary.nickname if summary is not None else None
    if profile is None and nickname is None:
        return None, []
    urls = [profile.character_image_url, profile.character_frame_url] if profile is not None else []
    return (nickname, profile), urls


async def _last_sync_date(ctx: ToolContext, table: WorkTable) -> date | None:
    """표 주인의 마지막 동기화 날짜(이 기계의 시간대 — 운영은 Asia/Tokyo). 동기화한 적이 없으면 None."""
    synced_at = await ctx.records.last_sync_at(table.subject) if table.subject is not None else None
    return datetime.fromisoformat(synced_at).astimezone().date() if synced_at is not None else None


def _max_rows(ctx: ToolContext, table: WorkTable) -> frozenset[int]:
    """Arcaea 이론치(최대 점수)인 행의 표 번호. 노트 수를 모르는 채보는 판정하지 않는다(PM으로만 남는다)."""
    if table.game != "arcaea":
        return frozenset()
    rows: set[int] = set()
    for number, row in table.numbered_rows():
        score = row.cells.get(tc.SCORE)
        code = row.cells.get(tc.DIFFICULTY)
        if score is None or not isinstance(score.raw, int) or code is None or not code.filled:
            continue
        if is_max_score(score.raw, ctx.songdb.note_count_for(row.cell(tc.SONG).text, code.text)):
            rows.add(number)
    return frozenset(rows)


@tool()
async def table_image(
    ctx: ToolContext,
    table: Annotated[TableRef, TableNeeds(nonempty=[tc.SONG])],
    layout: Layout = Layout.CARD,
    style_game: StyleGame = StyleGame.YUNI,
) -> ToolResult:
    """표를 재킷이 들어간 그림으로 그려 보낸다. 그림을 달라고 했을 때만 쓴다. layout은 안 주면 card(재킷 카드 격자)다. 사용자가 "목록", "리스트", "한 줄씩"이라고 말했을 때만 list를 준다 — 정렬 순서나 곡 수가 많은 것만으로 list를 고르지 않는다. style_game은 그림의 디자인을 어느 게임풍으로 할지다(표의 게임이 아니다). 안 주면 yuni(유니 스타일)이고, 사용자가 마이마이풍으로 그려 달라고 말했을 때만 maimai, 아르케아풍으로 그려 달라고 말했을 때만 arcaea를 준다."""
    assert isinstance(table, WorkTable)
    try:
        render.check_extras(table, Layout(layout).value)
        render.check_pages(table, Layout(layout).value, StyleGame(style_game).value)
    except TableError as exc:
        return ToolResult(error=str(exc))
    titles = list(dict.fromkeys(row.cell(tc.SONG).text for row in table.rows))
    jacket_urls = {title: jacket_url(ctx.songdb.jacket_for(title)) for title in titles}
    extra, profile_urls = await _header_profile(ctx, table)

    fetched = await ctx.image_cache.fetch_many([*jacket_urls.values(), *profile_urls])
    jackets = {title: fetched.get(url) if url else None for title, url in jacket_urls.items()}
    # 못 받은 재킷(사이트 장애·시드에 없는 신곡)은 대체 주소(Chunimaru 등), 일본판 CHUNITHM-NET 순으로 더 받는다.
    for address in (ctx.songdb.jacket_fallback_for, lambda title: japan_jacket_url(ctx.songdb.jacket_for(title))):
        urls = {title: url for title, data in jackets.items() if data is None and (url := address(title)) is not None}
        if urls:
            again = await ctx.image_cache.fetch_many(urls.values())
            jackets.update({title: again.get(url) for title, url in urls.items()})

    # 번호 지정이나 곡 칸이 빈 행 제외로 id가 비워진 표는 원래 표(source_id) 기준으로 본다.
    stored_id = table.id or table.source_id
    stale = bool(
        ctx.tables is not None and ctx.channel_id is not None
        and ctx.tables.is_stale(ctx.player_id, ctx.channel_id, stored_id)
    )
    # 가동 버전과 마지막 동기화 날짜는 레이팅표(요약에 최종 레이팅이 있는 표)에만 머리말에 넣는다.
    is_rating_table = render.header_rating(table) is not None
    version = ctx.songdb.current_version() if is_rating_table else None
    # 옛 값 표는 마지막 동기화보다 먼저 만든 것이라 그 날짜를 붙이면 거짓이 된다("동기화 전 값"만 표시한다).
    synced_on = await _last_sync_date(ctx, table) if is_rating_table and not stale else None
    header = None
    if extra is not None:
        nickname, profile = extra
        header = render.HeaderProfile(
            nickname=nickname,
            level=profile.level if profile is not None else None,
            character=fetched.get(profile.character_image_url) if profile is not None and profile.character_image_url else None,
            frame=fetched.get(profile.character_frame_url) if profile is not None and profile.character_frame_url else None,
            version=version,
            synced_on=synced_on,
        )
    elif version is not None or synced_on is not None:
        header = render.HeaderProfile(version=version, synced_on=synced_on)

    # 그림 그리기는 CPU를 오래 쓴다(최대 9장) — 이벤트 루프에서 돌리면 그동안 모든 응답과 하트비트가 멈춘다.
    files = await asyncio.to_thread(
        render.render_pages, table, layout=Layout(layout).value, jackets=jackets, profile=header, stale=stale,
        style=StyleGame(style_game).value, maxed=_max_rows(ctx, table),
    )
    missing = sum(1 for data in jackets.values() if data is None)
    return ToolResult(
        data={
            "table": table.id, "images": len(files), "rows": table.row_count, "missing_jackets": missing,
            "drawn_columns": render.drawn_labels(table),
        },
        display=Display(files=[DisplayFile(name, data) for name, data in files]),
        drew_table=stored_id or None,
    )
