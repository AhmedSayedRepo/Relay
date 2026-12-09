from dataclasses import asdict, replace
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Annotated, Any, Literal, cast
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
)
from pydantic import BaseModel, Field

from relay.application.operations import date_window
from relay.domain.agent import JsonValue
from relay.domain.operations import DateWindow, DuplicateGroupQuery, TransactionQuery
from relay.domain.review_categories import CATEGORIES, categorize
from relay.domain.search import SearchField, plain
from relay.infrastructure.config import Settings
from relay.infrastructure.repositories import SqlUnitOfWork
from relay.presentation.dependencies import (
    AuthenticatedUser,
    current_user,
    unit_of_work,
)
from relay.presentation.operations_dependencies import Service
from relay.presentation.operations_schemas import (
    DuplicateResolutionRequest,
    OperationData,
    OperationPage,
    RetryResponse,
)

router = APIRouter(tags=["Operator product"], dependencies=[Depends(current_user)])


def _dates(
    date_from: date | None, date_to: date | None, zone: tzinfo = UTC
) -> tuple[date, date]:
    """Default range: the last 30 days, ending today in ``zone`` (the zone the
    window is built in, so the first hours of a Cairo day are not left out)."""
    today = datetime.now(zone).date()
    return date_from or today - timedelta(days=29), date_to or today


def _transaction_query(
    *,
    date_from: date | None,
    date_to: date | None,
    search: str | None,
    review_status: str | None,
    duplicate_status: str | None,
    receipt_type: str | None,
    currency: str | None,
    device_id: UUID | None,
    source_type: str | None,
    processing_status: str | None,
    sort_by: str,
    sort_direction: str,
    limit: int,
    offset: int,
    window: DateWindow | None = None,
    search_field: str = "all",
) -> TransactionQuery:
    start, end = _dates(date_from, date_to)
    return TransactionQuery(
        window=window or date_window(start, end),
        search=plain(search) or None if search else None,
        search_field=search_field,
        review_status=review_status,
        duplicate_status=duplicate_status,
        receipt_type=receipt_type,
        currency=currency.upper() if currency else None,
        device_id=device_id,
        source_type=source_type,
        processing_status=processing_status,
        sort_by=sort_by,
        sort_direction=sort_direction,
        limit=limit,
        offset=offset,
    )


@router.get("/dashboard", response_model=OperationData)
async def dashboard(
    service: Service,
    request: Request,
    date_from: date | None = None,
    date_to: date | None = None,
    time_from: time | None = None,
    time_to: time | None = None,
) -> dict[str, JsonValue]:
    # Same basis as Reports: when receipts reached the phone's folder.
    return await service.dashboard(
        _folder_window(request, date_from, date_to, time_from, time_to)
    )


@router.get("/alerts")
async def alerts(
    request: Request, uow: Annotated[SqlUnitOfWork, Depends(unit_of_work)]
) -> dict[str, JsonValue]:
    """Warnings that need someone now: a silent receipt phone, a bank SMS
    with no receipt (see relay.infrastructure.alerts)."""
    from relay.infrastructure.alerts import current_alerts

    settings = cast(Settings, request.app.state.settings)
    found = await current_alerts(uow.session, settings)
    return {"alerts": cast(JsonValue, found)}


@router.get("/transactions", response_model=OperationPage)
async def transactions(
    service: Service,
    request: Request,
    uow: Annotated[SqlUnitOfWork, Depends(unit_of_work)],
    date_from: date | None = None,
    date_to: date | None = None,
    time_from: time | None = None,
    time_to: time | None = None,
    search: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    search_field: SearchField = "all",
    review_status: (
        Literal["AUTO_ACCEPTED", "NEEDS_REVIEW", "REJECTED", "SET_ASIDE"] | None
    ) = None,
    duplicate_status: (
        Literal["DUPLICATE", "CANONICAL", "GROUPED", "UNIQUE", "COPY"] | None
    ) = None,
    receipt_type: Literal["INSTAPAY_TRANSFER_RECEIPT", "UNKNOWN_RECEIPT"] | None = None,
    currency: Annotated[str | None, Query(pattern=r"^[A-Za-z]{3}$")] = None,
    device_id: UUID | None = None,
    source_type: Literal["saf_tree"] | None = None,
    processing_status: (
        Literal[
            "PENDING", "PROCESSING", "SUCCEEDED", "NEEDS_REVIEW", "FAILED", "SKIPPED"
        ]
        | None
    ) = None,
    sort_by: Literal[
        "folder_at",
        "created_at",
        "transaction_occurred_at",
        "amount",
        "reference",
        "review_status",
    ] = "folder_at",
    sort_direction: Literal["asc", "desc"] = "desc",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> OperationPage:
    values = locals().copy()
    for name in ("service", "request", "uow", "time_from", "time_to"):
        values.pop(name)
    # Same day basis as the dashboard: when the image reached the folder.
    values["window"] = _folder_window(request, date_from, date_to, time_from, time_to)
    query = _transaction_query(**values)
    rows, total = await service.transactions(query)
    if review_status == "SET_ASIDE":
        from relay.infrastructure.set_aside import sms_notes

        settings = cast(Settings, request.app.state.settings)
        await sms_notes(
            uow.session,
            cast(list[dict[str, Any]], rows),
            ZoneInfo(settings.receipt_timezone),
        )
    return OperationPage(items=rows, total=total, limit=limit, offset=offset)


@router.post("/receipts/{candidate_id}/reopen", status_code=204)
async def reopen_receipt(
    candidate_id: UUID,
    user: AuthenticatedUser,
    uow: Annotated[SqlUnitOfWork, Depends(unit_of_work)],
) -> Response:
    """Bring a rejected or hidden receipt back to Review (audited)."""
    from relay.infrastructure.set_aside import reopen

    await reopen(uow.session, candidate_id, user.id)
    return Response(status_code=204)


class RestoreWithSms(BaseModel):
    sms_event_id: UUID


@router.post("/receipts/{candidate_id}/restore-with-sms", status_code=204)
async def restore_receipt_with_sms(
    candidate_id: UUID,
    body: RestoreWithSms,
    request: Request,
    user: AuthenticatedUser,
) -> Response:
    """Bring a rejected receipt back and confirm it with an unused bank SMS
    that shows its amount (audited)."""
    from relay.infrastructure.set_aside import restore_with_sms

    state = request.app.state
    await restore_with_sms(
        state.database,
        state.object_storage,
        state.settings,
        candidate_id,
        body.sms_event_id,
        user.id,
    )
    return Response(status_code=204)


@router.get("/shifts")
async def shifts(
    request: Request,
    uow: Annotated[SqlUnitOfWork, Depends(unit_of_work)],
    day: date | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> dict[str, JsonValue]:
    """A branch's shifts: a day's (today by default), oldest first; or, with
    ``date_from`` and ``date_to`` (at most 62 days), every shift in those
    days, newest first. The open one is always included as ``open``.

    With several branches and none chosen: no shifts, only each branch's
    open one (``open_by_branch``); shifts are per branch."""
    from relay.infrastructure.shifts import as_dict, current, of_day, of_days
    from relay.infrastructure.tenancy import branches_of, shift_branch

    zone = ZoneInfo(cast(Settings, request.app.state.settings).receipt_timezone)
    branch = await shift_branch(uow.session)
    if branch is None:
        opens: list[JsonValue] = []
        for row in await branches_of(uow.session):
            if row.active:
                shift = await current(uow.session, zone, row.id)
                opens.append(cast(JsonValue, as_dict(shift) | branch_names(row)))
        return {"items": [], "open": None, "open_by_branch": opens}
    if date_from is not None or date_to is not None:
        if date_from is None or date_to is None or date_to < date_from:
            raise HTTPException(422, "date_from and date_to go together, in order.")
        if (date_to - date_from).days > 61:
            raise HTTPException(422, "At most 62 days of shifts at a time.")
        rows = await of_days(uow.session, date_from, date_to, zone, branch)
        open_shift = await current(uow.session, zone, branch)
        return {
            "date_from": date_from.isoformat(),
            "date_to": date_to.isoformat(),
            "items": [as_dict(row) for row in rows],
            "open": cast(JsonValue, as_dict(open_shift)),
        }
    chosen = day or datetime.now(UTC).astimezone(zone).date()
    rows = await of_day(uow.session, chosen, zone, branch)
    open_shift = await current(uow.session, zone, branch)
    return {
        "day": chosen.isoformat(),
        "items": [as_dict(row) for row in rows],
        "open": cast(JsonValue, as_dict(open_shift)),
    }


def branch_names(row: Any) -> dict[str, JsonValue]:
    return {"branch_name": row.name, "branch_name_ar": row.name_ar}


class CloseShift(BaseModel):
    note: Annotated[str | None, Field(max_length=500)] = None
    # The portal language of whoever closes it: the report email and its
    # Excel file come in that language.
    language: Literal["en", "ar"] = "en"


@router.post("/shifts/close")
async def close_shift(
    body: CloseShift,
    user: AuthenticatedUser,
    request: Request,
    background: BackgroundTasks,
    uow: Annotated[SqlUnitOfWork, Depends(unit_of_work)],
) -> dict[str, JsonValue]:
    """Close the branch's open shift now and open the next; the closed
    shift's report is emailed with its Excel list."""
    from relay.application.errors import Conflict
    from relay.infrastructure.company_settings import day_end
    from relay.infrastructure.daily_report import send_shift_report
    from relay.infrastructure.shifts import ShiftJustOpened, as_dict, close
    from relay.infrastructure.tenancy import current_tenant, shift_branch

    settings = cast(Settings, request.app.state.settings)
    if await day_end(uow.session, current_tenant(uow.session)) is not None:
        raise Conflict("This company works by date: each day closes by itself.")
    branch = await shift_branch(uow.session)
    if branch is None:
        raise HTTPException(422, "Choose a branch: shifts are per branch.")
    try:
        closed, opened = await close(
            uow.session,
            user.id,
            body.note,
            ZoneInfo(settings.receipt_timezone),
            branch,
        )
    except ShiftJustOpened:
        raise Conflict("shift_just_opened") from None
    report = as_dict(closed)
    background.add_task(send_shift_report, settings, report, body.language)
    return {
        "closed": cast(JsonValue, report),
        "opened": cast(JsonValue, as_dict(opened)),
    }


class ReceiptIds(BaseModel):
    ids: Annotated[list[UUID], Field(min_length=1, max_length=100)]


@router.post("/receipts/reject-copies")
async def reject_copies_route(
    body: ReceiptIds,
    user: AuthenticatedUser,
    uow: Annotated[SqlUnitOfWork, Depends(unit_of_work)],
) -> dict[str, JsonValue]:
    """Reject receipts waiting in Review as copies of another receipt."""
    from relay.infrastructure.copies import reject_copies

    done = await reject_copies(uow.session, body.ids, user.id)
    return {"rejected": done, "skipped": len(set(body.ids)) - done}


@router.post("/receipts/{candidate_id}/not-a-copy", status_code=204)
async def not_a_copy_route(
    candidate_id: UUID,
    user: AuthenticatedUser,
    uow: Annotated[SqlUnitOfWork, Depends(unit_of_work)],
) -> Response:
    """A different payment after all: checked like any other receipt."""
    from relay.infrastructure.copies import not_a_copy

    await not_a_copy(uow.session, candidate_id, user.id)
    return Response(status_code=204)


class DeleteReceipts(BaseModel):
    ids: Annotated[list[UUID], Field(min_length=1, max_length=100)]


@router.post("/receipts/delete")
async def delete_receipts(
    body: DeleteReceipts,
    user: AuthenticatedUser,
    request: Request,
    uow: Annotated[SqlUnitOfWork, Depends(unit_of_work)],
) -> dict[str, JsonValue]:
    """Delete rejected or hidden receipts for good, with their photos
    (admins only; each one recorded in the operator audit)."""
    from relay.infrastructure.set_aside import delete_set_aside

    settings = cast(Settings, request.app.state.settings)
    deleted, files = await delete_set_aside(
        uow.session, body.ids, user.id, settings.operator_audit_retention_days
    )
    storage = request.app.state.object_storage
    for key in files:
        try:
            storage.delete(key)
        except OSError:
            pass  # the nightly cleanup removes files left behind
    return {"deleted": deleted, "skipped": len(set(body.ids)) - deleted}


@router.get("/receipts/{candidate_id}/unused-sms")
async def receipt_unused_sms(
    candidate_id: UUID,
    request: Request,
    uow: Annotated[SqlUnitOfWork, Depends(unit_of_work)],
) -> dict[str, JsonValue]:
    """Unused bank SMS that day with an amount this receipt shows: asked
    before a reject, so a real receipt is not thrown away."""
    from relay.infrastructure.set_aside import unused_sms_for

    settings = cast(Settings, request.app.state.settings)
    found = await unused_sms_for(
        uow.session, candidate_id, ZoneInfo(settings.receipt_timezone)
    )
    return {"items": cast(JsonValue, found)}


@router.get("/transactions/{candidate_id}", response_model=OperationData)
async def transaction(candidate_id: UUID, service: Service) -> dict[str, JsonValue]:
    return await service.transaction(candidate_id)


@router.get("/duplicate-groups", response_model=OperationPage)
async def duplicate_groups(
    service: Service,
    date_from: date | None = None,
    date_to: date | None = None,
    search: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    device_id: UUID | None = None,
    currency: Annotated[str | None, Query(pattern=r"^[A-Za-z]{3}$")] = None,
    receipt_type: Literal["INSTAPAY_TRANSFER_RECEIPT", "UNKNOWN_RECEIPT"] | None = None,
    sort_by: Literal["created_at", "reference", "size"] = "created_at",
    sort_direction: Literal["asc", "desc"] = "desc",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> OperationPage:
    start, end = _dates(date_from, date_to)
    query = DuplicateGroupQuery(
        window=date_window(start, end),
        search=" ".join(search.split()) if search else None,
        device_id=device_id,
        currency=currency.upper() if currency else None,
        receipt_type=receipt_type,
        sort_by=sort_by,
        sort_direction=sort_direction,
        limit=limit,
        offset=offset,
    )
    rows, total = await service.duplicate_groups(query)
    return OperationPage(items=rows, total=total, limit=limit, offset=offset)


@router.get("/duplicate-groups/{group_id}", response_model=OperationData)
async def duplicate_group(
    group_id: UUID,
    service: Service,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> dict[str, JsonValue]:
    return await service.duplicate_group(group_id, limit=limit, offset=offset)


@router.post(
    "/duplicate-groups/{group_id}/members/{candidate_id}/resolution",
    response_model=OperationData,
)
async def resolve_duplicate(
    group_id: UUID,
    candidate_id: UUID,
    body: DuplicateResolutionRequest,
    service: Service,
    actor: AuthenticatedUser,
) -> dict[str, JsonValue]:
    return await service.resolve_duplicate(
        group_id, candidate_id, actor.id, body.decision, body.note
    )


ReviewCategory = Literal["ready", "missing", "duplicate", "in_progress", "done"]
MAX_CATEGORIZED = 5000


def _review_query(
    window: DateWindow,
    search: str | None,
    device_id: UUID | None,
    sort_by: str,
    sort_direction: str,
    limit: int,
    offset: int,
    search_field: str = "all",
) -> TransactionQuery:
    return _transaction_query(
        search_field=search_field,
        date_from=None,
        date_to=None,
        search=search,
        review_status="NEEDS_REVIEW",
        duplicate_status=None,
        receipt_type=None,
        currency=None,
        device_id=device_id,
        source_type=None,
        processing_status=None,
        sort_by=sort_by,
        sort_direction=sort_direction,
        limit=limit,
        offset=offset,
        window=window,
    )


async def _categorized(
    service: Service, query: TransactionQuery
) -> tuple[list[dict[str, JsonValue]], dict[str, str]]:
    rows: list[dict[str, JsonValue]] = []
    while len(rows) < MAX_CATEGORIZED:
        page, total = await service.transactions(
            replace(query, limit=100, offset=len(rows))
        )
        rows.extend(page)
        if not page or len(rows) >= total:
            break
    return rows, categorize(rows)


@router.get("/review-queue", response_model=OperationPage)
async def review_queue(
    service: Service,
    request: Request,
    date_from: date | None = None,
    date_to: date | None = None,
    time_from: time | None = None,
    time_to: time | None = None,
    search: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    search_field: SearchField = "all",
    device_id: UUID | None = None,
    category: ReviewCategory | None = None,
    sort_by: Literal[
        "folder_at", "created_at", "transaction_occurred_at", "amount", "reference"
    ] = "folder_at",
    sort_direction: Literal["asc", "desc"] = "desc",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> OperationPage:
    query = _review_query(
        _folder_window(request, date_from, date_to, time_from, time_to),
        search,
        device_id,
        sort_by,
        sort_direction,
        limit,
        offset,
        search_field,
    )
    if category is None:
        rows, total = await service.transactions(query)
        return OperationPage(items=rows, total=total, limit=limit, offset=offset)
    everything, categories = await _categorized(service, query)
    matching = [row for row in everything if categories[str(row["id"])] == category]
    for row in matching:
        row["review_category"] = category
    return OperationPage(
        items=matching[offset : offset + limit],
        total=len(matching),
        limit=limit,
        offset=offset,
    )


@router.get("/review-queue/categories", response_model=OperationData)
async def review_categories(
    service: Service,
    request: Request,
    date_from: date | None = None,
    date_to: date | None = None,
    time_from: time | None = None,
    time_to: time | None = None,
    search: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    search_field: SearchField = "all",
    device_id: UUID | None = None,
) -> dict[str, JsonValue]:
    query = _review_query(
        _folder_window(request, date_from, date_to, time_from, time_to),
        search,
        device_id,
        "folder_at",
        "desc",
        100,
        0,
        search_field,
    )
    _, categories = await _categorized(service, query)
    values = list(categories.values())
    return {name: values.count(name) for name in CATEGORIES}


@router.post("/processing/jobs/{job_id}/retry", response_model=RetryResponse)
async def retry_processing(
    job_id: UUID, service: Service, actor: AuthenticatedUser
) -> RetryResponse:
    job = await service.retry_processing(job_id, actor.id)
    value = asdict(job)
    return RetryResponse(
        id=str(value["id"]),
        status=job.status.value,
        attempt_count=job.attempt_count,
        max_attempts=job.max_attempts,
        next_attempt_at=job.next_attempt_at.isoformat(),
    )


@router.get("/operations/devices", response_model=OperationPage)
async def devices(
    service: Service,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> OperationPage:
    rows, total = await service.devices(limit=limit, offset=offset)
    return OperationPage(items=rows, total=total, limit=limit, offset=offset)


def _folder_window(
    request: Request,
    date_from: date | None,
    date_to: date | None,
    time_from: time | None,
    time_to: time | None,
) -> DateWindow:
    """Reports filter by when the image reached the phone's receipts folder,
    in the receipts' local time zone."""
    settings = cast(Settings, request.app.state.settings)
    zone = ZoneInfo(settings.receipt_timezone)
    start, end = _dates(date_from, date_to, zone)
    return date_window(
        start,
        end,
        zone=zone,
        time_from=time_from,
        time_to=time_to,
        folder_time=True,
    )


@router.get("/reports/summary", response_model=OperationData)
async def report_summary(
    service: Service,
    request: Request,
    date_from: date | None = None,
    date_to: date | None = None,
    time_from: time | None = None,
    time_to: time | None = None,
) -> dict[str, JsonValue]:
    return await service.dashboard(
        _folder_window(request, date_from, date_to, time_from, time_to)
    )


@router.get("/reports/export.xlsx")
async def export_report(
    service: Service,
    actor: AuthenticatedUser,
    request: Request,
    date_from: date | None = None,
    date_to: date | None = None,
    time_from: time | None = None,
    time_to: time | None = None,
    search: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    review_status: Literal["AUTO_ACCEPTED", "NEEDS_REVIEW", "REJECTED"] | None = None,
    duplicate_status: (
        Literal["DUPLICATE", "CANONICAL", "GROUPED", "UNIQUE"] | None
    ) = None,
    receipt_type: Literal["INSTAPAY_TRANSFER_RECEIPT", "UNKNOWN_RECEIPT"] | None = None,
    currency: Annotated[str | None, Query(pattern=r"^[A-Za-z]{3}$")] = None,
    device_id: UUID | None = None,
    source_type: Literal["saf_tree"] | None = None,
    processing_status: (
        Literal[
            "PENDING", "PROCESSING", "SUCCEEDED", "NEEDS_REVIEW", "FAILED", "SKIPPED"
        ]
        | None
    ) = None,
    sort_by: Literal[
        "created_at", "transaction_occurred_at", "amount", "reference", "review_status"
    ] = "created_at",
    sort_direction: Literal["asc", "desc"] = "desc",
    language: Literal["en", "ar"] = "en",
    # The dashboard's chosen shift, named on the Excel summary.
    shift: Annotated[int | None, Query(ge=1, le=99)] = None,
) -> Response:
    values = locals().copy()
    values.update({"limit": 100, "offset": 0})
    for key in (
        "service",
        "actor",
        "request",
        "time_from",
        "time_to",
        "language",
        "shift",
    ):
        values.pop(key)
    query = replace(
        _transaction_query(**values),
        window=_folder_window(request, date_from, date_to, time_from, time_to),
    )
    values.update({"time_from": time_from, "time_to": time_to})
    filters: dict[str, JsonValue] = {
        key: value.isoformat() if isinstance(value, date | time) else str(value)
        for key, value in values.items()
        if value is not None and key not in {"limit", "offset"}
    }
    if shift is not None:
        filters["shift"] = shift
    content = await service.export(query, actor.id, filters)
    if language == "ar":
        from relay.infrastructure.report_language import arabic_workbook

        content = arabic_workbook(content)
    filename = f"relay-transactions-{query.window.start.date().isoformat()}-to-"
    filename += (
        f"{(query.window.end_exclusive.date() - timedelta(days=1)).isoformat()}.xlsx"
    )
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
