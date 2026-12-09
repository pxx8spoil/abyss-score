"""符数推断规则配置的读取、校验与变更日志。

配置为单行表（id=1）：为空时用 constants.py 的默认值初始化。
推断运行时读取这张表；修改只影响之后的运行，不改历史推断记录。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings as app_settings
from app.models.forecast_settings import ForecastSettings, ForecastSettingsLog
from app.services.talisman_forecast.constants import (
    DEFAULT_HIGH_LAYER_START,
    DEFAULT_MAX_FAILURES,
    DEFAULT_PARTICIPANTS,
    DEFAULT_RESERVE_LAST_ATTEMPT_TIME,
    DEFAULT_TALISMANS_PER_PERSON,
    DEFAULT_TARGET_DEATHS,
    FIRST_N_ROUNDS_EXCLUDED,
    FORECAST_MAX_LAYER,
    LOW_LAYER_MINUTES,
    LOW_LAYER_START,
    MAX_TOTAL_MINUTES,
    TIME_MINUTES,
)

# 默认值全部来自 constants.py，避免两套口径
DEFAULTS: dict = {
    "weekly_talisman_budget": DEFAULT_PARTICIPANTS * DEFAULT_TALISMANS_PER_PERSON,
    "talismans_per_person": DEFAULT_TALISMANS_PER_PERSON,
    "max_failures": float(DEFAULT_MAX_FAILURES),
    "target_deaths": float(DEFAULT_TARGET_DEATHS),
    "max_total_minutes": float(MAX_TOTAL_MINUTES),
    "reserve_last_attempt_time": float(DEFAULT_RESERVE_LAST_ATTEMPT_TIME),
    "low_layer_start": int(LOW_LAYER_START),
    "low_layer_minutes": float(LOW_LAYER_MINUTES),
    "deep_layer_minutes": float(TIME_MINUTES[1.0]),
    "high_layer_start": int(DEFAULT_HIGH_LAYER_START),
    "multi_attempt_minutes": float(TIME_MINUTES[1.5]),
    "max_forecast_layer": int(FORECAST_MAX_LAYER),
    "high_cost_mode": (app_settings.HIGH_COST_MODE or "prefer_talisman"),
    "exclude_first_n_rounds": int(FIRST_N_ROUNDS_EXCLUDED),
    "top2_three_to_top1": True,
    "top2_two_to_top1": False,
    "top2_one_to_top1": False,
    "lock_enabled": True,
    "lock_weekday": 4,  # 0=周一，4=周五
    "lock_hour": 21,
    "lock_minute": 0,
    "lock_end_weekday": 6,  # 0=周一，6=周日
    "lock_end_hour": 5,
    "lock_end_minute": 0,
    "llm_enabled": False,
}

EDITABLE_KEYS = tuple(DEFAULTS.keys())

# 数值字段 -> (类型, 最小值, 最大值, 中文名)
_NUMERIC_RULES = {
    "weekly_talisman_budget": (int, 1, 100000, "整周符预算"),
    "talismans_per_person": (int, 1, 10, "每人每周符数上限"),
    "max_failures": (float, 0, 100, "失败次数上限"),
    "target_deaths": (float, 0, 100, "目标失败次数"),
    "max_total_minutes": (float, 1, 1440, "总时长上限（分钟）"),
    "reserve_last_attempt_time": (float, 0, 1440, "最后进场预留时间（分钟）"),
    "low_layer_start": (int, 1, 100, "低层区间起点"),
    "low_layer_minutes": (float, 0, 60, "低层每层耗时"),
    "deep_layer_minutes": (float, 0, 120, "高层单次耗时"),
    "high_layer_start": (int, int(app_settings.ABYSS_LAYER_MIN), int(app_settings.ABYSS_LAYER_MAX), "高层起点"),
    "multi_attempt_minutes": (float, 0, 240, "1.5/2 次耗时"),
    "max_forecast_layer": (int, int(app_settings.ABYSS_LAYER_MIN), int(app_settings.ABYSS_LAYER_MAX), "最高层上限"),
    "exclude_first_n_rounds": (int, 0, 50, "每赛季排除的前 N 轮"),
    "lock_weekday": (int, 0, 6, "锁定星期（0=周一）"),
    "lock_hour": (int, 0, 23, "锁定小时"),
    "lock_minute": (int, 0, 59, "锁定分钟"),
    "lock_end_weekday": (int, 0, 6, "解锁星期（0=周一）"),
    "lock_end_hour": (int, 0, 23, "解锁小时"),
    "lock_end_minute": (int, 0, 59, "解锁分钟"),
}

_BOOL_KEYS = (
    "top2_three_to_top1", "top2_two_to_top1", "top2_one_to_top1",
    "lock_enabled", "llm_enabled",
)
_HIGH_COST_MODES = {"prefer_talisman", "prefer_attempts"}


def defaults() -> dict:
    return dict(DEFAULTS)


def _row_dict(row: ForecastSettings) -> dict:
    data = {key: getattr(row, key) for key in EDITABLE_KEYS}
    # JSON 友好：int/float/bool/str 原样
    data["updated_by"] = row.updated_by
    data["updated_at"] = row.updated_at.isoformat() if row.updated_at else None
    return data


def ensure_defaults(db: Session) -> ForecastSettings:
    """保证 id=1 的配置行存在；为空时按 constants 默认值初始化。"""
    row = db.get(ForecastSettings, 1)
    if row is not None:
        return row
    try:
        row = ForecastSettings(id=1, **DEFAULTS)
        db.add(row)
        db.commit()
        db.refresh(row)
        return row
    except IntegrityError:
        # 多进程同时启动时可能已被另一个进程写入
        db.rollback()
        row = db.get(ForecastSettings, 1)
        if row is None:
            raise
        return row


def get_settings(db: Session, create: bool = True) -> dict:
    row = db.get(ForecastSettings, 1)
    if row is None and create:
        row = ensure_defaults(db)
    return _row_dict(row) if row is not None else defaults()


def _coerce(key: str, value):
    if key in _BOOL_KEYS:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in (0, 1):
            return bool(value)
        if isinstance(value, str) and value.strip().lower() in {"true", "false", "1", "0"}:
            return value.strip().lower() in {"true", "1"}
        raise ValueError(f"{key} 必须是布尔值")

    if key == "high_cost_mode":
        mode = str(value or "").strip().lower()
        if mode not in _HIGH_COST_MODES:
            raise ValueError("高消耗模式只能是 prefer_talisman 或 prefer_attempts")
        return mode

    if key in _NUMERIC_RULES:
        typ, low, high, label = _NUMERIC_RULES[key]
        try:
            num = typ(float(value)) if typ is int else typ(value)
        except (TypeError, ValueError):
            raise ValueError(f"{label} 必须是数字")
        if num < low or num > high:
            raise ValueError(f"{label} 需在 {low}~{high} 之间")
        return num

    raise ValueError(f"未知配置项：{key}")


def update_settings(db: Session, payload: dict, changed_by: str = "admin") -> dict:
    """校验并保存配置，写一条变更日志；返回最新配置。"""
    payload = {k: v for k, v in payload.items() if k != "updated_by"}
    unknown = [k for k in payload.keys() if k not in EDITABLE_KEYS]
    if unknown:
        raise ValueError(f"未知配置项：{', '.join(unknown)}")

    row = ensure_defaults(db)
    before = {key: getattr(row, key) for key in EDITABLE_KEYS}
    changes: dict = {}
    for key in EDITABLE_KEYS:
        if key not in payload:
            continue
        new_value = _coerce(key, payload[key])
        old_value = before[key]
        if new_value != old_value:
            changes[key] = {"before": old_value, "after": new_value}
            setattr(row, key, new_value)

    if changes:
        start = (row.lock_weekday, row.lock_hour, row.lock_minute)
        end = (row.lock_end_weekday, row.lock_end_hour, row.lock_end_minute)
        if end <= start:
            db.rollback()
            raise ValueError("锁定期结束时间必须晚于开始时间（同一周内）")
        if float(row.target_deaths) > float(row.max_failures):
            db.rollback()
            raise ValueError("目标失败次数不能超过失败次数上限")
        if float(row.reserve_last_attempt_time) >= float(row.max_total_minutes):
            db.rollback()
            raise ValueError("最后进场预留时间必须小于总时长上限")
        row.updated_by = (changed_by or "admin").strip()[:64]
        row.updated_at = datetime.now()
        db.add(ForecastSettingsLog(
            changed_by=row.updated_by,
            before_json=before,
            after_json={key: getattr(row, key) for key in EDITABLE_KEYS},
            changes_json=changes,
        ))
        db.commit()
        db.refresh(row)
        # 三个 top2 开关与属性配置的单一阈值保持一致
        from app.services import attribute_config_service
        attribute_config_service.sync_threshold_from_forecast_settings(db)
    return _row_dict(row)


def list_logs(db: Session, limit: int = 20) -> list[dict]:
    rows = (
        db.query(ForecastSettingsLog)
        .order_by(ForecastSettingsLog.id.desc())
        .limit(limit)
        .all()
    )
    return [
        {
            "id": r.id,
            "changed_by": r.changed_by,
            "changed_at": r.changed_at.isoformat() if r.changed_at else None,
            "changes": r.changes_json or {},
        }
        for r in rows
    ]
