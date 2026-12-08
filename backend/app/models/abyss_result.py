"""成绩计算结果表（去符后）。

每轮每人一条，UNIQUE(round_id, uid)。
is_bottom15: 本周后15名标记，用于劝退预警统计。
冗余 squad_id + nickname_snapshot 便于查询展示。
"""
from sqlalchemy import Integer, BigInteger, String, Boolean, DateTime, ForeignKey, func, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class AbyssResult(Base):
    __tablename__ = "abyss_results"
    __table_args__ = (UniqueConstraint("round_id", "uid", name="uq_abyss_results_round_uid"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    round_id: Mapped[int] = mapped_column(Integer, ForeignKey("abyss_rounds.id", ondelete="CASCADE"), nullable=False, index=True)
    uid: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)

    raw_rank: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_damage: Mapped[int] = mapped_column(BigInteger, nullable=False)
    lost_layer: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    talisman_damage: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    net_damage: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="去符后有效伤害")
    net_rank: Mapped[int] = mapped_column(Integer, nullable=False, comment="去符后总名次")
    rank_delta: Mapped[int] = mapped_column(Integer, nullable=False, comment="raw_rank - net_rank，正=进步负=退步")
    is_bottom15: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, comment="本周后15名")

    squad_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True, comment="冗余，便于按小队查询")
    nickname_snapshot: Mapped[str] = mapped_column(String(64), nullable=False)

    created_at: Mapped[str] = mapped_column(DateTime, server_default=func.now())

    round: Mapped["AbyssRound"] = relationship("AbyssRound", back_populates="results")
