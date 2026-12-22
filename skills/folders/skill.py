# skills/folders/skill.py
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Annotated, Any

import aiosqlite

from core.db import write_transaction
from core.decorators import tool
from core.tables import RowRef, TableBuilder, TableNeeds, WorkTable, cell
from core.tool_types import (
    ChartRef,
    Display,
    GameRef,
    TableRef,
    ToolContext,
    ToolResult,
)
from services.game import table_columns as tc
from services.game.chart_ref import ResolvedChart

_FOLDER = "folders.folder"
_F_NAME = "이름"
_F_COUNT = "채보 수"
_F_NOTE = "메모 유무"
# 일괄 추가/삭제 결과를 말로 늘어놓을 때 자르는 개수. 조건에 따라 대상이 백 개 가까이
# 나올 수 있어(예: 특정 레벨 전체), 전부 쓰면 디스코드 메시지가 과하게 길어진다.
_DISPLAY_LIMIT = 15
_AT_END = -1  # 넣을 자리 `at`의 "맨 뒤"


async def _fetch_folder(ctx: ToolContext, name: str) -> aiosqlite.Row | None:
    assert ctx.db is not None
    cursor = await ctx.db.execute(
        "SELECT id, name, note, created_at, updated_at FROM folders_folders "
        "WHERE player_id = ? AND game = ? AND LOWER(name) = LOWER(?)",
        (ctx.player_id, ctx.game, name),
    )
    return await cursor.fetchone()


async def _folder_names(ctx: ToolContext) -> list[str]:
    assert ctx.db is not None
    cursor = await ctx.db.execute(
        "SELECT name FROM folders_folders WHERE player_id = ? AND game = ? ORDER BY name",
        (ctx.player_id, ctx.game),
    )
    rows: list[aiosqlite.Row] = list(await cursor.fetchall())
    return [r["name"] for r in rows]


async def _require_folder(ctx: ToolContext, name: str) -> aiosqlite.Row | ToolResult:
    folder = await _fetch_folder(ctx, name)
    if folder is not None:
        return folder
    existing = await _folder_names(ctx)
    hint = f" 지금 있는 폴더: {', '.join(existing)}" if existing else " 아직 폴더가 없어."
    # 같은 이름 폴더가 있는 다른 게임 — 게임을 짐작했으면 실행기가 그 게임 하나로 다시 해 본다(2026-11-29).
    assert ctx.db is not None
    cursor = await ctx.db.execute(
        "SELECT DISTINCT game FROM folders_folders WHERE player_id = ? AND game != ? AND LOWER(name) = LOWER(?)",
        (ctx.player_id, ctx.game, name),
    )
    elsewhere = [row["game"] for row in await cursor.fetchall()]
    return ToolResult(error=f"'{name}' 폴더를 찾지 못했어.{hint}", found_in_games=elsewhere)


async def _chart_count(ctx: ToolContext, folder_id: int) -> int:
    assert ctx.db is not None
    cursor = await ctx.db.execute(
        "SELECT COUNT(*) AS n FROM folders_charts WHERE folder_id = ?", (folder_id,)
    )
    row = await cursor.fetchone()
    assert row is not None
    return int(row["n"])


type _ChartKey = tuple[str, str, str]  # (곡, 채보 종류, 난이도 코드). 종류가 없는 게임은 가운데가 ""다.


def _label(key: _ChartKey) -> str:
    title, chart_type, difficulty = key
    return f"{title} {chart_type} {difficulty}" if chart_type else f"{title} {difficulty}"


async def _ordered_keys(ctx: ToolContext, folder_id: int) -> list[_ChartKey]:
    """폴더 안 채보를 보이는 순서(`position`)대로. 번호가 같으면(옛 자료) 곡 이름 순이다."""
    assert ctx.db is not None
    cursor = await ctx.db.execute(
        "SELECT song_title, chart_type, difficulty FROM folders_charts WHERE folder_id = ? "
        "ORDER BY position, song_title, chart_type, difficulty",
        (folder_id,),
    )
    rows: list[aiosqlite.Row] = list(await cursor.fetchall())
    return [(r["song_title"], r["chart_type"], r["difficulty"]) for r in rows]


def _table_chart_keys(table: WorkTable) -> list[_ChartKey]:
    """표의 채보 행(곡·난이도 칸이 찬 행)의 (곡, 채보 종류, 난이도 코드). 같은 채보는 한 번만."""
    return list(dict.fromkeys(tc.row_chart_key(row) for row in table.rows))


def _input_keys(table: object, chart: object) -> tuple[list[_ChartKey], list[str]] | ToolResult:
    """넣기·빼기가 받은 채보 목록과 표에서 빠진 행 안내. 표와 채보 중 정확히 하나를 받는다."""
    if (table is None) == (chart is None):
        return ToolResult(error="table(표)과 chart(채보 하나) 중 하나만 준다.")
    if isinstance(chart, ResolvedChart):
        return [(chart.song.title, chart.chart.chart_type, chart.chart.difficulty)], []
    assert isinstance(table, WorkTable)
    return _table_chart_keys(table), _dropped_notes(table)


def _dropped_notes(table: WorkTable) -> list[str]:
    return [step for step in table.steps if "뺌" in step]


def _notes_text(notes: list[str]) -> str:
    return f" ({'; '.join(notes)})" if notes else ""


def _display_names(names: list[str]) -> str:
    shown = names[:_DISPLAY_LIMIT]
    text = ", ".join(shown)
    if len(names) > len(shown):
        text += f" 외 {len(names) - len(shown)}개"
    return text


def _now() -> str:
    return datetime.now(UTC).isoformat()


# ---------------------------------------------------------------- 쓰기와 되돌리기 (모두 쓰기 트랜잭션 안에서 부른다)


async def _snapshot(ctx: ToolContext, folder_id: int) -> dict[str, Any] | None:
    """폴더 하나의 지금 모습(이름·메모·채보와 순서). 없으면 None."""
    assert ctx.db is not None
    cursor = await ctx.db.execute("SELECT name, note, created_at FROM folders_folders WHERE id = ?", (folder_id,))
    folder = await cursor.fetchone()
    if folder is None:
        return None
    cursor = await ctx.db.execute(
        "SELECT song_title, chart_type, difficulty, added_at FROM folders_charts WHERE folder_id = ? "
        "ORDER BY position, song_title, chart_type, difficulty",
        (folder_id,),
    )
    charts = [[r["song_title"], r["chart_type"], r["difficulty"], r["added_at"]] for r in await cursor.fetchall()]
    return {"name": folder["name"], "note": folder["note"], "created_at": folder["created_at"], "charts": charts}


async def _remember(ctx: ToolContext, game: str, folder_id: int, action: str, before: dict[str, Any] | None) -> None:
    """바꾸기 전 모습을 그 게임의 되돌리기 자리에 담는다. 자리는 하나라 앞의 것은 덮인다."""
    assert ctx.db is not None
    await ctx.db.execute(
        "INSERT OR REPLACE INTO folders_undo (player_id, game, folder_id, action, before, changed_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            ctx.player_id, game, folder_id, action,
            None if before is None else json.dumps(before, ensure_ascii=False), _now(),
        ),
    )


async def _write_charts(ctx: ToolContext, folder_id: int, keys: list[_ChartKey], added_at: dict[_ChartKey, str]) -> None:
    """폴더의 채보를 `keys`로 통째로 바꾸고 자리를 1부터 매긴다. 원래 있던 채보의 넣은 시각은 `added_at`에서 이어 쓴다."""
    assert ctx.db is not None
    now = _now()
    await ctx.db.execute("DELETE FROM folders_charts WHERE folder_id = ?", (folder_id,))
    for position, key in enumerate(keys, start=1):
        await ctx.db.execute(
            "INSERT INTO folders_charts (folder_id, song_title, chart_type, difficulty, added_at, position) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (folder_id, *key, added_at.get(key, now), position),
        )


async def _delete_folder_rows(ctx: ToolContext, folder_id: int) -> None:
    assert ctx.db is not None
    await ctx.db.execute("DELETE FROM folders_charts WHERE folder_id = ?", (folder_id,))
    await ctx.db.execute("DELETE FROM folders_folders WHERE id = ?", (folder_id,))


def _snapshot_keys(snapshot: dict[str, Any] | None) -> dict[_ChartKey, str]:
    """모습에 든 채보 → 넣은 시각. 순서는 폴더 순서다."""
    return {} if snapshot is None else {(c[0], c[1], c[2]): c[3] for c in snapshot["charts"]}


async def _change_charts(
    ctx: ToolContext, folder_id: int, action: str, build: Callable[[list[_ChartKey]], list[_ChartKey]]
) -> None:
    """지금 채보 목록을 `build`로 바꿔 쓴다. 목록을 트랜잭션 안에서 다시 읽어, 그사이 바뀐 것을 잃지 않는다."""
    assert ctx.db is not None
    async with write_transaction(ctx.db):
        before = await _snapshot(ctx, folder_id)
        current = _snapshot_keys(before)
        await _write_charts(ctx, folder_id, build(list(current)), current)
        await ctx.db.execute("UPDATE folders_folders SET updated_at = ? WHERE id = ?", (_now(), folder_id))
        await _remember(ctx, ctx.game, folder_id, action, before)


def _placed(current: list[_ChartKey], keys: list[_ChartKey], at: int | None) -> list[_ChartKey]:
    """`keys`를 넣은 새 순서. `at`이 없으면 없는 것만 맨 뒤에 붙인다. 있으면 `keys` 전부가 준 순서대로 `at`번째부터
    놓이고(이미 있던 채보는 그 자리로 옮겨진다), 나머지는 원래 순서를 지킨다. -1이나 끝을 넘는 수는 맨 뒤다."""
    if at is None:
        known = set(current)
        return [*current, *(key for key in keys if key not in known)]
    moving = set(keys)
    rest = [key for key in current if key not in moving]
    index = len(rest) if at == _AT_END else min(at - 1, len(rest))
    return [*rest[:index], *keys, *rest[index:]]


# ---------------------------------------------------------------- 목록/보기


@tool()
async def list_folders(ctx: ToolContext, game: GameRef | None = None) -> ToolResult:
    """내 폴더 목록(이름, 채보 수, 메모 유무)을 표로 보여준다."""
    assert ctx.db is not None
    cursor = await ctx.db.execute(
        "SELECT id, name, note FROM folders_folders WHERE player_id = ? AND game = ? ORDER BY name",
        (ctx.player_id, ctx.game),
    )
    rows: list[aiosqlite.Row] = list(await cursor.fetchall())
    if not rows:
        return ToolResult(data={"folders": []}, display=Display(content="폴더가 없어."))
    items: list[dict[str, Any]] = []
    builder = TableBuilder(subject=ctx.player_id, unit="폴더")
    builder.column(_F_NAME)
    builder.column(_F_COUNT, value_type="number")
    builder.column(_F_NOTE)
    builder.step("내 폴더 (이름순)")
    for row in rows:
        count = await _chart_count(ctx, row["id"])
        has_note = row["note"] is not None
        items.append({"name": row["name"], "chart_count": count, "has_note": has_note})
        builder.row(
            RowRef(_FOLDER, row["id"]),
            {_F_NAME: cell(row["name"]), _F_COUNT: cell(count), _F_NOTE: cell("있음" if has_note else "없음")},
        )
    return ToolResult(data={"folders": items}, table=builder.build())


@tool()
async def show_folder(ctx: ToolContext, name: str, game: GameRef | None = None) -> ToolResult:
    """폴더의 메모와 안에 든 채보 전체(곡, 난이도, 상수)를 폴더 안 순서대로 표로 돌려준다. 표의 번호가 폴더 안 위치다."""
    assert ctx.db is not None
    folder = await _require_folder(ctx, name)
    if isinstance(folder, ToolResult):
        return folder
    rows = await _ordered_keys(ctx, folder["id"])
    if not rows:
        lines = [folder["name"]]
        if folder["note"]:
            lines.append(f"메모: {folder['note']}")
        lines.append("채보가 없어.")
        return ToolResult(
            data={"name": folder["name"], "note": folder["note"], "count": 0},
            display=Display(content="\n".join(lines)),
        )

    identity = tc.identity_columns(ctx.game)
    columns = (*identity, tc.CONST)
    builder = TableBuilder(subject=ctx.player_id, unit="채보")
    tc.add_columns(builder, *columns, game=ctx.game).step(f"{folder['name']} 폴더")
    summary = {"폴더": folder["name"]}
    if folder["note"]:
        summary["메모"] = folder["note"]
    builder.summary(summary)
    for title, chart_type, difficulty in rows:
        chart = ctx.songdb.chart_for(title, difficulty, chart_type)
        cells = {
            tc.SONG: tc.song_cell(title),
            tc.DIFFICULTY: tc.difficulty_cell(difficulty),
            tc.CONST: tc.const_cell(
                chart.const if chart is not None else None,
                estimated=chart is not None and chart.is_const_unknown,
            ),
        }
        if tc.CHART_TYPE in identity:
            cells[tc.CHART_TYPE] = tc.text_cell(chart_type)
        builder.row(tc.chart_ref(title, difficulty, chart_type), cells)
    # 표의 번호가 폴더 안 자리라, 보여 주기 전이라도 사용자가 말한 번호로 고를 수 있다("오스스메 폴더의 3번").
    table = replace(builder.build(), stable_numbers=True)
    return ToolResult(data={"name": folder["name"], "note": folder["note"], "count": len(rows)}, table=table)


# ---------------------------------------------------------------- 바꾸기

# 번호로 고른 표("t3:37,34,14,3")도 말한 번호 순서대로 담는다 — 표의 순서가 폴더 순서가 된다.
_CHARTS_IN_ORDER = TableNeeds(nonempty=[tc.SONG, tc.DIFFICULTY], keep_order=True)


@tool(mutates=True, confirm="bulk")
async def save_folder(
    ctx: ToolContext,
    name: str,
    table: Annotated[TableRef | None, _CHARTS_IN_ORDER] = None,
    overwrite: bool = False,
    game: GameRef | None = None,
    *,
    dry_run: bool = False,
) -> ToolResult:
    """작업 표의 채보 행(곡·난이도가 있는 행)으로 새 폴더를 만든다. table을 안 주면 빈 폴더다. 표의 행 순서가 폴더 순서가 되고 칸은 저장하지 않는다.
    같은 이름의 폴더가 이미 있으면 에러다. overwrite=true면 이미 있는 폴더의 채보를 그 표로 통째로 바꾼다(메모는 남는다).
    표에 없는 채보는 폴더에서 빠지므로, 폴더를 정렬하거나 섞을 때는 show_folder 표 전체를 table_query로 정렬(sort)하거나 섞은(shuffle) 표를 준다.
    몇 개만 더하는 것은 add_to_folder, 빼는 것은 remove_from_folder다."""
    assert ctx.db is not None
    assert table is None or isinstance(table, WorkTable)
    keys = [] if table is None else _table_chart_keys(table)
    notes = [] if table is None else _dropped_notes(table)
    labels = [_label(key) for key in keys]

    if overwrite:
        if table is None:
            return ToolResult(error="덮어쓸 표(table)가 없다.")
        folder = await _require_folder(ctx, name)
        if isinstance(folder, ToolResult):
            return folder
        current = set(await _ordered_keys(ctx, folder["id"]))
        added, removed = len(set(keys) - current), len(current - set(keys))
        data = {"name": folder["name"], "count": len(keys), "added": added, "removed": removed, "notes": notes}
        diff = f"{removed}개 빠짐, {added}개 추가" if added or removed else "채보는 그대로, 순서만 바뀜"
        if dry_run:
            return ToolResult(
                data=data,
                display=Display(content=f"'{folder['name']}' 폴더를 표의 {len(keys)}개로 덮어쓸게: {diff}{_notes_text(notes)}"),
            )
        await _change_charts(ctx, folder["id"], "덮어쓰기", lambda _latest: keys)
        undo_hint = " 잘못됐으면 \"폴더 되돌려 줘\"라고 해." if removed else ""
        return ToolResult(
            data=data,
            display=Display(content=f"'{folder['name']}' 폴더를 {len(keys)}개로 덮어썼어: {diff}.{_notes_text(notes)}{undo_hint}"),
            # 채보가 드나들었으면 유니의 말과 상관없이 개수를 보인다 — 거른 표로 덮어써 채보가 빠진 걸 바로 알아채게.
            display_mode="required" if added or removed else "optional",
        )

    if await _fetch_folder(ctx, name) is not None:
        return ToolResult(error=f"'{name}' 폴더가 이미 있어.")
    if dry_run:
        return ToolResult(
            data={"count": len(keys), "charts": labels, "notes": notes},
            display=Display(content=f"'{name}' 폴더를 만들고 {len(keys)}개를 담을게: {_display_names(labels)}"),
        )
    now = _now()
    async with write_transaction(ctx.db):
        cursor = await ctx.db.execute(
            "INSERT INTO folders_folders (player_id, game, name, note, created_at, updated_at) "
            "VALUES (?, ?, ?, NULL, ?, ?)",
            (ctx.player_id, ctx.game, name, now, now),
        )
        folder_id = cursor.lastrowid
        assert folder_id is not None
        await _write_charts(ctx, folder_id, keys, {})
        await _remember(ctx, ctx.game, folder_id, "만들기", None)
    # 결과 문구에 곡 목록을 넣지 않는다 — 유니의 한 줄 요약 뒤에 긴 목록이 또 붙는다. 폴더 안은 show_folder로 본다.
    made = f"'{name}' 폴더를 만들고 {len(keys)}개를 담았어.{_notes_text(notes)}" if keys else f"'{name}' 폴더를 만들었어."
    return ToolResult(
        data={"name": name, "count": len(keys), "notes": notes}, display=Display(content=made), display_mode="optional"
    )


@tool(mutates=True, confirm="bulk")
async def add_to_folder(
    ctx: ToolContext,
    name: str,
    table: Annotated[TableRef | None, _CHARTS_IN_ORDER] = None,
    chart: ChartRef | None = None,
    at: int | None = None,
    game: GameRef | None = None,
    *,
    dry_run: bool = False,
) -> ToolResult:
    """이미 있는 폴더에 채보를 넣거나, 이미 든 채보의 자리를 옮긴다. chart(채보 하나)나 table(작업 표의 채보 행) 중 하나만 준다.
    at은 넣을 자리다(1부터. "맨 앞"은 1, "5번째"는 5, "맨 뒤로 옮겨"는 -1). at을 주면 이미 폴더에 있는 채보도 그 자리로 옮겨진다.
    at을 안 주면 폴더에 없는 채보만 맨 뒤에 붙는다. 표는 행 순서대로, "t3:37,34"처럼 번호로 골랐으면 말한 번호 순서대로 들어간다."""
    if at is not None and at != _AT_END and at < 1:
        return ToolResult(error="넣을 자리는 1번째부터야. 맨 앞은 1이야.")
    taken = _input_keys(table, chart)
    if isinstance(taken, ToolResult):
        return taken
    keys, notes = taken
    folder = await _require_folder(ctx, name)
    if isinstance(folder, ToolResult):
        return folder
    current = await _ordered_keys(ctx, folder["id"])
    known = set(current)
    added = [key for key in keys if key not in known]
    existing = len(keys) - len(added)
    moved = 0 if at is None else existing
    already = existing - moved
    if already:
        notes.append(f"{already}개는 이미 폴더에 있음")
    if moved and added:
        notes.append(f"{moved}개는 원래 있던 채보라 자리를 옮김")
    targets = added if at is None else keys
    labels = [_label(key) for key in targets]
    data = {
        "name": folder["name"], "count": len(targets), "charts": labels, "added": len(added), "moved": moved,
        "already": already, "notes": notes,
    }
    if not targets:
        return ToolResult(
            data=data, display=Display(content=f"'{folder['name']}'에 이미 다 있어."), display_mode="optional"
        )
    what = labels[0] if len(labels) == 1 else f"{len(labels)}개"
    if dry_run:
        where = "맨 뒤에" if at in (None, _AT_END) else f"{at}번째 자리부터"
        return ToolResult(
            data=data,
            display=Display(content=f"'{folder['name']}'의 {where} {len(labels)}개를 넣을게: {_display_names(labels)}{_notes_text(notes)}"),
            display_mode="required",
        )
    await _change_charts(ctx, folder["id"], "채보 넣기" if added else "자리 옮기기", lambda latest: _placed(latest, keys, at))
    position = _placed(current, keys, at).index(targets[0]) + 1
    data["position"] = position
    where = "" if at is None else f" {position}번째 자리{'부터' if len(labels) > 1 else ''}야."
    verb = "넣었어" if added else "옮겼어"
    return ToolResult(
        data=data,
        display=Display(content=f"'{folder['name']}'에 {what} {verb}.{where}{_notes_text(notes)}"),
        display_mode="optional",
    )


@tool(mutates=True, confirm="bulk")
async def remove_from_folder(
    ctx: ToolContext,
    name: str,
    table: Annotated[TableRef | None, _CHARTS_IN_ORDER] = None,
    chart: ChartRef | None = None,
    game: GameRef | None = None,
    *,
    dry_run: bool = False,
) -> ToolResult:
    """폴더에서 채보를 뺀다. chart(채보 하나)나 table(작업 표의 채보 행, 그중 폴더에 든 것만) 중 하나만 준다.
    폴더 자체를 지우는 도구가 아니다."""
    taken = _input_keys(table, chart)
    if isinstance(taken, ToolResult):
        return taken
    keys, notes = taken
    folder = await _require_folder(ctx, name)
    if isinstance(folder, ToolResult):
        return folder
    known = set(await _ordered_keys(ctx, folder["id"]))
    targets = [key for key in keys if key in known]
    missing = len(keys) - len(targets)
    if missing:
        notes.append(f"{missing}개는 폴더에 없음")
    labels = [_label(key) for key in targets]
    data = {"name": folder["name"], "count": len(targets), "charts": labels, "missing": missing, "notes": notes}
    if not targets:
        return ToolResult(
            data=data, display=Display(content=f"'{folder['name']}'에 그 채보가 없어."), display_mode="optional"
        )
    if dry_run:
        return ToolResult(
            data=data,
            display=Display(content=f"'{folder['name']}'에서 {len(labels)}개를 뺄게: {_display_names(labels)}{_notes_text(notes)}"),
            display_mode="required",
        )
    dropping = set(targets)
    await _change_charts(ctx, folder["id"], "채보 빼기", lambda latest: [key for key in latest if key not in dropping])
    what = labels[0] if len(labels) == 1 else f"{len(labels)}개"
    return ToolResult(
        data=data,
        display=Display(content=f"'{folder['name']}'에서 {what} 뺐어.{_notes_text(notes)}"),
        display_mode="optional",
    )


@tool(mutates=True)
async def edit_folder(
    ctx: ToolContext,
    name: str,
    new_name: str | None = None,
    note: str | None = None,
    append_note: bool = False,
    game: GameRef | None = None,
) -> ToolResult:
    """폴더의 이름(new_name)이나 메모(note)를 바꾼다. 준 것만 바뀐다. 메모는 덮어쓰고, append_note=true면 줄바꿈으로 이어 붙인다.
    메모를 지우려면 note에 빈 문자열을 준다."""
    assert ctx.db is not None
    if new_name is None and note is None:
        return ToolResult(error="new_name이나 note 중 하나는 줘야 한다.")
    folder = await _require_folder(ctx, name)
    if isinstance(folder, ToolResult):
        return folder
    title = folder["name"] if new_name is None else new_name
    clash = await _fetch_folder(ctx, title)
    if clash is not None and clash["id"] != folder["id"]:
        return ToolResult(error=f"'{title}' 폴더가 이미 있어.")
    body = folder["note"]
    if note is not None:
        body = (f"{body}\n{note}" if append_note and body else note) or None
    async with write_transaction(ctx.db):
        before = await _snapshot(ctx, folder["id"])
        await ctx.db.execute(
            "UPDATE folders_folders SET name = ?, note = ?, updated_at = ? WHERE id = ?", (title, body, _now(), folder["id"])
        )
        await _remember(ctx, ctx.game, folder["id"], "이름·메모 바꾸기", before)
    done: list[str] = []
    if new_name is not None:
        done.append(f"'{folder['name']}' 이름을 '{title}'(으)로 바꿨어.")
    if note is not None:
        done.append(f"'{title}' 메모를 {'지웠어' if body is None else '저장했어'}.")
    return ToolResult(
        data={"old_name": folder["name"], "name": title, "note": body},
        display=Display(content=" ".join(done)),
        display_mode="optional",
    )


@tool(mutates=True, confirm="always")
async def delete_folder(ctx: ToolContext, name: str, game: GameRef | None = None) -> ToolResult:
    """폴더와 그 안의 채보 목록·메모를 통째로 지운다."""
    assert ctx.db is not None
    folder = await _require_folder(ctx, name)
    if isinstance(folder, ToolResult):
        return folder
    async with write_transaction(ctx.db):
        before = await _snapshot(ctx, folder["id"])
        await _delete_folder_rows(ctx, folder["id"])
        await _remember(ctx, ctx.game, folder["id"], "폴더 지우기", before)
    return ToolResult(
        data={"name": folder["name"]},
        display=Display(content=f"'{folder['name']}' 폴더를 지웠어."),
        display_mode="optional",
    )


@tool(mutates=True)
async def undo(ctx: ToolContext, game: str | None = None) -> ToolResult:
    """사용자가 되돌려 달라고 말했을 때만, 폴더를 마지막으로 바꾼 일(만들기·덮어쓰기·넣기·빼기·옮기기·이름·메모·지우기) 하나를 되돌린다.
    네가 이번에 한 일을 스스로 고치거나 확인하려고 부르지 않는다. 한 번 더 부르면 되돌린 것을 다시 적용한다.
    game은 사용자가 이번에 게임 이름을 말했을 때만 준다. 안 주면 게임을 가리지 않고 가장 최근 것이다. 그보다 앞의 변경은 되돌릴 수 없다."""
    assert ctx.db is not None
    async with write_transaction(ctx.db):
        cursor = await ctx.db.execute(
            "SELECT game, folder_id, action, before FROM folders_undo WHERE player_id = ? AND (? IS NULL OR game = ?) "
            "ORDER BY changed_at DESC LIMIT 1",
            (ctx.player_id, None if game is None else ctx.game, ctx.game),
        )
        saved = await cursor.fetchone()
        if saved is None:
            return ToolResult(error="되돌릴 폴더 변경이 없어.")
        folder_id = saved["folder_id"]
        now_state = await _snapshot(ctx, folder_id)
        before: dict[str, Any] | None = None if saved["before"] is None else json.loads(saved["before"])
        if before is None:
            await _delete_folder_rows(ctx, folder_id)
        else:
            now = _now()
            await ctx.db.execute(
                "INSERT INTO folders_folders (id, player_id, game, name, note, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (id) DO UPDATE SET name = excluded.name, note = excluded.note, updated_at = excluded.updated_at",
                (folder_id, ctx.player_id, saved["game"], before["name"], before["note"], before["created_at"], now),
            )
            old = _snapshot_keys(before)
            await _write_charts(ctx, folder_id, list(old), old)
        await _remember(ctx, saved["game"], folder_id, "되돌리기", now_state)

    was, back = _snapshot_keys(now_state), _snapshot_keys(before)
    restored, dropped = len(back.keys() - was.keys()), len(was.keys() - back.keys())
    state = before or now_state
    assert state is not None
    name = state["name"]
    if before is None:
        content = f"'{name}' 폴더를 만들기 전으로 되돌렸어. 폴더는 없어졌어."
    elif now_state is None:
        content = f"'{name}' 폴더를 {len(back)}개 그대로 되살렸어."
    else:
        diff = f" ({restored}개 돌아옴, {dropped}개 빠짐)" if restored or dropped else ""
        content = f"'{name}' 폴더를 바꾸기 전으로 되돌렸어.{diff}"
    return ToolResult(
        data={
            "name": name, "game": saved["game"], "undone": saved["action"], "exists": before is not None,
            "count": len(back), "restored": restored, "removed": dropped,
        },
        display=Display(content=content),
        display_mode="optional",
    )
