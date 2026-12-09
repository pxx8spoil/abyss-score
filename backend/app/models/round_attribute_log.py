"""轮次属性回写审计日志。

每次通过推断页回写某轮属性时写一条，记录轮次 id、旧值、新值和操作人。
"""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class RoundAttributeLog(Base):
    __tablename__ = "round_attribute_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    round_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("abyss_rounds.id", ondelete="CASCADE"), nullable=False, index=True
    )
    old_element: Mapped[str | None] = mapped_column(String(64), nullable=True)
    new_element: Mapped[str | None] = mapped_column(String(64), nullable=True)
    old_canonical: Mapped[str | None] = mapped_column(String(32), nullable=True)
    new_canonical: Mapped[str | None] = mapped_column(String(32), nullable=True)
    old_level: Mapped[str | None] = mapped_column(String(16), nullable=True)
    new_level: Mapped[str | None] = mapped_column(String(16), nullable=True)
    changed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
