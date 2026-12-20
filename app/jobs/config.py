import logging
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel

SCHEDULES_PATH = Path(__file__).resolve().parents[2] / "config" / "schedules.yaml"


class ScheduleConfig(BaseModel):
    timezone: str = "Africa/Cairo"
    daily_report_at: str = "09:00"
    catchup_minutes: int = 120
    daily_report_max_clients: int = 3
    job_attempts: int = 2
    prepare_minutes: int = 5


@lru_cache
def get_schedule_config() -> ScheduleConfig:
    with open(SCHEDULES_PATH, encoding="utf-8") as f:
        return ScheduleConfig.model_validate(yaml.safe_load(f))
