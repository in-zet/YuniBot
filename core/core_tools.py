from __future__ import annotations

import re
from typing import Any

from core.decorators import tool
from core.resolvers import ResolutionError, ResolverRegistry
from core.skill_loading import SkillLoadState
from core.tables import (
    TEXT_OPS,
    Column,
    Condition,
    TableError,
    WhereClause,
    WorkTable,
    canonical_order_value,
    concat_tables,
    peek_rows,
    select_rows,
)
from core.threads import ThreadEndRequest
from core.tool_types import (
    DifficultyRef,
    GameRef,
    LampRef,
    RankRef,
    ScoreRef,
    TableRef,
    ToolContext,
    ToolResult,
)


def _load_state(ctx: ToolContext) -> SkillLoadState | None:
    # core/agent.py가 매 턴 ctx.services["_skill_load_state"]에 이번 요청의 SkillLoadState를
    # 넣어 준다. 코어 도구 전용 내부 키라 manifest.services 선언 대상이 아니다
    # (스킬이 아니라 core/agent.py 자신이 만드는 ToolContext이기 때문).
    return ctx.services.get("_skill_load_state")  # pyright: ignore[reportReturnType]


@tool()
async def open_skill(ctx: ToolContext, skill_name: str) -> ToolResult:
    """스킬 하나를 펼친다. 이후 호출부터 그 스킬의 본문 지침과 도구 정의를 쓸 수 있다.

    여러 스킬을 한 번에 펼치려면 같은 턴에 이 도구를 스킬마다 한 번씩 부른다."""
    state = _load_state(ctx)
    if state is None:
        return ToolResult(error="스킬을 펼칠 수 없는 상태다")
    if skill_name not in state._known_skills:
        return ToolResult(error=f"'{skill_name}'이라는 스킬이 없다")
    state.open(skill_name)
    return ToolResult(data={"opened": skill_name})


@tool()
async def remember(
    ctx: ToolContext, content: str | None = None, nickname: str | None = None, game: GameRef | None = None
) -> ToolResult:
    """플레이어가 "이거 기억해 줘"라고 직접 요청한 내용을 플레이어 메모리에 바로 저장한다. 한 줄에 사실
    하나로 짧게 쓴다. 플레이어가 자기를 부를 이름을 정해 주면 content가 아니라 nickname에 그 이름만 넣는다.
    기억할 내용이 한 게임 이야기일 때만(예: 마이마이에서 약한 패턴) game에 그 게임을 준다 — 두 게임에 다 해당하거나
    게임과 무관한 내용은 game을 비운다. "다음엔 ○○ 칠게, 잊지 마"처럼 앞으로 할 일·계획은 사실이 아니라 여기 저장하지
    않는다(약속을 맡는 스킬이 있으면 그쪽을 쓴다)."""
    if not (content and content.strip()) and not (nickname and nickname.strip()):
        return ToolResult(error="기억할 내용이나 호칭이 필요하다")
    saved = await ctx.memory.remember(ctx.player_id, content=content, nickname=nickname, game=game)
    if saved.content_saved is None and saved.nickname_saved is None:
        return ToolResult(error="저장할 수 있는 내용이 없다")
    # 확인 말은 유니가 직접 하므로 고정 문구 Display를 붙이지 않는다(답 뒤에 어색하게 덧붙는다).
    return ToolResult(data={"saved": saved.content_saved, "nickname": saved.nickname_saved})


@tool()
async def list_capabilities(ctx: ToolContext, category: str | None = None) -> ToolResult:
    """등록된 스킬을 바탕으로 할 수 있는 일을 분류별로 안내한다. category를 주면 그 분류만 보여준다."""
    # 실제 카드 목록 조립은 core/capabilities.py가 맡는다 — 여기서는 그 모듈을 부르기만 한다.
    from core.capabilities import (  # pyright: ignore[reportMissingImports]
        build_capabilities_result,
    )

    return await build_capabilities_result(ctx, category=category)


_VALUE_REF_TYPES: dict[str, type] = {
    "ScoreRef": ScoreRef,
    "RankRef": RankRef,
    "LampRef": LampRef,
    "DifficultyRef": DifficultyRef,
}


def _comparable(value_type: str, resolved: Any) -> Any:
    """해석기가 돌려준 값을 표 칸의 원래 값과 비교할 수 있는 값으로 바꾼다.
    점수는 정수, 랭크는 기준 점수(그 칸의 원래 값도 기준 점수로 둔다), 램프·난이도는 정식 이름이다."""
    if value_type == "ScoreRef":
        return int(resolved)
    if value_type == "RankRef":
        return resolved.min_score
    return resolved.canonical


# 숫자 칸 조건 값: 숫자 뒤에 공백·한글/영문 단위만 허용한다("5", "5회", "12.5 %"는 되고 "5~7"은 안 된다).
_NUMBER_WITH_UNIT = re.compile(r"([-+]?\d[\d,]*(?:\.\d+)?|[-+]?\.\d+)\s*[^\d\s.,~\-+]*")


async def _rank_as_score(
    ctx: ToolContext, table: WorkTable, column: Column, clause: WhereClause, resolvers: ResolverRegistry
) -> Condition | None:
    """랭크 칸의 크기 비교에 점수가 왔으면("랭크 < 1005000") 같은 표의 점수 칸 조건으로 바꾼다. 점수 칸이 하나가 아니거나
    점수로도 못 읽으면 None."""
    scores = [c for c in table.columns if c.value_type == "ScoreRef"]
    if column.value_type != "RankRef" or clause["op"] in ("==", "!=") or len(scores) != 1:
        return None
    if not resolvers.is_registered(ScoreRef):
        return None
    try:
        score = await resolvers.get(ScoreRef).resolve(clause["value"], ctx)
    except ResolutionError:
        return None
    return Condition(column=scores[0].label, op=clause["op"], value=_comparable("ScoreRef", score), text=clause["value"])


async def _parse_where(ctx: ToolContext, table: WorkTable, where: list[WhereClause] | None) -> list[Condition]:
    conditions: list[Condition] = []
    resolvers = ctx.services.get("_ref_resolvers")
    for clause in where or []:
        column = table.column_by_label(clause["column"])
        if column is None:
            raise TableError(f"그 표에 '{clause['column']}' 칸이 없다")
        text = clause["value"]
        value: Any = text
        if column.value_type == "number":
            # 사용자 말 그대로 오므로 단위가 붙어 있을 수 있다("5회", "3번", "1,000개"). 숫자 하나에 글자 단위만 붙었을 때 숫자를 쓴다.
            number = _NUMBER_WITH_UNIT.fullmatch(text.strip())
            if number is None:
                raise TableError(f"'{column.label}' 칸 값 '{text}'은 숫자가 아니다")
            value = float(number.group(1).replace(",", ""))
        elif column.value_type in _VALUE_REF_TYPES and clause["op"] not in TEXT_OPS:
            if not isinstance(resolvers, ResolverRegistry) or not resolvers.is_registered(_VALUE_REF_TYPES[column.value_type]):
                raise TableError(f"'{column.label}' 칸 값을 해석할 수 없다")
            try:
                resolved = await resolvers.get(_VALUE_REF_TYPES[column.value_type]).resolve(text, ctx)
            except ResolutionError:
                by_score = await _rank_as_score(ctx, table, column, clause, resolvers)
                if by_score is None:
                    raise TableError(f"'{column.label}' 칸 값 '{text}'을(를) 해석하지 못했다") from None
                conditions.append(by_score)
                continue
            value = _comparable(column.value_type, resolved)
        elif column.order and clause["op"] not in TEXT_OPS:
            value = canonical_order_value(column, text)
        conditions.append(Condition(column=clause["column"], op=clause["op"], value=value, text=text))
    return conditions


def _guard_numbers(ctx: ToolContext, table: WorkTable, *numbers: list[int] | None) -> None:
    turn_ids = ctx.services.get("_turn_table_ids")
    if table.stable_numbers or all(n is None for n in numbers):
        return
    if isinstance(turn_ids, list) and table.id in turn_ids:
        raise TableError("번호는 사람이 본 표에만 쓴다")


@tool()
async def table_query(
    ctx: ToolContext,
    table: TableRef,
    rows: list[int] | None = None,
    exclude_rows: list[int] | None = None,
    where: list[WhereClause] | None = None,
    sort: str | None = None,
    descending: bool | None = None,
    limit: int | None = None,
    group_by: str | None = None,
    group_step: str | None = None,
    columns: list[str] | None = None,
    distinct_by: str | None = None,
    sample: int | None = None,
    shuffle: bool = False,
    exclude_table: TableRef | None = None,
    only_table: TableRef | None = None,
) -> ToolResult:
    """작업 표를 거르거나 정렬하거나 다시 묶어 새 표를 만든다(원래 표는 그대로). 결과 표가 사용자에게 보인다.
    rows/exclude_rows는 사람이 표에서 본 번호(1부터, 묶음을 넘어 이어짐)를 그대로 넣는다("3번부터 5번"이면 [3,4,5]).
    sort는 칸 하나다. 기준이 둘 이상이면 덜 중요한 기준부터 차례로 부르되 매번 직전 결과 표에 건다(같은 값은 앞 순서를 지킨다).
    descending은 사용자가 방향을 말했을 때만 준다(안 주면 숫자·순서 칸은 큰 쪽부터, 글 칸은 가나다순).
    where는 {column: 칸 이름, op: ==,!=,<,<=,>,>=,contains,not_contains,starts_with,ends_with, value: 사용자가 말한 값 그대로}의 목록(AND)이다.
    글 칸(곡·작곡가 등)의 ==·contains·not_contains(제외)·starts_with·ends_with는 전각·반각, 대소문자, 공백, 가운뎃점(・) 차이를 무시한다.
    limit은 묶음마다 앞에서 N개다. group_by는 칸 이름이면 그 칸 값으로 다시 묶고, 빈 문자열이면 묶음을 푼다.
    묶음 순서: 숫자 칸(상수 등)과 순서가 있는 칸(버전은 출시순)으로 묶으면 큰 값(최신)부터이고, 그 칸을 sort로
    정렬하면 descending을 따른다. 글 칸(곡·작곡가 등)으로 묶으면 sort한 순서에서 그 값이 처음 나온 순서다.
    group_step은 숫자·점수 칸으로 묶을 때 값이 아니라 구간으로 묶는 크기다(원문 그대로, 예 "0.1"). group_by="곡 레이팅",
    group_step="0.1"이면 16.80~16.89 같은 구간마다 묶음이 생긴다. 구간 안 순서는 sort가 정한다.
    columns는 보일 칸 이름 목록이다("곡명만"이면 ["곡"]). 안 준 칸은 지우지 않고 숨기기만 한다.
    distinct_by는 칸 이름이고, 그 칸 값이 같은 행은 정렬한 순서에서 첫 행만 남긴다("작곡가마다 상수 제일 높은 곡 하나"면
    sort="상수", descending, distinct_by="작곡가"). 채보 표를 곡 단위 행으로 바꾸는 것은 `songs_of`다.
    sample은 무작위로 뽑을 행 수다("랜덤 3곡"이면 3, "아무거나 하나"면 1). 랜덤·무작위·뽑아 달라는 말은 번호를 직접
    고르지 말고 반드시 sample로 한다. 다른 조건을 다 건 뒤 남은 행에서 중복 없이 뽑고, 같이 준 sort 순서로 보인다.
    "다시 뽑아"·"다시"는 직전에 뽑은 표에 같은 개수로 sample을 다시 준다 — 코드가 뽑기 전 후보 전체에서 새로 뽑는다.
    검색 도구를 다시 부를 필요가 없다.
    shuffle=true는 행을 빼지 않고 순서만 무작위로 섞는다("순서 섞어줘"). 몇 개만 뽑는 것은 sample이다. sort와 같이 쓰지 않는다.
    exclude_table은 다른 표 id이고 그 표에 있는 행을 뺀다. only_table은 반대로 그 표에도 있는 행만 남긴다. 폴더·베스트
    같은 목록을 빼거나 겹치는 것을 찾을 때 그 목록의 표를 만들어 id를 준다("랜덤1 폴더에 있는 건 빼고 50개" →
    `show_folder`의 표를 exclude_table에, sample=50). 번호나 곡 이름을 하나씩 대지 않는다. 채보 표끼리는 채보(곡+난이도)로
    맞춘다."""
    assert isinstance(table, WorkTable)
    assert exclude_table is None or isinstance(exclude_table, WorkTable)
    assert only_table is None or isinstance(only_table, WorkTable)
    try:
        _guard_numbers(ctx, table, rows, exclude_rows)
        conditions = await _parse_where(ctx, table, where)
        result = select_rows(
            table, rows=rows, exclude_rows=exclude_rows, where=conditions, sort=sort, descending=descending,
            limit=limit, group_by=group_by, group_step=group_step, columns=columns,
            distinct_by=distinct_by, sample=sample, shuffle=shuffle, exclude_table=exclude_table, only_table=only_table,
        )
    except TableError as exc:
        return ToolResult(error=str(exc))
    return ToolResult(table=result)


@tool()
async def table_concat(
    ctx: ToolContext, first: TableRef, second: TableRef, first_title: str, second_title: str
) -> ToolResult:
    """두 표의 행을 이어 한 표로 만든다(각 표가 묶음 하나, 묶음 이름은 first_title·second_title). 결과 표가 사용자에게 보인다.
    서로 다르게 거른 표 둘을 한 번에 보일 때 쓴다("구곡 중 상수 상위 30, 신곡 중 상위 20" → 같은 검색 표에 `table_query`를
    두 번 건 표 둘을 합친다). 같은 도구에서 나온, 칸이 같은 표끼리만 합친다. 셋 이상이면 합친 표에 다시 합친다."""
    assert isinstance(first, WorkTable) and isinstance(second, WorkTable)
    try:
        return ToolResult(table=concat_tables(first, second, (first_title, second_title)))
    except TableError as exc:
        return ToolResult(error=str(exc))


@tool()
async def table_peek(
    ctx: ToolContext,
    table: TableRef,
    rows: list[int] | None = None,
    where: list[WhereClause] | None = None,
    sort: str | None = None,
    descending: bool | None = None,
    limit: int = 10,
) -> ToolResult:
    """작업 표에서 고른 행의 원래 값을 읽는다(표를 만들거나 출력하지 않는다). 행 값을 말해야 할 때만 부른다.
    rows는 사람이 표에서 본 번호("3번 점수 얼마야?"면 [3]). 한 번에 최대 20행이다."""
    assert isinstance(table, WorkTable)
    try:
        _guard_numbers(ctx, table, rows)
        conditions = await _parse_where(ctx, table, where)
        data = peek_rows(table, rows=rows, where=conditions, sort=sort, descending=descending, limit=limit)
    except TableError as exc:
        return ToolResult(error=str(exc))
    return ToolResult(data=data)


CORE_TOOL_SPECS = [
    open_skill.__yuni_tool__,  # pyright: ignore[reportFunctionMemberAccess]
    remember.__yuni_tool__,  # pyright: ignore[reportFunctionMemberAccess]
    list_capabilities.__yuni_tool__,  # pyright: ignore[reportFunctionMemberAccess]
    table_query.__yuni_tool__,  # pyright: ignore[reportFunctionMemberAccess]
    table_concat.__yuni_tool__,  # pyright: ignore[reportFunctionMemberAccess]
    table_peek.__yuni_tool__,  # pyright: ignore[reportFunctionMemberAccess]
]


@tool()
async def end_conversation(ctx: ToolContext) -> ToolResult:
    """지금의 대화 스레드를 끝낸다. 플레이어가 대화를 끝내려는 뜻을 분명히 밝혔을 때만 부른다(예: "이만할게",
    "끝났어", "다음에 얘기하자"). 애매하면 부르지 말고 끝낼지 되묻는다. 먼저 짧게 마무리하는 말을 쓰고, 그 말을
    보낸 뒤 대화가 닫힌다."""
    request = ctx.services.get("_thread_end")
    if not isinstance(request, ThreadEndRequest):
        return ToolResult(error="끝낼 대화 스레드가 아니다")
    request.requested = True
    return ToolResult(data={"ending": True})


# 대화 스레드 안에서만 모델에게 보이는 코어 도구.
THREAD_TOOL_SPECS = [end_conversation.__yuni_tool__]  # pyright: ignore[reportFunctionMemberAccess]
