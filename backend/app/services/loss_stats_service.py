"""丢符统计服务：两张表的数据聚合。

表1：小队 0-9 × 层数（统一起始层，默认 60 起）× 空列 的丢符人数矩阵，含合计行。
表2：层数（统一起始层起）的 血量/Boss/次数/丢符数（丢符数取自表1合计）。
起始层以下的丢符记录不展示、不参与合计/场均/各层次数。
"""
from __future__ import annotations

from collections import defaultdict
from sqlalchemy.orm import Session

from app.models.abyss_round import AbyssRound
from app.models.round_layer_info import RoundLayerInfo
from app.models.squad import Squad
from app.models.talisman_loss import TalismanLoss
from app.services.talisman_forecast.constants import STATS_LAYERS

# 统计层数范围（0 为未丢符，不在此列）；与规则引擎/Agent 共用统一起始层（默认 60）
LAYERS = STATS_LAYERS

# 血量单位：万。从 DB 读取时 /10000 得到。


def _load_hp_map(db: Session, round_id: int) -> dict[int, int]:
    """读取该轮生效的各层 Boss 血量（万）。

    DB 里 hp 是精确原始值（如 272500000），÷10000 得到万口径（27250）。
    旧实现误用 ÷1,000,000，把百万当成万，已统一修正。
    """
    from app.services import layer_config_service
    cfg = layer_config_service.get_effective_configs(db, round_id)
    return {
        layer: max(1, cfg.get(layer, {}).get("boss_hp", 0) // 10000)
        for layer in LAYERS
    }


def get_loss_matrix(db: Session, round_id: int) -> dict:
    """表1：小队×层数 丢符人数矩阵。

    返回:
      layers: [56..75]
      squads: [ { squad_no, counts: {layer: 人数, 'zero': 未丢人数}, total: 小队总人数 } ]
      totals: {layer: 总人数, 'zero': 总未丢人数}
      round_date, week_key
    """
    rnd = db.get(AbyssRound, round_id)
    all_squads = db.query(Squad).filter(Squad.squad_no.isnot(None)).order_by(Squad.squad_no.asc()).all()

    # 名单：旧轮次取战报快照（当周100人），新轮次取当前花名册
    from app.services.talisman_loss_service import get_round_roster
    roster = get_round_roster(db, round_id)

    # 每个 uid 对应的小队号
    uid_squad: dict[int, int] = {}
    squad_members: dict[int, list[int]] = defaultdict(list)
    for m in roster:
        sn = m["squad_no"]
        if sn is None:
            continue
        uid = int(m["uid"])
        uid_squad[uid] = sn
        squad_members[sn].append(uid)

    # 拉取当前轮所有丢符记录
    losses = db.query(TalismanLoss).filter(TalismanLoss.round_id == round_id).all()
    loss_map: dict[int, int] = {}  # uid -> lost_layer
    for l in losses:
        loss_map[l.uid] = l.lost_layer

    squads_out = []
    totals: dict = {str(layer): 0 for layer in LAYERS}
    totals["zero"] = 0

    for s in all_squads:
        sn = s.squad_no
        uids = squad_members.get(sn, [])
        counts: dict = {str(layer): 0 for layer in LAYERS}
        counts["zero"] = 0
        for uid in uids:
            layer = loss_map.get(uid, 0)
            if layer == 0 or layer is None:
                counts["zero"] += 1
                totals["zero"] += 1
            else:
                key = str(layer)
                if key in counts:
                    counts[key] += 1
                    totals[key] += 1
        squads_out.append({
            "squad_no": sn,
            "counts": counts,
            "total": len(uids),
        })

    return {
        "round_id": round_id,
        "round_date": str(rnd.round_date) if rnd else None,
        "week_key": rnd.week_key if rnd else None,
        "layers": LAYERS,
        "squads": squads_out,
        "totals": totals,
    }


def get_layer_info(db: Session, round_id: int) -> dict:
    """表2：层数/血量/Boss/次数/丢符数。丢符数取自表1合计。"""
    matrix = get_loss_matrix(db, round_id)
    rnd = db.get(AbyssRound, round_id)

    infos = db.query(RoundLayerInfo).filter(RoundLayerInfo.round_id == round_id).all()
    info_map: dict[int, RoundLayerInfo] = {i.layer: i for i in infos}

    # 血量按该轮生效的层配置读取（支持按周调整）
    hp_map = _load_hp_map(db, round_id)

    rows = []
    for layer in LAYERS:
        info = info_map.get(layer)
        _hp = hp_map.get(layer, 0)
        _times = info.times if info else 0
        rows.append({
            "layer": layer,
            "hp": _hp,
            "boss_name": info.boss_name if info else "",
            "boss_attribute": (info.boss_attribute or "") if info else "",
            "times": _times,
            "remaining_hp": info.remaining_hp if info else 0,
            "avg_hp": round(_hp / _times, 1) if _times else 0,
            "lost_count": matrix["totals"].get(str(layer), 0),
        })

    total_lost = sum(r["lost_count"] for r in rows)

    return {
        "round_id": round_id,
        "round_date": str(rnd.round_date) if rnd else None,
        "week_key": rnd.week_key if rnd else None,
        "element": rnd.element if rnd else None,
        "layers": LAYERS,
        "rows": rows,
        "total_lost": total_lost,
    }


def save_round_info(
    db: Session,
    round_id: int,
    element: str | None,
    layers: list[dict],
    confirm_historical_edit: bool = False,
    operator: str | None = None,
    source_ip: str | None = None,
) -> dict:
    """保存轮次属性与各层 Boss/次数/剩余血量。

    已结算轮次默认拒绝；历史编辑必须显式确认，并写审计日志。
    """
    from app.services import round_snapshot_service
    rnd = round_snapshot_service.require_editable(db, round_id, confirm_historical_edit)
    locked = round_snapshot_service.is_locked(rnd)

    changes: list[dict] = []
    request_layers: dict[str, dict] = {}
    if (rnd.element or None) != (element or None):
        changes.append({"field": "element", "old": rnd.element, "new": element})
    rnd.element = element

    for item in layers:
        layer = int(item["layer"])
        info = db.query(RoundLayerInfo).filter_by(round_id=round_id, layer=layer).first()
        if info is None:
            info = RoundLayerInfo(round_id=round_id, layer=layer)
            db.add(info)
            old = {"boss_name": None, "boss_attribute": None, "times": 0, "remaining_hp": 0}
        else:
            old = {
                "boss_name": info.boss_name,
                "boss_attribute": info.boss_attribute,
                "times": info.times,
                "remaining_hp": info.remaining_hp,
            }
        info.boss_name = item.get("boss_name") or None
        info.boss_attribute = (item.get("boss_attribute") or "").strip() or None
        try:
            info.times = float(item.get("times", 0) or 0)
        except (TypeError, ValueError):
            info.times = 0
        try:
            info.remaining_hp = float(item.get("remaining_hp", 0) or 0)
        except (TypeError, ValueError):
            info.remaining_hp = 0
        new = {
            "boss_name": info.boss_name,
            "boss_attribute": info.boss_attribute,
            "times": info.times,
            "remaining_hp": info.remaining_hp,
        }
        request_layers[str(layer)] = new
        if old != new:
            changes.append({"field": f"layer{layer}", "old": old, "new": new})

    db.flush()
    from app.services.talisman_forecast.boss_matcher import apply_boss_matches

    match = apply_boss_matches(db, round_id)
    if locked:
        round_snapshot_service.refresh_locked_snapshot(
            db, rnd, "round_info", changes, operator, source_ip,
            request_summary={"element": element, "layers": request_layers},
        )
    else:
        db.commit()
    return {
        "round_id": round_id,
        "saved": len(layers),
        "matched": match["matched"],
        "unknown": match["rows"] - match["matched"],
        "locked": locked,
    }


# ===== 全局层配置（每层 Boss 血量 + 伤害比例） =====

def get_layer_configs(
    db: Session,
    round_id: int | None = None,
    season_id: int | None = None,
) -> list[dict]:
    """返回层配置：血量（万）、伤害比例、丢符伤害。

    round_id 指定时返回该轮实际生效的配置（显式快照或继承结果）；
    season_id 传入时校验轮次必须属于该赛季，防止跨赛季读取；
    不传 round_id 时返回全局默认值。
    """
    from app.services import layer_config_service
    if round_id is not None:
        rnd = db.get(AbyssRound, round_id)
        if rnd is None:
            raise ValueError(f"轮次 {round_id} 不存在")
        if season_id is not None and rnd.season_id != int(season_id):
            raise ValueError(f"轮次 {round_id} 不属于赛季 {season_id}，禁止跨赛季读取")
        cfg = layer_config_service.get_effective_configs(db, round_id)
    else:
        cfg = layer_config_service.get_global_configs(db)
    out = []
    for layer, c in cfg.items():
        out.append({
            "layer": layer,
            "boss_hp_wan": c["boss_hp"] // 10000,  # 万为单位，便于前端显示
            "boss_hp_raw": c["boss_hp"],
            "damage_ratio": c["damage_ratio"],
            "talisman_damage": c["talisman_damage"],
        })
    out.sort(key=lambda x: x["layer"])
    return out


def save_layer_configs(
    db: Session,
    layers: list[dict],
    round_ids: list[int],
    season_id: int | None,
    confirm_historical_edit: bool = False,
    operator: str | None = None,
    source_ip: str | None = None,
) -> dict:
    """把层配置按所选轮次保存为显式快照。

    season_id 必填，且 round_ids 必须全部属于该赛季；
    已结算轮次需 confirm_historical_edit=true。
    """
    from app.services import layer_config_service
    return layer_config_service.save_round_configs(
        db,
        season_id=season_id,
        round_ids=round_ids,
        layers=layers,
        confirm_historical_edit=confirm_historical_edit,
        operator=operator,
        source_ip=source_ip,
    )
