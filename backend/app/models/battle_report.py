"""战报原始数据表（官方战报上传后逐行写入）。

nickname_snapshot 是该轮战报里出现的昵称快照，用于事后追溯/比对；
匹配走 uid 主匹配 + 昵称二次匹配，记录 nickname_mismatch 标记不一致。
UNIQUE(round_id, uid) 防重复上传。
"""
from sqlalchemy import Integer, BigInteger, String, BigInteger as BigInt, DateTime, ForeignKey, func, UniqueConstraint, Boolean
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class BattleReport(Base):
    __tablename__ = "battle_reports"
    __table_args__ = (UniqueConstraint("round_id", "uid", name="uq_battle_reports_round_uid"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    round_id: Mapped[int] = mapped_column(Integer, ForeignKey("abyss_rounds.id", ondelete="CASCADE"), nullable=False, index=True)
    uid: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    nickname_snapshot: Mapped[str] = mapped_column(String(64), nullable=False, comment="战报里出现的昵称")
    raw_rank: Mapped[int] = mapped_column(Integer, nullable=False, comment="原始名次")
    raw_damage: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="原始伤害")
    challenge_count: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="挑战次数")

    nickname_mismatch: Mapped[bool] = mapped_column(Boolean, default=False, comment="战报昵称与当前昵称不一致")

    created_at: Mapped[str] = mapped_column(DateTime, server_default=func.now())

    round: Mapped["AbyssRound"] = relationship("AbyssRound", back_populates="battle_reports")
