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
    # 旧规则开关：top2 折算 top1；保留但默认关闭
    "fold_top2_enabled": False,
    "top2_to_top1_threshold": attributes.DEFAULT_THRESHOLD,
    # 等级方案：legacy = 旧 top1/top2/other；multi_tier = 分值制 SS+/SS/S/A/B/C/D
    "level_scheme": "legacy",
    # 分值权重与分档区间；游戏最多 3 个属性，分值上限 7
    "top1_score": attributes.DEFAULT_TOP1_SCORE,
    "top2_score": attributes.DEFAULT_TOP2_SCORE,
    "tier_rules": copy.deepcopy(attributes.DEFAULT_TIER_RULES),
    "min_samples_per_tier": attributes.DEFAULT_MIN_SAMPLES_PER_TIER,
    # 分值制样本池默认窗口（±N 档）；0=严格同档。legacy 不生效
    "level_window_default": attributes.DEFAULT_LEVEL_WINDOW,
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

    scheme = str(payload.get("level_scheme") or "legacy").strip()
    if scheme not in attributes.LEVEL_SCHEMES:
        raise ValueError(f"level_scheme 只能是 {'/'.join(attributes.LEVEL_SCHEMES)}")

    try:
        min_samples = int(payload.get("min_samples_per_tier", attributes.DEFAULT_MIN_SAMPLES_PER_TIER))
    except (TypeError, ValueError):
        raise ValueError("同等级最小样本数必须是整数")
    if not 1 <= min_samples <= 100:
        raise ValueError("同等级最小样本数只能是 1~100")

    try:
        level_window = int(payload.get("level_window_default", attributes.DEFAULT_LEVEL_WINDOW))
    except (TypeError, ValueError):
        raise ValueError("样本池窗口必须是整数")
    if not 0 <= level_window <= 5:
        raise ValueError("样本池窗口只能是 0~5（0 表示严格同档）")

    try:
        top1_score = int(payload.get("top1_score", attributes.DEFAULT_TOP1_SCORE))
        top2_score = int(payload.get("top2_score", attributes.DEFAULT_TOP2_SCORE))
    except (TypeError, ValueError):
        raise ValueError("分值权重必须是整数")
    if not 1 <= top1_score <= 10 or not 1 <= top2_score <= 10:
        raise ValueError("分值权重只能是 1~10")

    return {
        "top1_names": top1,
        "top2_names": top2,
        "aliases": aliases,
        "suffix_rules": suffixes,
        "fold_top2_enabled": bool(payload.get("fold_top2_enabled")),
        "top2_to_top1_threshold": threshold,
        "level_scheme": scheme,
        "top1_score": top1_score,
        "top2_score": top2_score,
        "tier_rules": _validate_tier_rules(payload.get("tier_rules")),
        "min_samples_per_tier": min_samples,
        "level_window_default": level_window,
    }


def _validate_tier_rules(value) -> list[dict]:
    """校验分档规则：名称唯一、rank 唯一、分值区间合法，至少一条非 fallback。

    分值制按组件加权求和，不穷举组合；游戏最多 3 个属性，默认分值上限 7。
    """
    if value is None:
        return copy.deepcopy(attributes.DEFAULT_TIER_RULES)
    if not isinstance(value, list) or not value:
        raise ValueError("tier_rules 必须是非空数组")
    rules: list[dict] = []
    names: set[str] = set()
    ranks: set[int] = set()
    for idx, item in enumerate(value):
        if not isinstance(item, dict):
            raise ValueError(f"tier_rules 第 {idx + 1} 条必须是对象")
        name = str(item.get("name") or "").strip()
        if not name:
            raise ValueError(f"tier_rules 第 {idx + 1} 条缺少名称")
        if name in names:
            raise ValueError(f"tier_rules 名称重复：{name}")
        names.add(name)
        try:
            rank = int(item.get("rank", idx))
            score_min = int(item.get("score_min", 0))
            score_max = int(item.get("score_max", 999))
        except (TypeError, ValueError):
            raise ValueError(f"tier_rules「{name}」的 rank / 分值区间必须是整数")
        if rank in ranks:
            raise ValueError(f"tier_rules rank 重复：{rank}")
        ranks.add(rank)
        if score_min > score_max:
            raise ValueError(f"tier_rules「{name}」的分值区间下限不能大于上限")
        rules.append({
            "name": name,
            "rank": rank,
            "score_min": score_min,
            "score_max": score_max,
            "fallback": bool(item.get("fallback")),
        })
    if not any(not r["fallback"] for r in rules):
        raise ValueError("tier_rules 至少需要一条非兜底规则")
    if not any(r["fallback"] for r in rules):
        rules.append({
            "name": "D",
            "rank": max(ranks) + 1,
            "score_min": 0,
            "score_max": 0,
            "fallback": True,
        })
    return rules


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


def _ensure_new_fields(db: Session, row: AttributeTierConfig) -> AttributeTierConfig:
    """老库补列后为 NULL 的新配置项写入默认值，不改已有值。"""
    changed = False
    for key in ("level_scheme", "tier_rules", "min_samples_per_tier",
                "level_window_default", "top1_score", "top2_score", "fold_top2_enabled"):
        if getattr(row, key, None) is None:
            setattr(row, key, copy.deepcopy(DEFAULT_CONFIG[key]))
            changed = True
    if changed:
        db.commit()
        db.refresh(row)
    return row


def _migrate_tier_names(db: Session, row: AttributeTierConfig) -> AttributeTierConfig:
    """把旧分值制档名迁移为 SS+/SS/S/A/B/C/D（幂等，只改名称并重排）。"""
    rules = row.tier_rules
    if not isinstance(rules, list) or not rules:
        return row
    if not any(
        isinstance(rule, dict) and rule.get("name") in attributes.TIER_NAME_MIGRATION
        for rule in rules
    ):
        return row
    before = copy.deepcopy(rules)
    migrated: list = []
    for rule in rules:
        if not isinstance(rule, dict):
            migrated.append(rule)
            continue
        item = dict(rule)
        if item.get("name") in attributes.TIER_NAME_MIGRATION:
            item["name"] = attributes.TIER_NAME_MIGRATION[item["name"]]
        migrated.append(item)
    migrated.sort(key=lambda r: int(r.get("rank", 999)) if isinstance(r, dict) else 999)
    row.tier_rules = migrated
    row.updated_by = "system:migration"
    row.updated_at = datetime.now()
    db.add(AttributeTierConfigLog(
        changed_by="system:migration",
        before_json={"tier_rules": before},
        after_json={"tier_rules": migrated},
        changes_json={
            "tier_rules": {
                "before": [r.get("name") for r in before if isinstance(r, dict)],
                "after": [r.get("name") for r in migrated if isinstance(r, dict)],
                "note": "分值制档名迁移：top0→SS+、top1→SS、top2→S、top3→A、top4→B、top5→C、other→D",
            }
        },
    ))
    db.commit()
    db.refresh(row)
    return row


def ensure_defaults(db: Session) -> AttributeTierConfig:
    row = db.get(AttributeTierConfig, 1)
    if row is not None:
        return _migrate_tier_names(db, _ensure_new_fields(db, row))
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
    elif row is not None:
        row = _migrate_tier_names(db, _ensure_new_fields(db, row))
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
    merged.setdefault("fold_top2_enabled", False)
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
