# services/game/records.py
from __future__ import annotations

import asyncio
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import TYPE_CHECKING

import aiosqlite
import msgspec

from core.db import transaction as db_transaction
from core.tool_types import DEFAULT_GAME, ToolContext
from services.common.players import PlayersService
from services.game.records_calc import (
    allowed_attacks,
    assign_session_date,
    average_rating,
    frame_changes,
    match_session_for_chart,
    overall_rating,
    remaining_to_target,
)
from services.game.registry import profile_for
from services.game.sync_types import ChartPlay, SyncSnapshot

if TYPE_CHECKING:
    from services.game.profile import GameProfile
    from services.game.songdb import SongDb

# records_pb.rating / records_sync_log.computed_rating은 TEXT NOT NULL이라 None을
# 그대로 넣을 수 없다 — 상수를 몰라 계산하지 못한 값은 이 표시로 남긴다.
_UNKNOWN_RATING = "계산 불가"
# 동기화 비교 데이터(diff)는 메모리에만 둔다(sync.md "구현 결정"). 한 요청 안에서 쓰고 버려지므로
# 이 이상 쌓일 일이 없다 — 넘치면 가장 오래된 것부터 지운다.
_DIFF_CACHE_LIMIT = 200
# 후보곡 추천 대역: 프레임 안 3~8위 레이팅 사이(양끝 포함). SSS를 냈을 때 그 정도 곡 레이팅이 되는
# 채보만 "닿을 만한" 후보로 본다(2026-10-19 사용자 결정).
_CANDIDATE_BAND_FIRST_RANK = 3
_CANDIDATE_BAND_LAST_RANK = 8

# (곡 제목, 채보 종류, 난이도 코드). 채보 종류가 없는 게임은 가운데가 ""이다.
type ChartKey = tuple[str, str, str]
_PB_KEYS_PER_QUERY = 400


def _rating_str(value: Decimal | None) -> str:
    return str(value) if value is not None else _UNKNOWN_RATING


def _rating_from_str(value: str | None) -> Decimal | None:
    """_rating_str의 반대 방향. "계산 불가"(또는 숫자로 읽을 수 없는 값)는 None이다 —
    Decimal("계산 불가")를 그대로 만들면 InvalidOperation이 터진다."""
    if value is None or value == _UNKNOWN_RATING:
        return None
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def _key_of(play: ChartPlay) -> ChartKey:
    return (play.song_title, play.chart_type, play.difficulty)


def _row_key(row: PbRow) -> ChartKey:
    return (row.song_title, row.chart_type, row.difficulty)


@dataclass(slots=True, kw_only=True, frozen=True)
class SessionInfo:
    id: str
    play_date: str  # ISO 날짜
    estimated: bool


@dataclass(slots=True, kw_only=True, frozen=True)
class ChartUpdate:
    song_title: str
    difficulty: str
    chart_type: str = ""
    old_score: int | None
    new_score: int
    old_rank: str | None
    new_rank: str
    old_rating: Decimal | None
    new_rating: Decimal | None
    session_id: str
    estimated_session: bool
    entered_frame: bool
    # 콤보 램프(FULL COMBO·ALL JUSTICE·AJC, 없으면 NONE). 옛 세션 상태에는 없어서 None/빈 값으로 읽힌다.
    old_combo_lamp: str | None = None
    new_combo_lamp: str = ""


@dataclass(slots=True, kw_only=True, frozen=True)
class LampChange:
    """점수는 그대로인데 콤보 램프만 오른 채보(점수가 오른 채보는 `ChartUpdate`에 램프가 같이 있다)."""

    song_title: str
    difficulty: str
    chart_type: str = ""
    old_combo_lamp: str
    new_combo_lamp: str
    session_id: str | None


@dataclass(slots=True, kw_only=True, frozen=True)
class UnchangedPlay:
    song_title: str
    difficulty: str
    chart_type: str = ""
    play_count: int
    current_score: int
    session_id: str


@dataclass(slots=True, kw_only=True, frozen=True)
class FrameExit:
    song_title: str
    difficulty: str
    chart_type: str = ""
    old_rating: Decimal | None


@dataclass(slots=True, kw_only=True, frozen=True)
class SyncDiff:
    sync_id: str
    sessions: list[SessionInfo]
    chart_updates: list[ChartUpdate]
    unchanged_plays: list[UnchangedPlay]
    frame_exits: list[FrameExit]
    previous_computed_rating: Decimal | None
    previous_best30_average: Decimal | None
    previous_new20_average: Decimal | None
    # 이번 동기화에서 램프만 오른 채보. 세션 누적에는 넣지 않는다(리포트가 쓰지 않는다).
    lamp_changes: list[LampChange] = field(default_factory=list)
    previous_total_plays: int | None = None


@dataclass(slots=True, kw_only=True, frozen=True)
class SessionState:
    """한 세션(날짜)에 지금까지 누적된 비교 데이터. 같은 날 다시 동기화하면 이 위에 더해, 리포트가
    그날 하루치를 보여 준다. `previous_*`는 그 세션을 처음 건드리기 직전 동기화의 값이다."""

    previous_computed_rating: Decimal | None
    previous_best30_average: Decimal | None
    previous_new20_average: Decimal | None
    chart_updates: list[ChartUpdate]
    unchanged_plays: list[UnchangedPlay]
    frame_exits: list[FrameExit]
    previous_total_plays: int | None = None


@dataclass(slots=True, kw_only=True)
class SyncResult:
    sync_id: str
    is_first_sync: bool
    has_new_plays: bool
    # 상수를 모르는 채보가 하나라도 있으면 None("계산 불가")이다.
    computed_rating: Decimal | None
    best30_average: Decimal | None
    new20_average: Decimal | None
    displayed_rating: Decimal | None
    rating_mismatch: bool
    overpower_value: float | None
    overpower_percentage: float | None


@dataclass(slots=True, kw_only=True, frozen=True)
class PbRow:
    song_title: str
    difficulty: str
    chart_type: str = ""
    score: int
    rank: str
    clear_lamp: str
    combo_lamp: str
    chain_lamp: str
    const: float | None
    rating: Decimal | None
    session_id: str | None
    updated_at: str
    dx_score: int | None = None


@dataclass(slots=True, kw_only=True, frozen=True)
class PlayerProfile:
    """동기화 때 저장한 프로필 값. 값이 없으면 None. 그림은 주소만 저장한다(받아 캐시하는 쪽은 그릴 때)."""

    level: int | None
    reincarnation_stars: int | None
    character_image_url: str | None
    character_frame_url: str | None
    updated_at: str
    username: str | None = None  # 그 게임 NET의 플레이어 이름


@dataclass(slots=True, kw_only=True, frozen=True)
class SyncLogSummary:
    nickname: str | None
    computed_rating: Decimal | None
    best30_average: Decimal | None  # 지금 시점 records_pb 기준(latest_sync_summary 참고)
    new20_average: Decimal | None  # 지금 시점 records_pb 기준
    last_synced_at: str
    total_plays: int | None = None  # 그 동기화 때의 전체 크레딧(Arcaea는 쌓은 플레이 수). 모르면 None


@dataclass(slots=True, kw_only=True, frozen=True)
class RatingDeltas:
    """최근 두 동기화 시점의 세 지표(records_sync_log 스냅샷). 변화량은 부르는 쪽이 뺀다."""

    computed_rating: Decimal | None
    best30_average: Decimal | None
    new20_average: Decimal | None
    has_previous: bool  # 직전 동기화가 있었나(없으면 previous_*는 전부 None)
    previous_computed_rating: Decimal | None
    previous_best30_average: Decimal | None
    previous_new20_average: Decimal | None
    # 동기화 때의 전체 플레이 수(크레딧, Arcaea는 쌓은 플레이 수). 모르거나 열이 생기기 전 행이면 None.
    total_plays: int | None = None
    previous_total_plays: int | None = None


@dataclass(slots=True, kw_only=True, frozen=True)
class CandidateHit:
    song_title: str
    difficulty: str
    chart_type: str = ""
    const: float
    upside: Decimal  # 기준 점수를 냈을 때 곡 레이팅 − 프레임 최저 레이팅
    current_score: int  # 안 쳤으면 0
    remaining_score: int | None  # SSS 기준, 노트 수 없으면 None


@dataclass(slots=True, kw_only=True, frozen=True)
class FrameMetrics:
    """전체 레이팅과 두 프레임 평균(`latest_sync_summary`와 같은 계산)."""

    computed_rating: Decimal | None
    best30_average: Decimal | None
    new20_average: Decimal | None


@dataclass(slots=True, kw_only=True, frozen=True)
class WhatIfChart:
    song_title: str
    difficulty: str
    chart_type: str = ""
    current_score: int | None  # 기록이 없으면 None
    assumed_score: int
    assumed_lamp: str | None  # 가정한 콤보 램프(없으면 None)
    applied: bool  # 가정이 기록을 바꿨나(점수가 오르거나 램프가 좋아졌나)
    frame: str | None  # 가정한 뒤 들어간 프레임("best"/"new"), 밖이면 None


@dataclass(slots=True, kw_only=True, frozen=True)
class WhatIfResult:
    best: list[PbRow]  # 가정을 반영한 베스트 프레임(레이팅 내림차순)
    new: list[PbRow]
    assumed_keys: frozenset[ChartKey]  # 가정으로 바뀐 채보. 이 채보의 랭크는 비어 있다(부르는 쪽이 점수로 채운다).
    charts: list[WhatIfChart]
    before: FrameMetrics
    after: FrameMetrics


@dataclass(slots=True, kw_only=True, frozen=True)
class AsOfFrames:
    """이전 버전 기준 레이팅표(`frames_as_of`). 기록·상수·레이팅 공식은 지금 것이고 베스트·신곡 구분만 그 버전 기준이다."""
    best: list[PbRow]
    new: list[PbRow]
    metrics: FrameMetrics  # 그 버전 기준
    current: FrameMetrics  # 지금 기준
    excluded: int  # 그때 없던 곡(또는 수록 버전을 모르는 곡)이라 뺀 기록 수


def _frame_sort_key(row: PbRow) -> tuple[bool, Decimal, str, str, str]:
    # 레이팅 내림차순. 레이팅을 모르는 채보는 맨 뒤로, 동점은 제목·채보 종류·난이도 순으로 고정한다.
    return (row.rating is None, -(row.rating or Decimal(0)), row.song_title, row.chart_type, row.difficulty)


def _frame_floor(frame: list[PbRow], size: int) -> Decimal:
    """프레임 최저 레이팅. 프레임이 아직 다 안 찼으면 어떤 채보든 그대로 들어가므로 0이다."""
    known = [r.rating for r in frame if r.rating is not None]
    if len(frame) < size or not known:
        return Decimal("0.00")
    return min(known)


def _candidate_band(frame: list[PbRow]) -> tuple[Decimal, Decimal] | None:
    """프레임 3~8위 레이팅의 (하한, 상한). 프레임이 8곡에 못 미치면 있는 곳까지만 쓰고, 3곡도
    없으면 대역을 못 잡아 None이다. `frame`은 레이팅 내림차순이다(`_frames`)."""
    ratings = [r.rating for r in frame if r.rating is not None]
    band = ratings[_CANDIDATE_BAND_FIRST_RANK - 1 : _CANDIDATE_BAND_LAST_RANK]
    if not band:
        return None
    return min(band), max(band)


def _known_min(ratings: list[Decimal | None]) -> Decimal | None:
    known = [r for r in ratings if r is not None]
    return min(known) if known else None


def _merge_plays(snapshot: SyncSnapshot, chart_codes: tuple[str, ...]) -> dict[ChartKey, ChartPlay]:
    """베스트·신곡·전체 기록을 (제목, 채보 종류, 난이도)로 합친다. 같은 채보가 여러 목록에 있으면
    점수가 높은 쪽을 쓴다. 점수가 같으면 전체 기록 쪽을 쓴다 — CHUNITHM 베스트30·신곡20(ratingDetail)
    페이지에는 램프 이미지가 아예 없어 파서가 FAILED/NONE을 기본값으로 채우므로, 램프는 전체 PB 페이지 것이
    맞다(2026-10-21: 이걸 몰라 베스트·신곡 50곡의 램프가 전부 틀렸다)."""
    merged: dict[ChartKey, ChartPlay] = {}
    for play in (*(snapshot.best or ()), *(snapshot.new or ())):
        key = _key_of(play)
        existing = merged.get(key)
        if existing is None or play.score > existing.score:
            merged[key] = play
    for code in chart_codes:
        for play in snapshot.all_plays:
            if play.difficulty != code:
                continue
            key = _key_of(play)
            existing = merged.get(key)
            if existing is None or play.score >= existing.score:
                merged[key] = play
    return merged


def _better_lamp(old: str, new: str, order: Mapping[str, int]) -> str:
    return new if order.get(new, 0) > order.get(old, 0) else old


def _as_aware(value: datetime) -> datetime:
    # 어댑터는 achieved_at을 Asia/Tokyo로 붙여 준다. 혹시 naive면 이 기계의 로컬 시각으로 본다.
    return value if value.tzinfo is not None else value.astimezone()


class RecordsService:
    """기록 스냅샷, 베스트, 세션 id, 레이팅 계산과 NET 표시 레이팅 대조."""

    def __init__(
        self,
        *,
        conn: aiosqlite.Connection,
        songdb: SongDb,
        players: PlayersService,
        game: str = DEFAULT_GAME,
        profile: GameProfile | None = None,
    ) -> None:
        self._game = game
        self._profile = profile if profile is not None else profile_for(game)
        self._conn = conn
        self._songdb = songdb
        self._players = players
        self._diff_cache: dict[str, SyncDiff] = {}
        # 같은 플레이어의 save_sync를 직렬화한다 — 여러 await 지점을 거치는 쓰기 묶음이라,
        # 같은 플레이어의 동기화가(중복 클릭 등으로) 겹치면 공유 커넥션의 같은 트랜잭션
        # 위에서 한쪽의 rollback이 다른 쪽의 커밋 안 된 쓰기까지 지울 수 있다.
        self._sync_locks: dict[str, asyncio.Lock] = {}

    async def save_sync(self, player_id: str, snapshot: SyncSnapshot, ctx: ToolContext) -> SyncResult:
        """동기화 결과를 저장한다. 같은 플레이어의 동시 호출은 직렬화된다(아래 참고)."""
        lock = self._sync_locks.setdefault(player_id, asyncio.Lock())
        # 같은 플레이어끼리는 위 락으로, 다른 플레이어의 커밋·롤백과는 연결 잠금으로 막는다.
        async with lock, db_transaction(self._conn):
            return await self._save_sync_locked(player_id, snapshot, ctx)

    async def _save_sync_locked(self, player_id: str, snapshot: SyncSnapshot, ctx: ToolContext) -> SyncResult:
        """동기화 결과를 저장한다. 베스트30·신곡20·전체 PB를 records_pb에 합쳐 넣고
        (점수가 오른 채보만 행 전체를 바꾼다), 첫 동기화가 아니면 직전 상태와 비교한
        diff를 계산해 메모리 캐시에 둔다(sync_diff로 읽는다, sync.md "구현 결정").

        첫 동기화는 기준점만 만든다 — 세션도 diff도 만들지 않는다(리포트를 내지 않는다).
        세션 날짜는 동기화 시각이 아니라 최근 플레이 이력의 achieved_at(NET이
        붙여 주는 +09:00 벽시계)으로 정한다."""
        cursor = await self._conn.execute(
            "SELECT synced_at, computed_rating, best30_average_snapshot, new20_average_snapshot, total_plays "
            "FROM records_sync_log WHERE player_id = ? AND game = ? ORDER BY synced_at DESC LIMIT 1",
            (player_id, self._game),
        )
        previous_log = await cursor.fetchone()
        is_first_sync = previous_log is None

        sync_id = str(uuid.uuid4())
        synced_at = datetime.now(UTC)
        merged = _merge_plays(snapshot, self._profile.chart_codes)
        self._songdb.adopt_played_titles(key[0] for key in merged)
        # NET이 베스트/신곡 목록을 주면 그걸 믿고, 안 주면 전체 기록으로 프레임을 직접 짠다.
        best_plays, new_plays = (
            (snapshot.best, snapshot.new)
            if snapshot.best is not None and snapshot.new is not None
            else self._derive_frames(merged)
        )

        # "베스트 평균"(통과 기준)은 베스트30과 신곡20을 각각 따로 평균한 값이다 — 둘을
        # 합쳐 50으로 나눈 전체 레이팅과는 다른 숫자다. 평균을 공식대로(30곡/20곡 가중)
        # 다시 합치면 이미 저장본으로 검산된 computed_rating과 정확히 같아야 한다.
        best30_ratings = [self._rating_of(play) for play in best_plays]
        new20_ratings = [self._rating_of(play) for play in new_plays]
        # 베스트30/신곡20 평균은 넷째 자리에서 버린다(average_rating 기본값, 사용자 확인 2026-10-18 —
        # records_calc.average_rating 참고). 전체 레이팅은 프로필의 규칙을 따른다.
        best30_average = average_rating(best30_ratings)
        new20_average = average_rating(new20_ratings)
        computed_rating = self._overall(best30_ratings, new20_ratings)

        displayed_rating = snapshot.profile.displayed_rating
        # 계산 불가(None)인데 표시값이 있으면 대조할 수 없으므로 불일치로 남긴다. NET이 실제로
        # 보여주는 자리수보다 computed_rating이 더 정밀하므로(CHUNITHM은 넷째 자리까지 유지), 그 자리에서
        # 버려 맞춰 비교한다 — 그대로 비교하면 셋째·넷째 자리 때문에 거의 항상 어긋난 것처럼 보인다.
        comparable_computed = (
            computed_rating.quantize(Decimal(1).scaleb(-self._profile.displayed_places), rounding=ROUND_DOWN)
            if computed_rating is not None
            else None
        )
        rating_mismatch = displayed_rating is not None and comparable_computed != displayed_rating

        overpower_value = snapshot.profile.overpower_value
        overpower_percentage = snapshot.profile.overpower_percentage

        diff: SyncDiff | None = None
        has_new_plays = False
        try:
            if previous_log is None:
                for play in merged.values():
                    await self._upsert_pb(player_id, play, session_id=None, synced_at=synced_at)
            else:
                diff, has_new_plays = await self._apply_with_diff(
                    player_id, snapshot, merged, (best_plays, new_plays), sync_id=sync_id, synced_at=synced_at,
                    previous_log=previous_log,
                )

            await self._refresh_stored_ratings(player_id)

            await self._conn.execute(
                "INSERT INTO records_sync_log (id, player_id, game, synced_at, nickname, "
                "displayed_rating, computed_rating, rating_mismatch, is_first_sync, "
                "overpower_value, overpower_percentage, best30_average_snapshot, new20_average_snapshot, total_plays) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    sync_id, player_id, self._game, synced_at.isoformat(), snapshot.profile.username,
                    str(displayed_rating) if displayed_rating is not None else None,
                    _rating_str(computed_rating), int(rating_mismatch), int(is_first_sync),
                    overpower_value, overpower_percentage,
                    # 첫 동기화도 남긴다 — 다음 동기화가 비교할 기준점이다.
                    _rating_str(best30_average), _rating_str(new20_average), snapshot.profile.total_plays,
                ),
            )
            # 플레이어당 최신 한 줄만 둔다(이력 없음).
            await self._conn.execute(
                "INSERT INTO records_profile (player_id, game, level, reincarnation_stars, "
                "character_image_url, character_frame_url, updated_at, username) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(player_id, game) DO UPDATE SET level = excluded.level, "
                "reincarnation_stars = excluded.reincarnation_stars, "
                "character_image_url = excluded.character_image_url, "
                "character_frame_url = excluded.character_frame_url, updated_at = excluded.updated_at, "
                "username = excluded.username",
                (
                    player_id, self._game, snapshot.profile.level, snapshot.profile.reincarnation_stars,
                    snapshot.profile.character_image_url, snapshot.profile.character_frame_url,
                    synced_at.isoformat(), snapshot.profile.username or None,
                ),
            )
            await self._conn.commit()
        except BaseException:
            # 부분 저장을 남기지 않는다 — PB·세션·로그는 한 단위로 들어가거나 하나도 안 들어간다.
            await self._conn.rollback()
            raise

        if is_first_sync:
            await self._players.set_status_tag(player_id, self._profile.synced_tag, source="records:first_sync")

        if diff is not None:
            self._diff_cache[sync_id] = diff
            while len(self._diff_cache) > _DIFF_CACHE_LIMIT:
                self._diff_cache.pop(next(iter(self._diff_cache)))

        return SyncResult(
            sync_id=sync_id,
            is_first_sync=is_first_sync,
            has_new_plays=has_new_plays,
            computed_rating=computed_rating,
            best30_average=best30_average,
            new20_average=new20_average,
            displayed_rating=displayed_rating,
            rating_mismatch=rating_mismatch,
            overpower_value=overpower_value,
            overpower_percentage=overpower_percentage,
        )

    async def _apply_with_diff(
        self,
        player_id: str,
        snapshot: SyncSnapshot,
        merged: dict[ChartKey, ChartPlay],
        frame_plays: tuple[list[ChartPlay], list[ChartPlay]],
        *,
        sync_id: str,
        synced_at: datetime,
        previous_log: aiosqlite.Row,
    ) -> tuple[SyncDiff, bool]:
        """첫 동기화가 아닐 때: PB를 합쳐 넣으면서 직전 상태와의 비교 데이터를 만든다.
        (diff, 새 플레이가 있었나)를 돌려준다. 커밋은 부르는 쪽(save_sync)이 한다."""
        previous_synced_at = datetime.fromisoformat(previous_log["synced_at"])
        # 1) 직전 동기화 이후의 최근 플레이만 "이번에 새로 생긴 플레이"로 본다.
        recent_times: dict[ChartKey, list[datetime]] = {}
        recent_scores: dict[ChartKey, list[int]] = {}
        for recent in snapshot.recent:
            if recent.achieved_at is None:
                continue
            achieved_at = _as_aware(recent.achieved_at)
            if achieved_at <= previous_synced_at:
                continue
            key = _key_of(recent)
            recent_times.setdefault(key, []).append(achieved_at)
            recent_scores.setdefault(key, []).append(recent.score)

        # 2) 새 플레이의 세션 날짜(새벽 4시 경계)마다 세션을 만든다(이미 있으면 그대로 쓴다).
        sessions: dict[date, SessionInfo] = {}
        for play_date in sorted({assign_session_date(t) for times in recent_times.values() for t in times}):
            sessions[play_date] = await self._get_or_create_session(player_id, play_date, estimated=False)
        sessions_by_date = {d: s.id for d, s in sessions.items()}
        latest_session_id = sessions[max(sessions)].id if sessions else None
        # match_session_for_chart는 achieved_at의 달력 날짜(.date())로 세션을 찾는다. 새벽 4시
        # 경계를 반영하려면 각 시각을 "그 플레이의 세션 날짜 자정"으로 바꿔 넘긴다 — 순서는
        # 그대로 보존되므로(경계 배정은 단조) "가장 늦은 플레이"도 그대로다.
        recent_by_session_day = {
            key: [datetime.combine(assign_session_date(t), time()) for t in times]
            for key, times in recent_times.items()
        }

        # 3) 동기화 적용 전 records_pb로 "이전 프레임"을 다시 계산한다.
        previous_rows = await self.all_pb_rows(player_id)
        previous_by_key = {_row_key(r): r for r in previous_rows}
        previous_best, previous_new = self._frames(previous_rows)
        previous_frame = {_row_key(r) for r in (*previous_best, *previous_new)}
        best_plays, new_plays = frame_plays
        current_frame = {_key_of(play) for play in (*best_plays, *new_plays)}
        entered, exited = frame_changes(previous_frame, current_frame)

        # 4) 채보별로 갱신 여부를 판단해 저장하고 ChartUpdate를 모은다.
        chart_updates: list[ChartUpdate] = []
        lamp_changes: list[LampChange] = []
        improved_keys: set[ChartKey] = set()
        for key, pb in merged.items():
            existing = previous_by_key.get(key)
            if existing is not None and pb.score <= existing.score:
                if pb.score == existing.score:
                    raised = await self._raise_lamps(player_id, existing, pb)
                    if raised is not None:
                        lamp_session, _ = match_session_for_chart(
                            key, recent_by_session_day, sessions_by_date, latest_session_id
                        )
                        lamp_changes.append(
                            LampChange(
                                song_title=key[0], chart_type=key[1], difficulty=key[2],
                                old_combo_lamp=raised[0], new_combo_lamp=raised[1], session_id=lamp_session,
                            )
                        )
                continue
            improved_keys.add(key)
            # 처음 보는 채보(old_score=None)도 이미 있던 채보의 갱신과 똑같이 다룬다 — 최근 이력에서
            # 못 찾으면 가장 늦은 세션에 estimated로 붙는다.
            session_id, estimated = match_session_for_chart(
                key, recent_by_session_day, sessions_by_date, latest_session_id
            )
            if session_id is None:
                # 플레이 없이 PB가 오를 수는 없지만, 생기면 오늘(로컬) 날짜 세션을 추정으로 붙인다.
                today = assign_session_date(datetime.now())  # noqa: DTZ005 - 로컬 벽시계 기준이 맞다
                info = await self._get_or_create_session(player_id, today, estimated=True)
                sessions[today] = info
                sessions_by_date[today] = info.id
                latest_session_id = info.id
                session_id, estimated = info.id, True

            _, rating = await self._upsert_pb(player_id, pb, session_id=session_id, synced_at=synced_at)
            chart_updates.append(
                ChartUpdate(
                    song_title=key[0],
                    chart_type=key[1],
                    difficulty=key[2],
                    old_score=existing.score if existing is not None else None,
                    new_score=pb.score,
                    old_rank=existing.rank if existing is not None else None,
                    new_rank=pb.rank,
                    old_rating=existing.rating if existing is not None else None,
                    new_rating=rating,
                    session_id=session_id,
                    estimated_session=estimated,
                    entered_frame=key in entered,
                    old_combo_lamp=existing.combo_lamp if existing is not None else None,
                    new_combo_lamp=pb.combo_lamp,
                )
            )

        # 5) 플레이했지만 최고 기록을 못 넘긴 채보(goals.md의 "미갱신").
        unchanged_plays: list[UnchangedPlay] = []
        for key in sorted(recent_times):
            if key in improved_keys:
                continue
            known_scores = [
                *([previous_by_key[key].score] if key in previous_by_key else []),
                *([merged[key].score] if key in merged else []),
            ]
            session_id, _ = match_session_for_chart(key, recent_by_session_day, sessions_by_date, latest_session_id)
            assert session_id is not None  # 최근 이력에 있는 채보는 그 날짜 세션이 반드시 있다
            unchanged_plays.append(
                UnchangedPlay(
                    song_title=key[0],
                    chart_type=key[1],
                    difficulty=key[2],
                    play_count=len(recent_times[key]),
                    current_score=max(known_scores) if known_scores else max(recent_scores[key]),
                    session_id=session_id,
                )
            )

        # 이탈 오탐 거르기: "이전 프레임"은 records_pb를 다시 정렬해 만든 것이라, 레이팅이 같은
        # 채보 사이의 순서가 NET의 실제 동점 처리와 다를 수 있다. 그래서 저장된 레이팅이
        # 이번 프레임(NET이 준 베스트/신곡 목록)의 최저 레이팅보다 엄격히 낮을 때만
        # 진짜 이탈로 본다. 같거나 높으면 정렬 차이로 생긴 오탐으로 보고 뺀다. 진입은
        # 이번 프레임을 그대로 믿으므로 손대지 않는다.
        best_floor = _known_min([self._rating_of(play) for play in best_plays])
        new_floor = _known_min([self._rating_of(play) for play in new_plays])
        frame_exits: list[FrameExit] = []
        for key in sorted(exited):
            old_rating = previous_by_key[key].rating
            floor = new_floor if self._songdb.is_new_for(key[0]) else best_floor
            if old_rating is not None and floor is not None and old_rating >= floor:
                continue
            frame_exits.append(FrameExit(song_title=key[0], chart_type=key[1], difficulty=key[2], old_rating=old_rating))
        accumulated = await self._accumulate_session_states(
            sessions,
            SessionState(
                # 직전 동기화가 남긴 값 그대로다(`rating_deltas`와 같은 출처).
                previous_computed_rating=_rating_from_str(previous_log["computed_rating"]),
                previous_best30_average=_rating_from_str(previous_log["best30_average_snapshot"]),
                previous_new20_average=_rating_from_str(previous_log["new20_average_snapshot"]),
                previous_total_plays=previous_log["total_plays"],
                chart_updates=chart_updates,
                unchanged_plays=unchanged_plays,
                frame_exits=frame_exits,
            ),
        )
        diff = SyncDiff(
            sync_id=sync_id,
            sessions=[sessions[d] for d in sorted(sessions)],
            chart_updates=accumulated.chart_updates,
            unchanged_plays=accumulated.unchanged_plays,
            frame_exits=accumulated.frame_exits,
            previous_computed_rating=accumulated.previous_computed_rating,
            previous_best30_average=accumulated.previous_best30_average,
            previous_new20_average=accumulated.previous_new20_average,
            previous_total_plays=accumulated.previous_total_plays,
            lamp_changes=lamp_changes,
        )
        # "새 플레이가 있었다"의 정의는 여기 한 곳뿐이다: 직전 동기화 이후 최근 이력에 새 항목이
        # 있거나, 최근 이력엔 아직 안 보여도 PB가 실제로 올랐다(크레딧 직후 동기화하면 최근
        # 이력 반영이 늦을 수 있다 — PB가 오른 것 자체가 플레이가 있었다는 증거다).
        return diff, bool(recent_times) or bool(chart_updates)

    async def _accumulate_session_states(self, sessions: dict[date, SessionInfo], this_sync: SessionState) -> SessionState:
        """이번 동기화가 건드린 세션마다, 앞서 저장된 그날의 누적 데이터 위에 이번 것을 더해 다시 저장하고,
        리포트가 쓸 합친 값을 돌려준다. 같은 날 두 번째 동기화부터는 하루치가 한 리포트로 나온다.
        프레임 이탈은 세션에 매이지 않아 가장 늦은 세션에 붙인다. 건드린 세션이 없으면 이번 것 그대로다."""
        if not sessions:
            return this_sync
        latest_date = max(sessions)
        parts: list[SessionState] = []
        first_previous: SessionState | None = None
        for play_date in sorted(sessions):
            session = sessions[play_date]
            part = replace(
                this_sync,
                chart_updates=[u for u in this_sync.chart_updates if u.session_id == session.id],
                unchanged_plays=[u for u in this_sync.unchanged_plays if u.session_id == session.id],
                frame_exits=this_sync.frame_exits if play_date == latest_date else [],
            )
            prior = await self._load_session_state(session.id)
            merged = merge_session_state(prior, part) if prior is not None else part
            await self._save_session_state(session.id, merged)
            if first_previous is None:
                first_previous = merged
            parts.append(merged)
        assert first_previous is not None
        return SessionState(
            previous_computed_rating=first_previous.previous_computed_rating,
            previous_best30_average=first_previous.previous_best30_average,
            previous_new20_average=first_previous.previous_new20_average,
            previous_total_plays=first_previous.previous_total_plays,
            chart_updates=sorted(
                (u for part in parts for u in part.chart_updates),
                key=lambda u: (u.new_rating is None, -(u.new_rating or Decimal(0)), u.song_title, u.chart_type, u.difficulty),
            ),
            unchanged_plays=[u for part in parts for u in part.unchanged_plays],
            frame_exits=[x for part in parts for x in part.frame_exits],
        )

    async def _load_session_state(self, session_id: str) -> SessionState | None:
        cursor = await self._conn.execute(
            "SELECT state FROM records_session_state WHERE session_id = ?", (session_id,)
        )
        row = await cursor.fetchone()
        return msgspec.json.decode(row["state"], type=SessionState) if row is not None else None

    async def _save_session_state(self, session_id: str, state: SessionState) -> None:
        await self._conn.execute(
            "INSERT INTO records_session_state (session_id, state, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(session_id) DO UPDATE SET state = excluded.state, updated_at = excluded.updated_at",
            (session_id, msgspec.json.encode(state).decode(), datetime.now(UTC).isoformat()),
        )

    async def sync_diff(self, sync_id: str) -> SyncDiff | None:
        """save_sync가 만든 비교 데이터. 첫 동기화였거나 캐시에서 밀려났으면(재시작 포함) None."""
        return self._diff_cache.get(sync_id)

    async def latest_overpower(self, player_id: str) -> tuple[float | None, float | None] | None:
        """최신 동기화 로그의 (오버파워 값, 퍼센트). CHUNITHM-NET 표시값 그대로다(goals.md "구현 결정").
        동기화한 적이 없으면 None, 있지만 값이 없으면 (None, None)."""
        cursor = await self._conn.execute(
            "SELECT overpower_value, overpower_percentage FROM records_sync_log "
            "WHERE player_id = ? AND game = ? ORDER BY synced_at DESC LIMIT 1",
            (player_id, self._game),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return row["overpower_value"], row["overpower_percentage"]

    async def latest_sync_summary(self, player_id: str) -> SyncLogSummary | None:
        """최신 동기화 로그의 닉네임·시각과, 전체 레이팅·베스트30/신곡20 평균.

        세 값은 로그에 열을 늘리지 않고 **지금 시점** records_pb를 레이팅 내림차순으로
        다시 훑어 계산한다 — 그래서 "그 동기화 시점"이 아니라 "지금" 값이다(동기화 사이에
        records_pb가 바뀌는 길은 save_sync뿐이라 보통은 같다)."""
        cursor = await self._conn.execute(
            "SELECT nickname, computed_rating, synced_at, total_plays FROM records_sync_log "
            "WHERE player_id = ? AND game = ? ORDER BY synced_at DESC LIMIT 1",
            (player_id, self._game),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        metrics = self._metrics(*self._frames(await self.all_pb_rows(player_id)))
        # 전체 레이팅도 두 평균처럼 지금 시점이다 — 로그의 값은 동기화 때 얼어 있어, 곡 DB 상수가 바뀌거나
        # 버전이 바뀌어 신곡 프레임이 비어도 그대로이기 때문이다(2026-10-22).
        return SyncLogSummary(
            nickname=row["nickname"],
            computed_rating=metrics.computed_rating,
            best30_average=metrics.best30_average,
            new20_average=metrics.new20_average,
            last_synced_at=row["synced_at"],
            total_plays=row["total_plays"],
        )

    async def rating_deltas(self, player_id: str) -> RatingDeltas | None:
        """가장 최근 두 동기화 로그의 레이팅·베스트30 평균·신곡20 평균(동기화 시점 스냅샷).
        동기화한 적이 없으면 None. 한 번뿐이면 has_previous=False이고 previous_*는 None이다.
        "계산 불가"(와 스냅샷 열이 생기기 전 행의 NULL)는 None으로 돌려준다."""
        cursor = await self._conn.execute(
            "SELECT computed_rating, best30_average_snapshot, new20_average_snapshot, total_plays FROM records_sync_log "
            "WHERE player_id = ? AND game = ? ORDER BY synced_at DESC LIMIT 2",
            (player_id, self._game),
        )
        rows = list(await cursor.fetchall())
        if not rows:
            return None
        latest = rows[0]
        previous = rows[1] if len(rows) > 1 else None
        return RatingDeltas(
            computed_rating=_rating_from_str(latest["computed_rating"]),
            best30_average=_rating_from_str(latest["best30_average_snapshot"]),
            new20_average=_rating_from_str(latest["new20_average_snapshot"]),
            has_previous=previous is not None,
            previous_computed_rating=_rating_from_str(previous["computed_rating"]) if previous else None,
            previous_best30_average=_rating_from_str(previous["best30_average_snapshot"]) if previous else None,
            previous_new20_average=_rating_from_str(previous["new20_average_snapshot"]) if previous else None,
            total_plays=latest["total_plays"],
            previous_total_plays=previous["total_plays"] if previous else None,
        )

    async def pb_row(
        self, player_id: str, *, song_title: str, difficulty: str, chart_type: str = ""
    ) -> PbRow | None:
        cursor = await self._conn.execute(
            f"SELECT {_PB_COLUMNS} FROM records_pb "
            "WHERE player_id = ? AND game = ? AND song_title = ? AND chart_type = ? AND difficulty = ?",
            (player_id, self._game, song_title, chart_type, difficulty),
        )
        row = await cursor.fetchone()
        return self._current(_pb_row_from(row)) if row is not None else None

    async def pb_rows_for[K: tuple[str, ...]](self, player_id: str, keys: Sequence[K]) -> dict[K, PbRow]:
        """주어진 채보들의 PB를 한 번에 가져온다(기록 없는 채보는 결과에 없다). 키는 (제목, 난이도)이거나
        채보 종류까지 든 (제목, 채보 종류, 난이도)이고, 결과는 넘긴 키 모양 그대로 매긴다. 변수 개수 상한을
        넘지 않게 키를 나눠 묻는다."""
        full_of = {key: key if len(key) == 3 else (key[0], "", key[1]) for key in dict.fromkeys(keys)}
        keys_by_full: dict[ChartKey, list[K]] = {}
        for key, full in full_of.items():
            keys_by_full.setdefault(full, []).append(key)
        found: dict[K, PbRow] = {}
        unique = list(keys_by_full)
        for start in range(0, len(unique), _PB_KEYS_PER_QUERY):
            chunk = unique[start : start + _PB_KEYS_PER_QUERY]
            triples = ", ".join("(?, ?, ?)" for _ in chunk)
            cursor = await self._conn.execute(
                f"SELECT {_PB_COLUMNS} FROM records_pb "
                f"WHERE player_id = ? AND game = ? AND (song_title, chart_type, difficulty) IN (VALUES {triples})",
                (player_id, self._game, *(value for key in chunk for value in key)),
            )
            for row in await cursor.fetchall():
                pb = self._current(_pb_row_from(row))
                for key in keys_by_full[_row_key(pb)]:
                    found[key] = pb
        return found

    async def all_pb_rows(self, player_id: str) -> list[PbRow]:
        """그 플레이어의 모든 PB(제목·채보 종류·난이도 순). 레이팅 순 정렬은 부르는 쪽이 한다."""
        cursor = await self._conn.execute(
            f"SELECT {_PB_COLUMNS} FROM records_pb "
            "WHERE player_id = ? AND game = ? ORDER BY song_title, chart_type, difficulty",
            (player_id, self._game),
        )
        return [self._current(_pb_row_from(row)) for row in await cursor.fetchall()]

    async def adopt_played_titles(self) -> None:
        """기동 때: 기록에 있는 곡 제목을 곡 DB에 알려 준다(`SongDb.adopt_played_titles`). 동기화 때는 save_sync가 알린다."""
        cursor = await self._conn.execute(
            "SELECT DISTINCT song_title FROM records_pb WHERE game = ?", (self._game,)
        )
        self._songdb.adopt_played_titles(row["song_title"] for row in await cursor.fetchall())

    async def current_frames(self, player_id: str) -> tuple[list[PbRow], list[PbRow]]:
        """지금 시점 (베스트30, 신곡20). 제목 순이 아니라 프레임 순(레이팅 내림차순)이다 —
        latest_sync_summary/candidates가 쓰는 _frames와 같은 계산이라 숫자가 어긋나지 않는다."""
        return self._frames(await self.all_pb_rows(player_id))

    async def frames_as_of(self, player_id: str, version: str) -> AsOfFrames:
        """이전 버전 기준 (베스트, 신곡) 프레임. 지금 기록·상수·레이팅 공식으로 계산하되 곡을 그 버전 기준으로
        신곡·구곡으로 나누고, 그때 없던 곡은 뺀다(2026-11-21). 나중에 추가된 채보는 자료가 없어 못 뺀다."""
        rows = await self.all_pb_rows(player_id)
        best, new = self._frames(rows, as_of=version)
        excluded = sum(1 for r in rows if self._songdb.is_new_as_of(r.song_title, version) is None)
        return AsOfFrames(
            best=best, new=new, metrics=self._metrics(best, new), current=self._metrics(*self._frames(rows)),
            excluded=excluded,
        )

    async def what_if(
        self, player_id: str, assumed: Sequence[tuple[ChartKey, int, str | None]]
    ) -> WhatIfResult:
        """채보마다 (점수, 콤보 램프)를 냈다고 치고 프레임과 전체 레이팅을 다시 계산한다. 아무것도 저장하지 않는다.
        PB처럼 점수와 램프는 각각 좋은 쪽만 남는다 — 지금보다 낮은 가정은 반영되지 않는다. 같은 채보를 여러 번 주면
        차례로 겹쳐 반영한다."""
        rows = await self.all_pb_rows(player_id)
        by_key = {_row_key(r): r for r in rows}
        merged = dict(by_key)
        lamp_order = self._profile.combo_lamp_order
        for key, score, lamp in assumed:
            title, chart_type, difficulty = key
            base = merged.get(key)
            best_score = max(score, base.score) if base is not None else score
            base_lamp = base.combo_lamp if base is not None else ""
            best_lamp = lamp if lamp and lamp_order.get(lamp, 0) > lamp_order.get(base_lamp, 0) else base_lamp
            if base is not None and best_score == base.score and best_lamp == base_lamp:
                continue
            const = self._songdb.const_for(title, difficulty, chart_type)
            merged[key] = PbRow(
                song_title=title, chart_type=chart_type, difficulty=difficulty, score=best_score,
                rank=base.rank if base is not None and best_score == base.score else "",
                clear_lamp=base.clear_lamp if base is not None else "", combo_lamp=best_lamp,
                chain_lamp=base.chain_lamp if base is not None else "", const=const,
                rating=self._profile.song_rating(
                    best_score, const, best_lamp,
                    # 가정한 점수는 클리어한 것으로 본다(점수가 그대로면 원래 클리어 램프).
                    clear_lamp=base.clear_lamp if base is not None and best_score == base.score else None,
                ),
                session_id=None, updated_at="",
            )
        best, new = self._frames(list(merged.values()))
        frame_of = {_row_key(r): "best" for r in best} | {_row_key(r): "new" for r in new}
        changed = frozenset(key for key, row in merged.items() if by_key.get(key) is not row)
        charts = [
            WhatIfChart(
                song_title=key[0], chart_type=key[1], difficulty=key[2],
                current_score=by_key[key].score if key in by_key else None,
                assumed_score=score, assumed_lamp=lamp or None, applied=key in changed, frame=frame_of.get(key),
            )
            for key, score, lamp in assumed
        ]
        return WhatIfResult(
            best=best, new=new, assumed_keys=changed, charts=charts,
            before=self._metrics(*self._frames(rows)), after=self._metrics(best, new),
        )

    def _metrics(self, best: list[PbRow], new: list[PbRow]) -> FrameMetrics:
        return FrameMetrics(
            computed_rating=self._overall([r.rating for r in best], [r.rating for r in new]),
            best30_average=average_rating([r.rating for r in best]),
            new20_average=average_rating([r.rating for r in new]),
        )

    async def candidates(
        self, player_id: str, *, min_const: float | None, max_const: float | None, count: int,
        charts: Collection[tuple[str, str, str]] | None = None,
    ) -> list[CandidateHit]:
        """레이팅을 올릴 후보곡. 상수 범위 안에서 지금 프레임(베스트30/신곡20, records_pb
        기준) 밖에 있는 채보 중, 기준 점수(프로필의 candidate_target_score: CHUNITHM SSS, maimai
        SSS+)를 냈을 때의 곡 레이팅이 그 채보가 속할 프레임의 3~8위 레이팅 사이(`_candidate_band`)인
        것만, 그 점수를 냈을 때 프레임 최저점을 얼마나 넘는지 내림차순으로 count개까지 돌려준다.
        상승폭이 0 이하인 채보는 뺀다. 안 친 채보는 현재 점수 0으로 본다. charts를 주면 그 (곡, 채보 종류, 난이도)
        채보 안에서만 고른다(다른 도구가 거른 표를 받을 때, 2026-11-07)."""
        rows = await self.all_pb_rows(player_id)
        best, new = self._frames(rows)
        frame_keys = {_row_key(r) for r in (*best, *new)}
        best_floor = _frame_floor(best, self._profile.best_frame_size)
        new_floor = _frame_floor(new, self._profile.new_frame_size)
        best_band = _candidate_band(best)
        new_band = _candidate_band(new)
        rows_by_key = {_row_key(r): r for r in rows}
        low = min_const if min_const is not None else 0.0
        high = max_const if max_const is not None else 99.0

        hits: list[CandidateHit] = []
        for code in self._profile.chart_codes:
            for hit in self._songdb.find_by_const(min_const=low, max_const=high, difficulty=code):
                key = (hit.song.title, hit.chart.chart_type, code)
                const = hit.chart.const
                if key in frame_keys or const is None or (charts is not None and key not in charts):
                    continue
                is_new = self._songdb.is_new_for(hit.song.title)
                floor = new_floor if is_new else best_floor
                band = new_band if is_new else best_band
                # 기준 점수(CHUNITHM SSS, maimai SSS+)를 냈을 때의 곡 레이팅. CHUNITHM은 상수 + 2.00이다.
                target_rating = self._profile.chart_rating(self._profile.candidate_target_score, const)
                if target_rating is None or band is None:
                    continue
                upside = target_rating - floor
                if upside <= 0 or not band[0] <= target_rating <= band[1]:
                    continue
                current_score = rows_by_key[key].score if key in rows_by_key else 0
                remaining = remaining_to_target(
                    hit.chart.note_count, current_score, self._profile.candidate_target_score
                )
                hits.append(
                    CandidateHit(
                        song_title=hit.song.title,
                        difficulty=code,
                        chart_type=hit.chart.chart_type,
                        const=const,
                        upside=upside,
                        current_score=current_score,
                        remaining_score=remaining[0] if remaining is not None else None,
                    )
                )
        hits.sort(key=lambda h: (-h.upside, -h.const, h.song_title, h.chart_type, h.difficulty))
        return hits[:count]

    async def best_score(
        self, player_id: str, *, song_title: str, difficulty: str, chart_type: str = ""
    ) -> int | None:
        cursor = await self._conn.execute(
            "SELECT score FROM records_pb "
            "WHERE player_id = ? AND game = ? AND song_title = ? AND chart_type = ? AND difficulty = ?",
            (player_id, self._game, song_title, chart_type, difficulty),
        )
        row = await cursor.fetchone()
        return row["score"] if row is not None else None

    async def new_frame_floor(self, player_id: str) -> Decimal:
        """지금 신곡20 프레임의 최저 레이팅(`_frame_floor`와 같은 규칙 — 20곡을 아직 못
        채웠으면 0.00). `updates`가 새로 들어온 곡이 이 프레임에 들어올 상수대인지
        `candidate_upside(const, floor)`로 판정할 때 쓴다(`candidates()`의 new_floor와 같은
        계산이라 숫자가 어긋나지 않는다)."""
        _, new = self._frames(await self.all_pb_rows(player_id))
        return _frame_floor(new, self._profile.new_frame_size)

    async def player_profile(self, player_id: str) -> PlayerProfile | None:
        """마지막 동기화 때 저장한 레벨·환생 별·캐릭터 그림 주소·NET 이름. 동기화한 적 없으면 None."""
        cursor = await self._conn.execute(
            "SELECT level, reincarnation_stars, character_image_url, character_frame_url, updated_at, username "
            "FROM records_profile WHERE player_id = ? AND game = ?",
            (player_id, self._game),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return PlayerProfile(
            level=row["level"],
            reincarnation_stars=row["reincarnation_stars"],
            character_image_url=row["character_image_url"],
            character_frame_url=row["character_frame_url"],
            updated_at=row["updated_at"],
            username=row["username"],
        )

    async def last_sync_at(self, player_id: str) -> str | None:
        cursor = await self._conn.execute(
            "SELECT synced_at FROM records_sync_log WHERE player_id = ? AND game = ? "
            "ORDER BY synced_at DESC LIMIT 1",
            (player_id, self._game),
        )
        row = await cursor.fetchone()
        return row["synced_at"] if row is not None else None

    async def latest_session(self, player_id: str) -> SessionInfo | None:
        """가장 최근 플레이 세션(날짜 기준). `arcade`의 `record_visit`이
        날짜를 안 받았을 때 기본값("최근 세션")을 정하는 데 쓴다."""
        cursor = await self._conn.execute(
            "SELECT id, play_date, estimated FROM records_sessions WHERE player_id = ? AND game = ? "
            "ORDER BY play_date DESC LIMIT 1",
            (player_id, self._game),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return SessionInfo(id=row["id"], play_date=row["play_date"], estimated=bool(row["estimated"]))

    @staticmethod
    def allowed_attacks(note_count: int | None, target_score: int) -> Decimal | None:
        """chunithm-border 스킬이 쓰는 순수 계산 패스스루(services/game/records_calc.py)."""
        return allowed_attacks(note_count, target_score)

    @staticmethod
    def remaining_to_target(
        note_count: int | None, current_score: int, target_score: int
    ) -> tuple[int, Decimal] | None:
        return remaining_to_target(note_count, current_score, target_score)

    def _rating_of(self, play: ChartPlay) -> Decimal | None:
        const = self._songdb.const_for(play.song_title, play.difficulty, play.chart_type)
        return self._profile.song_rating(play.score, const, play.combo_lamp, clear_lamp=play.clear_lamp)

    def _overall(self, best: Sequence[Decimal | None], new: Sequence[Decimal | None]) -> Decimal | None:
        """전체 레이팅. 합산·나눗셈·자리수는 게임 프로필의 규칙이다."""
        return overall_rating(
            best, new,
            best_size=self._profile.best_frame_size, new_size=self._profile.new_frame_size,
            divisor=self._profile.rating_divisor, places=self._profile.overall_places,
            double_top=self._profile.best_double_count,
        )

    def _derive_frames(self, merged: dict[ChartKey, ChartPlay]) -> tuple[list[ChartPlay], list[ChartPlay]]:
        """NET이 베스트/신곡 목록을 주지 않을 때, 전체 기록으로 (베스트, 신곡) 프레임을 짠다. 규칙은 저장된
        기록으로 프레임을 짜는 `_frames`와 같다."""
        rows = [
            PbRow(
                song_title=play.song_title, chart_type=play.chart_type, difficulty=play.difficulty,
                score=play.score, rank=play.rank, clear_lamp=play.clear_lamp, combo_lamp=play.combo_lamp,
                chain_lamp=play.chain_lamp, const=self._songdb.const_for(play.song_title, play.difficulty, play.chart_type),
                rating=self._rating_of(play), session_id=None, updated_at="",
            )
            for play in merged.values()
        ]
        best, new = self._frames(rows)
        return [merged[_row_key(r)] for r in best], [merged[_row_key(r)] for r in new]

    def _current(self, row: PbRow) -> PbRow:
        """저장된 PB 행의 상수·곡 레이팅을 지금 곡 DB 상수로 다시 계산한 행. 저장값은 동기화 때의 상수라서,
        Chunimaru 갱신으로 상수가 바뀌면 곡 DB와 어긋난다(2026-10-22 HERA 15.0→15.1). 점수는 저장된 그대로다.
        곡 DB가 상수를 모르면 저장값을 쓴다."""
        const = self._songdb.const_for(row.song_title, row.difficulty, row.chart_type)
        if const is None:
            return row
        return replace(row, const=const, rating=self._profile.song_rating(row.score, const, row.combo_lamp, clear_lamp=row.clear_lamp))

    async def _refresh_stored_ratings(self, player_id: str) -> None:
        """저장된 상수·곡 레이팅을 지금 곡 DB 기준으로 맞춘다. `_upsert_pb`는 점수가 오른 채보만 쓰므로,
        점수가 그대로인 채보의 상수가 바뀌어도 저장값은 옛것으로 남는다. 읽을 때 `_current`가 다시 계산하니
        숫자는 어긋나지 않고, 이 갱신은 저장값을 정직하게 두려는 것이다. 커밋은 부르는 쪽이 한다."""
        cursor = await self._conn.execute(
            "SELECT song_title, chart_type, difficulty, score, combo_lamp, const, rating FROM records_pb "
            "WHERE player_id = ? AND game = ?",
            (player_id, self._game),
        )
        for row in await cursor.fetchall():
            const = self._songdb.const_for(row["song_title"], row["difficulty"], row["chart_type"])
            if const is None:
                continue
            rating = _rating_str(self._profile.song_rating(row["score"], const, row["combo_lamp"]))
            if row["const"] == const and row["rating"] == rating:
                continue
            await self._conn.execute(
                "UPDATE records_pb SET const = ?, rating = ? "
                "WHERE player_id = ? AND game = ? AND song_title = ? AND chart_type = ? AND difficulty = ?",
                (const, rating, player_id, self._game, row["song_title"], row["chart_type"], row["difficulty"]),
            )

    def _frames(self, rows: list[PbRow], *, as_of: str | None = None) -> tuple[list[PbRow], list[PbRow]]:
        """records_pb 행들로 (베스트30, 신곡20) 프레임을 다시 계산한다. 신곡 여부는
        songdb.is_new_for로 판정한다. as_of(버전 이름)를 주면 그 버전 기준으로 판정하고(`is_new_as_of`)
        그때 없던 곡은 뺀다."""
        best: list[PbRow] = []
        new: list[PbRow] = []
        for row in sorted(rows, key=_frame_sort_key):
            is_new = (
                self._songdb.is_new_for(row.song_title) if as_of is None
                else self._songdb.is_new_as_of(row.song_title, as_of)
            )
            if is_new is None:
                continue
            if is_new:
                if len(new) < self._profile.new_frame_size:
                    new.append(row)
            elif len(best) < self._profile.best_frame_size:
                best.append(row)
        return best, new

    async def _upsert_pb(
        self, player_id: str, play: ChartPlay, *, session_id: str | None, synced_at: datetime
    ) -> tuple[float | None, Decimal | None]:
        """PB 한 행을 넣는다. 점수가 실제로 올랐을 때만 행 전체(점수·랭크·램프·상수·레이팅·
        세션·시각)를 한 단위로 바꾼다 — "이 기록을 언제 세웠나"(session_id/updated_at)는
        세션·리포트 스킬이 쓰는 정보다. (상수, 레이팅)을 돌려준다."""
        const = self._songdb.const_for(play.song_title, play.difficulty, play.chart_type)
        rating = self._profile.song_rating(play.score, const, play.combo_lamp)
        await self._conn.execute(
            "INSERT INTO records_pb (player_id, game, song_title, chart_type, difficulty, score, rank, "
            "clear_lamp, combo_lamp, chain_lamp, dx_score, const, rating, session_id, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (player_id, game, song_title, chart_type, difficulty) DO UPDATE SET "
            "score = excluded.score, rank = excluded.rank, clear_lamp = excluded.clear_lamp, "
            "combo_lamp = excluded.combo_lamp, chain_lamp = excluded.chain_lamp, dx_score = excluded.dx_score, "
            "const = excluded.const, rating = excluded.rating, session_id = excluded.session_id, "
            "updated_at = excluded.updated_at "
            "WHERE excluded.score > records_pb.score",
            (
                player_id, self._game, play.song_title, play.chart_type, play.difficulty, play.score, play.rank,
                play.clear_lamp, play.combo_lamp, play.chain_lamp, play.dx_score,
                const, _rating_str(rating), session_id, synced_at.isoformat(),
            ),
        )
        return const, rating

    async def _raise_lamps(self, player_id: str, existing: PbRow, play: ChartPlay) -> tuple[str, str] | None:
        """점수가 같은 채보의 램프와 DX 스코어를 더 좋은 쪽으로만 고친다(내리지 않는다). 점수·세션·시각은
        그대로다. 예전에 램프 없이 저장된 행(위 `_merge_plays`의 옛 버그)을 다음 동기화가 고친다.
        콤보 램프가 올랐으면 (이전, 이후)를 돌려준다."""
        profile = self._profile
        clear = _better_lamp(existing.clear_lamp, play.clear_lamp, profile.clear_lamp_order)
        combo = _better_lamp(existing.combo_lamp, play.combo_lamp, profile.combo_lamp_order)
        chain = _better_lamp(existing.chain_lamp, play.chain_lamp, profile.chain_lamp_order)
        dx_score = max(filter(None, (existing.dx_score, play.dx_score)), default=None)
        if (clear, combo, chain, dx_score) == (
            existing.clear_lamp, existing.combo_lamp, existing.chain_lamp, existing.dx_score
        ):
            return None
        await self._conn.execute(
            "UPDATE records_pb SET clear_lamp = ?, combo_lamp = ?, chain_lamp = ?, dx_score = ? "
            "WHERE player_id = ? AND game = ? AND song_title = ? AND chart_type = ? AND difficulty = ?",
            (
                clear, combo, chain, dx_score,
                player_id, self._game, existing.song_title, existing.chart_type, existing.difficulty,
            ),
        )
        return (existing.combo_lamp, combo) if combo != existing.combo_lamp else None

    async def _get_or_create_session(self, player_id: str, play_date: date, *, estimated: bool) -> SessionInfo:
        cursor = await self._conn.execute(
            "SELECT id, estimated FROM records_sessions WHERE player_id = ? AND game = ? AND play_date = ?",
            (player_id, self._game, play_date.isoformat()),
        )
        row = await cursor.fetchone()
        if row is not None:
            return SessionInfo(id=row["id"], play_date=play_date.isoformat(), estimated=bool(row["estimated"]))

        session_id = str(uuid.uuid4())
        await self._conn.execute(
            "INSERT INTO records_sessions (id, player_id, game, play_date, estimated, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (session_id, player_id, self._game, play_date.isoformat(), int(estimated), datetime.now(UTC).isoformat()),
        )
        return SessionInfo(id=session_id, play_date=play_date.isoformat(), estimated=estimated)


def merge_session_state(prior: SessionState, part: SessionState) -> SessionState:
    """같은 세션의 앞선 누적(prior) 위에 이번 동기화의 조각(part)을 더한다. 시작 시점 값(previous_*)은
    앞선 것을 지킨다. 같은 채보가 또 갱신되면 이전 값은 앞선 것, 새 값은 이번 것이다. 갱신된 채보는 미갱신
    목록에서 뺀다. 미갱신 플레이는 횟수를 더하고 점수는 높은 쪽을 쓴다."""
    updates: dict[ChartKey, ChartUpdate] = {(u.song_title, u.chart_type, u.difficulty): u for u in prior.chart_updates}
    for update in part.chart_updates:
        key = (update.song_title, update.chart_type, update.difficulty)
        earlier = updates.get(key)
        updates[key] = update if earlier is None else replace(
            update,
            old_score=earlier.old_score, old_rank=earlier.old_rank, old_rating=earlier.old_rating,
            old_combo_lamp=earlier.old_combo_lamp,
            entered_frame=earlier.entered_frame or update.entered_frame,
            estimated_session=earlier.estimated_session and update.estimated_session,
        )

    unchanged: dict[ChartKey, UnchangedPlay] = {}
    for play in (*prior.unchanged_plays, *part.unchanged_plays):
        key = (play.song_title, play.chart_type, play.difficulty)
        if key in updates:
            continue
        earlier_play = unchanged.get(key)
        unchanged[key] = play if earlier_play is None else replace(
            play,
            play_count=earlier_play.play_count + play.play_count,
            current_score=max(earlier_play.current_score, play.current_score),
        )

    exits = {(x.song_title, x.chart_type, x.difficulty): x for x in (*prior.frame_exits, *part.frame_exits)}
    return SessionState(
        previous_computed_rating=prior.previous_computed_rating,
        previous_best30_average=prior.previous_best30_average,
        previous_new20_average=prior.previous_new20_average,
        previous_total_plays=prior.previous_total_plays,
        chart_updates=list(updates.values()),
        unchanged_plays=list(unchanged.values()),
        frame_exits=list(exits.values()),
    )


_PB_COLUMNS = (
    "song_title, chart_type, difficulty, score, rank, clear_lamp, combo_lamp, chain_lamp, dx_score, const, "
    "rating, session_id, updated_at"
)


def _pb_row_from(row: aiosqlite.Row) -> PbRow:
    return PbRow(
        song_title=row["song_title"],
        chart_type=row["chart_type"],
        difficulty=row["difficulty"],
        dx_score=row["dx_score"],
        score=row["score"],
        rank=row["rank"],
        clear_lamp=row["clear_lamp"],
        combo_lamp=row["combo_lamp"],
        chain_lamp=row["chain_lamp"],
        const=row["const"],
        rating=_rating_from_str(row["rating"]),
        session_id=row["session_id"],
        updated_at=row["updated_at"],
    )

