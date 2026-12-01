# tests/core/test_executor.py
import logging
from typing import Annotated

import pytest

from core.decorators import tool
from core.executor import ToolExecutor
from core.manifest import DefinedTag
from core.permissions import InMemoryTagProvider
from core.resolvers import ResolutionError, ResolverRegistry
from core.tables import RowRef, TableBuilder, TableNeeds, TableStore, WorkTable, cell
from core.tool_types import (
    ArcadeRef,
    ChartRef,
    GameRef,
    TableRef,
    ToolContext,
    ToolResult,
    UserFacingError,
)


@tool(slash="보더")
async def lookup(ctx: ToolContext, chart: ChartRef, count: int = 1) -> ToolResult:
    """채보 기준 계산."""
    return ToolResult(data={"chart": chart, "count": count})


@tool(slash="보더잠김", tags=["sega-linked"])
async def locked(ctx: ToolContext) -> ToolResult:
    """상태 태그가 필요한 도구."""
    return ToolResult(data={})


@tool(slash="비밀도구", tags=["practice-secret"])
async def hidden_tool(ctx: ToolContext) -> ToolResult:
    """숨김 태그가 필요한 도구."""
    return ToolResult(data={})


@tool(slash="위험", mutates=True, confirm="always")
async def dangerous(ctx: ToolContext) -> ToolResult:
    """확인이 필요한 도구."""
    return ToolResult(data={"done": True})


_risky_call_count: list[int] = []


@tool(slash="위험2", mutates=True, confirm="always")
async def risky(ctx: ToolContext) -> ToolResult:
    """실제 호출 여부를 횟수로 증명하기 위한, 확인이 필요한 도구."""
    _risky_call_count.append(1)
    return ToolResult(data={"done": True})


@tool(slash="해석기없음")
async def no_resolver_tool(ctx: ToolContext, arcade: ArcadeRef) -> ToolResult:
    """ResolverRegistry에 해석기가 등록되지 않은 표준 타입을 쓰는 도구."""
    return ToolResult(data={"arcade": arcade})


@tool(slash="터짐")
async def boom(ctx: ToolContext) -> ToolResult:
    """예외를 던지는 도구."""
    raise RuntimeError("oops")


@tool(slash="태그호환", tags_any=["tool-c", "tool-d"])
async def tags_any_tool(ctx: ToolContext) -> ToolResult:
    """도구 레벨 tags_any와 스킬 레벨 tags_any 합성을 시험하는 도구."""
    return ToolResult(data={})


@tool()
async def lookup_many(ctx: ToolContext, charts: list[ChartRef]) -> ToolResult:
    """채보 여러 개를 받는 도구."""
    return ToolResult(data={"charts": charts})


class _FakeChartResolver:
    async def resolve(self, raw: object, ctx: ToolContext) -> dict[str, str]:
        if raw == "크로노":
            return {"song": "크로노"}
        raise ResolutionError(candidates=["크로노"])


def _make_executor() -> tuple[ToolExecutor, InMemoryTagProvider]:
    resolvers = ResolverRegistry()
    resolvers.register(ChartRef, _FakeChartResolver())
    tag_provider = InMemoryTagProvider()
    tag_defs = {
        "sega-linked": DefinedTag(
            name="sega-linked", description="연동됨", how_to_get="로그인하면 얻는다", hidden=False
        ),
        "practice-secret": DefinedTag(
            name="practice-secret", description="비밀", how_to_get="관리자 부여", hidden=True
        ),
    }
    return ToolExecutor(resolvers=resolvers, tag_provider=tag_provider, tag_definitions=tag_defs), tag_provider


@pytest.mark.asyncio
async def test_invoke_happy_path() -> None:
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(lookup.__yuni_tool__, ctx, {"chart": "크로노", "count": 2})  # pyright: ignore[reportFunctionMemberAccess]

    assert outcome.needs_confirm is False
    assert outcome.result is not None
    assert outcome.result.data["count"] == 2
    assert outcome.result.data["chart"]["song"] == "크로노"


@pytest.mark.asyncio
async def test_invoke_resolution_failure_returns_error() -> None:
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(lookup.__yuni_tool__, ctx, {"chart": "없는곡"})  # pyright: ignore[reportFunctionMemberAccess]

    assert outcome.result is not None
    assert outcome.result.error is not None
    assert "크로노" in outcome.result.error


@pytest.mark.asyncio
async def test_list_of_ref_args_are_resolved_one_by_one() -> None:
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(lookup_many.__yuni_tool__, ctx, {"charts": ["크로노", "크로노"]})  # pyright: ignore[reportFunctionMemberAccess]

    assert outcome.result is not None
    assert outcome.result.data["charts"] == [{"song": "크로노"}, {"song": "크로노"}]


@pytest.mark.asyncio
async def test_list_of_ref_args_name_the_item_that_failed() -> None:
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(lookup_many.__yuni_tool__, ctx, {"charts": ["크로노", "없는곡"]})  # pyright: ignore[reportFunctionMemberAccess]

    assert outcome.result is not None and outcome.result.error is not None
    assert "'없는곡'" in outcome.result.error and "크로노" in outcome.result.error


@pytest.mark.asyncio
async def test_list_of_ref_args_must_be_a_list() -> None:
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(lookup_many.__yuni_tool__, ctx, {"charts": "크로노"})  # pyright: ignore[reportFunctionMemberAccess]

    assert outcome.result is not None and "목록" in (outcome.result.error or "")


@pytest.mark.asyncio
async def test_invoke_missing_visible_tag_gives_guidance() -> None:
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(locked.__yuni_tool__, ctx, {})  # pyright: ignore[reportFunctionMemberAccess]

    assert outcome.result is not None
    assert "로그인" in (outcome.result.error or "")


@pytest.mark.asyncio
async def test_invoke_missing_hidden_tag_gives_generic_error() -> None:
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(hidden_tool.__yuni_tool__, ctx, {})  # pyright: ignore[reportFunctionMemberAccess]

    assert outcome.result is not None
    assert "로그인" not in (outcome.result.error or "")
    assert "비밀" not in (outcome.result.error or "")


@pytest.mark.asyncio
async def test_invoke_with_satisfied_tag_succeeds() -> None:
    executor, tag_provider = _make_executor()
    tag_provider.grant("p1", "sega-linked")
    tags = await tag_provider.tags_for("p1")
    ctx = ToolContext(player_id="p1", tags=frozenset(tags), services={})

    outcome = await executor.invoke(locked.__yuni_tool__, ctx, {})  # pyright: ignore[reportFunctionMemberAccess]

    assert outcome.result is not None
    assert outcome.result.error is None


@pytest.mark.asyncio
async def test_invoke_confirm_flow() -> None:
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(dangerous.__yuni_tool__, ctx, {})  # pyright: ignore[reportFunctionMemberAccess]
    assert outcome.needs_confirm is True
    assert outcome.result is None
    assert outcome.confirm_token is not None

    result = await executor.confirm(outcome.confirm_token, confirmed=True, player_id="p1")
    assert result.data == {"done": True}


@pytest.mark.asyncio
async def test_invoke_confirm_declined_does_not_run() -> None:
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(dangerous.__yuni_tool__, ctx, {})  # pyright: ignore[reportFunctionMemberAccess]
    assert outcome.confirm_token is not None
    result = await executor.confirm(outcome.confirm_token, confirmed=False, player_id="p1")
    assert result.error is not None


@pytest.mark.asyncio
async def test_invoke_exception_becomes_error_result() -> None:
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(boom.__yuni_tool__, ctx, {})  # pyright: ignore[reportFunctionMemberAccess]

    assert outcome.result is not None
    assert "oops" in (outcome.result.error or "")


@pytest.mark.asyncio
async def test_invoke_confirm_twice_second_call_fails() -> None:
    """같은 확인 토큰으로 두 번 confirm하면(디스코드 버튼 중복 클릭) 두 번째는 실패해야 한다."""
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(dangerous.__yuni_tool__, ctx, {})  # pyright: ignore[reportFunctionMemberAccess]
    token = outcome.confirm_token
    assert token is not None

    first = await executor.confirm(token, confirmed=True, player_id="p1")
    assert first.data == {"done": True}

    second = await executor.confirm(token, confirmed=True, player_id="p1")
    assert second.error is not None
    assert second.data == {}


@pytest.mark.asyncio
async def test_confirm_with_unknown_token_fails() -> None:
    executor, _ = _make_executor()

    result = await executor.confirm("never-issued-token", confirmed=True, player_id="p1")

    assert result.error is not None


@pytest.mark.asyncio
async def test_skill_and_tool_tags_any_are_independent_conditions() -> None:
    """스킬의 tags_any와 도구의 tags_any는 각각 독립된 "둘 중 하나" 조건이다.
    둘을 하나로 합쳐서 "넷 중 하나"로 느슨하게 검사하면 안 된다
    ((skill-a 또는 skill-b)와 (tool-c 또는 tool-d)를 모두 만족해야 한다)."""
    executor, _ = _make_executor()

    # 스킬 조건만 만족, 도구 조건은 불만족 -> 실패해야 한다.
    ctx_skill_only = ToolContext(player_id="p1", tags=frozenset({"skill-a"}), services={})
    outcome_skill_only = await executor.invoke(
        tags_any_tool.__yuni_tool__,  # pyright: ignore[reportFunctionMemberAccess]
        ctx_skill_only,
        {},
        skill_tags_any=["skill-a", "skill-b"],
    )
    assert outcome_skill_only.result is not None
    assert outcome_skill_only.result.error is not None

    # 도구 조건만 만족, 스킬 조건은 불만족 -> 실패해야 한다.
    ctx_tool_only = ToolContext(player_id="p1", tags=frozenset({"tool-c"}), services={})
    outcome_tool_only = await executor.invoke(
        tags_any_tool.__yuni_tool__,  # pyright: ignore[reportFunctionMemberAccess]
        ctx_tool_only,
        {},
        skill_tags_any=["skill-a", "skill-b"],
    )
    assert outcome_tool_only.result is not None
    assert outcome_tool_only.result.error is not None

    # 둘 다 만족 -> 성공해야 한다.
    ctx_both = ToolContext(player_id="p1", tags=frozenset({"skill-a", "tool-c"}), services={})
    outcome_both = await executor.invoke(
        tags_any_tool.__yuni_tool__,  # pyright: ignore[reportFunctionMemberAccess]
        ctx_both,
        {},
        skill_tags_any=["skill-a", "skill-b"],
    )
    assert outcome_both.result is not None
    assert outcome_both.result.error is None


@pytest.mark.asyncio
async def test_invoke_missing_resolver_becomes_error_result() -> None:
    """ref-type 인자의 해석기가 아예 등록되지 않았으면(ResolverRegistry.get()이 던지는
    KeyError) 예외가 그대로 터지지 않고 에러 ToolResult로 와야 한다. invoke()는 호출자에게
    절대 날것 예외를 흘려보내지 않는다는 보장이 해석 단계에도 적용돼야 한다."""
    executor, _ = _make_executor()  # ArcadeRef용 해석기는 등록돼 있지 않다
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(
        no_resolver_tool.__yuni_tool__,  # pyright: ignore[reportFunctionMemberAccess]
        ctx,
        {"arcade": "아무거나"},
    )

    assert outcome.result is not None
    assert outcome.result.error is not None


@pytest.mark.asyncio
async def test_invoke_confirm_declined_does_not_call_function() -> None:
    """미승인(confirmed=False, player_id="p1")이면 실제 도구 함수가 호출되지 않는다는 것을
    호출 횟수로 직접 증명한다(result is None이라는 구조만으로는 부족하다)."""
    before = len(_risky_call_count)
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(risky.__yuni_tool__, ctx, {})  # pyright: ignore[reportFunctionMemberAccess]
    assert outcome.needs_confirm is True
    assert len(_risky_call_count) == before  # invoke()만으로는 아직 호출되지 않는다

    assert outcome.confirm_token is not None
    result = await executor.confirm(outcome.confirm_token, confirmed=False, player_id="p1")

    assert len(_risky_call_count) == before  # 거절해도 호출되지 않는다
    assert result.error is not None


@pytest.mark.asyncio
async def test_invoke_confirm_after_decline_cannot_be_retried_as_confirmed() -> None:
    """한 번 거절한 토큰으로 다시 confirmed=True를 보내도(토큰 재사용) 도구가
    실행돼서는 안 된다 — 거절 시점에 토큰이 이미 소비된다."""
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(dangerous.__yuni_tool__, ctx, {})  # pyright: ignore[reportFunctionMemberAccess]
    assert outcome.confirm_token is not None
    token = outcome.confirm_token

    declined = await executor.confirm(token, confirmed=False, player_id="p1")
    assert declined.error is not None

    retried = await executor.confirm(token, confirmed=True, player_id="p1")
    assert retried.error is not None
    assert retried.data == {}


@pytest.mark.asyncio
async def test_confirm_by_a_different_player_is_rejected_and_does_not_run() -> None:
    """확인 버튼은 요청한 본인만 누를 수 있다. 다른 플레이어가 같은 토큰으로 확인(또는 취소)해도
    도구가 실행되지 않고, 토큰도 소비되지 않아 본인은 그대로 확인할 수 있어야 한다."""
    before = len(_risky_call_count)
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(risky.__yuni_tool__, ctx, {})  # pyright: ignore[reportFunctionMemberAccess]
    token = outcome.confirm_token
    assert token is not None

    hijack = await executor.confirm(token, confirmed=True, player_id="p2")
    assert hijack.error is not None
    assert hijack.data == {}
    assert len(_risky_call_count) == before

    cancel_attempt = await executor.confirm(token, confirmed=False, player_id="p2")
    assert cancel_attempt.error is not None
    assert len(_risky_call_count) == before

    owner = await executor.confirm(token, confirmed=True, player_id="p1")
    assert owner.error is None
    assert owner.data == {"done": True}
    assert len(_risky_call_count) == before + 1


class _BuggyResolver:
    async def resolve(self, raw: object, ctx: ToolContext) -> object:
        raise KeyError("resolver internal bug")


@pytest.mark.asyncio
async def test_buggy_registered_resolver_is_logged_not_masked_as_unregistered(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """등록된 해석기 자체의 버그(KeyError 등)는 "해석기 미등록"과 구분되어 로그에 남아야 한다.
    그래도 호출자에게 날것 예외를 흘려보내지는 않는다."""
    executor, _ = _make_executor()
    executor._resolvers.register(ArcadeRef, _BuggyResolver())  # pyright: ignore[reportPrivateUsage]
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    with caplog.at_level(logging.ERROR):
        outcome = await executor.invoke(
            no_resolver_tool.__yuni_tool__,  # pyright: ignore[reportFunctionMemberAccess]
            ctx,
            {"arcade": "아무거나"},
        )

    assert outcome.result is not None
    assert outcome.result.error is not None
    assert "등록된 해석기가 없다" not in outcome.result.error
    assert "resolver internal bug" in caplog.text


@pytest.mark.asyncio
async def test_unregistered_resolver_error_names_the_type() -> None:
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(
        no_resolver_tool.__yuni_tool__,  # pyright: ignore[reportFunctionMemberAccess]
        ctx,
        {"arcade": "아무거나"},
    )

    assert outcome.result is not None
    assert "ArcadeRef" in (outcome.result.error or "")


class _FakeSettings:
    def __init__(self) -> None:
        self._disabled: set[tuple[str, str]] = set()

    def disable(self, guild_id: str, skill: str) -> None:
        self._disabled.add((guild_id, skill))

    async def is_skill_enabled(self, *, guild_id: str, skill: str) -> bool:
        return (guild_id, skill) not in self._disabled


async def test_invoke_blocks_tool_when_skill_disabled_for_guild() -> None:
    @tool(slash="보더")
    async def lookup(ctx: ToolContext) -> ToolResult:
        """더미."""
        return ToolResult(data={})

    settings = _FakeSettings()
    settings.disable("g1", "chunithm-border")
    executor = ToolExecutor(
        resolvers=ResolverRegistry(),
        tag_provider=InMemoryTagProvider(),
        tag_definitions={},
        settings=settings,  # type: ignore[arg-type]
    )
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={}, guild_id="g1")

    outcome = await executor.invoke(
        lookup.__yuni_tool__, ctx, {}, skill_name="chunithm-border"  # pyright: ignore[reportFunctionMemberAccess]
    )

    assert outcome.result is not None
    assert outcome.result.error == "모르는 명령이야"


async def test_invoke_allows_tool_when_no_guild_context() -> None:
    @tool(slash="보더2")
    async def lookup(ctx: ToolContext) -> ToolResult:
        """더미."""
        return ToolResult(data={"ok": True})

    settings = _FakeSettings()
    settings.disable("g1", "chunithm-border")
    executor = ToolExecutor(
        resolvers=ResolverRegistry(), tag_provider=InMemoryTagProvider(), tag_definitions={}, settings=settings  # type: ignore[arg-type]
    )
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={}, guild_id=None)

    outcome = await executor.invoke(
        lookup.__yuni_tool__, ctx, {}, skill_name="chunithm-border"  # pyright: ignore[reportFunctionMemberAccess]
    )

    assert outcome.result is not None
    assert outcome.result.data == {"ok": True}


# ---------------------------------------------------------------- confirm="bulk"

_bulk_writes: list[int] = []


@tool(slash="일괄", mutates=True, confirm="bulk")
async def bulk_tool(ctx: ToolContext, n: int, *, dry_run: bool = False) -> ToolResult:
    """n건을 바꾸는 도구. dry_run이면 바꿀 건수만 돌려준다."""
    if n < 0:
        return ToolResult(error="음수는 안 된다")
    if dry_run:
        return ToolResult(data={"count": n})
    _bulk_writes.append(n)
    return ToolResult(data={"count": n, "written": True})


@pytest.mark.asyncio
@pytest.mark.parametrize("n", [0, 1])
async def test_bulk_tool_with_zero_or_one_item_runs_immediately(n: int) -> None:
    _bulk_writes.clear()
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(bulk_tool.__yuni_tool__, ctx, {"n": n})  # pyright: ignore[reportFunctionMemberAccess]

    assert outcome.needs_confirm is False
    assert outcome.confirm_token is None
    assert outcome.result is not None
    assert outcome.result.data == {"count": n, "written": True}
    assert _bulk_writes == [n]


@pytest.mark.asyncio
async def test_bulk_tool_with_many_items_pauses_until_confirmed() -> None:
    _bulk_writes.clear()
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(bulk_tool.__yuni_tool__, ctx, {"n": 3})  # pyright: ignore[reportFunctionMemberAccess]

    assert outcome.needs_confirm is True
    assert outcome.result is None
    assert outcome.confirm_token is not None
    assert outcome.preview is not None
    assert outcome.preview.data == {"count": 3}
    assert _bulk_writes == []  # 확인 전에는 아무것도 쓰지 않는다

    result = await executor.confirm(outcome.confirm_token, confirmed=True, player_id="p1")
    assert result.data == {"count": 3, "written": True}
    assert _bulk_writes == [3]


@pytest.mark.asyncio
async def test_bulk_tool_declined_does_not_write() -> None:
    _bulk_writes.clear()
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(bulk_tool.__yuni_tool__, ctx, {"n": 5})  # pyright: ignore[reportFunctionMemberAccess]
    assert outcome.confirm_token is not None
    result = await executor.confirm(outcome.confirm_token, confirmed=False, player_id="p1")
    assert result.error is not None
    assert _bulk_writes == []


@pytest.mark.asyncio
async def test_bulk_tool_dry_run_error_is_returned_without_pending() -> None:
    _bulk_writes.clear()
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(bulk_tool.__yuni_tool__, ctx, {"n": -1})  # pyright: ignore[reportFunctionMemberAccess]
    assert outcome.needs_confirm is False
    assert outcome.result is not None
    assert outcome.result.error == "음수는 안 된다"
    assert _bulk_writes == []


@pytest.mark.asyncio
async def test_bulk_tool_ignores_caller_supplied_dry_run() -> None:
    """dry_run은 실행기가 넣는 인자다 — 모델/슬래시가 넘겨도 스키마에 없어 무시된다."""
    _bulk_writes.clear()
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(
        bulk_tool.__yuni_tool__, ctx, {"n": 1, "dry_run": True}  # pyright: ignore[reportFunctionMemberAccess]
    )
    assert outcome.result is not None
    assert outcome.result.data.get("written") is True
    assert _bulk_writes == [1]


@pytest.mark.asyncio
async def test_always_tool_still_pauses_regardless_of_count() -> None:
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(dangerous.__yuni_tool__, ctx, {})  # pyright: ignore[reportFunctionMemberAccess]
    assert outcome.needs_confirm is True
    assert outcome.preview is None


# ---- 표 인자 ----


@tool()
async def count_charts(
    ctx: ToolContext, table: Annotated[TableRef, TableNeeds(ref_kind="chunithm.chart", nonempty=["song"])]
) -> ToolResult:
    """채보 행 수를 센다."""
    assert isinstance(table, WorkTable)
    return ToolResult(data={"rows": table.row_count, "steps": list(table.steps)})


@tool(mutates=True)
async def change_charts(ctx: ToolContext, table: TableRef) -> ToolResult:
    """표의 행을 바꾸는 도구."""
    return ToolResult(data={"changed": True})


def _table_with_rows() -> WorkTable:
    builder = TableBuilder(subject="p1").column("song", "곡")
    builder.row(RowRef("chunithm.chart", "1"), {"song": cell("A")})
    builder.row(RowRef("chunithm.chart", "2"), {"song": cell("B")})
    builder.row(RowRef("goal", "3"), {"song": cell(None)})
    return builder.build()


def _table_executor() -> tuple[ToolExecutor, TableStore, ToolContext]:
    store = TableStore()
    executor = ToolExecutor(
        resolvers=ResolverRegistry(), tag_provider=InMemoryTagProvider(), tag_definitions={}, tables=store
    )
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={}, channel_id="c1")
    return executor, store, ctx


@pytest.mark.asyncio
async def test_table_arg_is_resolved_and_filtered_by_declared_needs() -> None:
    executor, store, ctx = _table_executor()
    _ = store.put("p1", "c1", _table_with_rows(), now=0)

    outcome = await executor.invoke(count_charts.__yuni_tool__, ctx, {"table": "t1"})  # pyright: ignore[reportFunctionMemberAccess]

    assert outcome.result is not None and outcome.result.error is None
    assert outcome.result.data == {"rows": 2, "steps": ["대상 종류가 아닌 행 1개 뺌"]}
    assert outcome.stale_input is False


@pytest.mark.asyncio
async def test_table_arg_with_numbers_hands_over_only_those_rows() -> None:
    executor, store, ctx = _table_executor()
    _ = store.put("p1", "c1", _table_with_rows(), now=0)

    outcome = await executor.invoke(count_charts.__yuni_tool__, ctx, {"table": "t1:2,3"})  # pyright: ignore[reportFunctionMemberAccess]

    assert outcome.result is not None
    assert outcome.result.data["rows"] == 1
    assert outcome.result.data["steps"] == ["2·3번", "대상 종류가 아닌 행 1개 뺌"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("t9", "그 표 없음"),
        ("표", "표 id 모양이 틀렸다"),
        ("t1:9", "그 표는 3행까지 있다"),
        ("t1:3", "대상 행이 없다(전부 1개 뺌"),
    ],
)
async def test_table_arg_errors_come_back_as_tool_errors_without_calling(raw: str, message: str) -> None:
    executor, store, ctx = _table_executor()
    _ = store.put("p1", "c1", _table_with_rows(), now=0)

    outcome = await executor.invoke(count_charts.__yuni_tool__, ctx, {"table": raw})  # pyright: ignore[reportFunctionMemberAccess]

    assert outcome.result is not None and outcome.result.error is not None
    assert message in outcome.result.error


@pytest.mark.asyncio
async def test_table_arg_cannot_see_other_players_or_channels_tables() -> None:
    executor, store, ctx = _table_executor()
    _ = store.put("p2", "c1", _table_with_rows(), now=0)
    _ = store.put("p1", "c2", _table_with_rows(), now=0)

    outcome = await executor.invoke(count_charts.__yuni_tool__, ctx, {"table": "t1"})  # pyright: ignore[reportFunctionMemberAccess]

    assert outcome.result is not None and outcome.result.error is not None
    assert "그 표 없음" in outcome.result.error


@pytest.mark.asyncio
async def test_number_on_a_table_made_this_turn_is_refused() -> None:
    executor, store, ctx = _table_executor()
    _ = store.put("p1", "c1", _table_with_rows(), now=0)

    outcome = await executor.invoke(
        count_charts.__yuni_tool__, ctx, {"table": "t1:1"}, turn_table_ids={"t1"}  # pyright: ignore[reportFunctionMemberAccess]
    )

    assert outcome.result is not None
    assert outcome.result.error == "번호는 사람이 본 표에만 쓴다"


@pytest.mark.asyncio
async def test_mutating_tool_refuses_stale_table_but_read_only_tool_takes_it() -> None:
    executor, store, ctx = _table_executor()
    _ = store.put("p1", "c1", _table_with_rows(), now=0)
    store.mark_stale("p1")

    refused = await executor.invoke(change_charts.__yuni_tool__, ctx, {"table": "t1"})  # pyright: ignore[reportFunctionMemberAccess]
    assert refused.result is not None
    assert refused.result.error == "표가 동기화 전 값이라 다시 만들어야 한다"

    accepted = await executor.invoke(count_charts.__yuni_tool__, ctx, {"table": "t1"})  # pyright: ignore[reportFunctionMemberAccess]
    assert accepted.result is not None and accepted.result.error is None
    assert accepted.stale_input is True


@pytest.mark.asyncio
async def test_table_arg_without_store_is_a_plain_error() -> None:
    executor = ToolExecutor(resolvers=ResolverRegistry(), tag_provider=InMemoryTagProvider(), tag_definitions={})
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(count_charts.__yuni_tool__, ctx, {"table": "t1"})  # pyright: ignore[reportFunctionMemberAccess]

    assert outcome.result is not None and outcome.result.error is not None
    assert "그 표 없음" in outcome.result.error


@tool(slash="사용자실패")
async def fails_for_user(ctx: ToolContext) -> ToolResult:
    """사용자에게 보일 실패."""
    raise UserFacingError("지금은 못 해. 조금 뒤에 다시 해 줘.")


@pytest.mark.asyncio
async def test_user_facing_error_becomes_error_result_without_traceback(caplog: pytest.LogCaptureFixture) -> None:
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})
    with caplog.at_level(logging.WARNING):
        outcome = await executor.invoke(fails_for_user.__yuni_tool__, ctx, {})  # pyright: ignore[reportFunctionMemberAccess]
    assert outcome.result is not None
    assert outcome.result.error == "지금은 못 해. 조금 뒤에 다시 해 줘."
    assert "raised" not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


@tool(slash="게임확인")
async def which_game(ctx: ToolContext, game: str | None = None) -> ToolResult:
    """ctx.game을 그대로 돌려주는 도구."""
    return ToolResult(data={"game": ctx.game})


def _game_chooser(requested: str | None, preferred: str | None = None) -> str:
    if requested is None:
        return preferred or "chunithm"
    if requested == "maimai":
        return "maimai"
    raise UserFacingError("모르는 게임이야")


@pytest.mark.asyncio
async def test_invoke_sets_ctx_game_from_the_chooser_using_the_requested_game_arg() -> None:
    executor = ToolExecutor(
        resolvers=ResolverRegistry(), tag_provider=InMemoryTagProvider(), tag_definitions={},
        game_chooser=_game_chooser,
    )
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    spec = which_game.__yuni_tool__  # pyright: ignore[reportFunctionMemberAccess]
    default = await executor.invoke(spec, ctx, {})
    said = await executor.invoke(spec, ctx, {"game": "maimai"})
    unknown = await executor.invoke(spec, ctx, {"game": "other"})

    assert default.result is not None and default.result.data == {"game": "chunithm"}
    assert said.result is not None and said.result.data == {"game": "maimai"}
    assert unknown.result is not None and unknown.result.error == "모르는 게임이야"
    assert ctx.game == "chunithm"


@pytest.mark.asyncio
async def test_invoke_without_a_chooser_leaves_ctx_game_alone() -> None:
    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(which_game.__yuni_tool__, ctx, {})  # pyright: ignore[reportFunctionMemberAccess]

    assert outcome.result is not None and outcome.result.data == {"game": "chunithm"}


@tool(slash="서비스확인")
async def which_songdb(ctx: ToolContext, game: str | None = None) -> ToolResult:
    """선언한 songdb 서비스가 어느 게임 것인지 돌려주는 도구."""
    return ToolResult(data={"game": ctx.game, "songdb": ctx.songdb})


def _per_game_executor(*, skill_games: dict[str, tuple[str, ...]] | None = None) -> ToolExecutor:
    return ToolExecutor(
        resolvers=ResolverRegistry(), tag_provider=InMemoryTagProvider(), tag_definitions={},
        game_chooser=_game_chooser,
        game_services={"chunithm": {"songdb": "chuni-db"}, "maimai": {"songdb": "mai-db", "terms": "mai-terms"}},
        skill_games=skill_games,
    )


@pytest.mark.asyncio
async def test_invoke_swaps_declared_services_for_the_chosen_game() -> None:
    executor = _per_game_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={"songdb": "chuni-db"})
    spec = which_songdb.__yuni_tool__  # pyright: ignore[reportFunctionMemberAccess]

    default = await executor.invoke(spec, ctx, {})
    said = await executor.invoke(spec, ctx, {"game": "maimai"})

    assert default.result is not None and default.result.data == {"game": "chunithm", "songdb": "chuni-db"}
    assert said.result is not None and said.result.data == {"game": "maimai", "songdb": "mai-db"}
    assert ctx.services == {"songdb": "chuni-db"}  # 원래 ctx는 건드리지 않는다


@pytest.mark.asyncio
async def test_invoke_does_not_hand_out_game_services_the_skill_did_not_declare() -> None:
    executor = _per_game_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={"songdb": "chuni-db"})

    outcome = await executor.invoke(which_songdb.__yuni_tool__, ctx, {"game": "maimai"})  # pyright: ignore[reportFunctionMemberAccess]

    assert outcome.result is not None
    scoped = {"songdb": outcome.result.data["songdb"]}
    assert scoped == {"songdb": "mai-db"}  # terms는 선언하지 않았으니 끼워지지 않는다(접근하면 UndeclaredServiceError)


@pytest.mark.asyncio
async def test_invoke_rejects_an_explicit_game_the_skill_does_not_support() -> None:
    executor = _per_game_executor(skill_games={"only-chuni": ("chunithm",)})
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})
    spec = which_game.__yuni_tool__  # pyright: ignore[reportFunctionMemberAccess]

    outcome = await executor.invoke(spec, ctx, {"game": "maimai"}, skill_name="only-chuni")

    assert outcome.result is not None and outcome.result.error == "이 기능은 maimai에서는 아직 지원하지 않아"


@pytest.mark.asyncio
async def test_invoke_falls_back_to_the_skills_game_when_no_game_was_said() -> None:
    def chooser(requested: str | None, preferred: str | None) -> str:
        return requested or "maimai"  # 주 게임이 maimai인 플레이어

    executor = ToolExecutor(
        resolvers=ResolverRegistry(), tag_provider=InMemoryTagProvider(), tag_definitions={},
        game_chooser=chooser, skill_games={"only-chuni": ("chunithm",), "free": ()},
    )
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})
    spec = which_game.__yuni_tool__  # pyright: ignore[reportFunctionMemberAccess]

    unsupported = await executor.invoke(spec, ctx, {}, skill_name="only-chuni")
    game_free = await executor.invoke(spec, ctx, {}, skill_name="free")

    assert unsupported.result is not None and unsupported.result.data["game"] == "chunithm"
    assert game_free.result is not None and game_free.result.data == {"game": "maimai"}


@tool(slash="게임인자")
async def takes_game(ctx: ToolContext, game: GameRef | None = None) -> ToolResult:
    """GameRef 인자를 받는 도구."""
    return ToolResult(data={"ctx_game": ctx.game, "arg": game})


@pytest.mark.asyncio
async def test_game_ref_arg_is_resolved_by_the_registered_resolver() -> None:
    class _Resolver:
        async def resolve(self, raw: str, ctx: ToolContext) -> str:
            return {"마이마이": "maimai"}.get(raw, raw)

    resolvers = ResolverRegistry()
    resolvers.register(GameRef, _Resolver())
    executor = ToolExecutor(
        resolvers=resolvers, tag_provider=InMemoryTagProvider(), tag_definitions={},
        game_chooser=lambda requested, preferred: {"마이마이": "maimai"}.get(requested or "", "chunithm"),
    )
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(takes_game.__yuni_tool__, ctx, {"game": "마이마이"})  # pyright: ignore[reportFunctionMemberAccess]

    assert outcome.result is not None and outcome.result.data == {"ctx_game": "maimai", "arg": "maimai"}


@pytest.mark.asyncio
async def test_invoke_uses_the_players_main_game_when_no_game_was_said() -> None:
    async def preferred(player_id: str) -> str | None:
        return {"maimai-fan": "maimai"}.get(player_id)

    executor = ToolExecutor(
        resolvers=ResolverRegistry(), tag_provider=InMemoryTagProvider(), tag_definitions={},
        game_chooser=_game_chooser, preferred_game=preferred,
    )
    spec = which_game.__yuni_tool__  # pyright: ignore[reportFunctionMemberAccess]

    fan = await executor.invoke(spec, ToolContext(player_id="maimai-fan", tags=frozenset(), services={}), {})
    other = await executor.invoke(spec, ToolContext(player_id="p1", tags=frozenset(), services={}), {})
    said = await executor.invoke(
        spec, ToolContext(player_id="maimai-fan", tags=frozenset(), services={}), {"game": "maimai"}
    )

    assert fan.result is not None and fan.result.data == {"game": "maimai"}
    assert other.result is not None and other.result.data == {"game": "chunithm"}
    assert said.result is not None and said.result.data == {"game": "maimai"}


@tool(slash="노트확인")
async def says_something(ctx: ToolContext) -> ToolResult:
    """표시 글이 있는 결과를 돌려주는 도구."""
    from core.tool_types import Display

    return ToolResult(data={"game": ctx.game}, display=Display(content="결과"))


@pytest.mark.asyncio
async def test_invoke_tells_when_it_fell_back_to_the_skills_game() -> None:
    executor = ToolExecutor(
        resolvers=ResolverRegistry(), tag_provider=InMemoryTagProvider(), tag_definitions={},
        game_chooser=lambda requested, preferred: requested or "maimai", skill_games={"only-chuni": ("chunithm",)},
    )
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})
    spec = says_something.__yuni_tool__  # pyright: ignore[reportFunctionMemberAccess]

    outcome = await executor.invoke(spec, ctx, {}, skill_name="only-chuni")

    assert outcome.result is not None
    assert outcome.result.data["game"] == "chunithm"
    assert outcome.result.data["game_note"] == "maimai는 이 기능이 아직 없어서 chunithm 기준으로 처리했다"
    assert outcome.result.display is not None
    assert outcome.result.display.content == "결과\n(maimai는 이 기능이 아직 없어서 chunithm 기준으로 처리했다)"


@tool(slash="널선택")
async def optional_chart(ctx: ToolContext, chart: ChartRef | None = None) -> ToolResult:
    """선택 인자 하나를 받는 도구."""
    return ToolResult(data={"chart": chart})


@pytest.mark.asyncio
async def test_explicit_null_for_an_optional_arg_is_treated_as_omitted() -> None:
    class _NeverCalled:
        async def resolve(self, raw: object, ctx: ToolContext) -> object:
            raise AssertionError(f"None을 해석기에 넘기면 안 된다: {raw!r}")

    resolvers = ResolverRegistry()
    resolvers.register(ChartRef, _NeverCalled())
    executor = ToolExecutor(resolvers=resolvers, tag_provider=InMemoryTagProvider(), tag_definitions={})
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(optional_chart.__yuni_tool__, ctx, {"chart": None})  # pyright: ignore[reportFunctionMemberAccess]

    assert outcome.result is not None and outcome.result.error is None
    assert outcome.result.data == {"chart": None}


@pytest.mark.asyncio
async def test_tag_check_runs_before_any_argument_resolution() -> None:
    calls: list[object] = []

    class _Recording:
        async def resolve(self, raw: object, ctx: ToolContext) -> object:
            calls.append(raw)
            return {"song": "x"}

    @tool(slash="잠긴조회", tags=["sega-linked"])
    async def locked_lookup(ctx: ToolContext, chart: ChartRef) -> ToolResult:
        """태그가 필요한 조회."""
        return ToolResult(data={})

    resolvers = ResolverRegistry()
    resolvers.register(ChartRef, _Recording())
    executor = ToolExecutor(resolvers=resolvers, tag_provider=InMemoryTagProvider(), tag_definitions={})
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})

    outcome = await executor.invoke(locked_lookup.__yuni_tool__, ctx, {"chart": "아무거나"})  # pyright: ignore[reportFunctionMemberAccess]

    assert outcome.result is not None and outcome.result.error is not None
    assert calls == []


@pytest.mark.asyncio
async def test_unpressed_confirmations_expire(monkeypatch: pytest.MonkeyPatch) -> None:
    import core.executor as executor_module

    executor, _ = _make_executor()
    ctx = ToolContext(player_id="p1", tags=frozenset(), services={})
    first = await executor.invoke(dangerous.__yuni_tool__, ctx, {})  # pyright: ignore[reportFunctionMemberAccess]
    assert first.confirm_token is not None

    real_monotonic = executor_module.time.monotonic
    monkeypatch.setattr(executor_module.time, "monotonic", lambda: real_monotonic() + 601)
    second = await executor.invoke(dangerous.__yuni_tool__, ctx, {})  # pyright: ignore[reportFunctionMemberAccess]

    assert second.confirm_token is not None
    stale = await executor.confirm(first.confirm_token, confirmed=True, player_id="p1")
    assert stale.error is not None and "만료" in stale.error
    fresh = await executor.confirm(second.confirm_token, confirmed=True, player_id="p1")
    assert fresh.error is None


# ---------------------------------------------------------------- 짐작한 게임에 없으면 그것이 있는 게임 하나로 (2026-11-29)


class _SongsByGame:
    """게임마다 아는 곡이 다른 채보 해석기."""

    def __init__(self, songs: dict[str, set[str]]) -> None:
        self._songs = songs

    async def resolve(self, raw: str, ctx: ToolContext) -> str:
        if raw in self._songs.get(ctx.game, set()):
            return f"{ctx.game}:{raw}"
        raise ResolutionError(message="찾지 못함")


@tool(slash="게임별기록")
async def game_lookup(ctx: ToolContext, chart: ChartRef, game: str | None = None) -> ToolResult:
    """채보를 받아 게임과 함께 돌려준다."""
    from core.tool_types import Display

    return ToolResult(data={"game": ctx.game, "chart": chart}, display=Display(content="결과"))


def _games_executor(songs: dict[str, set[str]]) -> ToolExecutor:
    resolvers = ResolverRegistry()
    resolvers.register(ChartRef, _SongsByGame(songs))
    names = {"chunithm": ("츄니즘", "츄니"), "maimai": ("마이마이", "마이"), "arcaea": ("아르케아",)}
    return ToolExecutor(
        resolvers=resolvers, tag_provider=InMemoryTagProvider(), tag_definitions={},
        game_chooser=lambda requested, preferred: (
            {"마이마이": "maimai", "츄니즘": "chunithm"}.get(requested, requested) if requested else preferred or "maimai"
        ),
        game_services={"chunithm": {}, "maimai": {}, "arcaea": {}},
        game_named=lambda text, game: any(name in text for name in names[game]),
        game_label={"chunithm": "츄니즘", "maimai": "마이마이", "arcaea": "아르케아"}.get,  # pyright: ignore[reportArgumentType]
    )


def _game_ctx(text: str) -> ToolContext:
    return ToolContext(player_id="p1", tags=frozenset(), services={}, request_text=text)


_GAME_LOOKUP = game_lookup.__yuni_tool__  # pyright: ignore[reportFunctionMemberAccess]


@pytest.mark.asyncio
async def test_a_guessed_game_moves_to_the_one_game_that_has_the_song() -> None:
    """앞 대화가 마이마이라 모델이 game=마이마이를 넣었지만 이번 메시지엔 게임이 없고 곡은 츄니즘에만 있다."""
    executor = _games_executor({"chunithm": {"칼레이도"}, "maimai": {"テトリス"}})

    outcome = await executor.invoke(_GAME_LOOKUP, _game_ctx("칼레이도 기록"), {"chart": "칼레이도", "game": "마이마이"})

    assert outcome.result is not None and outcome.result.error is None
    assert outcome.result.data["game"] == "chunithm" and outcome.result.data["chart"] == "chunithm:칼레이도"
    assert outcome.result.data["game_note"] == "마이마이에는 없어서 츄니즘 기준으로 처리했다"
    assert outcome.result.display is not None and (outcome.result.display.content or "").endswith("(마이마이에는 없어서 츄니즘 기준으로 처리했다)")


@pytest.mark.asyncio
async def test_the_main_game_default_also_moves_when_the_song_is_elsewhere() -> None:
    executor = _games_executor({"chunithm": {"칼레이도"}})

    outcome = await executor.invoke(_GAME_LOOKUP, _game_ctx("칼레이도 기록"), {"chart": "칼레이도"})

    assert outcome.result is not None and outcome.result.data["game"] == "chunithm"


@pytest.mark.asyncio
async def test_a_game_said_in_this_message_never_moves() -> None:
    executor = _games_executor({"chunithm": {"칼레이도"}})

    outcome = await executor.invoke(_GAME_LOOKUP, _game_ctx("마이마이 칼레이도 기록"), {"chart": "칼레이도", "game": "마이마이"})

    assert outcome.result is not None and outcome.result.error == "찾지 못함"


@pytest.mark.asyncio
async def test_a_song_in_two_other_games_does_not_move() -> None:
    executor = _games_executor({"chunithm": {"같은곡"}, "arcaea": {"같은곡"}})

    outcome = await executor.invoke(_GAME_LOOKUP, _game_ctx("같은곡 기록"), {"chart": "같은곡", "game": "마이마이"})

    assert outcome.result is not None and outcome.result.error == "찾지 못함"


@tool(slash="폴더보기")
async def folder_like(ctx: ToolContext, name: str, game: str | None = None) -> ToolResult:
    """폴더가 츄니즘에만 있다고 알리는 도구."""
    if ctx.game == "chunithm":
        return ToolResult(data={"game": ctx.game, "name": name})
    return ToolResult(error="폴더를 찾지 못했어.", found_in_games=["chunithm"])


@pytest.mark.asyncio
async def test_a_tool_that_knows_where_the_thing_is_moves_a_guessed_game() -> None:
    executor = _games_executor({})
    spec = folder_like.__yuni_tool__  # pyright: ignore[reportFunctionMemberAccess]

    guessed = await executor.invoke(spec, _game_ctx("오스스메 폴더 보여줘"), {"name": "오스스메", "game": "마이마이"})
    said = await executor.invoke(spec, _game_ctx("마이마이 오스스메 폴더"), {"name": "오스스메", "game": "마이마이"})

    assert guessed.result is not None and guessed.result.data["game"] == "chunithm"
    assert said.result is not None and said.result.error == "폴더를 찾지 못했어."


@tool(slash="기록없음")
async def no_record_there(ctx: ToolContext, chart: ChartRef, game: str | None = None) -> ToolResult:
    """채보는 풀리지만 기록이 없다."""
    return ToolResult(error="기록이 없어.")


@pytest.mark.asyncio
async def test_a_moved_call_that_still_fails_reports_the_other_games_error_with_the_note() -> None:
    executor = _games_executor({"chunithm": {"칼레이도"}})
    spec = no_record_there.__yuni_tool__  # pyright: ignore[reportFunctionMemberAccess]

    outcome = await executor.invoke(spec, _game_ctx("칼레이도 기록"), {"chart": "칼레이도", "game": "마이마이"})

    assert outcome.result is not None
    assert outcome.result.error == "기록이 없어. (마이마이에는 없어서 츄니즘 기준으로 처리했다)"


@tool(slash="표게임")
async def table_tool(ctx: ToolContext, table: TableRef, game: str | None = None) -> ToolResult:
    """받은 표의 게임과 실행 게임을 돌려준다."""
    return ToolResult(data={"game": ctx.game})


@pytest.mark.asyncio
async def test_a_tables_game_beats_a_guessed_game_but_not_a_said_one() -> None:
    """2026-11-29 실기: 츄니즘 폴더 표에 모델이 game=마이마이를 넣어 점수가 전부 "기록 없음"이었다."""
    store = TableStore()
    builder = TableBuilder().column("song", "곡")
    builder.row(RowRef("chunithm.chart", "k"), {"song": cell("곡")})
    table_id = store.put("p1", "c1", builder.build(), game="chunithm")
    executor = _games_executor({})
    executor._tables = store  # pyright: ignore[reportPrivateUsage]
    spec = table_tool.__yuni_tool__  # pyright: ignore[reportFunctionMemberAccess]

    def ctx(text: str) -> ToolContext:
        return ToolContext(player_id="p1", tags=frozenset(), services={}, channel_id="c1", request_text=text)

    guessed = await executor.invoke(spec, ctx("이 표에 점수 붙여 줘"), {"table": table_id, "game": "마이마이"})
    said = await executor.invoke(spec, ctx("이 표에 마이마이 점수 붙여 줘"), {"table": table_id, "game": "마이마이"})

    assert guessed.result is not None and guessed.result.data == {"game": "chunithm"}
    assert said.result is not None and said.result.data == {"game": "maimai"}
