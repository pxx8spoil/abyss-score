"""Agent 推断：模型注册表、提示词版本、推断结果。

敏感信息只存环境变量名（api_key_env），不存 API Key 明文。
"""
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, JSON, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class AgentModelConfig(Base):
    __tablename__ = "agent_model_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    display_name: Mapped[str] = mapped_column(String(64), nullable=False, comment="前端显示名")
    provider: Mapped[str] = mapped_column(
        String(32), nullable=False, default="dashscope", comment="dashscope / openai-compatible"
    )
    model_id: Mapped[str] = mapped_column(String(64), nullable=False, comment="真正传给 API 的模型 id")
    base_url: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="OpenAI 兼容地址")
    api_key_env: Mapped[str] = mapped_column(
        String(64), nullable=False, default="DASHSCOPE_API_KEY", comment="只存环境变量名"
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    params: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="temperature/top_p/max_tokens 等")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    note: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="显示名与真实 model_id 映射说明")
    created_at: Mapped[str] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[str] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class AgentPromptTemplate(Base):
    __tablename__ = "agent_prompt_template"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, unique=True, index=True)
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    data_note: Mapped[str | None] = mapped_column(Text, nullable=True, comment="喂给模型的数据说明")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[str] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class AgentForecast(Base):
    __tablename__ = "agent_forecast"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    round_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("abyss_rounds.id", ondelete="CASCADE"), nullable=False, index=True
    )
    week_key: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    attribute_raw: Mapped[str | None] = mapped_column(String(255), nullable=True)
    model_id: Mapped[str] = mapped_column(String(64), nullable=False, comment="实际调用的模型 id")
    model_config_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    prompt_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    request_payload: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="脱敏后的请求")
    raw_response: Mapped[str | None] = mapped_column(Text, nullable=True)
    parsed_top_layer: Mapped[int | None] = mapped_column(Integer, nullable=True)
    parsed_total_talismans: Mapped[int | None] = mapped_column(Integer, nullable=True)
    parsed_total_time_minutes: Mapped[float | None] = mapped_column(Float, nullable=True)
    parsed_failures_used: Mapped[float | None] = mapped_column(Float, nullable=True)
    parsed_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    parsed_layers: Mapped[list | None] = mapped_column(JSON, nullable=True, comment="模型逐层方案")
    rule_result: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="规则引擎结论快照")
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tokens_in: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tokens_out: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="success", index=True)
    error_type: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="异常类型，便于前端区分")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    finish_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reasoning_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    retry_thinking: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    retry_consistency: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    totals_corrected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    totals_original: Mapped[int | None] = mapped_column(Integer, nullable=True)
    totals_warning: Mapped[str | None] = mapped_column(Text, nullable=True)
    parse_fallback: Mapped[str | None] = mapped_column(
        String(16), nullable=True, comment="容错解析分支：bare_array/wrapped"
    )
    derived_fields: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="容错解析时推断出的字段（逗号分隔）"
    )
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(DateTime, server_default=func.now(), index=True)
    started_at: Mapped[str | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[str | None] = mapped_column(DateTime, nullable=True)
