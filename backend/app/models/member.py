"""成员表。

uid 是稳定主键（游戏内不会变），current_nickname 由管理确认/修改；
战报上传后按 uid 主匹配、昵称二次匹配，互相验证。
未匹配上的成员标记 squad_id = NULL（未分配小队）。
seq_no 对应队长填写表中的"序号"小数部分（队员在小队内顺序）。
"""
from sqlalchemy import Integer, String, BigInteger, DateTime, ForeignKey, func, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class Member(Base):
    __tablename__ = "members"
    __table_args__ = (UniqueConstraint("uid", name="uq_members_uid"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uid: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="游戏 UID，稳定主键")
    squad_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("squads.id", ondelete="SET NULL"), nullable=True, index=True)
    seq_no: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="小队内序号 0-9")
    is_captain: Mapped[bool] = mapped_column(Integer, default=False, nullable=False, comment="是否队长（每队最多1人，固定在序号0）")
    current_nickname: Mapped[str] = mapped_column(String(64), nullable=False, comment="当前昵称，由管理确认/修改")

    created_at: Mapped[str] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[str] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    squad: Mapped["Squad | None"] = relationship("Squad", back_populates="members")
    nickname_logs: Mapped[list["MemberNicknameLog"]] = relationship("MemberNicknameLog", back_populates="member", cascade="all, delete-orphan")
