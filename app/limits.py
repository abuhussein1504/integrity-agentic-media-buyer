from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel

LIMITS_PATH = Path(__file__).resolve().parents[1] / "config" / "limits.yaml"


class Limits(BaseModel):
    messages_per_minute: int = 10
    max_message_chars: int = 4000
    history_messages: int = 20
    conversation_idle_hours: int = 12
    memory_value_max_chars: int = 200


@lru_cache
def get_limits() -> Limits:
    with open(LIMITS_PATH, encoding="utf-8") as f:
        return Limits.model_validate(yaml.safe_load(f))
