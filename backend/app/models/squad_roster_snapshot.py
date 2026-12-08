"""每周小队名单快照。

管理在每周调整完小队后点“保存本周小队”写入，作为下一周比对基线：
- change_type=new   本周新进入小队（上一已保存周不在任何小队）
- change_type=moved 本周调整了小队（上一已保存周在别的小队）
- change_type=normal 与上周一致
新一轮保存后，上一轮高亮过的人自动回归 normal（高亮每周重置）。
"""
from sqlalchemy import Integer, BigInteger, String, DateTime, ForeignKey, func, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

CHANGE_NEW = "new"
CHANGE_MOVED = "moved"
CHANGE_NORMAL = "normal"


class SquadRosterSnapshot(Base):
    __tablename__ = "squad_roster_snapshot"
    __table_args__ = (UniqueConstraint("round_id", "uid", name="uq_squad_roster_round_uid"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    round_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("abyss_rounds.id", ondelete="CASCADE"), nullable=False, index=True)
    uid: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)

    squad_id: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="当周小队ID（快照）")
    squad_no: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="当周小队号 0-9")
    seq_no: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="队内序号")
    is_captain: Mapped[bool] = mapped_column(Integer, default=0, nullable=False)
    nickname_snapshot: Mapped[str] = mapped_column(String(64), nullable=False, comment="当周昵称")
    change_type: Mapped[str] = mapped_column(String(16), default=CHANGE_NORMAL, nullable=False,
                                             comment="相对上一已保存周：new/moved/normal")

    created_at: Mapped[str] = mapped_column(DateTime, server_default=func.now())
