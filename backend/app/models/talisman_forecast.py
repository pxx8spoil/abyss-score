"""符数推断记录与实战回写。

预测只做逐层伤害估计与资源分配；Qwen 仅写解释，不参与数值。
"""
from sqlalchemy import Integer, Float, String, Text, DateTime, JSON, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class TalismanForecast(Base):
    __tablename__ = "talisman_forecast"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    round_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("abyss_rounds.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    rule_version: Mapped[str] = mapped_column(String(32), nullable=False)
    week_key: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True, comment="推断所属周次快照")
    attribute_raw: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="原始属性文本")
    attribute_norm: Mapped[str | None] = mapped_column(String(32), nullable=True, comment="规范化属性")
    settings_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="本次推断使用的规则快照")
    trigger: Mapped[str] = mapped_column(String(16), nullable=False, default="auto", comment="manual/auto")
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="触发人")
    qwen_model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    attribute_canonical: Mapped[str | None] = mapped_column(String(32), nullable=True)
    attribute_level: Mapped[str | None] = mapped_column(String(8), nullable=True)
    strength_delta: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    delta_source: Mapped[str] = mapped_column(String(24), nullable=False, default="season")
    predicted_top_layer: Mapped[int | None] = mapped_column(Integer, nullable=True)
    top_layer_low: Mapped[int | None] = mapped_column(Integer, nullable=True)
    top_layer_high: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_talismans: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_time_minutes: Mapped[float | None] = mapped_column(Float, nullable=True)
    failures_used: Mapped[float | None] = mapped_column(Float, nullable=True)
    confidence: Mapped[str] = mapped_column(String(8), nullable=False)
    confidence_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    n_eff: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    matched_rounds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    plan_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    per_layer_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    similar_rounds_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    warnings_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    llm_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    llm_status: Mapped[str] = mapped_column(String(16), nullable=False, default="skipped")
    created_at: Mapped[str] = mapped_column(DateTime, server_default=func.now(), index=True)


class TalismanForecastFeedback(Base):
    __tablename__ = "talisman_forecast_feedback"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    forecast_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("talisman_forecast.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    round_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    actual_top_layer: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actual_total_talismans: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    actual_total_time_minutes: Mapped[float | None] = mapped_column(Float, nullable=True)
    actual_failures_used: Mapped[float | None] = mapped_column(Float, nullable=True)
    actual_by_layer_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    residual_top_layer: Mapped[int | None] = mapped_column(Integer, nullable=True)
    residual_total_talismans: Mapped[int | None] = mapped_column(Integer, nullable=True)
    residual_time_minutes: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="auto")
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    filled_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(DateTime, server_default=func.now())
