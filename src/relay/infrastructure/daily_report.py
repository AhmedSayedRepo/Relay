"""End-of-day summary email for the admin, with the day's Excel export."""

from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from relay.application.operations import OperationsService, date_window
from relay.domain.agent import JsonValue
from relay.domain.operations import DateWindow, TransactionQuery
from relay.domain.users import Role
from relay.infrastructure.config import Settings
from relay.infrastructure.database import Database
from relay.infrastructure.email_settings import mail_config
from relay.infrastructure.excel_export import OpenpyxlWorkbookExporter
from relay.infrastructure.mailer import SmtpMailer
from relay.infrastructure.report_language import CORRECTION_NOTE
from relay.infrastructure.repositories import SqlUnitOfWork
from relay.infrastructure.sms_verification_repository import (
    build_sms_verification_service,
)

SEND_HOUR = 23  # cron runs hourly at :59; only the 23:59 run sends


def _money(items: Any) -> str:
    rows = items if isinstance(items, list) else []
    parts = [
        f"{float(item.get('amount') or 0):,.2f} {item.get('currency')}"
        for item in rows
        if isinstance(item, dict)
    ]
    return ", ".join(parts) or "0.00 EGP"


def _number(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _subject(day: date, shift: dict[str, Any] | None) -> str:
    if not shift or (shift.get("by_day") and not shift.get("correction")):
        return f"Relay daily report: {day.isoformat()}"
    if shift.get("by_day"):
        return f"Relay daily correction: {day.isoformat()}"
    kind = "correction" if shift.get("correction") else "report"
    return f"Relay shift {kind}: {day.isoformat()} shift {shift['number']}"


def _changed_title(shift: dict[str, Any] | None) -> str:
    if (shift or {}).get("by_day"):
        return "Changed after the day closed"
    return "Changed after the shift closed"


def _amounts(money: Any, signed: bool = False) -> str:
    items = money.items() if isinstance(money, dict) else []
    parts = [
        f"{float(amount):{'+' if signed else ''},.2f} {currency}"
        for currency, amount in items
    ]
    return ", ".join(parts) or "0.00 EGP"


def _changes(correction: dict[str, Any]) -> list[tuple[str, str]]:
    """At close, now and the difference, as label and value."""
    before, after = correction.get("before") or {}, correction.get("after") or {}
    change = correction.get("change") or {}
    was, now = _number(before.get("count")), _number(after.get("count"))
    return [
        (
            "At the last report",
            f"{_amounts(before.get('money'))} ({was} receipts)",
        ),
        (
            "Now",
            f"{_amounts(after.get('money'))} ({now} receipts)",
        ),
        (
            "Difference",
            # A left-to-right mark keeps the "+" in front in Arabic.
            "\u200e"
            f"{_amounts(change.get('money'), signed=True)} "
            f"({_number(change.get('count')):+d} receipts)",
        ),
    ]


def render(
    day: date,
    summary: dict[str, Any],
    sms: dict[str, Any],
    shift: dict[str, Any] | None = None,
    brand: Any = None,
) -> tuple[str, str]:
    """Plain-text and HTML bodies for one day's report, or one shift's
    (``brand``: the company's look, email_layout.Brand)."""
    sms_status = summary.get("sms_by_status") or {}
    bank = sms.get("counts") or {}
    facts = [
        ("Confirmed money", _money(summary.get("totals_by_currency"))),
        ("Confirmed receipts", _number(summary.get("final_transaction_count"))),
        ("Auto-confirmed", _number(summary.get("auto_confirmed_count"))),
        ("Confirmed by a reviewer", _number(summary.get("manual_confirmed_count"))),
        ("Waiting for review", _number(summary.get("needs_review_count"))),
        ("Duplicate groups", _number(summary.get("duplicate_group_count"))),
    ]
    matching = [
        ("Receipts matched to a bank SMS", _number(sms_status.get("VERIFIED"))),
        ("Receipts waiting for an SMS", _number(sms_status.get("WAITING"))),
        ("Receipts with no matching SMS", _number(sms_status.get("UNMATCHED"))),
        ("Receipts with several possible SMS", _number(sms_status.get("AMBIGUOUS"))),
        ("Bank SMS used for a receipt", _number(bank.get("MATCHED"))),
        ("Bank SMS not used yet", _number(bank.get("UNUSED"))),
        ("Unused SMS money", _money(sms.get("unused_totals"))),
        ("SMS without an amount", _number(bank.get("NO_AMOUNT"))),
    ]
    activity = [
        ("Receipt images received", _number(summary.get("receipt_image_activity"))),
        ("Bank SMS received", _number(summary.get("sms_activity"))),
        ("Images still processing", _number(summary.get("pending_processing_count"))),
        ("Images that failed", _number(summary.get("processing_failure_count"))),
    ]
    phones = [
        item
        for item in summary.get("transactions_by_device") or []
        if isinstance(item, dict)
    ]
    title = _subject(day, shift)
    lines = [title, ""]
    correction = (shift or {}).get("correction")
    if isinstance(correction, dict):
        lines += [_changed_title(shift)]
        lines += [f"  {label}: {value}" for label, value in _changes(correction)]
        lines += [f"  {CORRECTION_NOTE}", ""]
    for heading, rows in (
        ("Summary", facts),
        ("Bank SMS matching", matching),
        ("Activity", activity),
    ):
        lines += [heading] + [f"  {label}: {value}" for label, value in rows] + [""]
    lines.append("Per phone (received / confirmed / SMS matched / confirmed money)")
    for item in phones:
        lines.append(
            f"  {item.get('device_name')}: {_number(item.get('count'))} / "
            f"{_number(item.get('confirmed_count'))} / "
            f"{_number(item.get('sms_verified_count'))} / "
            f"{float(item.get('confirmed_amount') or 0):,.2f} EGP"
        )
    if not phones:
        lines.append("  No receipts today.")
    lines += ["", "The full list is in the attached Excel file."]

    html = _html(day, summary, sms, matching, activity, phones, shift, brand)
    return "\n".join(lines), html


def _html(
    day: date,
    summary: dict[str, Any],
    sms: dict[str, Any],
    matching: list[tuple[str, Any]],
    activity: list[tuple[str, Any]],
    phones: list[dict[str, Any]],
    shift: dict[str, Any] | None = None,
    brand: Any = None,
) -> str:
    """The QA-Studio-style HTML body (see email_layout)."""
    from relay.infrastructure import email_layout as layout

    bank = sms.get("counts") or {}
    waiting = _number(summary.get("needs_review_count"))
    unused = _number(bank.get("UNUSED"))
    strip = layout.kpis(
        [
            ("Confirmed money", _money(summary.get("totals_by_currency")), "ok"),
            (
                "Confirmed",
                str(_number(summary.get("final_transaction_count"))),
                "brand",
            ),
            ("Needs review", str(waiting), "warn" if waiting else "muted"),
            ("SMS not used", str(unused), "bad" if unused else "muted"),
        ]
    )
    phone_rows = [
        (
            str(item.get("device_name") or ""),
            str(_number(item.get("count"))),
            str(_number(item.get("confirmed_count"))),
            str(_number(item.get("sms_verified_count"))),
            f"{float(item.get('confirmed_amount') or 0):,.2f}",
        )
        for item in phones
    ]
    status_rows = [
        (
            "Auto-confirmed (bank SMS)",
            _number(summary.get("auto_confirmed_count")),
        ),
        (
            "Confirmed by a reviewer",
            _number(summary.get("manual_confirmed_count")),
        ),
        ("Waiting for review", waiting),
        (
            "Duplicate groups",
            _number(summary.get("duplicate_group_count")),
        ),
    ]
    correction = (shift or {}).get("correction")
    # A company that works by date: its "shift" is the day.
    by_day = bool((shift or {}).get("by_day"))
    changed = (
        [
            layout.section_head(_changed_title(shift), dot=layout.ACCENT)
            + "<div style='margin-top:14px'>"
            + layout.facts(_changes(correction))
            + layout.note(CORRECTION_NOTE)
            + "</div>"
        ]
        if isinstance(correction, dict)
        else []
    )
    sections = changed + [
        layout.section_head("Per phone", len(phones))
        + "<div style='margin-top:14px'>"
        + layout.table(
            ("Phone", "Received", "Confirmed", "SMS matched", "Money (EGP)"),
            phone_rows,
            right=(1, 2, 3, 4),
            empty="No receipts today.",
        )
        + "</div>",
        layout.section_head("Receipts")
        + "<div style='margin-top:14px'>"
        + layout.table(
            ("Status", "Count"),
            [(label, str(count)) for label, count in status_rows],
            right=(1,),
        )
        + "</div>",
        layout.section_head("Bank SMS matching", dot=layout.ACCENT)
        + "<div style='margin-top:14px'>"
        + layout.facts([(label, str(value)) for label, value in matching])
        + "</div>",
        layout.section_head("Activity", dot=layout.INK3)
        + "<div style='margin-top:14px'>"
        + layout.facts([(label, str(value)) for label, value in activity])
        + "</div>",
    ]
    return layout.page(
        kind=(
            ("Daily correction" if by_day else "Shift correction")
            if correction
            else "Shift report" if shift and not by_day else "Daily report"
        ),
        stamp=day.isoformat(),
        badge=(
            (
                ("DAY CORRECTED", "warn")
                if by_day
                else (f"SHIFT {shift['number']} CORRECTED", "warn")
            )
            if correction and shift
            else (
                (f"SHIFT {shift['number']}", "brand")
                if shift and not by_day
                else ("DAILY SUMMARY", "brand")
            )
        ),
        title=f"{day:%A %d %B %Y}",
        subtitle=(
            f"{shift['span']}, by when receipts reached each phone"
            if shift
            else "12:00 AM to 11:59 PM, by when receipts reached each phone"
        ),
        strip=strip,
        sections=sections,
        footer="The full list is attached as Excel.",
        brand=brand,
    )


async def send_daily_report(
    settings: Settings, *, force: bool = False, now: datetime | None = None
) -> bool:
    """Send today's report at 23:xx local time (or now, with ``force``)."""
    zone = ZoneInfo(settings.receipt_timezone)
    local = (now or datetime.now(UTC)).astimezone(zone)
    if not force and local.hour != SEND_HOUR:
        return False
    day = local.date()
    window = date_window(day, day, zone=zone, folder_time=True)
    # One report per company, each to its own address: a session with no
    # company would read every company's receipts into one email.
    from relay.infrastructure.tenancy import active_tenants

    database = Database(settings)
    try:
        async with database.session() as session:
            companies = await active_tenants(session)
    finally:
        await database.close()
    sent = False
    for company in companies:
        sent = await send_window_report(settings, day, window, company=company) or sent
    return sent


async def send_shift_report(
    settings: Settings, shift: dict[str, Any], language: str = "en"
) -> bool:
    """Send a closed shift's report: its counts and Excel list."""
    zone = ZoneInfo(settings.receipt_timezone)
    start = datetime.fromisoformat(str(shift["opened_at"]))
    end = datetime.fromisoformat(str(shift["closed_at"]))
    if end <= start:
        return False  # an empty shift: nothing to report
    span = f"{start.astimezone(zone):%I:%M %p} to {end.astimezone(zone):%I:%M %p}"
    window = DateWindow(start, end, folder_time=True)
    day = date.fromisoformat(str(shift["day"]))
    if "correction" not in shift and shift.get("id"):
        from relay.infrastructure.shift_corrections import record_close

        database = Database(settings)
        try:
            await record_close(database, str(shift["id"]))
        finally:
            await database.close()
    return await send_window_report(
        settings, day, window, shift | {"span": span}, language=language
    )


async def _bind_shift_branch(session: Any, branch_id: str, language: str) -> str | None:
    """Bind the session to the shift's branch; its name for the subject when
    the company has more than one branch."""
    from uuid import UUID

    from relay.infrastructure.tenancy import bind_branch, branches_of

    row = await bind_branch(session, UUID(branch_id))
    if row is None or len(await branches_of(session)) < 2:
        return None
    return (row.name_ar or row.name) if language == "ar" else row.name


async def send_window_report(
    settings: Settings,
    day: date,
    window: DateWindow,
    shift: dict[str, Any] | None = None,
    language: str = "en",
    to: str | None = None,
    company: Any = None,
) -> bool:
    """Email one period's report, in English or Arabic (the operator's
    portal language when they close a shift). ``to``: other addresses than
    the report addresses (the daily summary's own); ``company``: the
    company it is for, when no shift says so."""
    if company is None and not shift:
        raise ValueError("A report is for one company: name it, or a shift.")
    zone = ZoneInfo(settings.receipt_timezone)
    database = Database(settings)
    branch_name: str | None = None
    try:
        async with database.session(company) as session:
            if shift and shift.get("branch_id"):
                # A shift's report counts its own branch's receipts only.
                branch_name = await _bind_shift_branch(
                    session, str(shift["branch_id"]), language
                )
            config = await mail_config(session, settings)
            if config is None or not config.report_email:
                print("Report email is not configured; nothing sent.")
                return False
            from relay.infrastructure.branding import email_brand
            from relay.infrastructure.tenancy import current_tenant

            brand = await email_brand(
                session, current_tenant(session), settings.operator_public_url
            )
            from relay.infrastructure.company_settings import day_end

            if shift and await day_end(session, current_tenant(session)):
                shift = shift | {"by_day": True}
            if shift and not shift.get("by_day"):
                from relay.infrastructure.report_schedule import load

                # The company's admin may send its reports daily instead.
                if not (await load(session)).shift:
                    print("Shift reports are switched off; nothing sent.")
                    return False
            recipient: str = to or config.report_email
            mailer = SmtpMailer(config)
            uow = SqlUnitOfWork(session)
            service = OperationsService(
                uow,
                OpenpyxlWorkbookExporter(settings.receipt_timezone),
                audit_retention_days=settings.operator_audit_retention_days,
            )
            summary = await service.dashboard(window)
            sms = await build_sms_verification_service(uow, settings).bank_sms(
                window.start, window.end_exclusive, limit=1
            )
            active = await uow.users.list_active()
            admins = [user for user in active if user.role == Role.ADMIN]
            workbook: bytes | None = None
            if admins:
                filters: dict[str, JsonValue] = {
                    "date_from": day.isoformat(),
                    "date_to": day.isoformat(),
                }
                if shift:
                    filters["shift"] = int(shift["number"])
                    start, end = window.start, window.end_exclusive
                    filters["time_from"] = f"{start.astimezone(zone):%H:%M}"
                    filters["time_to"] = f"{end.astimezone(zone):%H:%M}"
                workbook = await service.export(
                    TransactionQuery(window=window, limit=100), admins[0].id, filters
                )
    finally:
        await database.close()
    text, html = render(day, dict(summary), dict(sms), shift, brand)
    name = f"relay-{day.isoformat()}"
    if shift and not shift.get("by_day"):
        name += f"-shift-{shift['number']}"
    if shift and shift.get("correction"):
        name += "-corrected"
    attachment = (f"{name}.xlsx", workbook) if workbook else None
    subject = _subject(day, shift)
    if language == "ar":
        from relay.infrastructure import report_language as arabic

        text, html, subject = (
            arabic.arabic_text(text),
            arabic.arabic_html(html),
            arabic.translate(subject),
        )
        if attachment is not None:
            attachment = (attachment[0], arabic.arabic_workbook(attachment[1]))
    if branch_name:
        subject = f"{subject} · {branch_name}"
    await mailer.send_report(recipient, subject, text, html, attachment)
    return True
