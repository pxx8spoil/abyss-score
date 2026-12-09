"""自定义高消耗 Boss 名单。

命中后该层使用保守伤害 D1_low，并提示用户。
只做名称识别，不预测 Boss。
"""
from sqlalchemy import Integer, String, Boolean, DateTime, JSON, func, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class HighCostBoss(Base):
    __tablename__ = "high_cost_boss"
    __table_args__ = (UniqueConstraint("canonical_name", name="uq_high_cost_boss_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    canonical_name: Mapped[str] = mapped_column(String(64), nullable=False)
    aliases_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[str] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[str] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
