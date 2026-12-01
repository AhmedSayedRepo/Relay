"""Durable audit records for Sprint 6 operator actions."""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from relay.infrastructure.database import Base
from relay.infrastructure.processing_models import JSON_TYPE
from relay.infrastructure.tenancy import BranchFiltered, TenantScoped


class OperatorAuditRow(TenantScoped, Base):
    __tablename__ = "operator_audit"
    # Written by background jobs too: the company of the receipt or job.
    __tenant_parents__ = {
        "candidate_id": "receipt_candidates",
        "job_id": "processing_jobs",
    }
    __table_args__ = (
        CheckConstraint(
            "action IN ('DUPLICATE_RESOLUTION','PROCESSING_RETRY','EXPORT',"
            "'RECEIPT_DELETE')",
            name="operator_audit_action",
        ),
        CheckConstraint(
            "(action = 'DUPLICATE_RESOLUTION' AND candidate_id IS NOT NULL "
            "AND job_id IS NULL) OR "
            "(action = 'PROCESSING_RETRY' AND job_id IS NOT NULL "
            "AND candidate_id IS NULL) OR "
            "(action IN ('EXPORT','RECEIPT_DELETE') "
            "AND candidate_id IS NULL AND job_id IS NULL)",
            name="operator_audit_target",
        ),
        Index("ix_operator_audit_actor", "actor_id", "created_at"),
        Index("ix_operator_audit_candidate", "candidate_id", "created_at"),
        Index("ix_operator_audit_job", "job_id", "created_at"),
        Index("ix_operator_audit_expires", "expires_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    actor_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    # Target identifiers intentionally outlive short-retention receipt/job rows.
    candidate_id: Mapped[UUID | None] = mapped_column()
    job_id: Mapped[UUID | None] = mapped_column()
    context: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class ShiftRow(TenantScoped, BranchFiltered, Base):
    """A cashier shift of one branch: open until someone closes it; closing
    opens the next. Numbers run on across days per branch (Shift 1, 2, 3
    ...); ``day`` is the day it opened."""

    __tablename__ = "shifts"
    __table_args__ = (
        UniqueConstraint(
            "branch_id", "day", "number", name="uq_shifts_branch_day_number"
        ),
        Index("ix_shifts_opened", "opened_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    note: Mapped[str | None] = mapped_column(String(500))
    # Confirmed count and money when its report went out, and corrections
    # emailed since (see shift_corrections).
    reported: Mapped[dict[str, Any] | None] = mapped_column(JSON_TYPE)
