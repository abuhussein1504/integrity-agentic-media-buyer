from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel

LIMITS_PATH = Path(__file__).resolve().parents[1] / "config" / "limits.yaml"


class Limits(BaseModel):
    messages_per_minute: int = 10
    max_message_chars: int = 4000
    history_messages: int = 10
    conversation_idle_hours: int = 12
    memory_value_max_chars: int = 200
    search_max_results: int = 5
    web_calls_per_hour: int = 30
    fetch_timeout_seconds: int = 10
    fetch_max_bytes: int = 2_000_000
    max_redirects: int = 3
    web_page_max_chars: int = 6000
    crawl_timeout_seconds: int = 20
    crawl_concurrency: int = 3
    crawl_max_urls: int = 3
    crawl_multi_page_max_chars: int = 4000
    crawl_min_text_chars: int = 200
    finding_summary_max_chars: int = 2000
    reports_per_hour: int = 10


@lru_cache
def get_limits() -> Limits:
    with open(LIMITS_PATH, encoding="utf-8") as f:
        return Limits.model_validate(yaml.safe_load(f))
