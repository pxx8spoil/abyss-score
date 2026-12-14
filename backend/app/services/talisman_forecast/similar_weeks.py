"""相似周查询：按属性等级匹配历史周次。

口径：
- 等级一律按当前属性配置以分值制（SS+/SS/S/A/B/C/D）重新判定，
  不依赖历史落库的旧档名（top1/top2/other），避免字符串比较；
- 优先返回等级完全相同的周，其次返回等级上下相差 1 档的周；
- 只读历史数据；仅当显式 save_attribute 时才把属性回写到当前轮次，
  回写规则与「本周推断」一致（锁定期/已结束轮次拒绝，写审计日志）。
- 逐层丢符数据不在此聚合，前端展开时直接复用
  /admin/loss-stats/layer-info（同一数据源、同样字段、同样从 60 层起）。
"""
from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from app.models.abyss_round import AbyssRound
from app.models.round_attribute_log import RoundAttributeLog
from app.models.season import Season
from app.services import attribute_config_service, forecast_settings_service
from app.services.talisman_forecast import attributes


def _date_ordinal(value) -> int:
    if isinstance(value, date):
        return value.toordinal()
    try:
        return date.fromisoformat(str(value)[:10]).toordinal()
    except (TypeError, ValueError):
        return 0


def _int_list(value) -> list[int]:
    if value is None:
        return []
    if isinstance(value, (int, str)):
        value = [value]
    out: list[int] = []
    for item in value:
        try:
            num = int(item)
        except (TypeError, ValueError):
            continue
        if num not in out:
            out.append(num)
    return out


def _name_list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    out: list[str] = []
    for item in value:
        name = str(item or "").strip()
        if name and name not in out:
            out.append(name)
    return out


def _round_payload(db: Session, rnd: AbyssRound, forecast_service, cfg: dict) -> dict:
    """当前轮次定位信息 + 锁定期状态（与本周推断页一致的字段口径）。"""
    season = db.get(Season, rnd.season_id)
    detail = forecast_service.resolve_current_round_detail(db, rnd.id)
    lock = forecast_service.forecast_lock_status(db, rnd, cfg)
    return {
        "round": {
            "round_id": rnd.id,
            "season_id": rnd.season_id,
            "season_code": season.season_code if season else None,
            "week_key": rnd.week_key,
            "round_date": str(rnd.round_date),
            "element": rnd.element,
            "attribute_canonical": rnd.attribute_canonical,
            "attribute_level": rnd.attribute_level,
            "is_current_week": detail["is_current_week"],
            "expected_date": detail["expected_date"],
            "fallback_reason": detail["fallback_reason"],
            "ended": forecast_service.round_end_status(db, rnd, cfg)["ended"],
        },
        "locked": lock["locked"],
        "lock": lock,
    }


def query_similar_weeks(
    db: Session,
    round_id: int | None = None,
    attribute_raw: str | None = None,
    save_attribute: bool = False,
    season_ids=None,
    levels=None,
    attributes_filter=None,
    created_by: str | None = None,
) -> dict:
    """按等级匹配历史周次：同档优先，其次上下相差 1 档。"""
    from app.services.talisman_forecast import service as forecast_service

    cfg = forecast_settings_service.get_settings(db)
    tier = attribute_config_service.get_config(db)
    # 等级分档统一用分值制，历史遗留的 top1/top2/other 也按当前配置重新判档
    scored_tier = {**tier, "level_scheme": "multi_tier"}
    rank_map = attributes.tier_rank_map(scored_tier)
    level_order = [name for name, _ in sorted(rank_map.items(), key=lambda kv: kv[1])]

    if round_id:
        # 指定轮次不存在时直接报错，避免静默换轮
        rnd = forecast_service.resolve_current_round(db, round_id)
    else:
        try:
            rnd = forecast_service.resolve_current_round(db)
        except ValueError:
            rnd = None

    payload = (
        _round_payload(db, rnd, forecast_service, cfg)
        if rnd is not None
        else {"round": None, "locked": False, "lock": None}
    )
    round_info = payload["round"] or {}

    raw = (attribute_raw or "").strip()
    if not raw and rnd is not None:
        raw = (rnd.element or rnd.attribute_canonical or "").strip()

    result = {
        **payload,
        "target": None,
        "items": [],
        "summary": {"total": 0, "same_level": 0, "near_level": 0},
        "level_order": level_order,
        "level_ranks": rank_map,
        "attribute_saved": False,
        "attribute_old": None,
        "reason": None,
        "message": None,
    }

    if not raw:
        result["reason"] = "attribute_missing"
        result["message"] = "本周属性为空，请先填写本周属性后再查询（例如：雷+水+风）"
        return result

    target_info = attributes.split_attribute(raw, tier=scored_tier)
    if not target_info["components"]:
        result["reason"] = "attribute_unrecognized"
        result["message"] = "本周属性无法识别，请检查后再查询"
        return result

    target_rank = rank_map.get(target_info["level"])

    if save_attribute:
        if rnd is None:
            raise ValueError("未定位到当前轮次，无法回写属性")
        if payload["locked"]:
            raise ValueError((payload["lock"] or {}).get("message") or "本周推断已锁定，不能修改属性")
        end = forecast_service.round_end_status(db, rnd, cfg)
        if end["ended"]:
            raise ValueError(end["reason"] or "该轮已结束，不能修改属性")
        actual = attributes.normalize_attribute(raw, cfg, tier=tier)
        old = {
            "element": rnd.element,
            "attribute_canonical": rnd.attribute_canonical,
            "attribute_level": rnd.attribute_level,
            "attribute_note": rnd.attribute_note,
        }
        rnd.element = raw
        rnd.attribute_canonical = actual["canonical"]
        rnd.attribute_level = actual["level"]
        rnd.attribute_note = actual["note"]
        db.add(RoundAttributeLog(
            round_id=rnd.id,
            old_element=old["element"],
            new_element=raw,
            old_canonical=old["attribute_canonical"],
            new_canonical=rnd.attribute_canonical,
            old_level=old["attribute_level"],
            new_level=rnd.attribute_level,
            changed_by=created_by or "admin",
        ))
        db.commit()
        db.refresh(rnd)
        payload = _round_payload(db, rnd, forecast_service, cfg)
        round_info = payload["round"] or {}
        result.update(payload)
        result["attribute_saved"] = True
        result["attribute_old"] = old

    result["target"] = {
        "round_id": round_info.get("round_id"),
        "week_key": round_info.get("week_key"),
        "round_date": round_info.get("round_date"),
        "season_id": round_info.get("season_id"),
        "season_code": round_info.get("season_code"),
        "element": round_info.get("element") or raw,
        "attribute_canonical": target_info["canonical"],
        "attribute_level": target_info["level"],
        "attribute_score": target_info["score"],
        "level_rank": target_rank,
        "level_scheme": "multi_tier",
    }

    if target_rank is None:
        result["reason"] = "attribute_unrecognized"
        result["message"] = "本周属性无法映射到等级分档，请检查属性配置"
        return result

    season_id_filter = _int_list(season_ids)
    level_filter = set(_name_list(levels))
    attr_filter = set(_name_list(attributes_filter))

    q = (
        db.query(AbyssRound, Season.season_code)
        .join(Season, Season.id == AbyssRound.season_id)
        .order_by(AbyssRound.round_date.desc(), AbyssRound.id.desc())
    )
    if season_id_filter:
        q = q.filter(AbyssRound.season_id.in_(season_id_filter))

    items: list[dict] = []
    for candidate, season_code in q.all():
        if rnd is not None and candidate.id == rnd.id:
            continue
        info = attributes.split_attribute(
            candidate.attribute_canonical or candidate.element, tier=scored_tier
        )
        if not info["components"]:
            continue
        level = info["level"]
        rank = rank_map.get(level)
        if rank is None:
            continue
        delta = rank - target_rank
        if abs(delta) > 1:
            continue
        if level_filter and level not in level_filter:
            continue
        if attr_filter and not (set(info["components"]) & attr_filter):
            continue
        items.append({
            "round_id": candidate.id,
            "season_id": candidate.season_id,
            "season_code": season_code,
            "week_key": candidate.week_key,
            "round_date": str(candidate.round_date),
            "element": candidate.element,
            "attribute_canonical": info["canonical"],
            "attribute_level": level,
            "attribute_score": info["score"],
            "level_delta": delta,
            "same_level": delta == 0,
            "is_locked": bool(candidate.is_locked or candidate.snapshot_at),
            "_ordinal": _date_ordinal(candidate.round_date),
        })

    # 同档优先，其次按档距；组内按时间新→旧
    items.sort(key=lambda x: (abs(x["level_delta"]), -x["_ordinal"], -x["round_id"]))
    for item in items:
        item.pop("_ordinal", None)

    same_level = sum(1 for x in items if x["same_level"])
    result["items"] = items
    result["summary"] = {
        "total": len(items),
        "same_level": same_level,
        "near_level": len(items) - same_level,
    }
    return result
