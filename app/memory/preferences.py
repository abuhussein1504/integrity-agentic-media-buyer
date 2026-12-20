import json
import logging
import re
from functools import lru_cache

from pydantic import BaseModel
from pydantic_ai import Agent

from app.agent.model_provider import build_model, EXTRACTOR_SETTINGS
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
    "timezone": (
        "the IANA time zone name of the user, for example Africa/Cairo or Asia/Dubai, "
        "only when the user says where they are or asks to change their time zone"
    ),
}

INSTRUCTIONS = """You read ONE message from a user of a work assistant.
Decide if the user is telling the assistant how it should work with them in the future.
A direct instruction about how the assistant should talk or behave with the user (tone,
language, length, formatting) counts, unless the user says it is only for now, this
time, or this answer.
Most messages contain nothing to save: questions, requests for information or work,
and anything about clients. For those reply [].
Never save secrets.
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
        model_settings=EXTRACTOR_SETTINGS,
    )


def _parse(raw: str) -> list[PreferenceUpdate]:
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
