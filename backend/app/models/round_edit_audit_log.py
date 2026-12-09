"""历史轮次成绩编辑审计日志。

只有已结算（locked）轮次走“解锁编辑 + 确认标记”时才会写入；
每条记录对应一个被修改字段，保留旧值/新值、操作人、时间与来源 IP。
历史编辑即使值没有变化也会写一条 field=request 的记录，并标记 no_change=true。
"""
from datetime import datetime

from sqlalchemy import Integer, String, JSON, Boolean, DateTime, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class RoundEditAuditLog(Base):
    __tablename__ = "round_edit_audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    round_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    season_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    week_key: Mapped[str | None] = mapped_column(String(32), nullable=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False, default="historical_edit", comment="historical_edit")
    field: Mapped[str] = mapped_column(String(64), nullable=False, comment="被修改字段；无变化时为 request")
    old_value: Mapped[dict | list | str | int | float | None] = mapped_column(JSON, nullable=True)
    new_value: Mapped[dict | list | str | int | float | None] = mapped_column(JSON, nullable=True)
    no_change: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0", comment="值是否未变化")
    operator: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    __table_args__ = (
        # 常用查询：按轮次倒序看最近一次编辑
        {"comment": "历史轮次成绩编辑审计日志"},
    )
