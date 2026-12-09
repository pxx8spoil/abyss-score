"""add talisman forecast tables, attributes and boss matching

Revision ID: a9b0c1d2e3f4
Revises: f7b8c9d0e1f2
Create Date: 2026-12-08 10:00:00.000000

新增：
- season_strength_delta / season_strength_delta_log
- high_cost_boss / season_boss
- round_outcome
- talisman_forecast / talisman_forecast_feedback
- abyss_rounds.attribute_canonical / attribute_level
- round_layer_info.boss_canonical / boss_match_type / boss_match_score / boss_match_note
并补齐 talisman_damage_chart 的 0 层（旧库偶发缺失）。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a9b0c1d2e3f4"
down_revision: Union[str, None] = "f7b8c9d0e1f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _tables(bind) -> set[str]:
    return set(sa.inspect(bind).get_table_names())


def _columns(bind, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def _indexes(bind, table: str) -> set[str]:
    return {i["name"] for i in sa.inspect(bind).get_indexes(table)}


def upgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)

    if "season_strength_delta" not in tables:
        op.create_table(
            "season_strength_delta",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("season_id", sa.Integer(), nullable=False),
            sa.Column("delta", sa.Float(), nullable=False, server_default="0"),
            sa.Column("note", sa.String(length=255), nullable=True),
            sa.Column("updated_by", sa.String(length=64), nullable=True),
            sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
            sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
            sa.ForeignKeyConstraint(["season_id"], ["seasons.id"], ondelete="CASCADE"),
            sa.UniqueConstraint("season_id", name="uq_season_strength_delta"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_season_strength_delta_season_id", "season_strength_delta", ["season_id"])

    if "season_strength_delta_log" not in tables:
        op.create_table(
            "season_strength_delta_log",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("season_id", sa.Integer(), nullable=False),
            sa.Column("old_delta", sa.Float(), nullable=True),
            sa.Column("new_delta", sa.Float(), nullable=False),
            sa.Column("note", sa.String(length=255), nullable=True),
            sa.Column("changed_by", sa.String(length=64), nullable=True),
            sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_season_strength_delta_log_season_id", "season_strength_delta_log", ["season_id"])

    if "high_cost_boss" not in tables:
        op.create_table(
            "high_cost_boss",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("canonical_name", sa.String(length=64), nullable=False),
            sa.Column("aliases_json", sa.JSON(), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("1")),
            sa.Column("note", sa.String(length=255), nullable=True),
            sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
            sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
            sa.UniqueConstraint("canonical_name", name="uq_high_cost_boss_name"),
            sa.PrimaryKeyConstraint("id"),
        )

    if "season_boss" not in tables:
        op.create_table(
            "season_boss",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("season_id", sa.Integer(), nullable=False),
            sa.Column("canonical_name", sa.String(length=64), nullable=False),
            sa.Column("aliases_json", sa.JSON(), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("1")),
            sa.Column("note", sa.String(length=255), nullable=True),
            sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
            sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
            sa.ForeignKeyConstraint(["season_id"], ["seasons.id"], ondelete="CASCADE"),
            sa.UniqueConstraint("season_id", "canonical_name", name="uq_season_boss_name"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_season_boss_season_id", "season_boss", ["season_id"])

    if "round_outcome" not in tables:
        op.create_table(
            "round_outcome",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("round_id", sa.Integer(), nullable=False),
            sa.Column("max_layer_reached", sa.Integer(), nullable=True),
            sa.Column("total_talismans", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("participant_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("total_attempts", sa.Float(), nullable=False, server_default="0"),
            sa.Column("total_time_minutes", sa.Float(), nullable=False, server_default="0"),
            sa.Column("by_layer_json", sa.JSON(), nullable=True),
            sa.Column("source", sa.String(length=16), nullable=False, server_default="auto"),
            sa.Column("computed_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
            sa.ForeignKeyConstraint(["round_id"], ["abyss_rounds.id"], ondelete="CASCADE"),
            sa.UniqueConstraint("round_id", name="uq_round_outcome_round"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_round_outcome_round_id", "round_outcome", ["round_id"])

    if "talisman_forecast" not in tables:
        op.create_table(
            "talisman_forecast",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("round_id", sa.Integer(), nullable=False),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="draft"),
            sa.Column("rule_version", sa.String(length=32), nullable=False),
            sa.Column("qwen_model", sa.String(length=64), nullable=True),
            sa.Column("attribute_canonical", sa.String(length=32), nullable=True),
            sa.Column("attribute_level", sa.String(length=8), nullable=True),
            sa.Column("strength_delta", sa.Float(), nullable=False, server_default="0"),
            sa.Column("delta_source", sa.String(length=24), nullable=False, server_default="season"),
            sa.Column("predicted_top_layer", sa.Integer(), nullable=True),
            sa.Column("top_layer_low", sa.Integer(), nullable=True),
            sa.Column("top_layer_high", sa.Integer(), nullable=True),
            sa.Column("total_talismans", sa.Integer(), nullable=True),
            sa.Column("total_time_minutes", sa.Float(), nullable=True),
            sa.Column("failures_used", sa.Float(), nullable=True),
            sa.Column("confidence", sa.String(length=8), nullable=False),
            sa.Column("confidence_score", sa.Float(), nullable=False, server_default="0"),
            sa.Column("n_eff", sa.Float(), nullable=False, server_default="0"),
            sa.Column("matched_rounds", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("plan_json", sa.JSON(), nullable=True),
            sa.Column("per_layer_json", sa.JSON(), nullable=True),
            sa.Column("similar_rounds_json", sa.JSON(), nullable=True),
            sa.Column("warnings_json", sa.JSON(), nullable=True),
            sa.Column("llm_summary", sa.Text(), nullable=True),
            sa.Column("llm_status", sa.String(length=16), nullable=False, server_default="skipped"),
            sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
            sa.ForeignKeyConstraint(["round_id"], ["abyss_rounds.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_talisman_forecast_round_id", "talisman_forecast", ["round_id"])
        op.create_index("ix_talisman_forecast_created_at", "talisman_forecast", ["created_at"])

    if "talisman_forecast_feedback" not in tables:
        op.create_table(
            "talisman_forecast_feedback",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("forecast_id", sa.Integer(), nullable=False),
            sa.Column("round_id", sa.Integer(), nullable=False),
            sa.Column("actual_top_layer", sa.Integer(), nullable=True),
            sa.Column("actual_total_talismans", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("actual_total_time_minutes", sa.Float(), nullable=True),
            sa.Column("actual_failures_used", sa.Float(), nullable=True),
            sa.Column("actual_by_layer_json", sa.JSON(), nullable=True),
            sa.Column("residual_top_layer", sa.Integer(), nullable=True),
            sa.Column("residual_total_talismans", sa.Integer(), nullable=True),
            sa.Column("residual_time_minutes", sa.Float(), nullable=True),
            sa.Column("source", sa.String(length=16), nullable=False, server_default="auto"),
            sa.Column("note", sa.String(length=255), nullable=True),
            sa.Column("filled_by", sa.String(length=64), nullable=True),
            sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
            sa.ForeignKeyConstraint(["forecast_id"], ["talisman_forecast.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("forecast_id", name="uq_forecast_feedback_forecast"),
        )
        op.create_index("ix_talisman_forecast_feedback_round_id", "talisman_forecast_feedback", ["round_id"])

    # abyss_rounds 属性字段
    cols = _columns(bind, "abyss_rounds")
    if "attribute_canonical" not in cols:
        op.add_column("abyss_rounds", sa.Column("attribute_canonical", sa.String(length=32), nullable=True))
    if "attribute_level" not in cols:
        op.add_column("abyss_rounds", sa.Column("attribute_level", sa.String(length=8), nullable=True))
    idx = _indexes(bind, "abyss_rounds")
    if "ix_abyss_rounds_attribute_canonical" not in idx:
        op.create_index("ix_abyss_rounds_attribute_canonical", "abyss_rounds", ["attribute_canonical"])
    if "ix_abyss_rounds_attribute_level" not in idx:
        op.create_index("ix_abyss_rounds_attribute_level", "abyss_rounds", ["attribute_level"])

    # round_layer_info Boss 匹配字段
    cols = _columns(bind, "round_layer_info")
    if "boss_canonical" not in cols:
        op.add_column("round_layer_info", sa.Column("boss_canonical", sa.String(length=64), nullable=True))
    if "boss_match_type" not in cols:
        op.add_column("round_layer_info", sa.Column("boss_match_type", sa.String(length=16), nullable=True))
    if "boss_match_score" not in cols:
        op.add_column("round_layer_info", sa.Column("boss_match_score", sa.Float(), nullable=True))
    if "boss_match_note" not in cols:
        op.add_column("round_layer_info", sa.Column("boss_match_note", sa.String(length=255), nullable=True))
    idx = _indexes(bind, "round_layer_info")
    if "ix_round_layer_info_boss_match_type" not in idx:
        op.create_index("ix_round_layer_info_boss_match_type", "round_layer_info", ["boss_match_type"])

    # 旧库可能缺 0 层（未丢符）的全局配置
    bind.execute(sa.text(
        "INSERT INTO talisman_damage_chart (layer, hp, talisman_damage, damage_ratio) "
        "SELECT 0, 0, 0, 0.014 FROM DUAL "
        "WHERE NOT EXISTS (SELECT 1 FROM talisman_damage_chart WHERE layer = 0)"
    ))


def downgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)

    for name in (
        "talisman_forecast_feedback",
        "talisman_forecast",
        "round_outcome",
        "season_boss",
        "high_cost_boss",
        "season_strength_delta_log",
        "season_strength_delta",
    ):
        if name in tables:
            op.drop_table(name)

    cols = _columns(bind, "abyss_rounds")
    if "attribute_canonical" in cols:
        op.drop_column("abyss_rounds", "attribute_canonical")
    if "attribute_level" in cols:
        op.drop_column("abyss_rounds", "attribute_level")

    cols = _columns(bind, "round_layer_info")
    for col in ("boss_canonical", "boss_match_type", "boss_match_score", "boss_match_note"):
        if col in cols:
            op.drop_column("round_layer_info", col)
