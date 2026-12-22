# services/game/talk.py
"""게임 이야기인지 가르는 낱말. 이 낱말이 든 메시지·답의 줄에서는 유니가 일반 지식이라고 표시해도 숫자를 계속 대조한다
(core/numeric_check.py `GENERAL_TAG`). "기록"·"점수"·"추천"처럼 일상에서도 쓰는 말은 넣지 않는다."""
from __future__ import annotations

GAME_WORDS: tuple[str, ...] = (
    "츄니즘", "츄니", "chunithm", "마이마이", "maimai", "아르케아", "arcaea",
    "상수", "레이팅", "포텐셜", "오버파워", "보더", "어택", "채보", "노트 수", "달성률", "플레이 횟수", "플카",
    "울티마", "익스퍼트", "리마스터", "SSS", "SS+", "풀콤", "올저스",
)
