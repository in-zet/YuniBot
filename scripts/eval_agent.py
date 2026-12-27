"""도구 선택(해석) 평가 명령. 운영과 같은 제공자·모델(.env의 LLM_PROVIDER·AGENT_MODEL 등)로 실제 LLM을 부르므로
키가 필요하고 비용이 든다. uv run pytest에는 수집되지 않는다.

운영과 같은 배선(core.bot.build_client)을 임시 DB로 띄워 실제 서비스·도구·표 보관소를 그대로 쓴다.
운영 DB(DB_PATH)는 건드리지 않는다. 곡 DB는 운영처럼 기동 때 받아 온다. 평가 플레이어는 CHUNITHM-NET에 접속하지 않고,
대신 시작할 때 지어낸 츄니즘·maimai 기록(곡 DB의 채보에 정해진 점수를 돌려 준다)과 폴더 "연습"을 받아 서버(`_EVAL_GUILD`) 안에서
묻는다 — 기록·폴더·서버가 없으면 베스트 → 그림, 폴더 → 분석, 서버 설정 같은 흐름이 앞 단계에서 끊겨 판정할 수 없다(2026-11-07 탐색).

두 묶음:
- examples: 스킬 `examples` 질문마다 그 스킬의 도구가 한 번이라도 불렸는지.
- scenarios: `scripts/eval_scenarios.py`의 시나리오마다 불린 도구와 사용자에게 보인 표의 출처(계보).

사용법:
    PYTHONPATH=.:third_party uv run python3 scripts/eval_agent.py                 # 둘 다
    PYTHONPATH=.:third_party uv run python3 scripts/eval_agent.py --suite scenarios --only 상수표 --repeat 3
"""
from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, cast

from chuni_penguin.types import ClearLamp, ComboLamp, Rank

from core.agent import AgentLoop, AgentTurnResult
from core.bot import YuniClient, build_client
from core.config import CoreConfig, load_config
from core.executor import ToolExecutor
from core.llm import LlmAdapter
from core.llm_claude import ClaudeLlmAdapter
from core.llm_gemini import GeminiLlmAdapter
from core.llm_pricing import estimate_cost_usd
from core.prompt import PromptAssembler
from core.registry import SkillRegistry
from core.registry_snapshot import build_snapshot
from core.response_assembly import assemble_response
from core.skill_loading import SkillLoadState
from core.tables import TableError, parse_table_arg
from core.tool_types import ToolContext, ToolResult
from scripts.eval_scenarios import SCENARIOS, Scenario
from services.common.players import PlayersService
from services.game.records import RecordsService
from services.game.songdb import SongDb
from services.game.sync_types import ChartPlay, ProfileSnapshot, SyncSnapshot
from services.game.talk import GAME_WORDS
from services.game.terms import TermsService

_EVAL_CHANNEL = "eval"
_EVAL_GUILD = "eval-guild"
_FIXTURE_FOLDER = "연습"
_FIXTURE_FOLDER_TITLES: list[str] = []
# 지어낸 기록의 점수를 이 순서로 돌려 준다 — SSS+부터 S 아래까지 랭크가 고루 섞이게.
_FIXTURE_SCORES = (1_009_400, 1_008_200, 1_007_600, 1_006_100, 1_004_200, 1_001_300, 996_500, 988_000, 979_000, 962_000)


# maimai 지어낸 기록: (달성률 ×10000, 콤보 램프)를 이 순서로 돌려 준다 — AP 보너스가 붙는 채보도 섞이게.
_MAIMAI_FIXTURE_PLAYS = (
    (1_006_000, "AP+"), (1_005_000, "AP"), (1_002_000, "FC+"), (996_000, "FC"),
    (991_000, ""), (982_000, "FC"), (971_000, ""), (945_000, ""),
)


@dataclass(slots=True, kw_only=True, frozen=True)
class EvalCase:
    skill_name: str
    question: str


@dataclass(slots=True, kw_only=True)
class TurnTrace:
    """한 턴에 불린 도구와 표 계보. 계보는 표 id → 그 표를 만들기까지 거친 도구 이름들."""

    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    lineage: dict[str, set[str]] = field(default_factory=dict)
    shown_table_ids: list[str] = field(default_factory=list)
    # 플레이어가 받는 글(유니의 말 + 붙는 표시물). `must_not_say` 판정에 쓴다.
    answer: str = ""
    # 답에 붙은 표시물이 있는지. `must_attach` 판정에 쓴다.
    attached: bool = False

    @property
    def tool_names(self) -> list[str]:
        return [name for name, _ in self.calls]


@dataclass(slots=True, kw_only=True)
class EvalReport:
    total: int = 0
    failures: int = 0
    numeric_violations: int = 0
    # 숫자 규칙 위반으로 답을 한 번 되돌려 다시 쓰게 한 턴 수(다시 쓴 뒤에도 남으면 numeric_violations에도 센다).
    numeric_retries: int = 0
    latencies_seconds: list[float] = field(default_factory=list)
    estimated_cost_usd: float = 0.0


def collect_eval_cases(registry: SkillRegistry) -> list[EvalCase]:
    """도구 선택 평가 대상. LLM이 부를 수 있는 도구가 하나도 없는 스킬(전부 slash_only,
    예: account-link)은 뺀다 — 그런 스킬의 examples는 애초에 도구 호출로 통과할 길이 없다."""
    cases: list[EvalCase] = []
    for skill in registry.enabled_skills():
        if not skill.code.tools:
            print(f"[스킵] {skill.manifest.name}: LLM 도구가 없다(슬래시 전용)")
            continue
        cases.extend(EvalCase(skill_name=skill.manifest.name, question=example) for example in skill.manifest.examples)
    return cases


def all_manifest_tags(registry: SkillRegistry) -> frozenset[str]:
    """평가용 가짜 플레이어에게 줄 태그. 등록된 스킬이 요구하는 태그를 모두 모아 쥐여 줘서
    (실제 서버엔 이 조합을 가진 사람이 없을 수 있지만) 태그 때문에 도구 자체가 안 보여 평가가
    뭉개지는 것을 막는다(각 스킬의 manifest.tags/tags_any)."""
    tags: set[str] = set()
    for skill in registry.enabled_skills():
        tags.update(skill.manifest.tags)
        tags.update(skill.manifest.tags_any)
    return frozenset(tags)


def judge_example(case: EvalCase, trace: TurnTrace) -> list[str]:
    """examples는 그 스킬 도구가 한 번이라도 불렸으면 통과다(낱말 트리거로 다른 스킬이 먼저 불릴 수 있다)."""
    if any(name.startswith(f"{case.skill_name}_") for name in trace.tool_names):
        return []
    return [f"{case.skill_name} 도구가 안 불렸다"]


def judge_scenario(scenario: Scenario, trace: TurnTrace) -> list[str]:
    problems: list[str] = []
    called = set(trace.tool_names)
    if scenario.must_call_any and not called & set(scenario.must_call_any):
        problems.append(f"{'/'.join(scenario.must_call_any)} 중 아무것도 안 불렸다")
    problems.extend(f"{name}이 안 불렸다" for name in scenario.must_call if name not in called)
    problems.extend(f"{name}이 불렸다" for name in scenario.must_not_call if name in called)
    for rules, wanted in ((scenario.must_args, True), (scenario.must_not_args, False)):
        for tool_name, arg, text in rules:
            values = [args.get(arg) for name, args in trace.calls if name == tool_name]
            joined = [" ".join(map(str, v)) if isinstance(v, list) else str(v or "") for v in values]
            if any(option in value for value in joined for option in text.split("|")) != wanted:
                problems.append(f"{tool_name}의 {arg}에 '{text}'가 {'없다' if wanted else '있다'}(받은 값: {values})")
    problems.extend(f"답에 '{text}'가 있다: {trace.answer[:200]!r}" for text in scenario.must_not_say if text in trace.answer)
    problems.extend(f"답에 '{text}'가 없다: {trace.answer[:200]!r}" for text in scenario.must_say if text not in trace.answer)
    if scenario.must_attach and not trace.attached:
        problems.append("표가 안 붙었다")
    if scenario.shown_from:
        if not trace.shown_table_ids:
            problems.append("보인 표가 없다")
        for table_id in trace.shown_table_ids:
            origin = trace.lineage.get(table_id, set())
            if not origin & set(scenario.shown_from):
                problems.append(f"보인 표 {table_id}의 출처 {sorted(origin)}에 {'/'.join(scenario.shown_from)}가 없다")
    return problems


def _input_table_ids(args: dict[str, Any]) -> list[str]:
    ids: list[str] = []
    for value in args.values():
        if isinstance(value, str):
            try:
                ids.append(parse_table_arg(value)[0])
            except TableError:
                continue
    return ids


class _TracingAgentLoop(AgentLoop):
    """불린 도구와 표 계보를 기록한다(평가 전용, core/agent.py는 안 바꾼다)."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.trace = TurnTrace()
        self._current: tuple[str, dict[str, Any]] | None = None

    async def _invoke(self, ctx: ToolContext, tool_name: str, args: dict[str, Any], **kwargs: Any) -> ToolResult:  # type: ignore[override]
        # 접두어 없이 부른 이름(`table_image`)은 코어가 실제로 실행할 도구 이름으로 적는다 — 판정은 실행된 도구를 본다.
        found = self._find_spec(tool_name)
        if found is not None and found[1] is not None:
            tool_name = f"{found[1]}_{found[0].name}"
        self._current = (tool_name, dict(args))
        self.trace.calls.append(self._current)
        return await super()._invoke(ctx, tool_name, args, **kwargs)

    def _keep_table(self, ctx: ToolContext, tool_result: ToolResult, turn: AgentTurnResult) -> ToolResult:
        kept = super()._keep_table(ctx, tool_result, turn)
        if self._current is not None and turn.last_table_id is not None and kept.error is None:
            name, args = self._current
            origin = {name}
            for source in _input_table_ids(args):
                origin |= self.trace.lineage.get(source, set())
            self.trace.lineage[turn.last_table_id] = origin
        return kept


def _fixture_play(title: str, difficulty: str, score: int) -> ChartPlay:
    combo = ComboLamp.all_justice if score >= 1_009_000 else ComboLamp.full_combo if score >= 1_007_500 else ComboLamp.none
    return ChartPlay(
        song_title=title, difficulty=difficulty, score=score, rank=str(Rank.from_score(score)),
        clear_lamp=str(ClearLamp.clear), combo_lamp=str(combo),
    )


async def seed_fixture(
    *, executor: ToolExecutor, loop: AgentLoop, player_id: str, tags: frozenset[str],
) -> int:
    """평가 플레이어에게 츄니즘 기록과 폴더를 준다. 상수 13.0~15.7 익스퍼트·마스터·울티마 채보를 하나 걸러 하나씩
    `_FIXTURE_SCORES`를 돌려 가며 기록하고(동기화와 같은 `save_sync` — 베스트·신곡 프레임은 서비스가 짠다),
    폴더 "연습"에 마스터 몇 개를 넣는다. 넣은 기록 수를 돌려준다."""
    songdb = cast("SongDb", executor.services["songdb"])
    records = cast("RecordsService", executor.services["records"])
    hits = sorted(
        songdb.find_songs(min_const=13.0, max_const=15.7, difficulty=("EXP", "MAS", "ULT")),
        key=lambda hit: (hit.song.title, hit.chart.difficulty),
    )
    plays = [
        _fixture_play(hit.song.title, hit.chart.difficulty, _FIXTURE_SCORES[i % len(_FIXTURE_SCORES)])
        for i, hit in enumerate(hits[::2])
    ]
    # 곡 별명 시나리오("칼레이도" → Kaleidoscope)가 기록을 찾게 — 운영에서 그 곡을 친 플레이어의 요청이었다(2026-11-29).
    if not any(play.song_title == "Kaleidoscope" and play.difficulty == "MAS" for play in plays):
        plays.append(_fixture_play("Kaleidoscope", "MAS", 1_006_116))
    ctx = ToolContext(player_id=player_id, tags=tags, services={}, event_bus=executor.event_bus)
    await records.save_sync(player_id, SyncSnapshot(profile=ProfileSnapshot(username="EVAL"), all_plays=plays), ctx)
    # SSS 아래 마스터 여섯 개 — "연습 폴더 랭크 분포"·"연습 폴더 SSS 목표"가 고를 거리가 있게.
    _FIXTURE_FOLDER_TITLES[:] = [play.song_title for play in plays if play.difficulty == "MAS" and play.score < 1_007_500][:6]
    await reset_fixture_folder(executor=executor, loop=loop, player_id=player_id, tags=tags)
    return len(plays)


async def reset_fixture_folder(*, executor: ToolExecutor, loop: AgentLoop, player_id: str, tags: frozenset[str]) -> None:
    """폴더 "연습"을 처음 채운 그대로 되돌린다. 폴더에서 빼는 시나리오가 있어 시도마다 부른다 — 안 그러면 앞 시도가
    비운 폴더로 다음 시도·다른 시나리오가 돈다(2026-11-29)."""
    folder_ctx = ToolContext(
        player_id=player_id, tags=tags, services={}, event_bus=executor.event_bus, guild_id=_EVAL_GUILD,
        tables=executor.tables, channel_id=_EVAL_CHANNEL,
    )
    invoke = loop._invoke  # pyright: ignore[reportPrivateUsage]
    await invoke(folder_ctx, "folders_delete_folder", {"name": "임시"})  # 다른 폴더로 옮겨 담는 시나리오가 쓴다
    await invoke(folder_ctx, "folders_save_folder", {"name": "임시"})
    await invoke(folder_ctx, "folders_delete_folder", {"name": _FIXTURE_FOLDER})  # 없으면 오류 — 괜찮다
    await invoke(folder_ctx, "folders_save_folder", {"name": _FIXTURE_FOLDER})
    for title in _FIXTURE_FOLDER_TITLES:
        result = await invoke(folder_ctx, "folders_add_to_folder", {"name": _FIXTURE_FOLDER, "chart": f"{title} MASTER"})
        if result.error is not None:
            print(f"[준비] 폴더에 '{title}'를 못 넣었다: {result.error}")


async def seed_maimai_fixture(*, executor: ToolExecutor, player_id: str, tags: frozenset[str]) -> int:
    """평가 플레이어에게 maimai 기록을 준다. 상수 12.0~14.9 마스터·리마스터 채보를 하나 걸러 하나씩
    `_MAIMAI_FIXTURE_PLAYS`를 돌려 가며 기록한다(`save_sync`). 넣은 기록 수를 돌려준다."""
    services = executor._game_services["maimai"]  # pyright: ignore[reportPrivateUsage]
    songdb = cast("SongDb", services["songdb"])
    records = cast("RecordsService", services["records"])
    terms = cast("TermsService", services["terms"])
    rank_scores = terms.rank_scores()
    hits = sorted(
        songdb.find_songs(min_const=12.0, max_const=14.9, difficulty=("MAS", "REM")),
        key=lambda hit: (hit.song.title, hit.chart.chart_type, hit.chart.difficulty),
    )
    plays: list[ChartPlay] = []
    for i, hit in enumerate(hits[::2]):
        score, lamp = _MAIMAI_FIXTURE_PLAYS[i % len(_MAIMAI_FIXTURE_PLAYS)]
        rank = max((value, name) for name, value in rank_scores.items() if value <= score)[1]
        plays.append(ChartPlay(
            song_title=hit.song.title, difficulty=hit.chart.difficulty, chart_type=hit.chart.chart_type,
            score=score, rank=rank, combo_lamp=lamp,
        ))
    ctx = ToolContext(player_id=player_id, tags=tags, services={}, event_bus=executor.event_bus, game="maimai")
    await records.save_sync(player_id, SyncSnapshot(profile=ProfileSnapshot(username="EVAL"), all_plays=plays), ctx)
    return len(plays)


# Arcaea 지어낸 기록: (점수, 클리어 램프, 콤보 램프)를 이 순서로 돌려 준다.
_ARCAEA_FIXTURE_PLAYS = (
    (10_001_000, "HARD CLEAR", "PURE MEMORY"), (9_960_000, "NORMAL CLEAR", "FULL RECALL"), (9_910_000, "HARD CLEAR", ""),
    (9_850_000, "NORMAL CLEAR", ""), (9_720_000, "EASY CLEAR", ""), (9_400_000, "TRACK LOST", ""),
)


async def seed_arcaea_fixture(*, executor: ToolExecutor, player_id: str, tags: frozenset[str]) -> int:
    """평가 플레이어에게 Arcaea 기록을 준다. 상수 9.0~11.5 채보를 하나 걸러 하나씩 기록한다. 곡 DB 캐시
    (`data/arcaea/songs.json`)가 없으면 0개다. 넣은 기록 수를 돌려준다."""
    services = executor._game_services.get("arcaea")  # pyright: ignore[reportPrivateUsage]
    if services is None:
        return 0
    songdb = cast("SongDb", services["songdb"])
    records = cast("RecordsService", services["records"])
    rank_scores = cast("TermsService", services["terms"]).rank_scores()
    hits = sorted(songdb.find_songs(min_const=9.0, max_const=11.5), key=lambda h: (h.song.title, h.chart.difficulty))
    plays: list[ChartPlay] = []
    for i, hit in enumerate(hits[::2]):
        score, clear, combo = _ARCAEA_FIXTURE_PLAYS[i % len(_ARCAEA_FIXTURE_PLAYS)]
        rank = max((value, name) for name, value in rank_scores.items() if value <= score)[1]
        plays.append(ChartPlay(song_title=hit.song.title, difficulty=hit.chart.difficulty, score=score, rank=rank,
                               clear_lamp=clear, combo_lamp=combo))
    ctx = ToolContext(player_id=player_id, tags=tags, services={}, event_bus=executor.event_bus, game="arcaea")
    profile = ProfileSnapshot(username="EVAL", total_plays=812)
    await records.save_sync(player_id, SyncSnapshot(profile=profile, all_plays=plays), ctx)
    return len(plays)


async def seed_play_counts(*, executor: ToolExecutor, conn: Any, player_id: str) -> None:
    """두 게임 기록의 채보마다 지어낸 플레이 횟수(1~12회)를 저장하고 "다 받음" 상태로 둔다 — "플카 5 이상" 같은 거르기가
    걸러질 거리가 있게. 수집(NET)은 평가에서 돌지 않는다."""
    now = "2026-11-28T00:00:00+00:00"
    for game, bundle in executor._game_services.items():  # pyright: ignore[reportPrivateUsage]
        records = cast("RecordsService", bundle["records"])
        store = cast("Any", bundle["play_counts"])
        songs: dict[tuple[str, str], dict[str, int]] = {}
        for i, row in enumerate(await records.all_pb_rows(player_id)):
            key = store.key_for(row.song_title, row.chart_type, row.difficulty)
            if key is not None:
                songs.setdefault(key, {})[row.difficulty] = i % 12 + 1
        await conn.executemany(
            "INSERT INTO play_counts (player_id, game, song_key, chart_type, counts_json, fetched_at) VALUES (?, ?, ?, ?, ?, ?)",
            [(player_id, game, key[0], key[1], json.dumps(counts), now) for key, counts in songs.items()],
        )
        if game == "arcaea":  # Arcaea는 해마다 쌓은 합이다(운영처럼 "2026년부터"가 나오게)
            await conn.executemany(
                "INSERT INTO play_counts_yearly (player_id, game, song_key, chart_type, year, counts_json, fetched_at) "
                "VALUES (?, ?, ?, ?, 2026, ?, ?)",
                [(player_id, game, key[0], key[1], json.dumps(counts), now) for key, counts in songs.items()],
            )
        await conn.execute(
            "INSERT INTO play_count_state (player_id, game, total_plays, newest_play_at, complete, updated_at) "
            "VALUES (?, ?, 100, NULL, 1, ?)", (player_id, game, now),
        )
    await conn.commit()


async def _run_turn(
    *, config: CoreConfig, llm: LlmAdapter, prompt: PromptAssembler, executor: ToolExecutor, client: YuniClient,
    registry: SkillRegistry, player_id: str, tags: frozenset[str], question: str, context: str = "",
) -> tuple[AgentTurnResult, TurnTrace, float]:
    loop = _TracingAgentLoop(
        llm=llm, executor=executor, prompt=prompt, model=config.agent_model, thinking_level=config.thinking_level,
        max_tool_calls=config.max_tool_calls_per_turn, max_tokens=config.max_tokens_per_turn, db=client.conn,
        registry_snapshot=build_snapshot(registry), game_words=GAME_WORDS,
    )
    ctx = ToolContext(
        player_id=player_id, tags=tags, services={}, event_bus=executor.event_bus,
        usage=cast("Any", executor.services["usage"]), tables=executor.tables, channel_id=_EVAL_CHANNEL,
        guild_id=_EVAL_GUILD,
    )
    state = SkillLoadState(mode=config.skill_loading_mode, known_skills={s.manifest.name for s in registry.enabled_skills()})
    started = time.monotonic()
    result = await loop.run(ctx=ctx, skill_state=state, user_text=question, prompt_context_snippets=[context] if context else [])
    elapsed = time.monotonic() - started
    trace = loop.trace
    trace.shown_table_ids = list(result.drawn_table_ids) or ([result.last_table_id] if result.last_table_id else [])
    return result, trace, elapsed


def _llm_for(config: CoreConfig) -> ClaudeLlmAdapter | GeminiLlmAdapter:
    if config.llm_provider == "claude":
        if not config.anthropic_api_key:
            raise SystemExit("ANTHROPIC_API_KEY가 없다")
        return ClaudeLlmAdapter(api_key=config.anthropic_api_key)
    if not config.gemini_api_key:
        raise SystemExit("GEMINI_API_KEY가 없다")
    return GeminiLlmAdapter(api_key=config.gemini_api_key, fallback_model=config.fallback_model or None)


async def _main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--suite", default="all", choices=["all", "examples", "scenarios"])
    parser.add_argument("--only", help="이 글자가 이름(시나리오)·질문(examples)에 든 것만")
    parser.add_argument("--repeat", type=int, default=1, help="같은 질문을 몇 번 돌릴지(답이 흔들리는지 보려면 2 이상)")
    parser.add_argument("--model", help="AGENT_MODEL 대신 쓸 모델(같은 제공자)")
    args = parser.parse_args()

    base = load_config()
    with tempfile.TemporaryDirectory(prefix="yuni_eval_") as tmp:
        config = replace(base, db_path=Path(tmp) / "eval.db", test_guild_id=None, agent_model=args.model or base.agent_model)
        await _run_all(args, config)


async def _run_all(args: argparse.Namespace, config: CoreConfig) -> None:
    client, registry, executor = await build_client(config)
    llm = _llm_for(config)
    prompt = PromptAssembler(
        rules_text=Path("prompts/rules.md").read_text(), persona_text=Path("prompts/persona.md").read_text(),
        registry=registry,
    )
    players = cast("PlayersService", executor.services["players"])
    player = await players.create_player()
    tags = all_manifest_tags(registry)

    jobs: list[tuple[str, str, str, EvalCase | Scenario]] = []
    if args.suite in ("all", "examples"):
        jobs += [("examples", c.skill_name, c.question, c) for c in collect_eval_cases(registry)]
    if args.suite in ("all", "scenarios"):
        jobs += [("scenarios", s.name, s.question, s) for s in SCENARIOS]
    if args.only:
        jobs = [job for job in jobs if args.only in job[1] or args.only in job[2]]

    reports: dict[str, EvalReport] = {"examples": EvalReport(), "scenarios": EvalReport()}
    try:
        # 준비가 실패해도 아래 finally가 DB 연결을 닫게 try 안에서 한다(안 닫으면 프로세스가 끝나지 않는다).
        seeding_loop = AgentLoop(
            llm=llm, executor=executor, prompt=prompt, model=config.agent_model, thinking_level=config.thinking_level,
            max_tool_calls=config.max_tool_calls_per_turn, max_tokens=config.max_tokens_per_turn, db=client.conn,
        )
        seeded = await seed_fixture(executor=executor, loop=seeding_loop, player_id=player.id, tags=tags)
        seeded_maimai = await seed_maimai_fixture(executor=executor, player_id=player.id, tags=tags)
        seeded_arcaea = await seed_arcaea_fixture(executor=executor, player_id=player.id, tags=tags)
        await seed_play_counts(executor=executor, conn=client.conn, player_id=player.id)
        print(
            f"모델 {config.llm_provider}/{config.agent_model} · 모드 {config.skill_loading_mode} · "
            f"지어낸 기록 츄니즘 {seeded}개 · maimai {seeded_maimai}개 · Arcaea {seeded_arcaea}개"
        )
        for suite, label, question, case in jobs:
            for attempt in range(args.repeat):
                await reset_fixture_folder(executor=executor, loop=seeding_loop, player_id=player.id, tags=tags)
                result, trace, elapsed = await _run_turn(
                    config=config, llm=llm, prompt=prompt, executor=executor, client=client, registry=registry,
                    player_id=player.id, tags=tags, question=question,
                    context=getattr(case, "context", ""),
                )
                report = reports[suite]
                report.total += 1
                report.latencies_seconds.append(elapsed)
                report.estimated_cost_usd += estimate_cost_usd(
                    config.agent_model, input_tokens=result.usage.input_tokens,
                    output_tokens=result.usage.output_tokens, cached_input_tokens=result.usage.cached_input_tokens,
                )
                assembled = assemble_response(result)
                # 플레이어가 받는 글 전부(유니의 말 + 붙는 표시물). `must_not_say`가 이걸 본다.
                trace.answer = "\n".join([assembled.text, *(d.content for d in assembled.displays if d.content)])
                trace.attached = bool(assembled.displays)
                problems = judge_example(case, trace) if isinstance(case, EvalCase) else judge_scenario(case, trace)
                if result.numeric_retried:
                    report.numeric_retries += 1
                if assembled.numeric_violation:
                    report.numeric_violations += 1
                    problems.append(f"숫자 규칙 위반 {sorted(assembled.unknown_numbers)} — 답: {assembled.text!r}")
                if problems:
                    report.failures += 1
                tag = "통과" if not problems else "실패"
                run = f" #{attempt + 1}" if args.repeat > 1 else ""
                print(f"[{tag}] {suite}/{label}{run} {elapsed:4.1f}s {question!r}", flush=True)
                print(f"        도구 {trace.tool_names}  보인 표 {[(t, sorted(trace.lineage.get(t, set()))) for t in trace.shown_table_ids]}")
                if result.numeric_retried:
                    print("        (숫자 규칙 위반으로 한 번 다시 썼다)")
                for problem in problems:
                    print(f"        - {problem}")
                if problems and not assembled.numeric_violation:
                    print(f"        답: {assembled.text[:300]!r}")
                await asyncio.sleep(1)
    finally:
        await llm.aclose()
        await client.close()

    for suite, report in reports.items():
        if not report.total:
            continue
        avg = sum(report.latencies_seconds) / len(report.latencies_seconds)
        print(
            f"[{suite}] 총 {report.total}건 | 실패 {report.failures} | 숫자 다시 쓰기 {report.numeric_retries} · 그래도 위반 {report.numeric_violations} | "
            f"평균 지연 {avg:.2f}s | 추정 비용 ${report.estimated_cost_usd:.4f}"
        )


if __name__ == "__main__":
    asyncio.run(_main())
