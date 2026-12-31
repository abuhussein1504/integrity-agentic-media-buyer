import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from app.agent.deps import OutgoingFile
from app.agent.runner import handle_message
from app.api import schemas
from app.api.deps import SessionDep, UserDep, chat_lock
from app.db.models import File, JobRun, Schedule
from app.db.repositories import audit as audit_repo
from app.db.repositories import customers as customers_repo
from app.db.repositories import files as files_repo
from app.db.repositories import profiles as profiles_repo
from app.db.repositories import research as research_repo
from app.db.repositories import saved_reports as reports_repo
from app.db.repositories import schedules as schedules_repo

router = APIRouter(prefix="/api/v1")

Limit = Annotated[int, Query(ge=1, le=100)]


def _file_out(record: File) -> schemas.FileOut:
    return schemas.FileOut(
        id=record.id,
        kind=record.kind,
        filename=record.filename,
        size_bytes=record.size_bytes,
        created_at=record.created_at,
        download_url=f"/api/v1/files/{record.id}/download",
    )


def _run_out(run: JobRun, schedule: Schedule) -> schemas.RunOut:
    return schemas.RunOut(
        id=run.id,
        schedule_id=schedule.id,
        schedule_kind=schedule.kind,
        period=run.period_key,
        status=run.status,
        started_at=run.created_at,
        finished_at=run.finished_at,
        error=run.error,
    )


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/me", response_model=schemas.Me)
async def me(user: UserDep) -> schemas.Me:
    return schemas.Me(
        id=user.id, full_name=user.full_name, role=user.role, sees_all_clients=user.all_customers
    )


@router.post("/chat", response_model=schemas.ChatOut)
async def chat(
    body: schemas.ChatIn,
    user: UserDep,
    session: SessionDep,
) -> schemas.ChatOut:
    """Send a message to the agent. This can take up to a minute: use a timeout of 120 seconds."""
    outbox: list[OutgoingFile] = []
    async with chat_lock(user):
        reply = await handle_message(session, user, body.message, outbox=outbox)
        found = await files_repo.files_by_path(session, user, [str(f.path) for f in outbox])
    return schemas.ChatOut(reply=reply, files=[_file_out(f) for f in found.values()])


@router.get("/clients", response_model=list[schemas.ClientSummary])
async def clients(
    user: UserDep,
    session: SessionDep,
    q: Annotated[str, Query(max_length=100)] = "",
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[schemas.ClientSummary]:
    found = await customers_repo.find_customers(session, user, q, limit=limit)
    return [
        schemas.ClientSummary(
            id=c.id, name=c.name, industry=c.industry, status=c.status, web_links=c.web_links or {}
        )
        for c in found
    ]


@router.get("/clients/{client_id}", response_model=schemas.ClientDetail)
async def client_detail(
    client_id: uuid.UUID,
    user: UserDep,
    session: SessionDep,
) -> schemas.ClientDetail:
    details = await customers_repo.get_customer_details(session, user, client_id)
    if details is None:
        raise HTTPException(404, "Client not found")
    c = details.customer
    profile = (await profiles_repo.get_profiles(session, user, [c.id])).get(c.id)
    return schemas.ClientDetail(
        id=c.id,
        name=c.name,
        industry=c.industry,
        status=c.status,
        web_links=c.web_links or {},
        notes=c.notes,
        contacts=[
            schemas.ContactOut(
                full_name=x.full_name, job_title=x.job_title, email=x.email, phone=x.phone
            )
            for x in details.contacts
        ],
        recent_interactions=[
            schemas.InteractionOut(kind=i.kind, summary=i.summary, occurred_at=i.occurred_at)
            for i in details.interactions
        ],
        profile=schemas.ProfileOut(
            about=profile.about, sources=profile.sources, researched_at=profile.researched_at
        )
        if profile
        else None,
    )


@router.get("/findings", response_model=list[schemas.FindingOut])
async def findings(
    user: UserDep,
    session: SessionDep,
    client_id: uuid.UUID | None = None,
    days: Annotated[int, Query(ge=1, le=90)] = 7,
    limit: Limit = 20,
) -> list[schemas.FindingOut]:
    if (
        client_id is not None
        and await customers_repo.get_accessible_customer(session, user, client_id) is None
    ):
        raise HTTPException(404, "Client not found")
    rows = await research_repo.recent_findings(session, user, client_id, days=days, limit=limit)
    return [
        schemas.FindingOut(
            id=f.id,
            client_id=f.customer_id,
            client_name=name,
            topic=f.topic,
            summary=f.summary,
            source_url=f.source_url,
            source_title=f.source_title,
            fetched_at=f.fetched_at,
        )
        for f, name in rows
    ]


@router.get("/reports", response_model=list[schemas.ReportOut])
async def reports(
    user: UserDep,
    session: SessionDep,
    kind: Annotated[str | None, Query(pattern="^(report|brief)$")] = None,
    limit: Limit = 20,
) -> list[schemas.ReportOut]:
    rows = await reports_repo.list_reports(session, user, kind, limit)
    return [
        schemas.ReportOut(
            id=r.id,
            kind=r.kind,
            title=r.title,
            client_names=[str(n) for n in r.client_names],
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.get("/reports/{report_id}", response_model=schemas.ReportDetail)
async def report_detail(
    report_id: uuid.UUID,
    user: UserDep,
    session: SessionDep,
) -> schemas.ReportDetail:
    r = await reports_repo.get_report(session, user, report_id)
    if r is None:
        raise HTTPException(404, "Report not found")
    return schemas.ReportDetail(
        id=r.id,
        kind=r.kind,
        title=r.title,
        client_names=[str(n) for n in r.client_names],
        created_at=r.created_at,
        text=r.text,
    )


@router.get("/schedules", response_model=list[schemas.ScheduleOut])
async def schedules(user: UserDep, session: SessionDep) -> list[schemas.ScheduleOut]:
    out: list[schemas.ScheduleOut] = []
    for schedule, last in await schedules_repo.list_user_schedules(session, user, limit=50):
        out.append(
            schemas.ScheduleOut(
                id=schedule.id,
                kind=schedule.kind,
                run_time=schedule.run_time,
                timezone=schedule.timezone,
                clients=schedules_repo.client_names_of(schedule),
                as_word=bool((schedule.params or {}).get("as_word")),
                last_run=_run_out(last, schedule) if last else None,
            )
        )
    return out


@router.delete("/schedules/{schedule_id}", status_code=204)
async def stop_schedule(
    schedule_id: uuid.UUID,
    user: UserDep,
    session: SessionDep,
) -> None:
    stopped = await schedules_repo.stop_user_schedule(session, user, schedule_id)
    if stopped is None:
        raise HTTPException(404, "Schedule not found")
    await audit_repo.log_action(session, user, "api.stop_schedule", "schedule", str(schedule_id))
    await session.commit()


@router.get("/runs", response_model=list[schemas.RunOut])
async def runs(
    user: UserDep,
    session: SessionDep,
    limit: Limit = 20,
) -> list[schemas.RunOut]:
    return [_run_out(r, s) for r, s in await schedules_repo.recent_runs(session, user, limit)]


@router.get("/activity", response_model=list[schemas.ActivityOut])
async def activity(
    user: UserDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[schemas.ActivityOut]:
    rows = await audit_repo.recent_actions(session, user, limit)
    return [
        schemas.ActivityOut(
            action=a.action,
            target_type=a.target_type,
            target_id=a.target_id,
            details=a.details,
            created_at=a.created_at,
        )
        for a in rows
    ]


@router.get("/files", response_model=list[schemas.FileOut])
async def files(
    user: UserDep,
    session: SessionDep,
    limit: Limit = 20,
) -> list[schemas.FileOut]:
    return [_file_out(f) for f in await files_repo.list_files(session, user, limit)]


@router.get("/files/{file_id}/download")
async def download(
    file_id: uuid.UUID,
    user: UserDep,
    session: SessionDep,
) -> FileResponse:
    record = await files_repo.get_file(session, user, file_id)
    if record is None or not Path(record.storage_path).is_file():
        raise HTTPException(404, "File not found")
    return FileResponse(record.storage_path, filename=record.filename)
