"""轮次结算快照与历史编辑锁定。

设计目标：
1. 每周结算（结束当前轮/进入下一轮）时，把当时的成绩、符比例、逐层配置
   和丢符记录写入 abyss_rounds.snapshot_payload，并置 is_locked=true；
2. 锁定后普通编辑接口直接拒绝（400），必须显式传
   confirm_historical_edit=true 且指定 round_id 才允许修改；
3. 历史编辑必须写审计日志（轮次、字段、旧值、新值、操作人、时间、来源 IP）；
4. 展示层优先读 snapshot_payload，避免后续重算/配置变化影响历史展示。
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.abyss_result import AbyssResult
from app.models.abyss_round import AbyssRound
from app.models.round_edit_audit_log import RoundEditAuditLog
from app.models.round_layer_info import RoundLayerInfo
from app.models.season import Season
from app.models.squad import Squad
from app.models.talisman_loss import TalismanLoss

LOCKED_MESSAGE = "该轮已结算，成绩已锁定，如需修改请进入该轮记录后使用编辑功能"

# 与 layer_config_service 保持一致：0 表示未丢符，56-75 为深渊层
CONFIG_LAYERS = [0] + list(range(settings.ABYSS_LAYER_MIN, settings.ABYSS_LAYER_MAX + 1))


def is_locked(rnd: AbyssRound | None) -> bool:
    """已生成快照或显式置锁即视为已结算。"""
    return bool(rnd and (rnd.is_locked or rnd.snapshot_at is not None))


def require_editable(db: Session, round_id: int, confirm_historical_edit: bool = False) -> AbyssRound:
    """返回可编辑的轮次；已锁定且未确认时抛出 ValueError（路由层转 400）。"""
    rnd = db.get(AbyssRound, round_id)
    if rnd is None:
        raise ValueError(f"轮次 {round_id} 不存在")
    if is_locked(rnd) and not confirm_historical_edit:
        raise ValueError(LOCKED_MESSAGE)
    return rnd


def _json_safe(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, (date, datetime)):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v) for v in value]
    return str(value)


def record_audit(
    db: Session,
    rnd: AbyssRound,
    action: str,
    changes: list[dict],
    operator: str | None,
    source_ip: str | None,
    request_summary: Any = None,
) -> int:
    """把一次历史编辑按字段写入审计日志；返回写入条数。

    历史编辑请求即使没有任何字段变化，也必须留痕：
    写一条 field=request 的记录，old_value == new_value，并标记 no_change=true。
    action 统一为 historical_edit，具体来源由 field 区分。
    """
    now = datetime.now()
    written = 0
    for change in changes or []:
        field = str(change.get("field") or "")[:64]
        if not field:
            continue
        old_safe = _json_safe(change.get("old"))
        new_safe = _json_safe(change.get("new"))
        no_change = bool(change.get("no_change")) or old_safe == new_safe
        db.add(RoundEditAuditLog(
            round_id=rnd.id,
            season_id=rnd.season_id,
            week_key=rnd.week_key,
            action=str(action or "historical_edit")[:32],
            field=field,
            old_value=old_safe,
            new_value=new_safe,
            no_change=no_change,
            operator=(operator or "admin")[:64],
            source_ip=(source_ip or "")[:64],
            changed_at=now,
        ))
        written += 1

    if written == 0:
        summary = _json_safe(request_summary)
        if summary is None:
            summary = {
                "round_id": rnd.id,
                "week_key": rnd.week_key,
                "note": "no_field_changed",
            }
        db.add(RoundEditAuditLog(
            round_id=rnd.id,
            season_id=rnd.season_id,
            week_key=rnd.week_key,
            action=str(action or "historical_edit")[:32],
            field="request",
            old_value=summary,
            new_value=summary,
            no_change=True,
            operator=(operator or "admin")[:64],
            source_ip=(source_ip or "")[:64],
            changed_at=now,
        ))
        written = 1
    return written


def _result_rows(db: Session, round_id: int) -> list[dict]:
    """读取实时成绩，并补充小队号、队长/队内序号，供快照冻结。"""
    squad_no_map = {s.id: s.squad_no for s in db.query(Squad).all()}
    display: dict[int, tuple[bool, int]] = {}
    try:
        from app.services.squad_roster_service import get_display_order
        display = get_display_order(db, round_id)
    except Exception:
        display = {}

    rows = (
        db.query(AbyssResult)
        .filter(AbyssResult.round_id == round_id)
        .order_by(AbyssResult.net_rank.asc(), AbyssResult.raw_rank.asc())
        .all()
    )
    out: list[dict] = []
    for r in rows:
        is_captain, seq_no = display.get(int(r.uid), (False, 99))
        out.append({
            "uid": r.uid,
            "nickname": r.nickname_snapshot,
            "squad_no": squad_no_map.get(r.squad_id),
            "raw_rank": r.raw_rank,
            "raw_damage": r.raw_damage,
            "lost_layer": r.lost_layer,
            "talisman_damage": r.talisman_damage,
            "net_damage": r.net_damage,
            "net_rank": r.net_rank,
            "rank_delta": r.rank_delta,
            "is_bottom15": bool(r.is_bottom15),
            "is_captain": bool(is_captain),
            "seq_no": int(seq_no) if seq_no is not None else 99,
        })
    return out


def _pending_squads(db: Session, round_id: int) -> list[int]:
    """该轮尚未填写丢符的小队（与深渊表展示口径一致）。"""
    try:
        from app.services.talisman_loss_service import get_round_roster
        roster = get_round_roster(db, round_id)
    except Exception:
        return []
    squad_uids: dict[int, set[int]] = {}
    for m in roster:
        sn = m.get("squad_no")
        if sn is None:
            continue
        squad_uids.setdefault(int(sn), set()).add(int(m["uid"]))
    loss_uids = {
        int(uid)
        for (uid,) in db.query(TalismanLoss.uid).filter(TalismanLoss.round_id == round_id).all()
    }
    return [
        sn for sn, uids in sorted(squad_uids.items())
        if uids and not (uids & loss_uids)
    ]


def build_snapshot(db: Session, round_id: int) -> dict:
    """构建某轮结算快照（只读，不落库）。"""
    rnd = db.get(AbyssRound, round_id)
    if rnd is None:
        raise ValueError(f"轮次 {round_id} 不存在")
    season = db.get(Season, rnd.season_id)

    from app.services import layer_config_service
    configs = layer_config_service.get_effective_configs(db, round_id)
    info_map = {
        int(i.layer): i
        for i in db.query(RoundLayerInfo).filter(RoundLayerInfo.round_id == round_id).all()
    }
    loss_rows = db.query(TalismanLoss).filter(TalismanLoss.round_id == round_id).all()
    lost_counts: dict[int, int] = {}
    for tl in loss_rows:
        layer = int(tl.lost_layer or 0)
        lost_counts[layer] = lost_counts.get(layer, 0) + 1

    layers: list[dict] = []
    for layer in CONFIG_LAYERS:
        cfg = configs.get(layer) or {}
        info = info_map.get(layer)
        boss_hp = int(cfg.get("boss_hp") or 0)
        layers.append({
            "layer": layer,
            "boss_hp": boss_hp,
            "boss_hp_wan": boss_hp // 10000,
            "damage_ratio": cfg.get("damage_ratio"),
            "talisman_damage": cfg.get("talisman_damage"),
            "boss_name": info.boss_name if info else None,
            "times": info.times if info else 0,
            "remaining_hp": info.remaining_hp if info else 0,
            "lost_count": lost_counts.get(layer, 0),
        })

    results = _result_rows(db, round_id)
    ratios = [float(x["damage_ratio"]) for x in layers
              if x.get("damage_ratio") is not None and x["layer"] != 0]
    uniform_ratio = ratios[0] if ratios and len(set(ratios)) == 1 else None
    summary = {
        "total_results": len(results),
        "total_lost_count": sum(int(tl.lost_layer or 0) > 0 for tl in loss_rows),
        "total_raw_damage": sum(int(r["raw_damage"] or 0) for r in results),
        "total_talisman_damage": sum(int(r["talisman_damage"] or 0) for r in results),
        "total_net_damage": sum(int(r["net_damage"] or 0) for r in results),
        "total_boss_hp": sum(int(x["boss_hp"] or 0) for x in layers if x["layer"] != 0),
        "damage_ratio": uniform_ratio,
        "damage_ratio_avg": round(sum(ratios) / len(ratios), 6) if ratios else None,
        "damage_ratio_min": min(ratios) if ratios else None,
        "damage_ratio_max": max(ratios) if ratios else None,
        "layers_with_loss": sum(1 for x in layers if x["lost_count"] > 0),
    }

    return {
        "version": 1,
        "round": {
            "id": rnd.id,
            "season_id": rnd.season_id,
            "season_code": season.season_code if season else None,
            "week_key": rnd.week_key,
            "round_date": str(rnd.round_date),
            "title": rnd.title,
            "element": rnd.element,
            "attribute_canonical": rnd.attribute_canonical,
        },
        "summary": summary,
        "layers": layers,
        "talisman_losses": [
            {
                "uid": tl.uid,
                "lost_layer": tl.lost_layer,
                "submitted_by": tl.submitted_by,
                "submitted_at": _json_safe(tl.submitted_at),
            }
            for tl in sorted(loss_rows, key=lambda x: int(x.uid))
        ],
        "results": results,
        "pending_squads": _pending_squads(db, round_id),
    }


def settle_round(
    db: Session,
    round_id: int,
    reason: str = "manual",
    operator: str | None = None,
    commit: bool = True,
    edited: bool = False,
) -> dict:
    """生成/刷新快照并锁定该轮。

    snapshot_at 只在首次结算时写入；后续任何编辑/重算/重建快照都不覆盖。
    编辑触发的首次快照（从未结算）会同时写 snapshot_at 与 snapshot_edited_at。
    """
    rnd = db.get(AbyssRound, round_id)
    if rnd is None:
        raise ValueError(f"轮次 {round_id} 不存在")
    payload = build_snapshot(db, round_id)
    now = datetime.now()

    def _iso(value: datetime | None) -> str | None:
        return value.isoformat(timespec="seconds") if value else None

    first_settlement = rnd.snapshot_at is None
    previous = (rnd.snapshot_payload or {}).get("settlement") or {}
    if first_settlement:
        rnd.snapshot_at = now
        if edited:
            rnd.snapshot_edited_at = now
    else:
        rnd.snapshot_edited_at = now

    # settlement.settled_at 同样保留首次结算时间，编辑只追加 edited_at
    settlement = {
        "reason": previous.get("reason") or reason,
        "operator": previous.get("operator") or operator or "system",
        "settled_at": previous.get("settled_at") or _iso(rnd.snapshot_at),
    }
    if not first_settlement or edited:
        settlement["edited_at"] = _iso(rnd.snapshot_edited_at) or now.isoformat(timespec="seconds")
        settlement["last_edit_reason"] = reason
        settlement["last_editor"] = operator or "system"
    payload["settlement"] = settlement

    rnd.snapshot_payload = payload
    rnd.is_locked = True
    if commit:
        db.commit()
        db.refresh(rnd)
    else:
        db.flush()

    return {
        "round_id": rnd.id,
        "week_key": rnd.week_key,
        "snapshot_at": _iso(rnd.snapshot_at),
        "snapshot_edited_at": _iso(rnd.snapshot_edited_at),
        "is_locked": True,
        "results": len(payload.get("results") or []),
        "layers": len(payload.get("layers") or []),
    }


def refresh_locked_snapshot(
    db: Session,
    rnd: AbyssRound,
    action: str,
    changes: list[dict],
    operator: str | None,
    source_ip: str | None,
    request_summary: Any = None,
) -> None:
    """历史轮次编辑完成后：写审计 + 刷新快照，保持锁定。

    action 仅用于快照 settlement.reason 标记来源；
    审计日志的 action 统一写 historical_edit。
    """
    if not is_locked(rnd):
        return
    record_audit(
        db, rnd, "historical_edit", changes, operator, source_ip,
        request_summary=request_summary,
    )
    settle_round(
        db,
        rnd.id,
        reason=f"{action}_historical_edit",
        operator=operator,
        commit=False,
        edited=True,
    )
    db.commit()


def _results_digest(db: Session, round_id: int) -> list[dict]:
    rows = (
        db.query(AbyssResult)
        .filter(AbyssResult.round_id == round_id)
        .order_by(AbyssResult.uid.asc())
        .all()
    )
    return [{
        "uid": r.uid,
        "raw_damage": r.raw_damage,
        "lost_layer": r.lost_layer,
        "talisman_damage": r.talisman_damage,
        "net_damage": r.net_damage,
        "net_rank": r.net_rank,
        "rank_delta": r.rank_delta,
        "is_bottom15": bool(r.is_bottom15),
    } for r in rows]


def recompute_and_refresh(
    db: Session,
    round_id: int,
    confirm_historical_edit: bool = False,
    operator: str | None = None,
    source_ip: str | None = None,
) -> int:
    """重算某轮成绩；历史轮次需确认，完成后刷新快照并写审计。"""
    rnd = require_editable(db, round_id, confirm_historical_edit)
    old_digest = _results_digest(db, round_id) if is_locked(rnd) else None

    from app.services import calc_service
    computed = calc_service.compute_round(db, round_id)

    if is_locked(rnd):
        new_digest = _results_digest(db, round_id)
        refresh_locked_snapshot(
            db, rnd, "recompute",
            [{"field": "results", "old": old_digest, "new": new_digest}],
            operator, source_ip,
        )
    return computed
