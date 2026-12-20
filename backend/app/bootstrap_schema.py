"""一次性建表 / 补列命令（幂等）。

用法：
    cd backend
    python -m app.bootstrap_schema

说明：
- 只补缺失的表、列、索引，不删除、不重建已有结构；
- MySQL 下先拿 GET_LOCK('abyss_schema', 30)，多个进程同时执行时会串行等待；
- 命令只跑一次就退出，适合 systemd ExecStartPre 或上线前手动执行；
- 应用启动默认不执行任何 DDL，只有 ABYSS_AUTO_MIGRATE=true 时才调用本模块。
"""
from __future__ import annotations

import os
import sys

from sqlalchemy import inspect, text

from app.core.database import Base, SessionLocal, engine

LOCK_NAME = "abyss_schema"
LOCK_TIMEOUT_SECONDS = 30

# 老库补列（MySQL）；新库由 create_all 直接建全
_NEW_COLUMNS = {
    "abyss_rounds": [
        ("snapshot_payload", "JSON NULL"),
        ("snapshot_at", "DATETIME NULL"),
        ("snapshot_edited_at", "DATETIME NULL"),
        ("is_locked", "TINYINT(1) NOT NULL DEFAULT 0"),
    ],
    "round_layer_info": [
        ("boss_attribute", "VARCHAR(32) NULL"),
    ],
    "round_edit_audit_log": [
        ("no_change", "TINYINT(1) NOT NULL DEFAULT 0"),
    ],
    "forecast_settings": [
        ("target_deaths", "FLOAT NOT NULL DEFAULT 4"),
        ("reserve_last_attempt_time", "FLOAT NOT NULL DEFAULT 2.5"),
        ("high_layer_start", "INT NOT NULL DEFAULT 60"),
        ("lock_enabled", "TINYINT(1) NOT NULL DEFAULT 1"),
        ("lock_weekday", "INT NOT NULL DEFAULT 4"),
        ("lock_hour", "INT NOT NULL DEFAULT 21"),
        ("lock_minute", "INT NOT NULL DEFAULT 0"),
        ("lock_end_weekday", "INT NOT NULL DEFAULT 6"),
        ("lock_end_hour", "INT NOT NULL DEFAULT 5"),
        ("lock_end_minute", "INT NOT NULL DEFAULT 0"),
        ("llm_enabled", "TINYINT(1) NOT NULL DEFAULT 0"),
    ],
    "attribute_tier_config": [
        ("fold_top2_enabled", "TINYINT(1) NULL DEFAULT 0"),
        ("level_scheme", "VARCHAR(16) NULL DEFAULT 'legacy'"),
        ("top1_score", "INT NULL DEFAULT 3"),
        ("top2_score", "INT NULL DEFAULT 1"),
        ("tier_rules", "JSON NULL"),
        ("min_samples_per_tier", "INT NULL DEFAULT 8"),
        ("level_window_default", "INT NULL DEFAULT 1"),
    ],
    "talisman_forecast": [
        ("week_key", "VARCHAR(32) NULL"),
        ("attribute_raw", "VARCHAR(255) NULL"),
        ("attribute_norm", "VARCHAR(32) NULL"),
        ("settings_snapshot", "JSON NULL"),
        ("`trigger`", "VARCHAR(16) NOT NULL DEFAULT 'auto'"),
        ("created_by", "VARCHAR(64) NULL"),
    ],
    "agent_forecast": [
        ("parsed_layers", "JSON NULL"),
        ("started_at", "DATETIME NULL"),
        ("finished_at", "DATETIME NULL"),
        ("error_type", "VARCHAR(64) NULL"),
        ("finish_reason", "VARCHAR(32) NULL"),
        ("reasoning_tokens", "INT NULL"),
        ("retry_count", "INT NOT NULL DEFAULT 0"),
        ("retry_thinking", "INT NOT NULL DEFAULT 0"),
        ("retry_consistency", "INT NOT NULL DEFAULT 0"),
        ("totals_corrected", "TINYINT(1) NOT NULL DEFAULT 0"),
        ("totals_original", "INT NULL"),
        ("totals_warning", "TEXT NULL"),
        ("parse_fallback", "VARCHAR(16) NULL"),
        ("derived_fields", "TEXT NULL"),
    ],
}


def _log(message: str) -> None:
    print(f"[bootstrap][pid={os.getpid()}] {message}", flush=True)


def _acquire_lock(conn) -> bool:
    if engine.dialect.name != "mysql":
        return True
    value = conn.execute(
        text("SELECT GET_LOCK(:name, :timeout)"),
        {"name": LOCK_NAME, "timeout": LOCK_TIMEOUT_SECONDS},
    ).scalar()
    return value == 1


def _release_lock(conn) -> None:
    if engine.dialect.name != "mysql":
        return
    conn.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": LOCK_NAME})


def _ensure_schema() -> int:
    """补齐缺失列/索引，并回填旧推断记录；返回实际执行的 DDL 数量。"""
    if engine.dialect.name != "mysql":
        return 0
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    changes = 0
    with engine.begin() as conn:
        for table, columns in _NEW_COLUMNS.items():
            if table not in existing_tables:
                continue
            existing = {c["name"] for c in inspector.get_columns(table)}
            for name, ddl in columns:
                plain_name = name.strip("`")
                if plain_name not in existing:
                    conn.execute(text(f"ALTER TABLE `{table}` ADD COLUMN {name} {ddl}"))
                    changes += 1

        if "talisman_forecast" in existing_tables:
            indexes = {i["name"] for i in inspector.get_indexes("talisman_forecast")}
            if "ix_talisman_forecast_week_key" not in indexes:
                conn.execute(
                    text(
                        "ALTER TABLE `talisman_forecast` "
                        "ADD INDEX `ix_talisman_forecast_week_key` (`week_key`)"
                    )
                )
                changes += 1

            result = conn.execute(text(
                "UPDATE `talisman_forecast` tf "
                "JOIN `abyss_rounds` r ON r.id = tf.round_id "
                "SET tf.week_key = COALESCE(tf.week_key, r.week_key), "
                "    tf.attribute_raw = COALESCE(tf.attribute_raw, r.element), "
                "    tf.attribute_norm = COALESCE(tf.attribute_norm, tf.attribute_canonical, r.attribute_canonical), "
                "    tf.attribute_level = COALESCE(tf.attribute_level, r.attribute_level) "
                "WHERE tf.week_key IS NULL OR tf.attribute_raw IS NULL OR tf.attribute_norm IS NULL"
            ))
            if result.rowcount:
                _log(f"backfilled {result.rowcount} forecast records")
    return changes


def run_bootstrap() -> dict:
    """执行一次建表/补列；返回 {ok, skipped, ddl_changes}。"""
    import app.models  # noqa: F401  注册所有 ORM 模型

    before = set(inspect(engine).get_table_names())
    with engine.connect() as lock_conn:
        if not _acquire_lock(lock_conn):
            _log("schema lock busy, skip DDL")
            return {"ok": False, "skipped": True, "ddl_changes": 0}
        _log("schema lock acquired")
        try:
            Base.metadata.create_all(bind=engine)
            after = set(inspect(engine).get_table_names())
            created = len(after - before)
            changes = _ensure_schema() + created
            _ensure_config_defaults()
            if changes:
                _log(f"DDL done, changes={changes}")
            else:
                _log("schema already up to date, no DDL")
            return {"ok": True, "skipped": False, "ddl_changes": changes}
        finally:
            _release_lock(lock_conn)
            _log("schema lock released")


def _ensure_config_defaults() -> None:
    """配置表为空时写入默认行；幂等，不覆盖已有配置。"""
    from app.services import agent_forecast_service, attribute_config_service, forecast_settings_service

    db = SessionLocal()
    try:
        forecast_settings_service.ensure_defaults(db)
        attribute_config_service.ensure_defaults(db)
        agent_forecast_service.ensure_defaults(db)
        _log("config defaults ensured")
    finally:
        db.close()


def main() -> int:
    try:
        result = run_bootstrap()
    except Exception as exc:  # noqa: BLE001
        _log(f"bootstrap failed: {exc}")
        return 1
    if result["skipped"]:
        _log("another process holds the schema lock; aborting")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
