from types import SimpleNamespace
from typing import ClassVar

import pytest

from app.memory import preferences
from app.memory.preferences import _parse, extract_preferences

ALLOWED = ["language", "answer_style"]


def fake_extractor(
    monkeypatch: pytest.MonkeyPatch,
    output: str | None = None,
    error: BaseException | None = None,
    tokens: tuple[int | None, int | None] = (11, 7),
):
    class FakeAgent:
        prompts: ClassVar[list[str]] = []

        async def run(self, prompt):
            FakeAgent.prompts.append(prompt)
            if error:
                raise error
            usage = SimpleNamespace(input_tokens=tokens[0], output_tokens=tokens[1])
            return SimpleNamespace(output=output, usage=usage)

    monkeypatch.setattr(preferences, "_extractor", lambda: FakeAgent())
    return FakeAgent


def test_parse_reads_a_json_list():
    updates = _parse('[{"category": "language", "value": "English"}]')
    assert [(u.category, u.value) for u in updates] == [("language", "English")]


def test_parse_accepts_text_around_the_json():
    assert len(_parse('Sure!\n```json\n[{"category": "language", "value": "en"}]\n```')) == 1


def test_parse_accepts_an_updates_object():
    raw = '{"updates": [{"category": "language", "value": "en"}]}'
    assert len(_parse(raw)) == 1


@pytest.mark.parametrize(
    "raw", ["", "nothing to save", "[]", "[not json]", '{"a": 1}', '"text"', '{"updates": "text"}']
)
def test_parse_gives_nothing_for_unusable_output(raw):
    assert _parse(raw) == []


def test_parse_skips_bad_items_and_keeps_good_ones():
    raw = '[{"category": "language"}, {"category": "language", "value": "en"}, 5]'
    assert [u.value for u in _parse(raw)] == ["en"]


async def test_valid_preference_is_returned_with_token_counts(monkeypatch):
    fake_extractor(monkeypatch, '[{"category": "language", "value": "  English  "}]')
    updates, tokens_in, tokens_out = await extract_preferences("use English", ALLOWED, {})
    assert [(u.category, u.value) for u in updates] == [("language", "English")]
    assert (tokens_in, tokens_out) == (11, 7)


async def test_prompt_lists_allowed_categories_and_saved_values(monkeypatch):
    agent = fake_extractor(monkeypatch, "[]")
    await extract_preferences("hi there", ALLOWED, {"language": "English"})
    prompt = agent.prompts[-1]
    assert "- language:" in prompt and "- answer_style:" in prompt
    assert "- language: English" in prompt
    assert "hi there" in prompt


async def test_prompt_says_none_when_nothing_is_saved(monkeypatch):
    agent = fake_extractor(monkeypatch, "[]")
    await extract_preferences("hi", ALLOWED, {})
    assert "- (none)" in agent.prompts[-1]


async def test_category_not_allowed_for_the_role_is_dropped(monkeypatch):
    fake_extractor(monkeypatch, '[{"category": "working_hours", "value": "9 to 5"}]')
    updates, _, _ = await extract_preferences("I work 9 to 5", ALLOWED, {})
    assert updates == []


@pytest.mark.parametrize("value", ["", "   ", "x" * 201])
async def test_values_with_a_bad_length_are_dropped(monkeypatch, value):
    fake_extractor(monkeypatch, f'[{{"category": "language", "value": "{value}"}}]')
    updates, _, _ = await extract_preferences("text", ALLOWED, {})
    assert updates == []


async def test_at_most_three_preferences_are_taken(monkeypatch):
    items = ",".join(f'{{"category": "language", "value": "v{i}"}}' for i in range(5))
    fake_extractor(monkeypatch, f"[{items}]")
    updates, _, _ = await extract_preferences("text", ALLOWED, {})
    assert len(updates) == 3


async def test_extractor_failure_never_raises(monkeypatch):
    fake_extractor(monkeypatch, error=RuntimeError("429 rate limit"))
    assert await extract_preferences("text", ALLOWED, {}) == ([], 0, 0)


async def test_missing_token_counts_become_zero(monkeypatch):
    fake_extractor(monkeypatch, "[]", tokens=(None, None))
    assert await extract_preferences("text", ALLOWED, {}) == ([], 0, 0)


def test_extractor_agent_is_built_once(monkeypatch):
    preferences._extractor.cache_clear()
    first = preferences._extractor()
    assert preferences._extractor() is first
    preferences._extractor.cache_clear()
