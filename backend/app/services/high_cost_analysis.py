"""数据驱动的高消耗 Boss 统计。

口径：
- 只统计 times>0 的已到达层；
- 排除当轮最高层（最高层丢符通常包含收尾/放弃，不能代表该 Boss 的额外消耗）；
- 同一层其它 Boss 的丢符均值作为基线；
- 命中条件：丢符 >= 绝对阈值，且（高于基线 50% 或绝对高出 >= 绝对阈值）；
- 结果只作为候选，写回 season_boss 时 is_high_cost=true、high_cost_status=draft；
- 人工已 confirmed 的高消耗记录不会被刷新降级。
"""
from __future__ import annotations

from collections import defaultdict
from statistics import mean

from sqlalchemy.orm import Session

from app.models.abyss_round import AbyssRound
from app.models.round_layer_info import RoundLayerInfo
from app.models.season_boss import SeasonBoss
from app.models.talisman_loss import TalismanLoss
from app.services.talisman_forecast.boss_matcher import canonical_season_boss_name

DEFAULT_ABS_THRESHOLD = 10.0
DEFAULT_RATIO_THRESHOLD = 0.5


def _alias_map(db: Session) -> dict[str, str]:
    """原始规范名 -> 合并后的规范名；兼容历史未入名单的名字。"""
    mapping: dict[str, str] = {}
    for row in db.query(SeasonBoss).all():
        target = row.alias_of or row.canonical_name
        mapping[row.canonical_name] = target
        for alias in (row.aliases_json or []):
            mapping[str(alias)] = target
    # 本次已拍板的合并关系，防止名单尚未写入时漏合并
    mapping.update({"阳剑首领": "阳剑", "大太郎": "犬太郎", "雪胖子": "雪式神"})
    return mapping


def analyze_high_cost(
    db: Session,
    abs_threshold: float = DEFAULT_ABS_THRESHOLD,
    ratio_threshold: float = DEFAULT_RATIO_THRESHOLD,
) -> dict:
    rounds = {r.id: r for r in db.query(AbyssRound).all()}
    loss_counts: dict[int, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    for row in db.query(TalismanLoss).all():
        loss_counts[row.round_id][int(row.lost_layer or 0)] += 1

    infos = db.query(RoundLayerInfo).filter(RoundLayerInfo.times > 0).all()
    max_layer: dict[int, int] = {}
    for info in infos:
        max_layer[info.round_id] = max(max_layer.get(info.round_id, 0), int(info.layer))

    alias_map = _alias_map(db)
    occurrences = []
    for info in infos:
        raw = (info.boss_name or "").strip()
        if not raw:
            continue
        canonical = canonical_season_boss_name(raw)
        boss = alias_map.get(canonical, canonical)
        layer = int(info.layer)
        occurrences.append({
            "round_id": info.round_id,
            "week_key": rounds[info.round_id].week_key,
            "layer": layer,
            "boss": boss,
            "lost": int(loss_counts[info.round_id].get(layer, 0)),
            "is_top": layer == max_layer[info.round_id],
        })

    layer_all: dict[int, list[int]] = defaultdict(list)
    for occ in occurrences:
        layer_all[occ["layer"]].append(occ["lost"])

    by_boss: dict[str, list[dict]] = defaultdict(list)
    for occ in occurrences:
        by_boss[occ["boss"]].append(occ)

    bosses = []
    for boss, items in by_boss.items():
        layers = sorted({x["layer"] for x in items})
        non_top = [x for x in items if not x["is_top"]]
        details = []
        hits = 0
        ratios = []
        for occ in non_top:
            others = [
                x["lost"] for x in occurrences
                if x["layer"] == occ["layer"] and x["boss"] != boss
            ]
            baseline = mean(others) if others else mean(layer_all[occ["layer"]])
            if baseline > 0:
                ratio = (occ["lost"] - baseline) / baseline
                ratios.append(ratio)
            else:
                ratio = None
            abs_excess = occ["lost"] - baseline
            hit = (
                occ["lost"] >= abs_threshold
                and (
                    (ratio is not None and ratio >= ratio_threshold)
                    or abs_excess >= abs_threshold
                )
            )
            if hit:
                hits += 1
            details.append({
                **occ,
                "baseline": round(baseline, 2),
                "excess_ratio": round(ratio, 3) if ratio is not None else None,
                "abs_excess": round(abs_excess, 2),
                "hit": hit,
            })
        bosses.append({
            "boss": boss,
            "occurrences": len(items),
            "layer_min": min(layers),
            "layer_max": max(layers),
            "avg_lost": round(mean([x["lost"] for x in items]), 2),
            "max_lost": max(x["lost"] for x in items),
            "non_top_occurrences": len(non_top),
            "candidate_hits": hits,
            "avg_excess_ratio": round(mean(ratios), 3) if ratios else None,
            "max_excess_ratio": round(max(ratios), 3) if ratios else None,
            "max_abs_excess": round(max(
                [d["abs_excess"] for d in details] or [0.0]
            ), 2),
            "candidate": hits > 0,
            "details": details,
        })

    bosses.sort(key=lambda x: (-x["candidate_hits"], -x["max_lost"]))
    return {
        "thresholds": {
            "abs_lost": abs_threshold,
            "ratio_over_same_layer_others": ratio_threshold,
            "exclude_current_round_top_layer": True,
        },
        "bosses": bosses,
        "candidates": [b for b in bosses if b["candidate"]],
    }


def refresh_high_cost_flags(db: Session, analysis: dict) -> dict:
    """把分析结果写回 season_boss；默认 draft，人工 confirmed 的不降级。"""
    candidates = {b["boss"] for b in analysis["candidates"]}
    alias_map = _alias_map(db)
    rows = db.query(SeasonBoss).all()
    for row in rows:
        if row.status == "disabled" or not row.is_active:
            row.is_high_cost = False
            row.high_cost_status = "disabled"
            continue
        if row.high_cost_status == "confirmed":
            row.is_high_cost = True
            continue
        if row.high_cost_status == "disabled":
            row.is_high_cost = False
            continue
        effective = alias_map.get(row.alias_of or row.canonical_name, row.canonical_name)
        row.is_high_cost = effective in candidates
        row.high_cost_status = "draft"
    db.commit()
    return {"candidates": sorted(candidates), "rows_updated": len(rows)}
