"""每周实际结果快照（用于回测标签与复盘）。

由 round_outcome_service 根据 round_layer_info / talisman_loss / abyss_results
重算并 upsert。
"""
from sqlalchemy import Integer, Float, String, DateTime, JSON, ForeignKey, func, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class RoundOutcome(Base):
    __tablename__ = "round_outcome"
    __table_args__ = (UniqueConstraint("round_id", name="uq_round_outcome_round"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    round_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("abyss_rounds.id", ondelete="CASCADE"), nullable=False, index=True
    )
    max_layer_reached: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_talismans: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    participant_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_attempts: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    total_time_minutes: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    by_layer_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="auto")
    computed_at: Mapped[str] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
