# core/tables.py
from __future__ import annotations

import random
import re
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from types import MappingProxyType
from typing import Any, Literal, Self, TypedDict

from core.text_match import text_contains, text_ends_with, text_equals, text_starts_with

ValueType = Literal["text", "number", "ScoreRef", "RankRef", "LampRef", "DifficultyRef"]
VALUE_TYPES: frozenset[str] = frozenset(
    {"text", "number", "ScoreRef", "RankRef", "LampRef", "DifficultyRef"}
)


class TableError(ValueError):
    """작업 표를 만들거나 읽을 때의 오류. 메시지는 그대로 모델/사용자에게 보여도 되는 말이다."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Column:
    """표의 칸 정의. `name`은 칸을 가리키는 안정된 이름(공통 칸이면 그 상수), `label`은 사람과 모델이 보는 이름이다."""

    name: str
    label: str
    value_type: ValueType = "text"
    # 글자 출력에서는 숨기지만 거르기·정렬·모델 요약에는 그대로 쓰는 칸.
    hidden_in_text: bool = False
    # 기본 출력에서 칸 이름 없이 값만 쓰는 칸(곡·난이도).
    bare: bool = False
    # 글 칸이 가진 순서(작은 쪽부터 나열한 값 목록, 예: 수록 버전의 출시순). 있으면 정렬·묶기·크기 비교(<, >=…)가
    # 글자 순서가 아니라 이 목록의 위치를 따른다. 원래 값은 그대로 글이라 ==·contains도 그대로 된다.
    order: tuple[str, ...] = ()
    # 좁은 자리(그림 카드의 칸 이름·목록 머리)에서 쓰는 짧은 이름. 비면 `label`이다. 거르기·모델은 `label`을 그대로 쓴다
    # (2026-11-29 사용자 요청: 그림에서 "플레이 횟수"가 "플레이 …"로 잘렸다 → "카운트").
    short_label: str = ""


@dataclass(frozen=True, slots=True)
class Cell:
    """칸의 값 하나. `raw`는 거르기·정렬용 원래 값(없으면 None), `text`는 출력용 글자다."""

    raw: Any | None = None
    text: str = ""

    @property
    def filled(self) -> bool:
        return self.raw is not None and self.text != ""


def cell(raw: Any | None, text: str | None = None) -> Cell:
    """`text`를 안 주면 원래 값을 글자로 바꾼다. 값이 없으면 빈 글자."""
    if text is None:
        text = "" if raw is None else str(raw)
    return Cell(raw, text)


EMPTY_CELL = Cell()


@dataclass(frozen=True, slots=True)
class RowRef:
    """행이 가리키는 것: 종류와 키. 키는 보관만 하고 모델에게 보이지 않는다."""

    kind: str
    key: str


@dataclass(frozen=True, slots=True)
class Row:
    ref: RowRef
    cells: Mapping[str, Cell]

    def cell(self, name: str) -> Cell:
        return self.cells.get(name, EMPTY_CELL)


@dataclass(frozen=True, slots=True)
class Group:
    """묶음. `title`이 None이면 이름 없는 묶음이다."""

    title: str | None
    rows: tuple[Row, ...]
    summary: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkTable:
    """코어가 보관하는 작업 표. 한 번 만들면 바꾸지 않는다 — 거르거나 칸을 더하면 새 표를 만든다."""

    columns: tuple[Column, ...]
    groups: tuple[Group, ...]
    id: str = ""
    summary: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    steps: tuple[str, ...] = ()
    # 표의 데이터가 누구 것인지(플레이어 id). 플레이어와 무관한 표는 None.
    subject: str | None = None
    # 표지의 개수 단위("채보", "개").
    unit: str = "개"
    # 한 줄 서식. 자리는 `{칸 보이는 이름}`.
    row_formats: tuple[str, ...] = ()
    # 이 표의 값이 어느 게임 것인지. 보관소에 넣을 때 도구가 불린 게임으로 붙는다(`TableStore.put`).
    game: str = ""
    # 번호 지정·TableNeeds로 행이 빠져 id가 비워진 표가 원래 어느 보관 표에서 왔는지(`resolve_table_arg`가 채운다).
    # 그림 도구가 옛 값 표시와 "그렸다" 기록을 원래 표 기준으로 하려고 쓴다.
    source_id: str = ""
    # 무작위로 뽑은 표(`select_rows`의 `sample`)의 뽑기 전 후보. 다시 뽑을 때 쓰고, 이게 있는 표는 턴 끝에 늘 붙인다.
    sample_pool: WorkTable | None = None
    # 표의 번호가 데이터 자체의 순서다(폴더 안 자리). 사용자가 표를 보지 않고도 그 번호를 말할 수 있으므로, 같은 턴에
    # 만든 표라도 번호로 고를 수 있다. 거르거나 정렬하면 번호의 뜻이 달라지므로 새 표에는 이어지지 않는다.
    stable_numbers: bool = False

    @property
    def rows(self) -> tuple[Row, ...]:
        return tuple(row for group in self.groups for row in group.rows)

    @property
    def row_count(self) -> int:
        return sum(len(group.rows) for group in self.groups)

    def numbered_rows(self) -> Iterator[tuple[int, Row]]:
        """묶음 순서대로 늘어놓은 행에 1부터 번호를 붙인다. 출력에 찍는 번호와 같다."""
        number = 0
        for group in self.groups:
            for row in group.rows:
                number += 1
                yield number, row

    def column_by_label(self, label: str) -> Column | None:
        for column in self.columns:
            if column.label == label:
                return column
        return None

    def column_by_name(self, name: str) -> Column | None:
        for column in self.columns:
            if column.name == name:
                return column
        return None


def row_at(table: WorkTable, number: int) -> Row:
    """표에 찍힌 번호(1부터)의 행. 출력·텍스트 파일·그림 표·고르기가 모두 이 번호를 쓴다."""
    count = table.row_count
    if number < 1 or number > count:
        raise TableError(f"그 표는 {count}행까지 있다")
    for n, row in table.numbered_rows():
        if n == number:
            return row
    raise TableError(f"그 표는 {count}행까지 있다")  # pragma: no cover


def derive_table(table: WorkTable, groups: Iterable[Group], *, steps: Iterable[str] = ()) -> WorkTable:
    """같은 칸 정의로 행만 바꾼 새 표. id는 비우고, 원래 행 전체에서만 맞는 표·묶음 요약은 버린다.
    비어 버린 묶음은 뺀다. 표지 이름은 남는다."""
    kept = tuple(
        Group(group.title, group.rows) for group in groups if group.rows
    )
    return replace(
        table, id="", groups=kept, summary=MappingProxyType({}), steps=(*table.steps, *steps), stable_numbers=False
    )


def _new_columns(table: WorkTable, columns: Sequence[Column]) -> list[Column]:
    """`columns` 중 표에 아직 없는 칸. 이름이 같으면 이미 있는 것으로 보고, 보이는 이름만 겹치면 에러."""
    known = {column.name for column in table.columns}
    labels = {column.label for column in table.columns}
    added: list[Column] = []
    for column in columns:
        if column.name in known:
            continue
        if column.label in labels:
            raise TableError(f"칸 보이는 이름이 겹친다: {column.label}")
        added.append(column)
    return added


def expand_rows(
    table: WorkTable,
    expand: Callable[[Row], Sequence[Row] | None],
    columns: Sequence[Column] = (),
    *,
    steps: Iterable[str] = (),
) -> WorkTable:
    """행을 바꾼 새 표(곡 행을 채보 행으로 펼치는 도구의 바탕). `expand(행)`이 None이면 그 행은 그대로,
    빈 목록이면 뺀다. 아니면 돌려준 행들이 그 자리에 들어간다. 칸을 더하는 규칙은 `extend_table`과 같다."""
    added = _new_columns(table, columns)
    groups: list[Group] = []
    for group in table.groups:
        rows: list[Row] = []
        for row in group.rows:
            replaced = expand(row)
            rows.extend([row] if replaced is None else replaced)
        groups.append(Group(group.title, tuple(rows)))
    derived = derive_table(table, groups, steps=steps)
    return replace(derived, columns=(*table.columns, *added))


def extend_table(
    table: WorkTable,
    columns: Sequence[Column],
    cells_for: Callable[[Row], Mapping[str, Cell]],
    *,
    steps: Iterable[str] = (),
    keep_summary: bool = False,
) -> WorkTable:
    """칸을 더한 새 표(칸 더하기 도구의 바탕). 행은 그대로이고 `cells_for(행)`이 돌려준 셀이 그 행에 더해진다.
    이미 있는 칸(이름이 같음)이면 정의는 그대로 두고 셀만 덮어쓴다. 보이는 이름만 겹치면 에러.
    `derive_table`처럼 id와 요약은 비우고 표지 이름은 남긴다. 더하는 칸이 요약과 무관하면(곡 정보 칸)
    `keep_summary`로 표·묶음 요약을 남긴다 — 레이팅표 머리말의 최종 레이팅이 그대로 그려진다."""
    added = _new_columns(table, columns)
    groups = [
        Group(
            group.title,
            tuple(Row(row.ref, MappingProxyType({**row.cells, **cells_for(row)})) for row in group.rows),
        )
        for group in table.groups
    ]
    derived = derive_table(table, groups, steps=steps)
    if keep_summary:
        derived = replace(
            derived,
            summary=table.summary,
            groups=tuple(
                replace(new, summary=old.summary)
                for new, old in zip(derived.groups, (g for g in table.groups if g.rows), strict=True)  # 빈 묶음은 derive가 뺐다
            ),
        )
    return replace(derived, columns=(*table.columns, *added))


def keep_rows(table: WorkTable, keep: Callable[[int, Row], bool], *, steps: Iterable[str] = ()) -> WorkTable:
    """`keep(번호, 행)`이 참인 행만 남긴 새 표. 번호는 원래 표의 번호다."""
    number = 0
    groups: list[Group] = []
    for group in table.groups:
        rows: list[Row] = []
        for row in group.rows:
            number += 1
            if keep(number, row):
                rows.append(row)
        groups.append(Group(group.title, tuple(rows)))
    return replace(derive_table(table, groups, steps=steps), sample_pool=None)


def pick_numbers(table: WorkTable, numbers: Iterable[int], *, keep_order: bool = False) -> WorkTable:
    """표에 찍힌 번호의 행만 남긴 새 표. 없는 번호가 하나라도 있으면 에러. 행 순서는 원래 표를 따른다.
    `keep_order`면 말한 번호 순서대로 한 묶음에 늘어놓는다(같은 번호는 처음 것만) — 순서가 뜻이 있는 도구용."""
    listed = list(dict.fromkeys(numbers))
    count = table.row_count
    if any(n < 1 or n > count for n in listed):
        raise TableError(f"그 표는 {count}행까지 있다")
    if not keep_order:
        wanted = set(listed)
        return keep_rows(table, lambda n, _row: n in wanted, steps=[_numbers_step(wanted)])
    by_number = dict(table.numbered_rows())
    picked = derive_table(table, [Group(None, tuple(by_number[n] for n in listed))],
                          steps=["·".join(str(n) for n in listed) + "번(말한 순서)"])
    return replace(picked, sample_pool=None)


def _numbers_step(numbers: Collection[int]) -> str:
    return "·".join(str(n) for n in sorted(numbers)) + "번"


# 글자를 보는 비교(2026-10-31 결정). 값을 표 칸의 값 종류로 해석하지 않고 원문 그대로 비교한다.
TEXT_OPS: frozenset[str] = frozenset({"contains", "not_contains", "starts_with", "ends_with"})
COMPARE_OPS: frozenset[str] = frozenset({"==", "!=", "<", "<=", ">", ">="}) | TEXT_OPS
_ORDERING_OPS: frozenset[str] = frozenset({"<", "<=", ">", ">="})
# 값이 없는 행이 통과하는 비교(2026-10-21 결정, 그전엔 모든 조건을 통과시키는 임시 결정이었다).
_MISSING_PASSES: frozenset[str] = frozenset({"!=", "<", "<=", "not_contains"})
# 크기 비교(<, <=, >, >=)를 할 수 없는 칸 종류. 이름이 같은지만 본다(순서 목록을 가진 칸은 예외).
_UNORDERED_TYPES: frozenset[str] = frozenset({"LampRef", "DifficultyRef"})
# 값의 크기가 뜻을 가지는 칸 종류. 이 칸으로 묶으면 묶음을 큰 값부터 늘어놓는다(그 밖의 칸은 나온 순서).
_ORDERED_TYPES: frozenset[str] = frozenset({"number", "ScoreRef", "RankRef"})
# 한 번에 돌려주는 행 수의 상한(`table_peek`).
PEEK_MAX_ROWS = 20


@dataclass(frozen=True, slots=True)
class Condition:
    """`where` 항목 하나. `value`는 칸의 값 종류로 이미 해석한 비교용 값이고, `text`는 모델이 넘긴 원문(steps용)이다."""

    column: str
    op: str
    value: Any
    text: str


class WhereClause(TypedDict):
    """모델이 넘기는 조건. `column`은 칸 보이는 이름, `value`는 칸 값 종류로 해석할 원문이다."""

    column: str
    op: str
    value: str


_NumberedGroup = tuple[str | None, list[tuple[int, Row]]]


def _numbered_groups(table: WorkTable) -> list[_NumberedGroup]:
    groups: list[_NumberedGroup] = []
    number = 0
    for group in table.groups:
        rows: list[tuple[int, Row]] = []
        for row in group.rows:
            number += 1
            rows.append((number, row))
        groups.append((group.title, rows))
    return groups


def _column_by_label(table: WorkTable, label: str) -> Column:
    column = table.column_by_label(label)
    if column is None:
        raise TableError(f"그 표에 '{label}' 칸이 없다")
    return column


def _check_numbers(table: WorkTable, numbers: Iterable[int]) -> set[int]:
    wanted = set(numbers)
    count = table.row_count
    if any(n < 1 or n > count for n in wanted):
        raise TableError(f"그 표는 {count}행까지 있다")
    return wanted


def canonical_order_value(column: Column, text: str) -> str:
    """순서가 있는 칸의 값 이름을 목록에 있는 철자로 바로잡는다(대소문자 무시). 목록에 없으면 에러."""
    for name in column.order:
        if name.casefold() == text.strip().casefold():
            return name
    raise TableError(f"'{column.label}' 칸 값 '{text}'을(를) 모른다(쓸 수 있는 것: {', '.join(column.order)})")


def _order_key(column: Column, raw: Any) -> int | None:
    """순서가 있는 칸의 값이 목록에서 몇 번째인가. 목록에 없으면 None."""
    return column.order.index(raw) if raw in column.order else None


def _sort_key(column: Column, raw: Any) -> Any:
    """정렬에 쓸 값. 순서가 있는 칸은 목록 위치(목록에 없는 값은 None, 즉 값 없음 취급)고 그 밖에는 원래 값이다."""
    return _order_key(column, raw) if column.order else raw


def _is_ordered(column: Column) -> bool:
    return bool(column.order) or column.value_type in _ORDERED_TYPES


def _text_passes(raw: str, op: str, value: str, *, loose: bool) -> bool:
    """글자 비교 하나. 글 칸(`loose`)은 `core/text_match.py`처럼 느슨하게, 그 밖의 칸은 대소문자만 무시한다."""
    if loose:
        if op == "contains":
            return text_contains(raw, value)
        if op == "not_contains":
            return not text_contains(raw, value)
        return text_starts_with(raw, value) if op == "starts_with" else text_ends_with(raw, value)
    hay, needle = raw.casefold(), value.casefold()
    if op == "contains":
        return needle in hay
    if op == "not_contains":
        return needle not in hay
    return hay.startswith(needle) if op == "starts_with" else hay.endswith(needle)


def _passes(raw: Any, op: str, value: Any, column: Column) -> bool:
    if raw is None:
        # 값이 없는 행(안 친 채보의 점수·곡 레이팅 등)은 "아니다"·"더 작다"는 조건만 통과한다 — "SSS 못 한 것"에
        # 안 친 채보가 들어가야 한다. "16.8 이상", "같다", "포함"처럼 값이 있어야 성립하는 조건에는 탈락한다.
        return op in _MISSING_PASSES
    if column.order and op in _ORDERING_OPS:
        raw, value = _order_key(column, raw), _order_key(column, value)
        if raw is None or value is None:
            return False  # 순서를 모르는 값은 크기를 비교할 수 없다
    try:
        if op in TEXT_OPS:
            if not isinstance(raw, str):
                raise TypeError
            return _text_passes(raw, op, str(value), loose=column.value_type == "text")
        # 글 칸의 같다·다르다는 전각·반각·대소문자·공백·가운뎃점 차이를 무시한다(`core/text_match.py`).
        if column.value_type == "text" and isinstance(raw, str) and isinstance(value, str) and op in {"==", "!="}:
            return text_equals(raw, value) == (op == "==")
        if op == "==":
            return bool(raw == value)
        if op == "!=":
            return bool(raw != value)
        if column.value_type in _UNORDERED_TYPES and not column.order:
            raise TableError(f"'{column.label}' 칸은 크기를 비교할 수 없다")
        if op == "<":
            return bool(raw < value)
        if op == "<=":
            return bool(raw <= value)
        if op == ">":
            return bool(raw > value)
        return bool(raw >= value)
    except TypeError:
        raise TableError(f"'{column.label}' 칸은 '{value}'와 비교할 수 없다") from None


def _condition_step(condition: Condition) -> str:
    if condition.op == "contains":
        return f"{condition.column}에 {condition.text} 포함"
    if condition.op == "not_contains":
        return f"{condition.column}에 {condition.text} 없음"
    if condition.op == "starts_with":
        return f"{condition.column}이(가) {condition.text}(으)로 시작"
    if condition.op == "ends_with":
        return f"{condition.column}이(가) {condition.text}(으)로 끝남"
    return f"{condition.column}{condition.op}{condition.text}"


def _sorted_rows(
    rows: list[tuple[int, Row]], column: Column, *, descending: bool
) -> list[tuple[int, Row]]:
    keyed = [(_sort_key(column, item[1].cell(column.name).raw), item) for item in rows]
    present = [pair for pair in keyed if pair[0] is not None]
    absent = [item for key, item in keyed if key is None]
    try:
        present.sort(key=lambda pair: pair[0], reverse=descending)
    except TypeError:
        raise TableError(f"'{column.label}' 칸은 정렬할 수 없다") from None
    # 같은 값이면 원래 순서를 지킨다(안정 정렬). 값이 없는 행은 방향과 무관하게 맨 뒤
    return [*(item for _key, item in present), *absent]


def _bucket_floor(raw: Any, step: Decimal) -> Decimal | None:
    """`raw`가 속한 구간의 아래 끝(step의 배수). 값이 없으면 None."""
    if raw is None:
        return None
    try:
        return (Decimal(str(raw)) // step) * step
    except InvalidOperation:
        raise TableError("숫자가 아닌 값은 구간으로 묶을 수 없다") from None


def _bucket_title(low: Decimal, step: Decimal) -> str:
    """구간 이름. 0.1 단위면 "16.80~16.89", 정수 단위면 "1,007,000~1,007,999"."""
    if step == step.to_integral_value():
        return f"{int(low):,}~{int(low + step - 1):,}"
    exponent = step.normalize().as_tuple().exponent
    assert isinstance(exponent, int)  # 유한한 수만 들어온다(`_parse_step`이 거른다)
    places = -exponent + 1
    unit = Decimal(1).scaleb(-places)
    return f"{low:.{places}f}~{low + step - unit:.{places}f}"


def _regroup(
    groups: list[_NumberedGroup], column: Column, *, descending: bool, step: Decimal | None = None
) -> list[_NumberedGroup]:
    """칸 값마다 묶음을 만든다. 숫자·점수·순서가 있는 칸은 `descending`(기본은 큰 값부터)으로 늘어놓고, 글 칸은
    그 값이 처음 나온 순서를 지킨다(앞에서 정렬해 둔 순서가 묶음 순서가 된다). 값이 없는 행의 묶음은 맨 뒤.
    `step`을 주면 값이 아니라 그 크기의 구간("16.80~16.89")마다 묶는다."""
    buckets: dict[Any, list[tuple[int, Row]]] = {}
    titles: dict[Any, str] = {}
    for _title, rows in groups:
        for item in rows:
            cell_ = item[1].cell(column.name)
            if step is None:
                key, title = cell_.raw, cell_.text or "(없음)"
            else:
                key = _bucket_floor(cell_.raw, step)
                title = "(없음)" if key is None else _bucket_title(key, step)
            buckets.setdefault(key, []).append(item)
            titles.setdefault(key, title)
    keys = [key for key in buckets if key is not None]
    if column.order:
        known = sorted((key for key in keys if key in column.order), key=column.order.index, reverse=descending)
        keys = [*known, *(key for key in keys if key not in column.order)]  # 목록에 없는 값은 방향과 무관하게 뒤
    elif _is_ordered(column):
        try:
            keys.sort(reverse=descending)
        except TypeError:
            raise TableError(f"'{column.label}' 칸은 묶을 수 없다") from None
    if None in buckets:
        keys.append(None)
    return [(titles[key], buckets[key]) for key in keys]


def _parse_step(column: Column, text: str) -> Decimal:
    if column.order or column.value_type not in {"number", "ScoreRef"}:
        raise TableError(f"'{column.label}' 칸은 구간으로 묶을 수 없다(숫자·점수 칸만 된다)")
    try:
        step = Decimal(text.strip())
    except InvalidOperation:
        raise TableError(f"구간 크기 '{text}'는 숫자가 아니다") from None
    if not step.is_finite() or step <= 0:
        raise TableError("구간 크기는 0보다 큰 유한한 수여야 한다")
    return step


def _check_comparable(table: WorkTable, other: WorkTable) -> None:
    """다른 표의 행으로 거를 수 있는지. 행은 가리키는 것(`RowRef`)이 같으면 같은 행이다."""
    if table.game and other.game and table.game != other.game:
        raise TableError("다른 게임의 표로는 거를 수 없다")
    kinds, other_kinds = {row.ref.kind for row in table.rows}, {row.ref.kind for row in other.rows}
    if kinds and other_kinds and not kinds & other_kinds:
        # 그냥 두면 하나도 안 맞아 "아무것도 안 빠진 표"가 정상처럼 나간다.
        raise TableError("두 표의 행 단위가 달라 맞춰 볼 수 없다(곡 표와 채보 표 등) — `songs_of`나 `charts_of`로 같은 단위로 바꾼 뒤 거른다")


def _select_numbered(
    table: WorkTable,
    *,
    rows: Sequence[int] | None = None,
    exclude_rows: Sequence[int] | None = None,
    where: Sequence[Condition] = (),
    sort: str | None = None,
    descending: bool | None = None,
    limit: int | None = None,
    group_by: str | None = None,
    group_step: str | None = None,
    distinct_by: str | None = None,
    exclude_table: WorkTable | None = None,
    only_table: WorkTable | None = None,
) -> tuple[list[_NumberedGroup], list[str]]:
    """거르기·정렬 엔진. 순서는 번호 고르기 → where → 다른 표로 거르기 → 다시 묶기 → 정렬 → 칸 값이 겹치는 행 줄이기 →
    묶음마다 limit이다."""
    steps: list[str] = []
    groups = _numbered_groups(table)
    if rows is not None:
        wanted = _check_numbers(table, rows)
        groups = [(t, [item for item in rs if item[0] in wanted]) for t, rs in groups]
        steps.append(_numbers_step(wanted))
    if exclude_rows is not None:
        dropped = _check_numbers(table, exclude_rows)
        groups = [(t, [item for item in rs if item[0] not in dropped]) for t, rs in groups]
        steps.append(_numbers_step(dropped) + " 뺌")
    for condition in where:
        if condition.op not in COMPARE_OPS:
            raise TableError(f"모르는 비교 '{condition.op}' (쓸 수 있는 것: {', '.join(sorted(COMPARE_OPS))})")
        column = _column_by_label(table, condition.column)
        groups = [
            (t, [item for item in rs if _passes(item[1].cell(column.name).raw, condition.op, condition.value, column)])
            for t, rs in groups
        ]
        steps.append(_condition_step(condition))
    for other, keep_listed in ((exclude_table, False), (only_table, True)):
        if other is None:
            continue
        _check_comparable(table, other)
        listed = {row.ref for row in other.rows}
        groups = [(t, [item for item in rs if (item[1].ref in listed) == keep_listed]) for t, rs in groups]
        name = " → ".join(other.steps) or "다른 표"
        steps.append(f"{name}에 있는 것만" if keep_listed else f"{name}에 있는 것 뺌")
    if group_step is not None and group_by is None:
        raise TableError("group_step은 group_by에 칸 이름을 줄 때만 쓴다")
    sort_column = None if sort is None else _column_by_label(table, sort)
    if descending is None:
        # 방향을 안 정했으면 숫자·점수·순서가 있는 칸(상수·난이도·레이팅 등)은 큰 쪽부터, 글 칸은 가나다순이다.
        descending = sort_column is not None and _is_ordered(sort_column)
    presorted = False
    if group_by is not None:
        if group_by == "":
            if group_step is not None:
                raise TableError("group_step은 group_by에 칸 이름을 줄 때만 쓴다")
            groups = [(None, [item for _t, rs in groups for item in rs])]
            steps.append("묶음 풀기")
        else:
            group_column = _column_by_label(table, group_by)
            step = None if group_step is None else _parse_step(group_column, group_step)
            if sort_column is not None and not _is_ordered(group_column):
                # 글 칸의 묶음은 나온 순서를 따르므로, 먼저 전체를 정렬해 그 순서가 묶음 순서가 되게 한다.
                flat = [item for _t, rs in groups for item in rs]
                presorted_groups: list[_NumberedGroup] = [(None, _sorted_rows(flat, sort_column, descending=descending))]
                groups = presorted_groups
                presorted = True
            by_sort = sort_column is not None and sort_column.name == group_column.name
            groups = _regroup(groups, group_column, descending=descending if by_sort else True, step=step)
            steps.append(f"{group_by}별 묶음" if step is None else f"{group_by} {group_step} 단위 묶음")
    if sort_column is not None:
        if not presorted:
            groups = [(t, _sorted_rows(rs, sort_column, descending=descending)) for t, rs in groups]
        steps.append(f"{sort} {'내림' if descending else '오름'}차순")
    if distinct_by is not None:
        distinct_column = _column_by_label(table, distinct_by)
        seen: set[Any] = set()
        kept: list[_NumberedGroup] = []
        for title, rs in groups:
            fresh: list[tuple[int, Row]] = []
            for item in rs:
                raw = item[1].cell(distinct_column.name).raw
                if raw is not None and raw in seen:
                    continue  # 값이 없는 행은 서로 겹치지 않는다
                if raw is not None:
                    seen.add(raw)
                fresh.append(item)
            kept.append((title, fresh))
        groups = kept
        steps.append(f"{distinct_by}마다 첫 행만")
    if limit is not None:
        if limit < 1:
            raise TableError("limit은 1 이상이어야 한다")
        groups = [(t, rs[:limit]) for t, rs in groups]
        steps.append(f"앞 {limit}개" if len([1 for _t, rs in groups if rs]) <= 1 else f"묶음마다 앞 {limit}개")
    return [(t, rs) for t, rs in groups if rs], steps


# 행을 줄이는 `_select_numbered` 옵션. 뽑은 표를 이것으로 더 거르면 뽑기 전 후보(`sample_pool`)와 어긋나므로 버린다.
_NARROWING_OPTIONS = ("rows", "exclude_rows", "where", "exclude_table", "only_table", "distinct_by", "limit")


def select_rows(
    table: WorkTable, *, columns: Sequence[str] | None = None, sample: int | None = None, shuffle: bool = False,
    **options: Any,
) -> WorkTable:
    """`table_query`의 엔진. 조건에 맞는 행으로 새 표를 만든다(원래 표는 그대로). 표·묶음 요약은 버리고
    `steps`에 조건을 덧붙인다. 옵션은 `_select_numbered`와 같고, `columns`(칸 보이는 이름 목록)를 주면 그 칸만
    글자 출력에 보인다.

    `sample`은 위를 다 건 뒤 남은 행에서 그 수만큼 무작위로 뽑는다(행 순서·묶음은 그대로). 뽑은 표는 뽑기 전 후보를
    `sample_pool`에 남긴다. 뽑은 표에 그 행 수 이상을 다시 뽑으라 하면 그 안에서 고를 게 없으니 "다시 뽑기"로 보고
    후보 전체에서 뽑는다(더 적게면 보이는 행 안에서 고른다 — "이 셋 중에 하나").

    `shuffle`은 남은 행의 순서를 묶음 안에서 무작위로 섞는다(행은 늘거나 줄지 않는다)."""
    if shuffle and options.get("sort") is not None:
        raise TableError("sort와 shuffle은 같이 못 쓴다")
    if sample is not None:
        if sample < 1:
            raise TableError("sample은 1 이상이어야 한다")
        numbered = options.get("rows") is not None or options.get("exclude_rows") is not None  # 번호는 보이는 표의 것
        if table.sample_pool is not None and sample >= table.row_count and not numbered:
            table = table.sample_pool
    groups, steps = _select_numbered(table, **options)
    if shuffle:
        groups = [(title, random.sample(rs, len(rs))) for title, rs in groups]
        steps.append("순서 섞기")
    derived = derive_table(table, [Group(title, tuple(row for _n, row in rs)) for title, rs in groups], steps=steps)
    if columns is not None:
        derived = _show_columns(derived, columns)
    if sample is None:
        narrowed = any(options.get(name) for name in _NARROWING_OPTIONS)
        return replace(derived, sample_pool=None) if narrowed else derived
    count = derived.row_count
    chosen = set(random.sample(range(1, count + 1), min(sample, count)))
    picked = keep_rows(derived, lambda number, _row: number in chosen, steps=[f"{count}개 중 무작위 {len(chosen)}개"])
    return replace(picked, sample_pool=replace(derived, sample_pool=None))


def concat_tables(first: WorkTable, second: WorkTable, titles: Sequence[str]) -> WorkTable:
    """`table_concat`의 엔진. 두 표의 행을 이어 한 표로 만든다. 각 표는 묶음 하나가 되고 표지 이름은 `titles`다
    (서로 다르게 거른 표 둘을 한 번에 보이려고 — "구곡 상위 30 + 신곡 상위 20", 2026-11-22). 칸 정의·서식은 첫 표를
    따르므로 두 표의 칸이 같아야 하고, 같은 게임·같은 사람의 표여야 한다. 원래 표의 묶음은 푼다."""
    if len(titles) != 2 or not all(title.strip() for title in titles):
        raise TableError("묶음 이름을 두 표에 하나씩 줘야 한다")
    if {column.name for column in first.columns} != {column.name for column in second.columns}:
        raise TableError("칸이 다른 표는 합칠 수 없다 — 같은 도구에서 나온 표끼리 합친다")
    if first.game != second.game or first.subject != second.subject:
        raise TableError("다른 게임이나 다른 사람의 표는 합칠 수 없다")
    groups = [Group(title.strip(), table.rows) for title, table in zip(titles, (first, second), strict=True)]
    merged = derive_table(first, groups)
    steps = tuple(
        f"{title.strip()}: {' · '.join(table.steps)}" if table.steps else title.strip()
        for title, table in zip(titles, (first, second), strict=True)
    )
    return replace(merged, steps=steps, sample_pool=None)


def _show_columns(table: WorkTable, labels: Sequence[str]) -> WorkTable:
    """`labels`의 칸만 글자 출력에 보이게 한 새 표. 나머지 칸은 지우지 않고 숨기기만 하므로(`hidden_in_text`)
    거르기·정렬·다음 도구에 넘기는 일은 그대로 된다."""
    if not labels:
        raise TableError("보일 칸을 하나는 골라야 한다")
    shown: set[str] = set()
    for label in labels:
        shown.add(_column_by_label(table, label).name)
    columns = tuple(replace(column, hidden_in_text=column.name not in shown) for column in table.columns)
    return replace(table, columns=columns, steps=(*table.steps, "·".join(labels) + "만 보임"))



def _peek_value(column: Column, value: Cell) -> Any:
    """모델이 읽을 값. 랭크는 원래 값(기준 점수) 대신 이름을 준다 — 모델이 읽은 그대로 `where`에 쓴다."""
    return value.text if column.value_type == "RankRef" and value.raw is not None else value.raw


def peek_rows(table: WorkTable, *, limit: int = 10, **options: Any) -> dict[str, Any]:
    """`table_peek`의 엔진. 고른 행의 원래 값을 돌려준다. 행마다 원래 표의 번호를 붙인다."""
    if options.get("group_by") is not None or options.get("exclude_rows") is not None:
        raise TableError("table_peek은 묶기·번호 빼기를 쓰지 않는다")
    options = dict(options)
    limit = max(1, min(limit, PEEK_MAX_ROWS))
    if options.get("sort") is not None:
        options["group_by"] = ""  # 훑어보기는 묶음과 무관하게 전체에서 정렬한다
    groups, _steps = _select_numbered(table, **options)
    flat = [item for _t, rs in groups for item in rs]
    return {
        "table": table.id,
        "matched": len(flat),
        "rows": [
            {"number": number, "values": {column.label: _peek_value(column, row.cell(column.name)) for column in table.columns}}
            for number, row in flat[:limit]
        ],
    }


@dataclass(frozen=True, slots=True, init=False)
class TableNeeds:
    """표를 받는 도구가 선언하는 필요한 것. 쓰는 것만 준다.

    `ref_kind`: 행이 가리키는 것의 종류. `columns`: 표에 있어야 하는 칸 이름. `nonempty`: 행에서 차 있어야 하는
    칸 이름. `single`: 남은 행이 정확히 하나여야 한다(항목 하나만 다루는 도구). `keep_order`: `"t3:37,34,3"`처럼
    번호로 고를 때 말한 번호 순서를 지킨다(순서가 뜻이 있는 도구 — 폴더에 넣을 자리 등)."""

    ref_kind: str | None
    columns: tuple[str, ...]
    nonempty: tuple[str, ...]
    single: bool
    keep_order: bool

    def __init__(
        self,
        *,
        ref_kind: str | None = None,
        columns: Sequence[str] = (),
        nonempty: Sequence[str] = (),
        single: bool = False,
        keep_order: bool = False,
    ) -> None:
        object.__setattr__(self, "ref_kind", ref_kind)
        object.__setattr__(self, "columns", tuple(columns))
        object.__setattr__(self, "nonempty", tuple(nonempty))
        object.__setattr__(self, "single", single)
        object.__setattr__(self, "keep_order", keep_order)


@dataclass(frozen=True, slots=True, kw_only=True)
class PartialRowHint:
    """`column`이 비었지만 `given`은 차 있는 행("곡 단위 행")을 뺄 때 붙이는 따로 센 문구.
    코어는 칸의 뜻을 모르므로 칸 이름과 문구를 공통 칸 모듈이 정해서 넘겨 준다."""

    column: str
    given: str
    label: str
    advice: str


_TABLE_ARG_RE = re.compile(r"t(\d+)(?::(\d+(?:,\d+)*))?")


def parse_table_arg(raw: str) -> tuple[str, list[int] | None]:
    """`"t3"` 또는 `"t3:2,3"`을 (표 id, 번호 목록 또는 None)으로 나눈다."""
    compact = "".join(raw.split())
    match = _TABLE_ARG_RE.fullmatch(compact)
    if match is None:
        raise TableError("표 id 모양이 틀렸다")
    numbers = None if match.group(2) is None else [int(n) for n in match.group(2).split(",")]
    return f"t{int(match.group(1))}", numbers


@dataclass(frozen=True, slots=True)
class TableArg:
    table: WorkTable
    # 입력 표가 옛 값이다(결과 표도 옛 값이 된다).
    stale: bool


def resolve_table_arg(
    raw: object,
    *,
    store: TableStore | None,
    player_id: str,
    channel_id: str | None,
    needs: TableNeeds | None,
    mutates: bool,
    turn_table_ids: Collection[str] = (),
    partial_row_hints: Sequence[PartialRowHint] = (),
) -> TableArg:
    """`TableRef` 인자를 도구에 넘길 표로 바꾼다. 실패하면 `TableError`(메시지는 그대로 보여도 된다)."""
    if not isinstance(raw, str):
        raise TableError("표 id 모양이 틀렸다")
    table_id, numbers = parse_table_arg(raw)
    table = None if store is None or channel_id is None else store.get(player_id, channel_id, table_id)
    if table is None or store is None or channel_id is None:
        raise TableError("그 표 없음(지난 표이거나 다른 채널의 표)")
    stale = store.is_stale(player_id, channel_id, table_id)
    if mutates and stale:
        raise TableError("표가 동기화 전 값이라 다시 만들어야 한다")
    if numbers is not None:
        if table_id in turn_table_ids and not table.stable_numbers:
            raise TableError("번호는 사람이 본 표에만 쓴다")
        table = pick_numbers(table, numbers, keep_order=needs is not None and needs.keep_order)
    if needs is not None:
        table = _apply_needs(table, needs, partial_row_hints)
    if table.id != table_id:
        table = replace(table, source_id=table_id)
    return TableArg(table, stale)


def _apply_needs(table: WorkTable, needs: TableNeeds, hints: Sequence[PartialRowHint]) -> WorkTable:
    for name in needs.columns:
        if table.column_by_name(name) is None:
            raise TableError(f"그 표에는 '{name}' 칸이 없다")

    def label(name: str) -> str:
        column = table.column_by_name(name)
        return name if column is None else column.label

    hint_by_column = {hint.column: hint for hint in hints}
    dropped_kind = 0
    dropped_by_column: dict[str, int] = {}
    dropped_partial: dict[str, int] = {}

    def keep(_number: int, row: Row) -> bool:
        nonlocal dropped_kind
        if needs.ref_kind is not None and row.ref.kind != needs.ref_kind:
            dropped_kind += 1
            return False
        for name in needs.nonempty:
            if row.cell(name).filled:
                continue
            hint = hint_by_column.get(name)
            if hint is not None and row.cell(hint.given).filled:
                dropped_partial[name] = dropped_partial.get(name, 0) + 1
            else:
                dropped_by_column[name] = dropped_by_column.get(name, 0) + 1
            return False
        return True

    reduced = keep_rows(table, keep)
    reasons: list[str] = []
    if dropped_kind:
        reasons.append(f"대상 종류가 아닌 행 {dropped_kind}개 뺌")
    for name in needs.nonempty:
        if name in dropped_by_column:
            reasons.append(f"{label(name)} 없는 행 {dropped_by_column[name]}개 뺌")
        if name in dropped_partial:
            hint = hint_by_column[name]
            reasons.append(f"{hint.label} {dropped_partial[name]}개 뺌 — {hint.advice}")
    removed = table.row_count - reduced.row_count
    if reduced.row_count == 0:
        raise TableError(f"대상 행이 없다(전부 {removed}개 뺌: {'; '.join(reasons)})" if removed else "대상 행이 없다")
    if needs.single and reduced.row_count != 1:
        raise TableError(f"한 행만 골라야 한다(지금 {reduced.row_count}개)")
    if not removed:
        return table
    return replace(reduced, steps=(*table.steps, *reasons))


def summarize_table(table: WorkTable, *, stale: bool = False) -> dict[str, Any]:
    """모델이 표에 대해 받는 전부. 행 값·가리키는 것의 키·`subject`는 넣지 않는다."""
    summary: dict[str, Any] = {
        "table": table.id,
        "rows": table.row_count,
        "unit": table.unit,
        "columns": [column.label for column in table.columns],
    }
    if any(group.title is not None for group in table.groups):
        groups: list[dict[str, Any]] = []
        for group in table.groups:
            entry: dict[str, Any] = {"title": group.title, "rows": len(group.rows)}
            if group.summary:
                entry["summary"] = dict(group.summary)
            groups.append(entry)
        summary["groups"] = groups
    if table.steps:
        summary["steps"] = list(table.steps)
    if table.summary:
        summary["summary"] = dict(table.summary)
    if stale:
        summary["stale"] = True
    return summary


# 행이 이 수를 넘으면(11행부터) 행 목록을 메시지에 펼치지 않고 .txt 파일로 첨부한다.
TABLE_FILE_ROWS = 10
STALE_NOTE = "(동기화 전 값)"
_FORMAT_SLOT_RE = re.compile(r"\{([^{}]+)\}")
_FILENAME_KEEP_RE = re.compile(r"[^\w.\-]+")


def visible_columns(table: WorkTable) -> list[Column]:
    """글자 출력에 보이는 칸. 그림 표도 같은 기준으로 그릴 칸을 정한다."""
    return [column for column in table.columns if not column.hidden_in_text]


def row_text(table: WorkTable, row: Row) -> str:
    """행 한 줄의 글. 보일 칸만 골라, 칸이 모두 찬 첫 한 줄 서식을 쓰고, 없으면 기본 출력(칸 이름 + 값)으로 쓴다."""
    visible = visible_columns(table)
    by_label = {column.label: column for column in visible}
    used: set[str] = set()
    line: str | None = None
    for fmt in table.row_formats:
        labels = _FORMAT_SLOT_RE.findall(fmt)
        if all(label in by_label and row.cell(by_label[label].name).filled for label in labels):
            line = _FORMAT_SLOT_RE.sub(lambda m: row.cell(by_label[m.group(1)].name).text, fmt)
            used = set(labels)
            break
    parts: list[str] = [] if line is None else [line]
    for column in visible:
        cell_ = row.cell(column.name)
        if column.label in used or not cell_.filled:
            continue
        parts.append(cell_.text if column.bare and line is None else f"{column.label} {cell_.text}")
    return "  ".join(parts)


@dataclass(frozen=True, slots=True)
class RenderedTable:
    """글자로 그린 표. `file`이 있으면 행 목록은 거기 있고 `content`에는 머리말만 있다."""

    content: str
    file: tuple[str, bytes] | None = None


def _header_lines(table: WorkTable, *, stale: bool) -> list[str]:
    lines: list[str] = []
    if stale:
        lines.append(STALE_NOTE)
    if table.steps:
        lines.append(" → ".join(table.steps))
    if table.summary:
        lines.append(" · ".join(f"{key} {value}" for key, value in table.summary.items()))
    return lines


def _body_lines(table: WorkTable) -> list[str]:
    lines: list[str] = []
    number = 0
    bare_single = len(table.groups) == 1 and table.groups[0].title is None
    for group in table.groups:
        if not bare_single:
            rule = [] if group.title is None else [group.title]
            rule.append(f"{len(group.rows)}{table.unit}")
            rule.extend(f"{key} {value}" for key, value in group.summary.items())
            lines.append(f"── {' · '.join(rule)} ──")
        for row in group.rows:
            number += 1
            lines.append(f"{number}. {row_text(table, row)}")
    return lines


def table_file_name(table: WorkTable) -> str:
    """파일 이름은 `steps` 첫 항목에서 따온다(예 `15.0상수MAS.txt`). 쓸 글자가 없으면 `table.txt`."""
    stem = _FILENAME_KEEP_RE.sub("", table.steps[0])[:40] if table.steps else ""
    return f"{stem or 'table'}.txt"


def render_text(table: WorkTable, *, stale: bool = False) -> RenderedTable:
    """표를 글자로 그린다. 머리말(옛 값 표시·steps·요약) 뒤에 묶음마다 표지 줄과 `번호. 행 글`이 온다.
    행이 `TABLE_FILE_ROWS`를 넘으면 머리말만 `content`에 두고 전체를 .txt 파일로 돌려준다."""
    header = _header_lines(table, stale=stale)
    body = _body_lines(table)
    if table.row_count <= TABLE_FILE_ROWS:
        return RenderedTable("\n".join([*header, *body]))
    name = table_file_name(table)
    note = f"{table.row_count}{table.unit} — 목록은 첨부 파일({name})"
    return RenderedTable("\n".join([*header, note]), (name, "\n".join([*header, *body]).encode("utf-8")))


def describe_table(table: WorkTable, *, stale: bool = False) -> str:
    """살아 있는 표를 프롬프트에 한 줄로 알린다. 행 값은 넣지 않는다."""
    flag = f" {STALE_NOTE}" if stale else ""
    process = " → ".join(table.steps) if table.steps else "과정 없음"
    labels = "·".join(column.label for column in table.columns)
    return f"[살아 있는 표] {table.id}{flag} — {process} ({table.row_count}{table.unit}, 칸: {labels})"


class TableBuilder:
    """스킬이 표를 만드는 도우미. id는 비워 두고 코어가 보관할 때 붙인다."""

    def __init__(self, *, subject: str | None = None, unit: str = "개") -> None:
        self._columns: list[Column] = []
        self._groups: list[tuple[str | None, dict[str, str], list[Row]]] = []
        self._summary: dict[str, str] = {}
        self._steps: list[str] = []
        self._row_formats: list[str] = []
        self._subject = subject
        self._unit = unit

    @classmethod
    def from_table(cls, table: WorkTable) -> Self:
        """거르거나 칸을 더한 새 표의 바탕. 칸·묶음·행·요약·steps·서식을 그대로 복사한다."""
        builder = cls(subject=table.subject, unit=table.unit)
        builder._columns = list(table.columns)
        builder._groups = [
            (g.title, dict(g.summary), list(g.rows)) for g in table.groups
        ]
        builder._summary = dict(table.summary)
        builder._steps = list(table.steps)
        builder._row_formats = list(table.row_formats)
        return builder

    def column(
        self,
        name: str,
        label: str | None = None,
        value_type: ValueType = "text",
        *,
        hidden_in_text: bool = False,
        bare: bool = False,
        order: Sequence[str] = (),
        short_label: str = "",
    ) -> Self:
        if value_type not in VALUE_TYPES:
            raise TableError(f"칸 값 종류가 틀렸다: {value_type}")
        label = name if label is None else label
        for existing in self._columns:
            if existing.name == name:
                raise TableError(f"칸 이름이 겹친다: {name}")
            if existing.label == label:
                raise TableError(f"칸 보이는 이름이 겹친다: {label}")
        self._columns.append(
            Column(
                name=name,
                label=label,
                value_type=value_type,
                hidden_in_text=hidden_in_text,
                bare=bare,
                order=tuple(order),
                short_label=short_label,
            )
        )
        return self

    def group(
        self, title: str | None = None, summary: Mapping[str, str] | None = None
    ) -> Self:
        """새 묶음을 시작한다. 이후 `row`는 이 묶음에 들어간다."""
        self._groups.append((title, dict(summary or {}), []))
        return self

    def row(self, ref: RowRef, cells: Mapping[str, Cell]) -> Self:
        names = {column.name for column in self._columns}
        unknown = [name for name in cells if name not in names]
        if unknown:
            raise TableError(f"정의하지 않은 칸이다: {', '.join(unknown)}")
        if not self._groups:
            self.group()
        self._groups[-1][2].append(Row(ref, MappingProxyType(dict(cells))))
        return self

    def summary(self, values: Mapping[str, str]) -> Self:
        self._summary.update(values)
        return self

    def step(self, text: str) -> Self:
        self._steps.append(text)
        return self

    def steps(self, texts: Iterable[str]) -> Self:
        self._steps.extend(texts)
        return self

    def row_formats(self, formats: Sequence[str]) -> Self:
        self._row_formats = list(formats)
        return self

    def build(self) -> WorkTable:
        groups = tuple(
            Group(title, tuple(rows), MappingProxyType(summary))
            for title, summary, rows in self._groups
        )
        return WorkTable(
            columns=tuple(self._columns),
            groups=groups,
            summary=MappingProxyType(dict(self._summary)),
            steps=tuple(self._steps),
            subject=self._subject,
            unit=self._unit,
            row_formats=tuple(self._row_formats),
        )


# 만든 지 이만큼 지난 표는 맥락과 무관하게 지운다(그 채널에서 다시 멘션하지 않으면 지울 계기가 없다).
TABLE_TTL_SECONDS = 24 * 60 * 60


@dataclass(slots=True)
class _StoredTable:
    table: WorkTable
    created_at: float
    stale: bool = False
    message_id: str | None = None
    bound_seq: int = 0


class TableStore:
    """작업 표 보관소. 메모리에만 두고, 키는 (플레이어 id, 채널 id)다. 재시작하면 사라진다.

    표는 바꾸지 않는다. "옛 값" 표시도 표 객체가 아니라 이 보관소가 따로 기억한다."""

    def __init__(self) -> None:
        self._tables: dict[tuple[str, str], dict[str, _StoredTable]] = {}
        # 번호는 지운 뒤에도 되살리지 않는다 — 사라진 표의 id가 다른 표를 가리키는 일이 없게 한다.
        self._next_number: dict[tuple[str, str], int] = {}
        self._bind_seq = 0

    def put(
        self,
        player_id: str,
        channel_id: str,
        table: WorkTable,
        *,
        now: float | None = None,
        stale: bool = False,
        game: str = "",
    ) -> str:
        """표를 보관하고 id(`t1`부터 그 플레이어+채널에서 늘어난다)를 붙여 돌려준다. game은 표를 만든 도구가 불린
        게임이다(이미 게임이 붙은 표는 그대로 둔다)."""
        key = (player_id, channel_id)
        number = self._next_number.get(key, 0) + 1
        self._next_number[key] = number
        table_id = f"t{number}"
        created_at = time.time() if now is None else now
        self._tables.setdefault(key, {})[table_id] = _StoredTable(
            replace(table, id=table_id, game=table.game or game), created_at, stale=stale
        )
        return table_id

    def get(self, player_id: str, channel_id: str, table_id: str) -> WorkTable | None:
        stored = self._tables.get((player_id, channel_id), {}).get(table_id)
        return None if stored is None else stored.table

    def ids(self, player_id: str, channel_id: str) -> list[str]:
        """그 플레이어+채널의 살아 있는 표 id를 만든 순서대로."""
        return list(self._tables.get((player_id, channel_id), {}))

    def is_stale(self, player_id: str, channel_id: str, table_id: str) -> bool:
        stored = self._tables.get((player_id, channel_id), {}).get(table_id)
        return stored is not None and stored.stale

    def mark_stale(self, subject_player_id: str) -> None:
        """모든 채널에서 `subject`가 그 플레이어인 표에 "옛 값" 표시를 단다."""
        for tables in self._tables.values():
            for stored in tables.values():
                if stored.table.subject == subject_player_id:
                    stored.stale = True

    def bind(self, player_id: str, channel_id: str, table_id: str, message_id: str) -> None:
        """출력한 표를 유니 답장 메시지에 묶는다."""
        stored = self._tables.get((player_id, channel_id), {}).get(table_id)
        if stored is None:
            return
        self._bind_seq += 1
        stored.message_id = message_id
        stored.bound_seq = self._bind_seq

    def table_for_message(self, player_id: str, channel_id: str, message_id: str) -> str | None:
        for table_id, stored in self._tables.get((player_id, channel_id), {}).items():
            if stored.message_id == message_id:
                return table_id
        return None

    def last_bound(self, player_id: str, channel_id: str) -> str | None:
        """가장 최근에 메시지에 묶인 표."""
        best: tuple[int, str] | None = None
        for table_id, stored in self._tables.get((player_id, channel_id), {}).items():
            if stored.message_id is not None and (best is None or stored.bound_seq > best[0]):
                best = (stored.bound_seq, table_id)
        return None if best is None else best[1]

    def retain_only(self, player_id: str, channel_id: str, alive_message_ids: Collection[str]) -> None:
        """맥락 안 메시지에 묶인 표만 남기고 지운다. 묶이지 않은 표도 지운다."""
        tables = self._tables.get((player_id, channel_id))
        if not tables:
            return
        for table_id in [
            table_id
            for table_id, stored in tables.items()
            if stored.message_id is None or stored.message_id not in alive_message_ids
        ]:
            del tables[table_id]

    def discard(self, player_id: str, channel_id: str, table_id: str) -> None:
        """표 하나를 지운다(이 턴의 마지막이 아닌 중간 표)."""
        tables = self._tables.get((player_id, channel_id))
        if tables is not None:
            tables.pop(table_id, None)

    def drop_channel(self, channel_id: str) -> None:
        """그 채널의 표를 모든 플레이어 몫으로 지운다(대화 스레드가 닫힐 때)."""
        for key in [key for key in self._tables if key[1] == channel_id]:
            del self._tables[key]

    def expire(self, now: float) -> int:
        """만든 지 24시간이 지난 표를 지우고 지운 개수를 돌려준다."""
        removed = 0
        for key in list(self._tables):
            tables = self._tables[key]
            for table_id in [t for t, stored in tables.items() if now - stored.created_at >= TABLE_TTL_SECONDS]:
                del tables[table_id]
                removed += 1
            if not tables:
                del self._tables[key]
        return removed
