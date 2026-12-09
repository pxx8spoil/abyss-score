"""属性等级与别名配置。

单行配置表（id=1）：top1/top2 名单、别名、后缀归一规则、top2 折算阈值。
保存时写变更日志；推断运行时读取，读不到回退 attributes.py 的默认值。
"""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, JSON, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class AttributeTierConfig(Base):
    __tablename__ = "attribute_tier_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    top1_names: Mapped[list] = mapped_column(JSON, nullable=False)
    top2_names: Mapped[list] = mapped_column(JSON, nullable=False)
    # {规范属性名: [别名/写法变体, ...]}
    aliases: Mapped[dict] = mapped_column(JSON, nullable=False)
    # ["强化", "·强化", "强化版"]
    suffix_rules: Mapped[list] = mapped_column(JSON, nullable=False)
    # 旧规则开关：top2 折算 top1；保留但默认关闭
    fold_top2_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    top2_to_top1_threshold: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    # 等级方案：legacy / multi_tier（分值制）
    level_scheme: Mapped[str] = mapped_column(String(16), nullable=False, default="legacy")
    top1_score: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    top2_score: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # [{"name": "top0", "rank": 0, "score_min": 6, "score_max": 999}, ...]
    tier_rules: Mapped[list] = mapped_column(JSON, nullable=False)
    min_samples_per_tier: Mapped[int] = mapped_column(Integer, nullable=False, default=8)
    # 分值制样本池默认窗口：目标档 ±N 档纳入；0=严格同档，legacy 不生效
    level_window_default: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class AttributeTierConfigLog(Base):
    __tablename__ = "attribute_tier_config_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    changed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
    before_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    after_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    changes_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
