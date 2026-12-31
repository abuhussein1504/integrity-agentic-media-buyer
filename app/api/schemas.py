import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class Me(BaseModel):
    id: uuid.UUID
    full_name: str
    role: str
    sees_all_clients: bool


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class FileOut(BaseModel):
    id: uuid.UUID
    kind: str
    filename: str
    size_bytes: int
    created_at: datetime
    download_url: str


class ChatOut(BaseModel):
    reply: str
    files: list[FileOut]


class ClientSummary(BaseModel):
    id: uuid.UUID
    name: str
    industry: str | None
    status: str
    web_links: dict[str, Any]


class ContactOut(BaseModel):
    full_name: str
    job_title: str | None
    email: str | None
    phone: str | None


class InteractionOut(BaseModel):
    kind: str
    summary: str
    occurred_at: datetime


class ProfileOut(BaseModel):
    about: str | None
    sources: list[Any]
    researched_at: datetime


class ClientDetail(ClientSummary):
    notes: str | None
    contacts: list[ContactOut]
    recent_interactions: list[InteractionOut]
    profile: ProfileOut | None


class FindingOut(BaseModel):
    id: uuid.UUID
    client_id: uuid.UUID | None
    client_name: str
    topic: str
    summary: str
    source_url: str
    source_title: str | None
    fetched_at: datetime


class ReportOut(BaseModel):
    id: uuid.UUID
    kind: str
    title: str
    client_names: list[str]
    created_at: datetime


class ReportDetail(ReportOut):
    text: str


class RunOut(BaseModel):
    id: uuid.UUID
    schedule_id: uuid.UUID
    schedule_kind: str
    period: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    error: str | None


class ScheduleOut(BaseModel):
    id: uuid.UUID
    kind: str
    run_time: str
    timezone: str
    clients: list[str]
    as_word: bool
    last_run: RunOut | None


class ActivityOut(BaseModel):
    action: str
    target_type: str | None
    target_id: str | None
    details: dict[str, Any]
    created_at: datetime
