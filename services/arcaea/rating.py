# services/arcaea/rating.py
"""Arcaea 곡 포텐셜(7.0.0, 2026-08-27 개정). 근거는 팬 위키 "Gameplay and scoring"이고, Arcaea Online이 준 베스트 50의
곡별 값과 전체 포텐셜로 검산했다(`docs/reference/arcaea-online/README.md`)."""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal

# 클리어(TRACK LOST가 아님)하면 곡 포텐셜에 더한다. TRACK LOST는 프로필의 클리어 램프 보너스가 도로 뺀다.
CLEAR_BONUS = Decimal("0.2")
# 끝나지 않는 나눗셈(÷300,000)을 담는 자리수. 버리는 자리가 아니다.
_PLACES = Decimal("1e-10")


PURE_MEMORY_SCORE = 10_000_000


def is_max_score(score: int, note_count: int | None) -> bool:
    """이론치인가: 모든 노트가 최대 PURE면 10,000,000점에 노트마다 1점이 더 붙는다. 노트 수를 모르면 판정하지 않는다."""
    return note_count is not None and score == PURE_MEMORY_SCORE + note_count


def score_modifier(score: int) -> Decimal:
    """점수 보정. 10,000,000점 이상 +2, 9,800,000점 이상 +1 + 200,000점마다 1, 그 아래는 9,500,000점 기준 300,000점마다 1."""
    if score >= 10_000_000:
        return Decimal(2)
    if score >= 9_800_000:
        return 1 + Decimal(score - 9_800_000) / 200_000
    return Decimal(score - 9_500_000) / 300_000


def chart_rating(score: int, const: float | None) -> Decimal | None:
    """클리어했다고 본 곡 포텐셜. 상수를 모르면 None("계산 불가"). 0 밑으로는 안 내려간다. 곡마다 버리지 않는다 — 버리고
    더하면 전체 포텐셜이 Arcaea Online과 어긋난다(2026-12-12: 사이트 11.587인데 11.586). 버림은 전체 포텐셜과 화면 표시에서만
    한다(CHUNITHM·maimai는 게임이 곡마다 버리므로 그대로다)."""
    if const is None:
        return None
    value = max(Decimal(0), Decimal(str(const)) + score_modifier(score)) + CLEAR_BONUS
    return value.quantize(_PLACES, rounding=ROUND_HALF_EVEN)
