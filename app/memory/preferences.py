import json
import logging
import re
from functools import lru_cache

from pydantic import BaseModel
from pydantic_ai import Agent

from app.agent.model_provider import build_model
from app.limits import get_limits

logger = logging.getLogger(__name__)

CATEGORY_HELP = {
    "language": "the language the user wants answers in",
    "answer_style": (
        "how the assistant talks to the user: tone (positive, formal, friendly, direct), "
        "length, level of detail, or formatting such as bullet points"
    ),
    "report_format": "the layout or format the user wants for reports",
    "work_focus": "what the user mainly works on",
    "working_hours": "when the user works or wants scheduled reports",
}

TRIGGERS = (
    "always", "never", "from now on", "prefer", "remember", "use only", "only use",
    "i like", "i want", "keep your", "keep answers", "keep it", "talk", "speak",
    "answer in", "reply in", "respond in", "working hours", "i work", "my focus",
)

INSTRUCTIONS = """You read ONE message from a user of a work assistant.
Find lasting personal preferences the user states about how the assistant should work
with them. Save only what the user clearly says in this message and wants to keep
(not one-time requests, not questions, not about clients, never secrets).
Use only the allowed category names. Write each value as a short English instruction
using only the user's own ideas. One message can hold several preferences: one item each.
If a new preference adds to a saved one in the same category, return the combined value.

Reply with JSON only, no other text, in this shape:
[{"category": "<allowed category>", "value": "<short instruction>"}]
Reply [] when there is nothing to save."""


class PreferenceUpdate(BaseModel):
    category: str
    value: str


@lru_cache
def _extractor() -> Agent[None, str]:
    return Agent(
        build_model(),
        instructions=INSTRUCTIONS,
        model_settings={"temperature": 0},
    )


def looks_like_preference(text: str) -> bool:
    lowered = text.lower()
    return any(trigger in lowered for trigger in TRIGGERS)


def _parse(raw: str) -> list[PreferenceUpdate]:
    """Accept a JSON list, or an object with an 'updates' list, even inside code fences."""
    match = re.search(r"[\[{].*[\]}]", raw, re.S)
    if not match:
        return []
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        logger.warning("preference extractor returned invalid JSON: %r", raw[:200])
        return []
    if isinstance(data, dict):
        data = data.get("updates", [])
    if not isinstance(data, list):
        return []
    updates: list[PreferenceUpdate] = []
    for item in data:
        try:
            updates.append(PreferenceUpdate.model_validate(item))
        except Exception:
            logger.warning("preference item skipped: %r", item)
    return updates


async def extract_preferences(
    text: str, allowed: list[str], current: dict[str, str]
) -> tuple[list[PreferenceUpdate], int, int]:
    """Return (clean updates, input tokens, output tokens). Never raises."""
    if not looks_like_preference(text):
        return [], 0, 0

    categories = "\n".join(f"- {c}: {CATEGORY_HELP.get(c, c)}" for c in allowed)
    saved = "\n".join(f"- {k}: {v}" for k, v in current.items()) or "- (none)"
    prompt = (
        f"Allowed categories:\n{categories}\n\n"
        f"Saved preferences:\n{saved}\n\n"
        f"User message:\n{text}"
    )
    try:
        result = await _extractor().run(prompt)
    except Exception as exc:
        logger.warning("preference extraction failed: %s: %s", type(exc).__name__, str(exc)[:200])
        return [], 0, 0

    logger.info("preference extractor returned: %s", result.output[:300])

    max_chars = get_limits().memory_value_max_chars
    clean: list[PreferenceUpdate] = []
    for update in _parse(result.output)[:3]:
        value = update.value.strip()
        if update.category not in allowed:
            logger.warning("preference dropped, category not allowed: %s", update.category)
        elif not 0 < len(value) <= max_chars:
            logger.warning("preference dropped, bad length for: %s", update.category)
        else:
            clean.append(PreferenceUpdate(category=update.category, value=value))

    usage = result.usage
    return clean, usage.input_tokens or 0, usage.output_tokens or 0
