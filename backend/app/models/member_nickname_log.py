"""成员昵称历史日志。

每轮战报上传时，记录该成员当时在战报里出现的昵称；
若管理修改了 current_nickname，也写一条。便于追溯。
"""
from sqlalchemy import Integer, String, DateTime, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class MemberNicknameLog(Base):
    __tablename__ = "member_nicknames_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    member_id: Mapped[int] = mapped_column(Integer, ForeignKey("members.id", ondelete="CASCADE"), nullable=False, index=True)
    round_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("abyss_rounds.id", ondelete="SET NULL"), nullable=True, index=True)
    nickname: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="battle_report", nullable=False, comment="battle_report / admin_edit")
    recorded_at: Mapped[str] = mapped_column(DateTime, server_default=func.now())

    member: Mapped["Member"] = relationship("Member", back_populates="nickname_logs")
