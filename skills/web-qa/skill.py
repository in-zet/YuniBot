from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime

from core.agent import today_line
from core.decorators import tool
from core.search import SearchResult, SearchSource
from core.tool_types import Display, ToolContext, ToolResult
from services.common.websearch import NoSourcesError, SearchCooldownError

logger = logging.getLogger(__name__)

# 검색 한 번에 기다리는 총 시간. 재시도까지 합쳐 이 시간을 넘기면 포기하고 모델에게 실패를 알린다.
_SEARCH_TOTAL_SECONDS = 60
# 보여 주는 출처는 최대 이만큼, 제목은 이 글자 수까지(2026-10-22 사용자 지시: 출처가 너무 길었다).
_MAX_SOURCES = 3
_MAX_TITLE_CHARS = 40


def _now() -> datetime:
    return datetime.now(UTC)


def _shown_sources(found: list[SearchSource]) -> list[dict[str, str]]:
    """같은 주소는 한 번, 앞에서부터 최대 `_MAX_SOURCES`개, 제목은 짧게."""
    shown: list[dict[str, str]] = []
    seen: set[str] = set()
    for source in found:
        if source.url in seen:
            continue
        seen.add(source.url)
        title = source.title.strip() or source.url
        if len(title) > _MAX_TITLE_CHARS:
            title = title[: _MAX_TITLE_CHARS - 1] + "…"
        shown.append({"title": title, "url": source.url})
        if len(shown) == _MAX_SOURCES:
            break
    return shown


async def _record_usage(ctx: ToolContext, result: SearchResult) -> None:
    await _record(
        ctx, input_tokens=result.usage.input_tokens, output_tokens=result.usage.output_tokens,
        search_requests=result.usage.search_requests,
    )


async def _record(ctx: ToolContext, *, input_tokens: int, output_tokens: int, search_requests: int) -> None:
    if ctx.usage is not None:
        await ctx.usage.record(
            guild_id=ctx.guild_id or "dm", player_id=ctx.player_id, model=ctx.websearch.model, kind="websearch",
            input_tokens=input_tokens, output_tokens=output_tokens, search_requests=search_requests,
        )


@tool(cost="llm", max_calls_per_turn=5)
async def search(ctx: ToolContext, question: str) -> ToolResult:
    """웹에서 찾아 내용과 출처를 돌려준다. 최신 소식·새로 나온 것·처음 듣는 이름처럼 모르거나 확실하지 않은 것과 게임 시스템·공략·이벤트에 쓴다
    (게임과 상관없는 질문도 된다). 상수·노트 수·수록 버전이나 용어 사전에 있는 말은 이 도구를 쓰지 말고 song/terms를 쓴다."""
    # 검색 모델은 오늘이 언제인지 모른다. 안 알려 주면 옛 자료를 최신으로 여긴다(2026-12-22 평가: Opus 5.6을 물었는데 4.6을 최신이라고 답함).
    try:
        async with asyncio.timeout(_SEARCH_TOTAL_SECONDS):
            result = await ctx.websearch.search(query=f"{question}\n\n({today_line(_now())})", player_id=ctx.player_id, now=_now())
    except SearchCooldownError:
        return ToolResult(error="검색은 조금 더 기다렸다가 다시 해 달라고 전해라")
    except NoSourcesError as exc:
        await _record_usage(ctx, exc.result)  # 출처가 없어도 호출 비용은 나갔다 — 월 상한 집계에서 빠지면 안 된다.
        return ToolResult(error="이 질문은 출처를 찾지 못했다. 못 찾았다고 답하고 공식 사이트나 위키를 찾아보라고 제안해라")
    except Exception as exc:
        if isinstance(exc, TimeoutError):
            # 끊긴 호출은 쓴 토큰을 모른다. 요청은 이미 나갔으니 검색 요금 한 건만이라도 월 상한 집계에 넣는다.
            await _record(ctx, input_tokens=0, output_tokens=0, search_requests=1)
        logger.warning("웹 검색 실패", exc_info=True)
        return ToolResult(error="지금 웹 검색이 안 된다. 같은 검색을 다시 하지 말고, 검색이 안 돼서 못 찾았다고 말하고 잠시 뒤에 다시 물어봐 달라고 전해라")

    await _record_usage(ctx, result)

    sources = _shown_sources(result.sources)
    source_lines = "\n".join(f"- {s['title']}: {s['url']}" for s in sources)
    return ToolResult(
        data={"answer": result.text, "sources": sources},
        display=Display(content=f"출처\n{source_lines}"),
        display_mode="required",
    )
