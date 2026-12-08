"""队长填写的丢符层数表。

UNIQUE(round_id, uid) 保证每轮每人一条。
lost_layer = 0 表示未丢符。
submitted_by 标记是哪个小队队长提交的。
"""
from sqlalchemy import Integer, BigInteger, String, DateTime, ForeignKey, func, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class TalismanLoss(Base):
    __tablename__ = "talisman_loss"
    __table_args__ = (UniqueConstraint("round_id", "uid", name="uq_talisman_loss_round_uid"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    round_id: Mapped[int] = mapped_column(Integer, ForeignKey("abyss_rounds.id", ondelete="CASCADE"), nullable=False, index=True)
    uid: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    lost_layer: Mapped[int] = mapped_column(Integer, default=0, nullable=False, comment="丢符层数，0=未丢")

    submitted_by: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="提交者标识（如 队长3）")
    submitted_at: Mapped[str] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    round: Mapped["AbyssRound"] = relationship("AbyssRound", back_populates="talisman_losses")
