# skills/image/rating_look.py
"""플레이어 레이팅·포텐셜 숫자의 색 단계. 단계 경계와 이름은 각 게임 서비스의 `rating_tier`가 정하고, 여기는 색만 가진다."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from core.tool_types import DEFAULT_GAME
from services.arcaea.rating_tier import tier_for as arcaea_tier_for
from services.chunithm.rating_tier import stars_for, tier_for
from services.maimai.rating_tier import stars_for as maimai_stars_for
from services.maimai.rating_tier import tier_for as maimai_tier_for

# 플레이어 레이팅 색 단계의 색(2026-10-21 사용자 제공 그림). 단계 경계와 이름은 `rating_tier`(서비스)가 정하고, 색값은 그림을 눈으로 옮긴 것.
# 무지개 계열은 단색이 아니라 None(그라데이션으로 그린다).
_TIER_COLORS: dict[str, tuple[int, int, int] | None] = {
    "극무지개": None,
    "무지개": None,
    "백금": (250, 240, 200),
    "금": (250, 206, 58),
    "은": (190, 226, 242),
    "동": (226, 132, 42),
    "자주": (234, 92, 204),
    "빨강": (238, 86, 96),
    "주황": (250, 184, 36),
    "초록": (112, 232, 52),
}

# maimai DX 레이팅 색 단계의 색(2026-11-01 사용자 제공 단계표 그림을 눈으로 옮긴 것). 경계와 이름은 `services/maimai/rating_tier.py`.
# 무지개 계열은 단색이 아니라 None(그라데이션으로 그린다).
_MAIMAI_TIER_COLORS: dict[str, tuple[int, int, int] | None] = {
    "극무지개": None,
    "무지개": None,
    "백금": (250, 240, 180),
    "금": (250, 208, 56),
    "은": (176, 208, 236),
    "동": (214, 120, 72),
    "보라": (190, 132, 240),
    "빨강": (240, 100, 112),
    "노랑": (250, 196, 48),
    "초록": (120, 222, 70),
    "파랑": (82, 168, 242),
    "하양": (226, 236, 250),
}


# Arcaea 포텐셜 단계의 색(2026-11-28 사용자 제공 아이콘 표를 눈으로 옮긴 것). 경계·빛·별은 `services/arcaea/rating_tier.py`.
_ARCAEA_TIER_COLORS: dict[str, tuple[int, int, int]] = {
    "하늘": (90, 200, 220),
    "초록": (110, 210, 80),
    "보라": (205, 150, 240),  # 7 구간: 10 구간보다 살짝 연한 보라(2026-11-28 사용자 지적)
    "빛나는 보라": (185, 95, 230),
    "빛나는 빨강": (240, 60, 90),
    "빨강 1성": (242, 66, 112),  # 12 이상: 빨강에 핑크를 살짝 섞는다
    "빨강 2성": (244, 70, 120),
    "3성": (250, 110, 170),
}


def _decimal(rating: str) -> Decimal | None:
    try:
        return Decimal(rating)
    except InvalidOperation:
        return None


def rating_stars(rating: str, game: str = DEFAULT_GAME) -> int:
    """머리말 레이팅·포텐셜에 붙일 별 개수(2026-11-28 사용자 제공 표: CHUNITHM 백금부터, maimai 금부터, Arcaea 12.00부터)."""
    value = _decimal(rating)
    if value is None:
        return 0
    if game == "maimai":
        return maimai_stars_for(value)
    if game == "arcaea":
        tier = arcaea_tier_for(value)
        return tier.stars if tier is not None else 0
    return stars_for(value) if game in ("", DEFAULT_GAME) else 0


def rating_glows(rating: str, game: str = DEFAULT_GAME) -> bool:
    """글자 뒤에 빛을 두르는 단계인가(Arcaea 10.00부터)."""
    value = _decimal(rating)
    tier = arcaea_tier_for(value) if game == "arcaea" and value is not None else None
    return tier is not None and tier.glow


def rating_tier(rating: str, game: str = DEFAULT_GAME) -> tuple[str, tuple[int, int, int] | None] | None:
    """레이팅 글자("17.0024", maimai는 "8564", Arcaea 포텐셜 "11.366")의 색 단계 이름과 단색(무지개 계열은 None).
    숫자가 아니거나 단계 기준을 모르는 게임이면 None."""
    try:
        value = Decimal(rating)
    except InvalidOperation:
        return None
    if game == "arcaea":
        arcaea_tier = arcaea_tier_for(value)
        return None if arcaea_tier is None else (arcaea_tier.name, _ARCAEA_TIER_COLORS[arcaea_tier.name])
    if game == "maimai":
        maimai_tier = maimai_tier_for(value)
        return None if maimai_tier is None else (maimai_tier.name, _MAIMAI_TIER_COLORS[maimai_tier.name])
    if game not in ("", DEFAULT_GAME):
        return None
    tier = tier_for(value)
    return None if tier is None else (tier.name, _TIER_COLORS[tier.name])


def split_rating(rating: str) -> tuple[str, str]:
    """"17.0024" → ("17.00", "24"). 소수점 아래 셋째 자리부터가 뒷부분이고, 그런 자리가 없으면 뒷부분은 빈 글자."""
    whole, dot, fraction = rating.partition(".")
    # 셋째 자리까지인 값(Arcaea 포텐셜 "11.366")은 나누지 않고 다 크게 쓴다.
    if not dot or len(fraction) <= 3 or not fraction.isdigit():
        return rating, ""
    return f"{whole}.{fraction[:2]}", fraction[2:]
