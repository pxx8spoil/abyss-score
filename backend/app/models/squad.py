"""小队表。

squad_no 为 0-9，对应游戏内 10 个小队编号。
管理负责配置每个小队的成员。
"""
from sqlalchemy import Integer, String, DateTime, func, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class Squad(Base):
    __tablename__ = "squads"
    __table_args__ = (UniqueConstraint("squad_no", name="uq_squads_squad_no"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    squad_no: Mapped[int] = mapped_column(Integer, nullable=False, comment="小队编号 0-9")
    name: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="可选小队别名")

    created_at: Mapped[str] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[str] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    members: Mapped[list["Member"]] = relationship("Member", back_populates="squad", cascade="all, delete-orphan")
