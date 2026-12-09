"""数据体检：轮次可用性、单位口径、Boss/属性覆盖、D1 反推异常、重复轮次。"""
from __future__ import annotations

from collections import Counter, defaultdict

from sqlalchemy.orm import Session

from app.models.abyss_result import AbyssResult
from app.models.abyss_round import AbyssRound
from app.models.round_layer_config import RoundLayerConfig
from app.models.round_layer_info import RoundLayerInfo
from app.models.season import Season
from app.models.talisman_damage_chart import TalismanDamageChart
from app.models.talisman_loss import TalismanLoss
from app.services.talisman_forecast.constants import FIRST_N_ROUNDS_EXCLUDED, LAYERS
from app.services.talisman_forecast.d1_reverse import get_round_sequences, reverse_all_samples


def _unit_rows(db: Session) -> dict:
    rows = []
    for row in db.query(TalismanDamageChart).order_by(TalismanDamageChart.layer.asc()).all():
        raw = int(row.hp or 0)
        rows.append({
            "layer": row.layer,
            "raw": raw,
            "old_million": raw // 1_000_000,
            "correct_wan": raw // 10_000,
            "damage_ratio": row.damage_ratio,
            "talisman_damage": row.talisman_damage,
        })
    sample = next((r for r in rows if r["layer"] == 56), None)
    return {
        "layers": rows,
        "layer56": sample,
        "rule": "内部只用原始值；展示「万」用 raw // 10000；raw // 1000000 是旧的百万口径，已统一修正。",
    }


def _chart_coverage(db: Session) -> dict:
    rows = db.query(TalismanDamageChart).all()
    present = {int(r.layer) for r in rows}
    missing_layers = [l for l in LAYERS if l not in present]
    bad_ratio = [
        {"layer": r.layer, "damage_ratio": r.damage_ratio, "hp": r.hp}
        for r in rows
        if int(r.layer) in LAYERS
        and (not r.damage_ratio or float(r.damage_ratio) <= 0 or not r.hp)
    ]
    return {
        "row_count": len(rows),
        "missing_layers": missing_layers,
        "bad_ratio": bad_ratio,
        "has_zero_layer": 0 in present,
        "note": "layer=0 是「未丢符」占位行，hp=0 属正常，不计入异常。",
    }


def _duplicate_rounds(db: Session) -> list[dict]:
    rounds = db.query(AbyssRound).order_by(AbyssRound.round_date.asc(), AbyssRound.id.asc()).all()
    by_date: dict[str, list[AbyssRound]] = defaultdict(list)
    for rnd in rounds:
        by_date[str(rnd.round_date)].append(rnd)

    out = []
    for day, group in by_date.items():
        if len(group) < 2:
            continue
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                a, b = group[i], group[j]
                res_a = {r.uid for r in db.query(AbyssResult).filter(AbyssResult.round_id == a.id).all()}
                res_b = {r.uid for r in db.query(AbyssResult).filter(AbyssResult.round_id == b.id).all()}
                loss_a = {
                    r.uid: int(r.lost_layer or 0)
                    for r in db.query(TalismanLoss).filter(TalismanLoss.round_id == a.id).all()
                }
                loss_b = {
                    r.uid: int(r.lost_layer or 0)
                    for r in db.query(TalismanLoss).filter(TalismanLoss.round_id == b.id).all()
                }
                common = set(loss_a) & set(loss_b)
                same_loss = sum(1 for uid in common if loss_a[uid] == loss_b[uid])
                out.append({
                    "round_date": day,
                    "round_a": {"id": a.id, "week_key": a.week_key, "season_id": a.season_id},
                    "round_b": {"id": b.id, "week_key": b.week_key, "season_id": b.season_id},
                    "result_uid_overlap": len(res_a & res_b),
                    "loss_uid_overlap": len(common),
                    "same_lost_layer_overlap": same_loss,
                })
    return out


def run_data_health(db: Session) -> dict:
    seq_map = get_round_sequences(db)
    reverse = reverse_all_samples(db)
    reverse_by_round = {r["round_id"]: r for r in reverse["rounds"]}

    seasons = []
    for season in db.query(Season).order_by(Season.id.asc()).all():
        season_rounds = [rnd for rnd in seq_map.values() if rnd["season_id"] == season.id]
        ref_rounds = [r for r in season_rounds if r["seq"] > FIRST_N_ROUNDS_EXCLUDED]
        seasons.append({
            "season_id": season.id,
            "season_code": season.season_code,
            "is_active": season.is_active,
            "round_count": len(season_rounds),
            "reference_round_count": len(ref_rounds),
            "rounds": [
                {
                    "round_id": r["round_id"],
                    "week_key": r["week_key"],
                    "seq": r["seq"],
                    "round_date": str(r["round_date"]),
                    "usable_for_reference": r["seq"] > FIRST_N_ROUNDS_EXCLUDED,
                }
                for r in sorted(season_rounds, key=lambda x: x["seq"])
            ],
        })

    rounds = []
    for rnd in db.query(AbyssRound).order_by(AbyssRound.round_date.asc(), AbyssRound.id.asc()).all():
        infos = db.query(RoundLayerInfo).filter(RoundLayerInfo.round_id == rnd.id).all()
        times_counter = Counter(float(i.times or 0) for i in infos)
        meta = seq_map.get(rnd.id, {})
        rounds.append({
            "round_id": rnd.id,
            "week_key": rnd.week_key,
            "season_id": rnd.season_id,
            "season_code": meta.get("season_code"),
            "round_date": str(rnd.round_date),
            "seq": meta.get("seq"),
            "element": rnd.element,
            "attribute_canonical": rnd.attribute_canonical,
            "attribute_level": rnd.attribute_level,
            "result_count": db.query(AbyssResult).filter(AbyssResult.round_id == rnd.id).count(),
            "loss_count": db.query(TalismanLoss).filter(TalismanLoss.round_id == rnd.id).count(),
            "info_rows": len(infos),
            "times_distribution": {str(k): v for k, v in sorted(times_counter.items())},
            "config_rows": db.query(RoundLayerConfig).filter(RoundLayerConfig.round_id == rnd.id).count(),
            "d1_samples": reverse_by_round.get(rnd.id, {}).get("sample_count", 0),
            "d1_anomalies": reverse_by_round.get(rnd.id, {}).get("anomaly_count", 0),
            "usable_for_reference": (meta.get("seq") or 0) > FIRST_N_ROUNDS_EXCLUDED,
        })

    anomalies_by_reason = Counter(a["reason"] for a in reverse["anomalies"])
    return {
        "seasons": seasons,
        "rounds": rounds,
        "totals": {
            "season_count": len(seasons),
            "round_count": len(rounds),
            "d1_sample_count": len(reverse["samples"]),
            "d1_anomaly_count": len(reverse["anomalies"]),
        },
        "unit_check": _unit_rows(db),
        "chart_coverage": _chart_coverage(db),
        "duplicate_rounds": _duplicate_rounds(db),
        "d1_anomalies_by_reason": dict(anomalies_by_reason),
        "d1_anomalies": reverse["anomalies"],
        "notes": [
            "D1 反推要求 round_layer_info.times>0，且该轮不是所在赛季前 3 轮。",
            "每赛季前 3 轮不参与参考，也不会进入回测 fold。",
        ],
    }
