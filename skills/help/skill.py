# skills/help/skill.py
"""도움말. 짧은 도움말(게임별 네 가지)과 분류별 세부 도움말을 고정 문구로 보여 준다.

문구는 모델이 쓰지 않는다 — 예시 문장이 실제로 동작하는 것만 적어 두고(`scripts/eval_scenarios.py`의 `도움말/` 시나리오),
도구가 표시물로 그대로 붙인다. 게임을 말했으면 그 게임에서 되는 줄만 남긴다."""
from __future__ import annotations

from typing import NamedTuple

from core.decorators import tool
from core.tool_types import Display, ToolContext, ToolResult

_GAME_NAMES = {"chunithm": "츄니즘", "maimai": "마이마이", "arcaea": "아르케아"}
_GAME_ALIASES = {
    "chunithm": "chunithm", "츄니즘": "chunithm", "츄니": "chunithm",
    "maimai": "maimai", "마이마이": "maimai",
    "arcaea": "arcaea", "아르케아": "arcaea",
}

_TUTORIAL_LINE = '차근차근 알아가고 싶으면 "튜토리얼 해 줘". DM에서 같이 따라 해 볼게.'

# ── 짧은 도움말 ────────────────────────────────────────────────────────────────
_SHORT: dict[str | None, tuple[str, tuple[str, ...]]] = {
    None: (
        "**유니 사용법**: 나를 멘션해서 말로 시키면 돼",
        (
            '**처음**: `/로그인 세가`(아르케아는 `/로그인 아르케아`) → "동기화해줘"',
            '**내 기록**: "레이팅표 그려줘" · "IMPACT 마스터 기록" · "레이팅 올릴 곡 추천해 줘"',
            '**곡 찾기·거르기**: "IMPACT 마스터 상수" · "14.5 이상 중 SSS 아닌 것만" · "그중 랜덤 3곡"',
            '**상수표**: "14.5~14.9 상수표 그려줘"',
            '**폴더**: "15.0 상수 곡 폴더 만들어줘" · "내 폴더 보여줘"',
            '**계산**: "IMPACT 마스터 SSS 보더" · "상수 14.8에 1007500점이면?"',
            "**곡별 메모**: \"IMPACT 마스터에 '후반 왼손 주의' 메모해 줘\" · \"IMPACT 메모 보여줘\"",
            '**그 밖**: "17.00 목표 잡아 줘" · "게임플라자 세팅 알려 줘"',
        ),
    ),
    "chunithm": (
        "**츄니즘에서 되는 것**",
        (
            '**처음**: `/로그인 세가` → "동기화해줘"',
            '**내 기록**: "레이팅표 그려줘" · "IMPACT 마스터 기록" · "최근 친 거 보여줘"',
            '**추천**: "레이팅 올릴 곡 추천해 줘" · "오늘 뭐 치면 좋을까?"',
            '**곡 찾기·거르기**: "IMPACT 마스터 상수" · "14.5 이상 중 SSS 아닌 것만" · "그중 랜덤 3곡"',
            '**상수표**: "14.5~14.9 상수표 그려줘"',
            '**폴더**: "15.0 상수 곡 폴더 만들어줘" · "내 폴더 보여줘"',
            '**계산**: "IMPACT 마스터 SSS 보더" · "상수 14.8에 1007500점이면?"',
            "**곡별 메모**: \"IMPACT 마스터에 '후반 왼손 주의' 메모해 줘\"",
            '**그 밖**: "17.00 목표 잡아 줘" · "게임플라자 세팅 알려 줘"',
        ),
    ),
    "maimai": (
        "**마이마이에서 되는 것**",
        (
            '**처음**: `/로그인 세가` → "마이마이 동기화해줘"',
            '**내 기록**: "마이마이 레이팅표 그려줘" · "마이마이 Oshama Scramble! DX 마스터 기록"',
            '**추천**: "마이마이 레이팅 올릴 곡 추천해 줘"',
            '**곡 찾기·거르기**: "마이마이 13.5 이상 마스터 중 SSS+ 아닌 것만" · "그중 랜덤 3곡"',
            '**상수표**: "마이마이 13.7~13.9 상수표 그려줘"',
            '**폴더**: "마이마이 13.0 상수 곡 폴더 만들어줘"',
            '**계산**: "마이마이 상수 13.5에 100.5%면?"',
            "**곡별 메모**: \"마이마이 Oshama Scramble! DX 마스터에 '후반 조심' 메모해 줘\"",
            '**그 밖**: "마이마이 레이팅 16500 목표 잡아 줘" · "게임플라자 마이마이 세팅 알려 줘"',
        ),
    ),
    "arcaea": (
        "**아르케아에서 되는 것**",
        (
            '**처음**: `/로그인 아르케아` → "아르케아 동기화해줘"',
            '**내 기록**: "아르케아 포텐셜표 그려줘" · "아르케아 몇 판 했어"',
            '**추천**: "아르케아 포텐셜 올릴 곡 추천해 줘"',
            '**곡 찾기·거르기**: "Grievous Lady 상수" · "아르케아 10.5 이상 중 EX+ 아닌 것만" · "그중 랜덤 3곡"',
            '**상수표**: "아르케아 11.0~11.9 상수표 그려줘"',
            '**폴더**: "아르케아 11.0~11.9 채보 폴더 만들어줘" · "내 폴더 보여줘"',
            '**계산**: "아르케아 상수 10.5를 EX+로 치면?"',
            "**곡별 메모**: \"Grievous Lady에 '후반 트릴 주의' 메모해 줘\"",
        ),
    ),
}

# ── 세부 도움말 ────────────────────────────────────────────────────────────────
# 예시 안의 {…}는 게임마다 바뀐다(아래 _FILL). 게임을 말하지 않은 도움말은 츄니즘 값에 {g}만 비운다.
_FILL: dict[str, dict[str, str]] = {
    "chunithm": {
        "g": "", "song": "IMPACT 마스터", "table": "레이팅표", "rating": "레이팅", "lv": "14.0~14.9", "tlv": "14.5~14.9", "hi": "15.0",
        "lvx": "15.0~15.2", "lv1": "15.0", "rank": "SSS", "nick": "임팩트", "memo": "후반 왼손 주의",
        "calc": "상수 12.5에 1007500점이면?", "fold": "15.0 상수 곡 폴더 만들어줘", "favlimit": "츄니즘 50곡까지",
        "dist": "14 마스터 랭크 분포 보여줘",
    },
    "maimai": {
        "g": "마이마이 ", "song": "Oshama Scramble! DX 마스터", "table": "레이팅표", "rating": "레이팅", "lv": "13.0~13.9", "tlv": "13.7~13.9",
        "hi": "14.0", "lvx": "13.0~13.2", "lv1": "13.0", "rank": "SSS+", "nick": "오샤마", "memo": "후반 조심",
        "calc": "상수 13.5에 100.5%면?", "fold": "13.0 상수 곡 폴더 만들어줘", "favlimit": "마이마이 30곡까지",
        "dist": "13 마스터 랭크 분포 보여줘",
    },
    "arcaea": {
        "g": "아르케아 ", "song": "Grievous Lady", "table": "포텐셜표", "rating": "포텐셜", "lv": "11.0~11.9", "tlv": "11.0~11.9",
        "hi": "10.0", "lvx": "10.0~10.2", "lv1": "10.0", "rank": "EX+", "nick": "그리버스", "memo": "후반 트릴 주의",
        "calc": "상수 10.5를 EX+로 치면?", "fold": "11.0~11.9 채보 폴더 만들어줘", "favlimit": "",
        "dist": "10 퓨처 랭크 분포 보여줘",
    },
}
_FILL_GENERIC = {**_FILL["chunithm"], "favlimit": "츄니즘 50곡·마이마이 30곡까지"}

_CM = frozenset({"chunithm", "maimai"})
_C = frozenset({"chunithm"})
_M = frozenset({"maimai"})
_A = frozenset({"arcaea"})

# 예시는 문자열이거나 (문자열, 이 게임들에서만) 쌍이다. 게임을 말하지 않은 도움말에는 쌍도 모두 보인다.
_Example = str | tuple[str, frozenset[str]]


class _Item(NamedTuple):
    label: str
    examples: tuple[_Example, ...]
    games: frozenset[str] | None = None  # None이면 세 게임 모두


class _Topic(NamedTuple):
    name: str
    aliases: tuple[str, ...]
    items: tuple[_Item, ...]
    intro: str = ""
    intro_cm: str = ""  # 츄니즘·마이마이에만 해당하는 안내(게임을 말하지 않았을 때도 보인다)


_TOPICS: tuple[_Topic, ...] = (
    _Topic("계정", ("로그인", "연결", "동기화", "부계정"), (
        _Item("로그인", (("`/로그인 세가`", _CM), ("`/로그인 아르케아`", _A))),
        _Item("가져오기", ("{g}동기화해줘", ("마이마이 동기화해줘", _M), ("아르케아 동기화해줘", _A))),
        _Item("확인·로그아웃", ("나 로그인 돼 있어?", "{g}로그아웃해 줘", ("아르케아 로그아웃해 줘", _A))),
        _Item("기록 공개", ("내 기록 다른 사람도 볼 수 있게 해 줘",), _CM),
        _Item("부계정 연결", ("`/연결 시작` → 다른 계정에서 `/연결 참여`",)),
        _Item("주 게임 바꾸기", ("`/설정`",)),
    ), intro="비밀번호는 채팅에 쓰지 말고 `/로그인`의 입력 창에만 넣어."),
    _Topic("기록", ("프로필", "베스트", "레이팅", "포텐셜", "플레이 횟수", "최근"), (
        _Item("요약", ("{g}내 {rating} 얼마야", "{g}몇 판 했어")),
        _Item("표", ("{g}{table} 그려줘", "방금 그 표 그림으로")),
        _Item("곡 하나", ("{g}{song} 기록", "{g}{song} 플레이 횟수")),
        _Item("최근", ("최근 친 거 판정까지 보여줘",), _C),
        _Item("지난 버전", (("X-VERSE 기준 레이팅표", _C), ("마이마이 PRiSM 기준 레이팅표", _M)), _CM),
        _Item("남의 기록", ("민수 {song} 기록",), _CM),
    ), intro="남의 기록은 공개한 사람 것만 볼 수 있어."),
    _Topic("상수표", ("표",), (
        _Item("범위", ("{g}{tlv} 상수표 그려줘", "{g}{hi} 이상 상수표")),
        _Item("난이도", (("{g}{lv} 마스터 상수표", _CM), ("아르케아 11.0~11.9 퓨처 상수표", _A))),
        _Item("친 것만", ("{g}{lv} 상수표, 점수 있는 것만",)),
        _Item("신곡", ("{g}신곡 마스터 상수표",), _CM),
        _Item("팩", ("아르케아 Memory Archive 팩 상수표",), _A),
    ), intro="상수별로 묶어서 내 점수·랭크·램프를 같이 보여 줘."),
    _Topic("추천", ("추천곡", "분포", "가정"), (
        _Item("올릴 곡", ("{g}{rating} 올릴 곡 추천해 줘", ("14+에서 추천해 줘", _C))),
        _Item("가정", (
            ("IMPACT 마스터 1003866 치면 레이팅 얼마?", _C),
            ("마이마이 Oshama Scramble! DX 마스터 100.5% 치면 레이팅 얼마?", _M),
            ("아르케아 Grievous Lady 9900000 치면 포텐셜 얼마?", _A),
        )),
        _Item("분포", ("{g}{dist}",)),
        _Item("오늘 칠 곡", ("오늘 게임플라자 갈 건데 뭐 치지?",), _C),
    )),
    _Topic("곡", ("검색", "곡 찾기", "별명", "채보", "상수"), (
        _Item("정보", ("{g}{song} 상수", ("Zekk 작곡곡 뭐 있어?", _C))),
        _Item("조건", ("{g}{lvx} 중 노트 1000개 넘는 곡", ("아르케아 Memory Archive 팩 채보", _A))),
        _Item("거르기", ("그중 {rank} 아닌 것만", "플레이 횟수 5 이상만")),
        _Item("뽑기", ("랜덤 3곡", "다시 뽑아")),
        _Item("별명", ("{song} 별명으로 '{nick}' 등록해 줘",)),
        _Item("채보 링크", ("IMPACT 채보 링크 줘",), _C),
    )),
    _Topic("폴더", ("즐겨찾기 폴더",), (
        _Item("만들기", ("{g}{fold}",)),
        _Item("방금 본 표 저장", ("이거 '연습용' 폴더로 저장해 줘",)),
        _Item("넣기·빼기", ("연습용에 {song} 추가해 줘", "연습용에서 {song} 빼 줘")),
        _Item("순서", (
            "연습용 폴더 맨 앞에 {song} 추가해 줘", "연습용 폴더 3번째 자리에 {song} 넣어 줘",
            "연습용 폴더의 3번, 1번 채보를 순서대로 맨 앞으로 옮겨줘", "연습용 폴더 순서 랜덤으로 섞어줘",
            "연습용 폴더를 상수 높은 순으로 정렬해줘",
        )),
        _Item("다른 폴더에서", ("오스스메 폴더의 3번, 1번 채보를 연습용 폴더 맨 앞에 순서대로 추가해줘",)),
        _Item("보기", ("내 폴더 목록", "연습용 폴더 점수랑 같이 보여줘")),
        _Item("즐겨찾기 연동", (
            "연습용 폴더를 즐겨찾기에 넣어 줘", "연습용 폴더 곡을 즐겨찾기에서 빼 줘", "즐겨찾기 다 지우고 연습용 폴더를 넣어",
        ), _CM),
        _Item("지우기·되돌리기", ("연습용 폴더 삭제해 줘", "폴더 방금 바꾼 거 되돌려줘")),
    ), intro="폴더는 게임마다 따로야.", intro_cm="즐겨찾기 연동은 {favlimit} 들어가."),
    _Topic("계산", ("보더", "레이팅 계산", "점수 계산"), (
        _Item("곡 레이팅", ("{g}{calc}",)),
        _Item("필요 점수", ("상수 15.4에서 곡 레이팅 18.5 되려면?",), _C),
        _Item("상수 역산", ("마이마이 SSS+에 곡 레이팅 280이면 상수 몇?",), _M),
        _Item("보더", ("IMPACT 마스터 SSS+ 보더", "IMPACT 마스터 SSS+까지 몇 어택 남았어?"), _C),
    )),
    _Topic("목표", ("메모", "할 일", "투두", "세션", "약속"), (
        _Item("목표", (
            ("12월 31일까지 17.00 목표", _C), ("마이마이 12월 31일까지 레이팅 16500 목표", _M), ("내 목표 어디까지 왔어?", _CM),
        ), _CM),
        _Item("할 일", ("{g}{lv1} 마스터 중 {rank} 안 된 거 할 일에 넣어 줘",), _CM),
        _Item("곡별 메모", ("{g}{song}에 '{memo}' 메모해 줘", "{g}내 메모 목록")),
        _Item("지난 플레이", ("10월 5일 세션 보여줘", "후기 남길게"), _CM),
        _Item("약속", ("다음엔 IMPACT 연습할게, 기억해 줘",), _C),
    )),
    _Topic("설정", ("즐겨찾기", "게임 설정", "오락실", "스피드"), (
        _Item("게임 설정", ("내 설정 보여줘", "스피드 9.00으로 바꿔줘"), _CM),
        _Item("즐겨찾기", ("{song} 즐겨찾기에 추가해 줘", "즐겨찾기 보여줘"), _CM),
        _Item("폴더 연동", (
            "연습용 폴더를 즐겨찾기에 넣어 줘", "연습용 폴더 곡을 즐겨찾기에서 빼 줘", "즐겨찾기 다 지우고 연습용 폴더를 넣어",
        ), _CM),
        _Item("오락실별", ("오늘 광주 게임플라자에서 했어", "게임플라자 세팅 알려 줘"), _CM),
    ), intro="게임 설정은 실제 게임에 바로 반영돼. 즐겨찾기는 {favlimit} 들어가."),
    _Topic("기타", ("업데이트", "용어", "공략", "기억"), (
        _Item("업데이트", ("다음 업데이트 언제야?", "이번 신곡 보여줘"), _CM),
        _Item("용어", (
            ("오버파워가 뭐야?", _C), ("비비기가 뭐야?", _C),
            ("마이마이 SSS+는 몇 퍼센트부터야?", _M), ("아르케아 포텐셜이 뭐야?", _A),
        )),
        _Item("공략", ("IMPACT 마스터 공략 있어?",), _C),
        _Item("아무 얘기나", ("요즘 새로 나온 AI 뭐 있어?", "고민이 있는데 들어 줘")),
        _Item("기억", ("나에 대해 뭐 기억해?", "그건 잊어 줘")),
    )),
)


def _normalize_game(game: str | None) -> str | None | bool:
    """게임 이름을 id로. 안 말했으면 None, 모르는 이름이면 False."""
    if game is None or not game.strip():
        return None
    return _GAME_ALIASES.get(game.strip().lower(), False)


def _examples(item: _Item, game: str | None, fill: dict[str, str]) -> list[str]:
    seen: list[str] = []
    for example in item.examples:
        if isinstance(example, tuple):
            text, games = example
            if game is not None and game not in games:
                continue
        else:
            text = example
        text = text.format_map(fill)
        shown = text if text.startswith("`") else f'"{text}"'
        if shown not in seen:
            seen.append(shown)
    return seen


def _topic_rows(topic: _Topic, game: str | None) -> list[str]:
    fill = _FILL[game] if game else _FILL_GENERIC
    rows: list[str] = []
    for item in topic.items:
        if game is not None and item.games is not None and game not in item.games:
            continue
        examples = _examples(item, game, fill)
        if not examples:
            continue
        marker = ""
        if game is None and item.games is not None:
            marker = "(" + "·".join(_GAME_NAMES[g] for g in _GAME_NAMES if g in item.games) + ")"
        rows.append(f"- **{item.label}**{marker}: " + " · ".join(examples))
    return rows


def _topics_for(game: str | None) -> list[_Topic]:
    return [topic for topic in _TOPICS if _topic_rows(topic, game)]


def _topic_names(game: str | None) -> str:
    return " · ".join(topic.name for topic in _topics_for(game))


def short_help(game: str | None) -> str:
    title, lines = _SHORT[game]
    body = "\n".join(f"- {line}" for line in lines)
    footer = f'자세한 건 "폴더 도움말"처럼 물어봐: {_topic_names(game)}'
    return f"{title}\n{_TUTORIAL_LINE}\n{body}\n\n{footer}"


def detail_help(topic: _Topic, game: str | None) -> str:
    fill = _FILL[game] if game else _FILL_GENERIC
    title = f"**{topic.name} 도움말**" + (f" ({_GAME_NAMES[game]})" if game else "")
    parts = [title]
    intro = [topic.intro]
    if topic.intro_cm and (game is None or game in _CM):
        intro.append(topic.intro_cm)
    text = " ".join(line for line in intro if line).format_map(fill)
    if text:
        parts.append(text)
    parts.extend(_topic_rows(topic, game))
    return "\n".join(parts)


def _find_topic(query: str) -> _Topic | None:
    text = query.strip().replace("도움말", "").strip()
    for topic in _TOPICS:
        if text == topic.name or text in topic.aliases:
            return topic
    for topic in _TOPICS:
        if topic.name in text or any(alias in text for alias in topic.aliases):
            return topic
    return None


@tool()
async def guide(ctx: ToolContext, topic: str | None = None, game: str | None = None) -> ToolResult:
    """유니가 할 수 있는 일을 고정 문구로 안내한다. 분류를 말하지 않으면 짧은 도움말, 분류(계정·기록·상수표·추천·곡·폴더·계산·목표·설정·기타)를 말하면 그 세부 도움말.
    game은 메시지에 게임 이름을 말했을 때만 chunithm·maimai·arcaea 중 하나로 넣는다(안 말했으면 비운다)."""
    normalized = _normalize_game(game)
    if normalized is False:
        return ToolResult(error="게임은 츄니즘·마이마이·아르케아 중에서 말해 줘.")
    game_id = normalized if isinstance(normalized, str) else None

    if topic is None or not topic.strip():
        text = short_help(game_id)
    else:
        found = _find_topic(topic)
        if found is None or found not in _topics_for(game_id):
            where = f"{_GAME_NAMES[game_id]}에서 " if game_id else ""
            return ToolResult(error=f"그런 분류는 없어. {where}물어볼 수 있는 분류: {_topic_names(game_id)}")
        text = detail_help(found, game_id)
    return ToolResult(data={"shown": True}, display=Display(content=text))
