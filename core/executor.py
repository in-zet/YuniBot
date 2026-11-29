# core/executor.py
from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from core.decorators import DRY_RUN_PARAM, SlashOnlySpec, ToolSpec
from core.events import EventBus
from core.manifest import DefinedTag
from core.permissions import (
    SkillToggleProvider,
    TagProvider,
    TagRequirement,
    check_tags,
    describe_lock,
)
from core.player_data import PlayerDataScanner
from core.resolvers import ResolutionError, ResolverRegistry
from core.scheduler import Scheduler
from core.schema import ArgSpec, build_arg_schema
from core.tables import PartialRowHint, TableError, TableStore, resolve_table_arg
from core.tool_types import TableRef, ToolContext, ToolResult, UserFacingError

logger = logging.getLogger(__name__)


@dataclass(slots=True, kw_only=True)
class ExecutionOutcome:
    result: ToolResult | None
    needs_confirm: bool = False
    confirm_token: str | None = None
    # confirm="bulk" 도구가 dry_run으로 돌려준 미리보기(바뀔 건수와 안내문). 확인 버튼과
    # 함께 보여준다. confirm="always"면 None이다.
    preview: ToolResult | None = None
    # 입력 표 중 하나라도 옛 값(동기화 전)이었다 — 결과 표도 옛 값으로 보관해야 한다.
    stale_input: bool = False
    # 이 게임에서 못 푼 표준 인자(인자, 원문). 실행기가 다른 게임에서 다시 풀어 볼 때 쓴다.
    unresolved: tuple[ArgSpec, Any] | None = None


@dataclass(slots=True)
class _GameChoice:
    """한 번의 실행에서 고른 게임과, 그 게임이 짐작인지(이번 메시지에 게임 이름이 없고 표에서 온 것도 아님)."""

    game: str | None = None
    guessed: bool = False


def _add_game_note(result: ToolResult, note: str) -> None:
    """게임을 바꿔 처리한 사정을 결과 `data["game_note"]`와 표시물 끝에 붙인다(규칙: 유니가 한 줄로 알린다)."""
    result.data = {**result.data, "game_note": note}
    if result.display is not None and result.display.content:
        result.display.content = f"{result.display.content}\n({note})"


def _bulk_count(preview: ToolResult) -> int:
    count = preview.data.get("count", 0)
    return count if isinstance(count, int) else 0


@dataclass(slots=True, kw_only=True)
class _PendingConfirm:
    spec: ToolSpec | SlashOnlySpec
    ctx: ToolContext
    resolved_args: dict[str, Any]
    requester_id: str  # 확인을 요청한 플레이어. 이 사람만 확인/취소할 수 있다.
    created_at: float
    # 다른 게임으로 넘어가 실행할 때의 안내(`game_note`). 확인 뒤 결과에 붙인다.
    game_note: str | None = None


# 확인 버튼(ConfirmView)은 120초 뒤 사라진다 — 그 뒤에도 남은 대기 요청은 치운다(눌리지 않은 요청이 쌓이지 않게).
_CONFIRM_TTL_SECONDS = 600.0


def _missing_tags(requirement: TagRequirement, player_tags: set[str]) -> set[str]:
    """requirement를 만족하지 못했을 때, 안내에 쓸 "빠진 태그" 이름들을 모은다."""
    missing = set(requirement.tags) - player_tags
    if requirement.tags_any and not (set(requirement.tags_any) & player_tags):
        missing |= set(requirement.tags_any)
    return missing


class ToolExecutor:
    def __init__(
        self,
        *,
        resolvers: ResolverRegistry,
        tag_provider: TagProvider,
        tag_definitions: dict[str, DefinedTag],
        services: Mapping[str, object] | None = None,
        event_bus: EventBus | None = None,
        player_data: PlayerDataScanner | None = None,
        settings: SkillToggleProvider | None = None,
        scheduler: Scheduler | None = None,
        tables: TableStore | None = None,
        partial_row_hints: Sequence[PartialRowHint] = (),
        game_chooser: Callable[[str | None, str | None], str] | None = None,
        preferred_game: Callable[[str], Awaitable[str | None]] | None = None,
        game_services: Mapping[str, Mapping[str, object]] | None = None,
        skill_games: Mapping[str, Sequence[str]] | None = None,
        game_named: Callable[[str, str], bool] | None = None,
        game_label: Callable[[str], str] | None = None,
    ) -> None:
        self._resolvers = resolvers
        self._tag_provider = tag_provider
        self._tag_definitions = tag_definitions
        self._services = services or {}
        self._event_bus = event_bus or EventBus()
        self._player_data = player_data
        self._settings = settings
        self._scheduler = scheduler
        self._tables = tables
        self._partial_row_hints = tuple(partial_row_hints)
        self._game_chooser = game_chooser
        # 플레이어의 주 게임을 읽는 함수(player_id → 게임 이름 또는 None). 게임 고르기의 ②번이다.
        self._preferred_game = preferred_game
        # 게임 → {서비스 이름: 그 게임의 서비스}. 고른 게임에 맞춰 스킬이 받은 서비스를 바꿔 끼운다.
        self._game_services = game_services or {}
        # 스킬 이름 → manifest games. 빈 목록(또는 없음)이면 게임과 무관한 스킬이다.
        self._skill_games = skill_games or {}
        # (글, 게임) → 그 글에 게임 이름(별칭 포함)이 있는지. 게임이 짐작인지 가리는 데 쓴다. 없으면 말한 게임은 늘 확실하다.
        self._game_named = game_named
        self._game_label = game_label or (lambda game: game)
        self._pending: dict[str, _PendingConfirm] = {}

    @property
    def tag_provider(self) -> TagProvider:
        """슬래시 콜백(core/slash.py)이 실행기와 같은 태그 제공자를 공유하기 위해 쓴다."""
        return self._tag_provider

    @property
    def services(self) -> Mapping[str, object]:
        """등록된 모든 공통/게임 서비스. 슬래시 콜백이 스킬별로 걸러 ToolContext에 싣는다."""
        return self._services

    @property
    def event_bus(self) -> EventBus:
        return self._event_bus

    @property
    def player_data(self) -> PlayerDataScanner | None:
        return self._player_data

    @property
    def scheduler(self) -> Scheduler | None:
        return self._scheduler

    @property
    def resolvers(self) -> ResolverRegistry:
        return self._resolvers

    @property
    def tables(self) -> TableStore | None:
        return self._tables

    @property
    def settings(self) -> SkillToggleProvider | None:
        """core/slash.py의 모달 콜백이 일반 _dispatch와 같은 "스킬 꺼짐" 검사를 하기 위해 쓴다."""
        return self._settings

    def _with_game(self, ctx: ToolContext, game: str) -> ToolContext:
        ctx = ctx.with_game_services(self._game_services)
        # 게임별 서비스 묶음을 모르는 설치(게임이 하나뿐인 시험 등)는 게임 이름만 정한다.
        return ctx.for_game(game) if game in self._game_services else replace(ctx, game=game)

    async def context_for_game(
        self, ctx: ToolContext, requested: str | None, *, spec: ToolSpec | SlashOnlySpec | None = None,
        skill_name: str | None = None,
    ) -> ToolContext:
        """실행기를 거치지 않는 경로(입력 창을 여는 슬래시 명령)의 게임 고르기: 요청한 게임 → 주 게임 → 기본 게임.
        게임별 서비스 묶음도 붙여 `ctx.for_game`으로 다른 게임으로 바꿀 수 있게 한다. 모르는 게임이면 UserFacingError.
        `spec`·`skill_name`을 주면 `invoke`처럼, 게임을 말하지 않았는데 고른 게임을 그 도구·스킬이 다루지 않으면 다루는
        게임으로 간다(2026-11-28 — Arcaea 로그인 창이 주 게임 CHUNITHM의 서비스로 로그인하려다 TypeError)."""
        if self._game_chooser is None:
            return ctx
        preferred = await self._preferred_game(ctx.player_id) if self._preferred_game is not None else None
        game = self._game_chooser(requested, preferred)
        games = self._games_of(spec, skill_name) if spec is not None else ()
        if games and game not in games and not requested:
            game = games[0]
        return self._with_game(ctx, game)

    def _games_of(self, spec: ToolSpec | SlashOnlySpec, skill_name: str | None) -> tuple[str, ...]:
        """도구가 다루는 게임: 도구의 `games` → 없으면 스킬 manifest의 `games`. 둘 다 없으면 게임을 가리지 않는다."""
        games = tuple(getattr(spec, "games", None) or ())
        if not games and skill_name is not None:
            games = tuple(self._skill_games.get(skill_name, ()))
        return games

    async def invoke(
        self,
        spec: ToolSpec | SlashOnlySpec,
        ctx: ToolContext,
        raw_args: dict[str, Any],
        *,
        skill_tags: list[str] | None = None,
        skill_tags_any: list[str] | None = None,
        skill_name: str | None = None,
        turn_table_ids: Collection[str] = (),
    ) -> ExecutionOutcome:
        """skill_tags/skill_tags_any는 이 도구가 속한 스킬 manifest의 조건이다.

        도구 자신의 tags/tags_any에 "더해지는" 조건이지만, 독립된 조건으로 더해진다:
        스킬 조건과 도구 조건을 각각 check_tags로 검사해 AND로 묶는다. 둘의
        tags_any를 하나의 리스트로 합쳐 한 번에 검사하지 않는다 — 합치면
        "스킬의 tags_any 중 하나라도 있으면 도구의 tags_any 요구는 건너뛴다"는
        식으로 요구가 약해져 버린다(예: 스킬이 tags_any=[A,B], 도구가
        tags_any=[C,D]일 때 플레이어가 A만 가져도 통과해 버리는 것은 잘못이다.
        (A 또는 B)와 (C 또는 D)를 모두 만족해야 한다).

        게임이 짐작이면(이번 메시지에 게임 이름이 없고 표에서 온 것도 아님) 그 게임에 곡·채보·폴더가 없을 때 그것이 있는
        다른 게임 **하나**로 다시 실행하고 `game_note`를 붙인다(2026-11-29 실기: 앞 대화가 마이마이라 츄니즘에만 있는
        폴더·곡을 마이마이에서 찾다 실패). 두 게임 이상에 있으면 넘어가지 않는다.
        """
        choice = _GameChoice()
        outcome = await self._invoke_once(
            spec, ctx, raw_args, skill_tags=skill_tags, skill_tags_any=skill_tags_any, skill_name=skill_name,
            turn_table_ids=turn_table_ids, choice=choice,
        )
        other = await self._other_game(spec, ctx, outcome, choice, skill_name)
        if other is None or choice.game is None:
            return outcome
        retried = await self._invoke_once(
            spec, ctx, {**raw_args, "game": other}, skill_tags=skill_tags, skill_tags_any=skill_tags_any,
            skill_name=skill_name, turn_table_ids=turn_table_ids, choice=_GameChoice(),
        )
        note = f"{self._game_label(choice.game)}에는 없어서 {self._game_label(other)} 기준으로 처리했다"
        logger.info("tool '%s': %s", spec.name, note)
        if retried.result is not None and retried.result.error is not None:
            # 그 게임에서도 막히면(기록 없음 등) 그 게임의 사정을 그대로 준다 — 찾는 것은 그 게임에 있다.
            retried.result.error = f"{retried.result.error} ({note})"
            return retried
        if retried.needs_confirm and retried.confirm_token in self._pending:
            self._pending[retried.confirm_token].game_note = note
        if retried.preview is not None:
            _add_game_note(retried.preview, note)
        if retried.result is not None:
            _add_game_note(retried.result, note)
        return retried

    async def _other_game(
        self, spec: ToolSpec | SlashOnlySpec, ctx: ToolContext, outcome: ExecutionOutcome, choice: _GameChoice,
        skill_name: str | None,
    ) -> str | None:
        """짐작한 게임에서 못 찾은 것(표준 인자 원문, 또는 도구가 알려 준 `found_in_games`)이 있는 다른 게임이 딱 하나면 그 게임."""
        if not choice.guessed or choice.game is None:
            return None
        games = [g for g in (self._games_of(spec, skill_name) or tuple(self._game_services)) if g != choice.game]
        found: list[str] = []
        if outcome.unresolved is not None:
            arg, raw = outcome.unresolved
            resolver_type = arg.ref_item or arg.py_type
            if not self._resolvers.is_registered(resolver_type):
                return None
            resolver = self._resolvers.get(resolver_type)
            for game in games:
                try:
                    await resolver.resolve(raw, self._with_game(ctx, game))
                except ResolutionError:
                    continue
                except Exception:
                    # 그 게임의 해석기가 없거나 고장 — 그 게임은 후보가 아니다(원래 오류는 원래 게임의 것을 그대로 둔다).
                    logger.warning("resolving %r in %s failed unexpectedly", raw, game, exc_info=True)
                    continue
                found.append(game)
        elif outcome.result is not None and outcome.result.error is not None:
            found = [g for g in outcome.result.found_in_games if g in games]
        return found[0] if len(found) == 1 else None

    async def _invoke_once(
        self,
        spec: ToolSpec | SlashOnlySpec,
        ctx: ToolContext,
        raw_args: dict[str, Any],
        *,
        skill_tags: list[str] | None,
        skill_tags_any: list[str] | None,
        skill_name: str | None,
        turn_table_ids: Collection[str],
        choice: _GameChoice,
    ) -> ExecutionOutcome:
        if (
            skill_name is not None
            and ctx.guild_id is not None
            and self._settings is not None
            and not await self._settings.is_skill_enabled(guild_id=ctx.guild_id, skill=skill_name)
        ):
            return ExecutionOutcome(result=ToolResult(error="모르는 명령이야"))

        tool_requirement = TagRequirement(tags=list(spec.tags), tags_any=list(spec.tags_any))
        skill_requirement = TagRequirement(
            tags=list(skill_tags or []), tags_any=list(skill_tags_any or [])
        )
        player_tags = set(ctx.tags)

        tool_ok = check_tags(tool_requirement, player_tags)
        skill_ok = check_tags(skill_requirement, player_tags)
        if not (tool_ok and skill_ok):
            missing = _missing_tags(tool_requirement, player_tags) | _missing_tags(
                skill_requirement, player_tags
            )
            lock = describe_lock(missing_tags=sorted(missing), tag_definitions=self._tag_definitions)
            if lock.visible and lock.message:
                return ExecutionOutcome(result=ToolResult(error=lock.message))
            return ExecutionOutcome(result=ToolResult(error="모르는 명령이야"))

        schema = build_arg_schema(spec.fn)
        fallback_note: str | None = None

        table_args: dict[str, Any] = {}  # 게임을 정하려고 이미 푼 TableRef 인자(아래 인자 해석에서 다시 풀지 않는다)
        if self._game_chooser is not None:
            # 도구가 `game` 인자를 받으면 사용자가 말한 게임이다. 없으면 받은 표의 게임 → 주 게임 → 기본 게임이다.
            requested = raw_args.get("game")
            try:
                table_game = self._table_game(spec, schema.args, ctx, raw_args, turn_table_ids, table_args)
                preferred = table_game
                if preferred is None and self._preferred_game is not None:
                    preferred = await self._preferred_game(ctx.player_id)
                game = self._game_chooser(requested if isinstance(requested, str) else None, preferred)
            except UserFacingError as exc:
                return ExecutionOutcome(result=ToolResult(error=str(exc)))
            choice.game = game
            if requested:
                # 모델이 넣은 게임이 이번 메시지에 없으면 앞 대화에서 짐작한 것이다(메시지를 모르면 확실한 것으로 본다).
                choice.guessed = bool(ctx.request_text) and self._game_named is not None and not self._game_named(
                    ctx.request_text, game
                )
            else:
                choice.guessed = table_game is None
            if table_game is not None and requested and choice.guessed and game != table_game:
                # 받은 표는 자기 게임을 안다 — 짐작한 게임보다 표의 게임이 맞다(2026-11-29 실기: 츄니즘 폴더 표에 game=마이마이로
                # 점수를 붙여 전부 "기록 없음"이 됐다). 이번 메시지에서 말한 게임이면 그대로 둔다.
                game, choice.game, choice.guessed = table_game, table_game, False
            games = self._games_of(spec, skill_name)
            if games and game not in games:
                if requested:
                    return ExecutionOutcome(result=ToolResult(error=f"이 기능은 {game}에서는 아직 지원하지 않아"))
                # 게임을 말하지 않았는데 주 게임이 이 스킬이 다루지 않는 게임이면, 스킬이 다루는 게임으로 간다.
                fallback_note = f"{game}는 이 기능이 아직 없어서 {games[0]} 기준으로 처리했다"
                game = games[0]
            ctx = self._with_game(ctx, game)

        resolved: dict[str, Any] = {}
        stale_input = False
        for arg in schema.args:
            # 모델이 선택 인자를 명시적 null로 넘기면 생략과 같다 — 해석기에 None을 넘기지 않는다.
            if arg.name not in raw_args or raw_args[arg.name] is None:
                if arg.required:
                    return ExecutionOutcome(result=ToolResult(error=f"필수 인자 '{arg.name}'가 없어"))
                resolved[arg.name] = arg.default
                continue

            raw_value = raw_args[arg.name]
            if arg.py_type is TableRef:
                try:
                    table_arg = table_args.get(arg.name) or resolve_table_arg(
                        raw_value,
                        store=self._tables,
                        player_id=ctx.player_id,
                        channel_id=ctx.channel_id,
                        needs=arg.table_needs,
                        mutates=spec.mutates,
                        turn_table_ids=turn_table_ids,
                        partial_row_hints=self._partial_row_hints,
                    )
                except TableError as exc:
                    return ExecutionOutcome(result=ToolResult(error=str(exc)))
                resolved[arg.name] = table_arg.table
                stale_input = stale_input or table_arg.stale
            elif arg.ref_item is not None:
                if not isinstance(raw_value, list):
                    return ExecutionOutcome(result=ToolResult(error=f"인자 '{arg.name}'는 목록이어야 해"))
                outcome = await self._resolve_ref_list(spec, ctx, arg, raw_value)
                if isinstance(outcome, ExecutionOutcome):
                    return outcome
                resolved[arg.name] = outcome
            elif arg.is_ref_type:
                # 세 경우를 구분한다. 어느 쪽이든 날것 예외를 호출자(슬래시/LLM 루프)에 흘려보내지 않는다.
                # 1) 해석기 미등록: get()/resolve()를 부르기 전에 확인해 바로 에러 결과로.
                # 2) ResolutionError: 해석기의 문서화된 실패(찾지 못함/후보 여럿) — 그대로 안내.
                # 3) 그 밖의 예외: 해석기 자신의 버그다. 1)과 섞여 사라지지 않도록 로그를 남긴다.
                if not self._resolvers.is_registered(arg.py_type):
                    return ExecutionOutcome(
                        result=ToolResult(error=f"{arg.py_type.__name__}에 등록된 해석기가 없다")
                    )
                resolver = self._resolvers.get(arg.py_type)
                try:
                    resolved[arg.name] = await resolver.resolve(raw_value, ctx)
                except ResolutionError as exc:
                    return ExecutionOutcome(result=ToolResult(error=str(exc)), unresolved=(arg, raw_value))
                except Exception as exc:
                    logger.exception(
                        "resolver for %s raised unexpectedly (tool '%s', arg '%s')",
                        arg.py_type.__name__,
                        spec.name,
                        arg.name,
                    )
                    return ExecutionOutcome(
                        result=ToolResult(error=f"인자 '{arg.name}' 해석 중 오류: {exc}")
                    )
            else:
                resolved[arg.name] = raw_value

        confirm_mode = getattr(spec, "confirm", "never")
        if confirm_mode == "always":
            return self._hold(spec, ctx, resolved)

        if confirm_mode == "bulk":
            # 먼저 dry_run=True로 불러 바뀔 건수(data["count"])만 받는다 — 이 호출은 아무것도
            # 쓰지 않는다(도구의 약속, @tool이 dry_run 인자를 강제한다). 2건 이상이면 확인을
            # 받고, 0~1건(또는 count가 없음)이면 확인 없이 바로 실제로 부른다.
            preview = await self._call(spec, ctx, {**resolved, DRY_RUN_PARAM: True})
            if preview.error is not None:
                return ExecutionOutcome(result=preview)
            if _bulk_count(preview) > 1:
                return self._hold(spec, ctx, resolved, preview=preview)

        result = await self._call(spec, ctx, resolved)
        if fallback_note is not None and result.error is None:
            _add_game_note(result, fallback_note)
        return ExecutionOutcome(result=result, stale_input=stale_input)

    async def _resolve_ref_list(
        self, spec: ToolSpec | SlashOnlySpec, ctx: ToolContext, arg: ArgSpec, raw_items: list[Any]
    ) -> list[Any] | ExecutionOutcome:
        """`list[표준 인자 타입]` 인자를 항목마다 해석한다. 실패하면 어느 항목인지 붙여 하나의 오류로 돌려준다
        (인자 하나짜리 해석과 같은 세 경우 구분)."""
        assert arg.ref_item is not None
        if not self._resolvers.is_registered(arg.ref_item):
            return ExecutionOutcome(result=ToolResult(error=f"{arg.ref_item.__name__}에 등록된 해석기가 없다"))
        resolver = self._resolvers.get(arg.ref_item)
        values: list[Any] = []
        for raw in raw_items:
            try:
                values.append(await resolver.resolve(raw, ctx))
            except ResolutionError as exc:
                return ExecutionOutcome(result=ToolResult(error=f"'{raw}': {exc}"), unresolved=(arg, raw))
            except Exception as exc:
                logger.exception(
                    "resolver for %s raised unexpectedly (tool '%s', arg '%s')",
                    arg.ref_item.__name__,
                    spec.name,
                    arg.name,
                )
                return ExecutionOutcome(result=ToolResult(error=f"인자 '{arg.name}'의 '{raw}' 해석 중 오류: {exc}"))
        return values

    def _hold(
        self,
        spec: ToolSpec | SlashOnlySpec,
        ctx: ToolContext,
        resolved: dict[str, Any],
        *,
        preview: ToolResult | None = None,
    ) -> ExecutionOutcome:
        """확인을 받을 때까지 실행을 미룬다. resolved에는 dry_run이 들어가지 않는다 —
        확인 뒤 confirm()이 그대로 실제 호출에 쓴다."""
        self._drop_expired_pending()
        token = str(uuid.uuid4())
        self._pending[token] = _PendingConfirm(
            spec=spec, ctx=ctx, resolved_args=resolved, requester_id=ctx.player_id, created_at=time.monotonic()
        )
        return ExecutionOutcome(result=None, needs_confirm=True, confirm_token=token, preview=preview)

    def _drop_expired_pending(self) -> None:
        cutoff = time.monotonic() - _CONFIRM_TTL_SECONDS
        for token in [t for t, pending in self._pending.items() if pending.created_at < cutoff]:
            del self._pending[token]

    async def confirm(self, confirm_token: str, *, confirmed: bool, player_id: str) -> ToolResult:
        """player_id는 버튼을 누른 플레이어다. 요청한 본인이 아니면 실행도 취소도 하지 않고,
        토큰도 소비하지 않는다(본인은 그대로 확인/취소할 수 있다)."""
        self._drop_expired_pending()
        pending = self._pending.get(confirm_token)
        if pending is None:
            return ToolResult(error="만료됐거나 모르는 확인 요청이야")
        if pending.requester_id != player_id:
            logger.warning(
                "confirm token for '%s' pressed by another player (requester=%s, presser=%s)",
                pending.spec.name,
                pending.requester_id,
                player_id,
            )
            return ToolResult(error="본인이 요청한 확인만 누를 수 있어")
        del self._pending[confirm_token]
        if not confirmed:
            return ToolResult(error="취소했어")
        result = await self._call(pending.spec, pending.ctx, pending.resolved_args)
        if pending.game_note is not None and result.error is None:
            _add_game_note(result, pending.game_note)
        return result

    def _table_game(
        self,
        spec: ToolSpec | SlashOnlySpec,
        args: list[ArgSpec],
        ctx: ToolContext,
        raw_args: dict[str, Any],
        turn_table_ids: Collection[str],
        resolved_out: dict[str, Any],
    ) -> str | None:
        """도구가 받은 표가 어느 게임 것인지. 표를 못 풀면(없는 id 등) None — 오류는 인자 해석 단계가 낸다.
        푼 표는 `resolved_out`에 담아 인자 해석이 다시 풀지 않게 한다."""
        for arg in args:
            if arg.py_type is not TableRef or arg.name not in raw_args or raw_args[arg.name] is None:
                continue
            try:
                resolved = resolve_table_arg(
                    raw_args[arg.name], store=self._tables, player_id=ctx.player_id, channel_id=ctx.channel_id,
                    needs=arg.table_needs, mutates=spec.mutates, turn_table_ids=turn_table_ids,
                    partial_row_hints=self._partial_row_hints,
                )
            except TableError:
                continue
            resolved_out[arg.name] = resolved
            if resolved.table.game:
                return resolved.table.game
        return None

    async def _call(
        self, spec: ToolSpec | SlashOnlySpec, ctx: ToolContext, resolved_args: dict[str, Any]
    ) -> ToolResult:
        try:
            result = await spec.fn(ctx, **resolved_args)
            # 표는 만든 도구가 불린 게임을 달고 다닌다 — 이어지는 도구(table_query 등)가 같은 게임으로 읽는다.
            if result.table is not None and not result.table.game:
                result.table = replace(result.table, game=ctx.game)
            return result
        except UserFacingError as exc:
            logger.warning("tool '%s' failed: %s", spec.name, exc)
            return ToolResult(error=str(exc))
        except Exception as exc:
            logger.exception("tool '%s' raised", spec.name)
            return ToolResult(error=f"실행하다가 오류가 났어: {exc}")
