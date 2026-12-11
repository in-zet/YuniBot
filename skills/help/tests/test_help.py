from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

_SKILL_PY = Path(__file__).parent.parent / "skill.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("_help_skill_under_test", _SKILL_PY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


help_skill = _load()
_ALL_GAMES = (None, "chunithm", "maimai", "arcaea")
_ABBREVIATIONS = ("마스 ", "겜플", "플카", "익플", "투두", "11대", "14대", "/동기화")


async def _run(**kwargs: Any) -> Any:
    return await help_skill.guide(None, **kwargs)


@pytest.mark.parametrize("game", _ALL_GAMES)
def test_short_help_has_tutorial_line_and_only_real_topics(game: str | None) -> None:
    text = help_skill.short_help(game)
    assert '"튜토리얼 해 줘"' in text
    footer = text.splitlines()[-1]
    for topic in help_skill._topics_for(game):
        assert topic.name in footer


@pytest.mark.parametrize("game", _ALL_GAMES)
def test_help_texts_have_no_abbreviations_or_unformatted_placeholders(game: str | None) -> None:
    texts = [help_skill.short_help(game)] + [help_skill.detail_help(t, game) for t in help_skill._topics_for(game)]
    for text in texts:
        assert "{" not in text and "}" not in text
        for word in _ABBREVIATIONS:
            assert word not in text, (game, word)
        assert len(text) < 2000


def test_arcaea_help_hides_unsupported_features() -> None:
    texts = [help_skill.short_help("arcaea")] + [
        help_skill.detail_help(t, "arcaea") for t in help_skill._topics_for("arcaea")
    ]
    joined = "\n".join(texts)
    for word in ("최근 친", "목표 잡아", "즐겨찾기", "세션", "게임플라자", "IMPACT"):
        assert word not in joined, word
    assert {t.name for t in help_skill._topics_for("arcaea")}.isdisjoint({"설정"})


def test_favorite_limits_are_per_game() -> None:
    folder = next(t for t in help_skill._TOPICS if t.name == "폴더")
    assert "츄니즘 50곡" in help_skill.detail_help(folder, "chunithm")
    assert "마이마이 30곡" not in help_skill.detail_help(folder, "chunithm")
    assert "마이마이 30곡" in help_skill.detail_help(folder, "maimai")
    generic = help_skill.detail_help(folder, None)
    assert "츄니즘 50곡" in generic and "마이마이 30곡" in generic
    assert "확인 버튼" not in generic


def test_generic_detail_marks_game_limited_rows() -> None:
    record = next(t for t in help_skill._TOPICS if t.name == "기록")
    text = help_skill.detail_help(record, None)
    assert "**최근**(츄니즘)" in text
    assert "**지난 버전**(츄니즘·마이마이)" in text
    only_maimai = help_skill.detail_help(record, "maimai")
    assert "최근 친" not in only_maimai and "**지난 버전**:" in only_maimai


@pytest.mark.asyncio
async def test_guide_returns_short_help_without_topic() -> None:
    result = await _run()
    assert result.error is None
    assert result.display is not None and "유니 사용법" in result.display.content


@pytest.mark.asyncio
@pytest.mark.parametrize(("topic", "name"), [("폴더 도움말", "폴더"), ("즐겨찾기", "설정"), ("할 일", "목표"), ("상수표", "상수표")])
async def test_guide_finds_topic_by_name_or_alias(topic: str, name: str) -> None:
    result = await _run(topic=topic)
    assert result.error is None
    assert result.display is not None and result.display.content.startswith(f"**{name} 도움말**")


@pytest.mark.asyncio
async def test_guide_unknown_topic_or_game_names_choices() -> None:
    unknown = await _run(topic="날씨")
    assert unknown.error is not None and "분류" in unknown.error and "기능이 없" not in unknown.error
    unsupported = await _run(topic="설정", game="arcaea")
    assert unsupported.error is not None and "설정" not in unsupported.error.split("분류:")[1]
    bad_game = await _run(game="붕괴")
    assert bad_game.error is not None


@pytest.mark.asyncio
async def test_guide_accepts_korean_game_names() -> None:
    result = await _run(game="아르케아")
    assert result.display is not None and "아르케아에서 되는 것" in result.display.content
