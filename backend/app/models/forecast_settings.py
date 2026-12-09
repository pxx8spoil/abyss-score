"""符数推断规则配置与变更日志。

单行配置表（id=1），启动时为空则用 constants.py 的默认值初始化。
每次修改写一条日志，不回溯修改历史推断记录。
"""
from sqlalchemy import Boolean, DateTime, Float, Integer, JSON, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ForecastSettings(Base):
    __tablename__ = "forecast_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)

    # 资源预算
    weekly_talisman_budget: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    talismans_per_person: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    max_failures: Mapped[float] = mapped_column(Float, nullable=False, default=5.0)
    target_deaths: Mapped[float] = mapped_column(Float, nullable=False, default=4.0)

    # 时间模型
    max_total_minutes: Mapped[float] = mapped_column(Float, nullable=False, default=60.0)
    reserve_last_attempt_time: Mapped[float] = mapped_column(Float, nullable=False, default=2.5)
    low_layer_start: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    low_layer_minutes: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    high_layer_start: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    deep_layer_minutes: Mapped[float] = mapped_column(Float, nullable=False, default=2.5)
    multi_attempt_minutes: Mapped[float] = mapped_column(Float, nullable=False, default=5.0)

    # 推断口径
    max_forecast_layer: Mapped[int] = mapped_column(Integer, nullable=False, default=74)
    high_cost_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="prefer_talisman")
    exclude_first_n_rounds: Mapped[int] = mapped_column(Integer, nullable=False, default=3)

    # top2 折算 top1 的三个开关（满足对应数量即折算）
    top2_three_to_top1: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    top2_two_to_top1: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    top2_one_to_top1: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # 锁定期：每周 lock_weekday（0=周一）lock_hour:lock_minute 起，
    # 至 lock_end_weekday:lock_end_hour:lock_end_minute 止（同一自然周内）
    lock_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    lock_weekday: Mapped[int] = mapped_column(Integer, nullable=False, default=4)
    lock_hour: Mapped[int] = mapped_column(Integer, nullable=False, default=21)
    lock_minute: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    lock_end_weekday: Mapped[int] = mapped_column(Integer, nullable=False, default=6)
    lock_end_hour: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    lock_end_minute: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 大模型解释扩展点开关（默认关闭，当前只有规则实现）
    llm_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[str] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class ForecastSettingsLog(Base):
    __tablename__ = "forecast_settings_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    changed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    changed_at: Mapped[str] = mapped_column(DateTime, server_default=func.now(), index=True)
    before_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    after_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    changes_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
