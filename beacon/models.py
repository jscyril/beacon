"""Database tables, defined as SQLAlchemy ORM classes.

This file must not import beacon.config: Alembic imports it, and migrations
should only need DATABASE_URL.
"""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    # Store every timestamp with its time zone ("timestamptz" in Postgres).
    # Naive timestamps cause bugs the moment two servers disagree on local time.
    type_annotation_map = {datetime: DateTime(timezone=True)}


class Monitor(Base):
    __tablename__ = "monitors"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    url: Mapped[str] = mapped_column(String(2048))
    interval_seconds: Mapped[int] = mapped_column(default=60)
    expected_status: Mapped[int] = mapped_column(default=200)
    # UNKNOWN until the first check, then UP or DOWN.
    current_state: Mapped[str] = mapped_column(String(10), default="UNKNOWN")
    next_check_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Check(Base):
    __tablename__ = "checks"
    # The status page asks "latest checks for monitor X" constantly; this index makes that fast.
    __table_args__ = (Index("ix_checks_monitor_checked", "monitor_id", "checked_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    monitor_id: Mapped[int] = mapped_column(ForeignKey("monitors.id", ondelete="CASCADE"))
    checked_at: Mapped[datetime] = mapped_column(server_default=func.now())
    ok: Mapped[bool]
    status_code: Mapped[int | None]
    latency_ms: Mapped[int]
    error: Mapped[str | None] = mapped_column(String(500))


class Incident(Base):
    __tablename__ = "incidents"

    id: Mapped[int] = mapped_column(primary_key=True)
    monitor_id: Mapped[int] = mapped_column(
        ForeignKey("monitors.id", ondelete="CASCADE"), index=True
    )
    started_at: Mapped[datetime] = mapped_column(server_default=func.now())
    resolved_at: Mapped[datetime | None]
