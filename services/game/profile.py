# services/game/profile.py
"""게임마다 다른 값을 한 곳에 모은 자료형. 서비스는 프로필을 받아 동작하고 `if game == …`로 가르지 않는다.

게임을 더할 때는 `services/<게임>/profile.py`에 프로필 하나를 만들고 `services/game/registry.py`에 등록한다.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from services.game.net_settings import SettingField


@dataclass(frozen=True, slots=True, kw_only=True)
class GameProfile:
    game: str
    label: str
    # 사용자가 이 게임을 부르는 말(소문자). `game`·`label`은 따로 적지 않아도 된다.
    aliases: tuple[str, ...] = ()

    # 채보 난이도 코드를 낮은 쪽부터. 상수 없는 채보(WORLD'S END 등)도 기록·검색 대상이라 여기 들어 있다.
    chart_codes: tuple[str, ...]
    # 난이도 범위("익스퍼트 이상")가 훑는 순서. 쉬움·어려움 축에 없는 채보는 뺀다.
    range_codes: tuple[str, ...]
    # 같은 곡·난이도에 채보 종류가 따로 있는 게임(maimai STD/DX)의 종류. 없는 게임은 ("",).
    chart_types: tuple[str, ...] = ("",)
    # `terms`가 돌려주는 정식 긴 이름("MASTER") → 짧은 코드("MAS").
    long_to_short: Mapping[str, str]
    # 난이도를 말하지 않았을 때 쓰는 채보.
    default_difficulty_long: str
    default_difficulty_code: str

    # 수록 버전 이름을 출시 순서(오래된 것부터)로 나열한 것. 곡 DB의 `version` 값과 철자가 같다.
    version_order: tuple[str, ...]

    # 레이팅 프레임: 베스트와 신곡 각각 몇 곡을 세는가.
    best_frame_size: int
    new_frame_size: int
    # 프레임을 사용자에게 부르는 이름("베스트 30", "구곡 35"). 평균 줄과 표 묶음 머리글에 쓴다.
    best_label: str = "베스트 30"
    new_label: str = "신곡 20"
    # 후보곡 기준 점수를 부르는 이름(CHUNITHM SSS, maimai SSS+).
    candidate_target_label: str = "SSS"
    # 기록을 가져오는 사이트 이름. 오류 문구에 쓴다.
    net_name: str = "CHUNITHM-NET"
    # 로그인하는 계정("sega": CHUNITHM·maimai가 같은 SEGA 계정, "arcaea": lowiro 계정)과 로그인 안내에 쓰는 명령.
    account: str = "sega"
    login_command: str = "/로그인 세가"
    # 전체 레이팅을 부르는 이름(Arcaea는 포텐셜).
    rating_label: str = "레이팅"
    # 곡 레이팅 계산에서 볼 가장 높은 점수(CHUNITHM 1,010,000·maimai 101.0000%, Arcaea는 1,000만점 위로는 포텐셜이 그대로다).
    max_score: int = 1_010_000
    # 동기화 리포트의 전체 플레이 수 이름(2026-12-01 사용자 결정): NET이 크레딧 수를 주는 CHUNITHM·maimai는 "크레딧",
    # 채보별 플레이 횟수를 더하는 Arcaea는 "플레이".
    total_plays_label: str = "크레딧"
    # NET 인게임 설정 페이지에서 이름 붙여 다루는 항목(`arcade`·`settings`). 없으면 그 게임은 설정을 다루지 않는다.
    settings_fields: tuple[SettingField, ...] = ()
    # 풀콤보·올 저스티스(maimai는 올 퍼펙트)에 해당하는 콤보 램프 이름과 사용자에게 보일 이름. 램프 우열표의 키다.
    full_combo_lamp: str = "FULL COMBO"
    all_justice_lamp: str = "ALL JUSTICE"
    all_justice_label: str = "올 저스티스"
    # 오버파워가 있는 게임인가(maimai는 없다).
    has_overpower: bool = True
    # 곡 DB에 수록 팩이 있는 게임인가(Arcaea). 표의 `팩` 칸을 이 게임에서만 붙인다.
    has_packs: bool = False
    # 후보곡 상승폭·남은 점수의 기준점이 되는 점수(츄니즘은 SSS).
    candidate_target_score: int

    # 값 용어(랭크·난이도·램프) 사전 파일과, 점수를 달성률(%)로 말하는 게임인지(maimai).
    terms_path: Path
    score_is_percent: bool = False

    # 레이팅 규칙. 곡 레이팅 함수는 (점수, 상수)를 받아 곡 레이팅을 돌려주고, 상수를 모르면 None("계산 불가")이다.
    chart_rating: Callable[[int, float | None], Decimal | None]
    # 콤보 램프마다 곡 레이팅에 더하는 보너스(maimai AP·AP+ +1). 없는 게임은 비워 둔다. `song_rating`이 더한다.
    lamp_rating_bonus: Mapping[str, Decimal] = field(default_factory=dict)
    # 클리어 램프마다 곡 레이팅에 더하는 값(Arcaea는 `chart_rating`이 클리어 보너스 +0.2를 넣어 두고 TRACK LOST만 -0.2).
    clear_lamp_rating_bonus: Mapping[str, Decimal] = field(default_factory=dict)
    # 곡 레이팅을 보일 때 소수 자리수(CHUNITHM 2, maimai 0).
    song_rating_places: int
    # 전체 레이팅 = 프레임 곡 레이팅 합 ÷ rating_divisor, overall_places 자리에서 버림(CHUNITHM 50·4, maimai 1·0).
    rating_divisor: int
    # 베스트 프레임 위쪽 몇 곡을 한 번 더 세는가(Arcaea 7.0: 베스트 50 중 상위 10곡 두 배 ÷ 60). 없는 게임은 0.
    best_double_count: int = 0
    overall_places: int
    # NET이 보여 주는 레이팅의 자리수. 계산값을 이 자리에서 버려 표시값과 대조한다.
    displayed_places: int

    # 램프 저장 문자열 → 우열(클수록 좋다). 모르는 문자열은 0. 게임에 없는 램프 종류는 비워 둔다.
    clear_lamp_order: Mapping[str, int]
    combo_lamp_order: Mapping[str, int]
    chain_lamp_order: Mapping[str, int]

    # 첫 동기화를 마친 플레이어에게 붙는 상태 태그. 게임마다 따로 있다.
    synced_tag: str

    def song_rating(
        self, score: int, const: float | None, combo_lamp: str | None = None, *, clear_lamp: str | None = None
    ) -> Decimal | None:
        """램프 보너스까지 더한 곡 레이팅. 기록의 곡 레이팅은 모두 이것으로 계산한다(`chart_rating`은 점수만 본다).
        상수를 모르면 None("계산 불가")이다."""
        rating = self.chart_rating(score, const)
        if rating is None:
            return None
        return (
            rating
            + self.lamp_rating_bonus.get(combo_lamp or "", Decimal(0))
            + self.clear_lamp_rating_bonus.get(clear_lamp or "", Decimal(0))
        )
