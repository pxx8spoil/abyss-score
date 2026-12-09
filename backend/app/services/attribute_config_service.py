"""属性等级配置的读取、校验、保存与变更日志。

单行表（id=1）；未初始化时按 attributes.py 的默认名单创建。
"""
from __future__ import annotations

import copy
from datetime import datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.attribute_tier_config import AttributeTierConfig, AttributeTierConfigLog
from app.models.forecast_settings import ForecastSettings
from app.services.talisman_forecast import attributes
from app.services.talisman_forecast.constants import top2_to_top1_threshold


def _default_aliases() -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for alias, canonical in attributes.ALIASES.items():
        result.setdefault(canonical, [])
        if alias not in result[canonical]:
            result[canonical].append(alias)
    for canonical in list(attributes.TOP1) + list(attributes.TOP2):
        result.setdefault(canonical, [])
        if canonical not in result[canonical]:
            result[canonical].insert(0, canonical)
    return result


DEFAULT_CONFIG = {
    "top1_names": ["愈战愈勇", "忍术"],
    "top2_names": ["雷系", "风系", "水系", "火系", "武器", "同舟共济"],
    "aliases": _default_aliases(),
    "suffix_rules": list(attributes.DEFAULT_SUFFIX_RULES),
    "top2_to_top1_threshold": attributes.DEFAULT_THRESHOLD,
}

EDITABLE_KEYS = tuple(DEFAULT_CONFIG.keys())


def defaults() -> dict:
    return copy.deepcopy(DEFAULT_CONFIG)


def validate_config(payload: dict) -> dict:
    """校验并返回规范化后的配置；供试算等不落库场景使用。"""
    return _validate(payload)


def _as_name_list(value, label: str, allow_empty: bool = False) -> list[str]:
    if value is None:
        values = []
    elif isinstance(value, str):
        values = [x.strip() for x in value.replace("，", ",").replace("、", ",").split(",")]
    elif isinstance(value, (list, tuple, set)):
        values = [str(x).strip() for x in value]
    else:
        raise ValueError(f"{label} 必须是字符串列表")
    out: list[str] = []
    for item in values:
        if item and item not in out:
            out.append(item)
    if not out and not allow_empty:
        raise ValueError(f"{label} 不能为空")
    return out


def _validate(payload: dict) -> dict:
    top1 = _as_name_list(payload.get("top1_names"), "top1 属性名单")
    top2 = _as_name_list(payload.get("top2_names"), "top2 属性名单")
    overlap = set(top1) & set(top2)
    if overlap:
        raise ValueError(f"top1 与 top2 不能重复：{', '.join(sorted(overlap))}")

    known = set(top1) | set(top2)
    raw_aliases = payload.get("aliases") or {}
    if not isinstance(raw_aliases, dict):
        raise ValueError("aliases 必须是 {规范属性: [别名]} 的对象")
    aliases: dict[str, list[str]] = {name: [name] for name in top1 + top2}
    alias_owner: dict[str, str] = {}
    for canonical, variants in raw_aliases.items():
        name = str(canonical).strip()
        if not name:
            continue
        if name not in known:
            raise ValueError(f"别名归属的属性不存在：{name}")
        for value in _as_name_list(variants, f"{name} 的别名", allow_empty=True):
            if value == name:
                continue
            if value in known:
                raise ValueError(f"别名「{value}」与规范名重复，请换一个写法")
            owner = alias_owner.get(value)
            if owner and owner != name:
                raise ValueError(f"别名「{value}」同时归属「{owner}」和「{name}」，请只保留一处")
            alias_owner[value] = name
            if value not in aliases[name]:
                aliases[name].append(value)

    suffixes = _as_name_list(payload.get("suffix_rules"), "后缀规则", allow_empty=True)

    try:
        threshold = int(payload.get("top2_to_top1_threshold", attributes.DEFAULT_THRESHOLD))
    except (TypeError, ValueError):
        raise ValueError("折算阈值必须是整数")
    if threshold not in (1, 2, 3):
        raise ValueError("折算阈值只能是 1、2 或 3")

    return {
        "top1_names": top1,
        "top2_names": top2,
        "aliases": aliases,
        "suffix_rules": suffixes,
        "top2_to_top1_threshold": threshold,
    }


def _row_dict(row: AttributeTierConfig) -> dict:
    data = {key: getattr(row, key) for key in EDITABLE_KEYS}
    data["updated_by"] = row.updated_by
    data["updated_at"] = row.updated_at.isoformat() if row.updated_at else None
    return data


def _initial_threshold(db: Session) -> int:
    row = db.get(ForecastSettings, 1)
    if row is None:
        return attributes.DEFAULT_THRESHOLD
    flags = {
        "top2_one_to_top1": row.top2_one_to_top1,
        "top2_two_to_top1": row.top2_two_to_top1,
        "top2_three_to_top1": row.top2_three_to_top1,
    }
    return top2_to_top1_threshold(flags) or attributes.DEFAULT_THRESHOLD


def ensure_defaults(db: Session) -> AttributeTierConfig:
    row = db.get(AttributeTierConfig, 1)
    if row is not None:
        return row
    try:
        row = AttributeTierConfig(
            id=1,
            **{**copy.deepcopy(DEFAULT_CONFIG), "top2_to_top1_threshold": _initial_threshold(db)},
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row
    except IntegrityError:
        db.rollback()
        row = db.get(AttributeTierConfig, 1)
        if row is None:
            raise
        return row


def get_config(db: Session, create: bool = True) -> dict:
    row = db.get(AttributeTierConfig, 1)
    if row is None and create:
        row = ensure_defaults(db)
    return _row_dict(row) if row is not None else defaults()


def _sync_forecast_settings_flags(db: Session, threshold: int) -> None:
    row = db.get(ForecastSettings, 1)
    if row is None:
        return
    row.top2_one_to_top1 = threshold == 1
    row.top2_two_to_top1 = threshold == 2
    row.top2_three_to_top1 = threshold == 3


def _alias_change_items(before: dict, after: dict) -> list[str]:
    """生成“某属性新增/删除哪些别名”的可读日志。"""
    items: list[str] = []
    for canonical in sorted(set(before) | set(after)):
        old = set(before.get(canonical) or []) - {canonical}
        new = set(after.get(canonical) or []) - {canonical}
        added = sorted(new - old)
        removed = sorted(old - new)
        if added:
            items.append(f"{canonical} 新增别名：{'、'.join(added)}")
        if removed:
            items.append(f"{canonical} 删除别名：{'、'.join(removed)}")
    return items


def update_config(db: Session, payload: dict, changed_by: str = "admin") -> dict:
    """校验并保存属性配置，写一条变更日志；阈值同步到规则配置的旧开关。"""
    payload = {k: v for k, v in payload.items() if k != "updated_by"}
    unknown = [k for k in payload.keys() if k not in EDITABLE_KEYS]
    if unknown:
        raise ValueError(f"未知配置项：{', '.join(unknown)}")

    row = ensure_defaults(db)
    before = {key: getattr(row, key) for key in EDITABLE_KEYS}
    merged = {**copy.deepcopy(before), **payload}
    normalized = _validate(merged)

    changes = {
        key: {"before": before[key], "after": normalized[key]}
        for key in EDITABLE_KEYS
        if before[key] != normalized[key]
    }
    alias_items = _alias_change_items(before["aliases"], normalized["aliases"])
    if alias_items:
        changes["alias_changes"] = {"items": alias_items}
    if changes:
        for key, value in normalized.items():
            setattr(row, key, value)
        row.updated_by = (changed_by or "admin").strip()[:64]
        row.updated_at = datetime.now()
        db.add(AttributeTierConfigLog(
            changed_by=row.updated_by,
            before_json=before,
            after_json=normalized,
            changes_json=changes,
        ))
        _sync_forecast_settings_flags(db, normalized["top2_to_top1_threshold"])
        db.commit()
        db.refresh(row)
    return _row_dict(row)


def sync_threshold_from_forecast_settings(db: Session) -> None:
    """规则配置页改了三个 top2 开关时，同步属性配置的单一阈值。"""
    row = db.get(AttributeTierConfig, 1)
    flags_row = db.get(ForecastSettings, 1)
    if row is None or flags_row is None:
        return
    threshold = top2_to_top1_threshold({
        "top2_one_to_top1": flags_row.top2_one_to_top1,
        "top2_two_to_top1": flags_row.top2_two_to_top1,
        "top2_three_to_top1": flags_row.top2_three_to_top1,
    }) or attributes.DEFAULT_THRESHOLD
    if row.top2_to_top1_threshold != threshold:
        row.top2_to_top1_threshold = threshold
        db.commit()


def list_logs(db: Session, limit: int = 20) -> list[dict]:
    rows = (
        db.query(AttributeTierConfigLog)
        .order_by(AttributeTierConfigLog.id.desc())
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
