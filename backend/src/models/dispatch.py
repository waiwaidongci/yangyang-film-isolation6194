from sqlalchemy import JSON, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.config.database import Base


class DispatchCap(Base):
    """一次发布生效的各工位复测名额（当次森林的名额快照）。"""

    __tablename__ = 'dispatch_caps'

    run_id: Mapped[int] = mapped_column(ForeignKey('analysis_runs.id'), primary_key=True)
    caps: Mapped[dict] = mapped_column(JSON)
    published_at: Mapped[str] = mapped_column(String(32))


class DispatchOrder(Base):
    """已接单主条：占位保留原主条，重排时不参与重选。"""

    __tablename__ = 'dispatch_orders'
    __table_args__ = (UniqueConstraint('run_id', 'change_id', name='uq_dispatch_run_change'),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey('analysis_runs.id'), index=True)
    change_id: Mapped[str] = mapped_column(String(48))
    strip_id: Mapped[str] = mapped_column(String(48))
    owner: Mapped[str] = mapped_column(String(48))
    accepted_at: Mapped[str] = mapped_column(String(32))
    accepted_by: Mapped[int] = mapped_column(ForeignKey('accounts.id'))
    primary_snapshot: Mapped[dict] = mapped_column(JSON)


class LateStrip(Base):
    """迟到控制条：用冻结的原模型补算，分数与档位随发布时的森林固定。"""

    __tablename__ = 'late_strips'
    __table_args__ = (UniqueConstraint('run_id', 'strip_id', name='uq_late_run_strip'),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey('analysis_runs.id'), index=True)
    strip_id: Mapped[str] = mapped_column(String(48))
    change_id: Mapped[str] = mapped_column(String(48))
    sampled_at: Mapped[str] = mapped_column(String(32))
    score: Mapped[float] = mapped_column()
    triage: Mapped[str] = mapped_column(String(16))
    current_hit: Mapped[bool] = mapped_column()
    row: Mapped[dict] = mapped_column(JSON)
    received_at: Mapped[str] = mapped_column(String(32))
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
