"""每周实际结果快照：从 round_layer_info / talisman_loss / abyss_results 重算。"""
from __future__ import annotations

from collections import defaultdict

from sqlalchemy.orm import Session

from app.models.abyss_result import AbyssResult
from app.models.abyss_round import AbyssRound
from app.models.round_layer_info import RoundLayerInfo
from app.models.round_outcome import RoundOutcome
from app.models.talisman_loss import TalismanLoss
from app.services.talisman_forecast.constants import (
    BASE_LOW_LAYER_MINUTES,
    LAYERS,
    TIME_MINUTES,
)
from app.services.talisman_forecast.d1_reverse import reverse_round_samples


def compute_round_outcome(db: Session, round_id: int, persist: bool = True) -> dict:
    rnd = db.get(AbyssRound, round_id)
    if rnd is None:
        raise ValueError(f"轮次 {round_id} 不存在")

    infos = {
        int(i.layer): i
        for i in db.query(RoundLayerInfo).filter(RoundLayerInfo.round_id == round_id).all()
    }
    losses = db.query(TalismanLoss).filter(TalismanLoss.round_id == round_id).all()
    loss_counts: dict[int, int] = defaultdict(int)
    for row in losses:
        loss_counts[int(row.lost_layer or 0)] += 1

    participant_count = db.query(AbyssResult).filter(AbyssResult.round_id == round_id).count()
    if participant_count == 0:
        participant_count = len(losses)

    reverse = reverse_round_samples(db, round_id)
    d1_by_layer = {s["layer"]: s for s in reverse["samples"]}

    by_layer: dict[str, dict] = {}
    total_attempts = 0.0
    total_time = 0.0
    max_layer = None

    for layer in LAYERS:
        info = infos.get(layer)
        times = float(info.times or 0) if info else 0.0
        talismans = int(loss_counts.get(layer, 0))
        if times <= 0 and talismans == 0:
            continue
        if times > 0:
            max_layer = layer if max_layer is None else max(max_layer, layer)
            total_attempts += times
            total_time += TIME_MINUTES.get(times, 2.5 * times)
        sample = d1_by_layer.get(layer)
        by_layer[str(layer)] = {
            "times": times,
            "talismans": talismans,
            "remaining_hp": float(info.remaining_hp or 0) if info else 0.0,
            "d1_est": round(sample["d1_mid"], 2) if sample else None,
            "d1_low": round(sample["d1_low"], 2) if sample else None,
            "d1_high": round(sample["d1_high"], 2) if sample else None,
        }

    total_talismans = sum(1 for row in losses if int(row.lost_layer or 0) > 0)
    if max_layer is not None:
        total_time += BASE_LOW_LAYER_MINUTES
    result = {
        "round_id": round_id,
        "week_key": rnd.week_key,
        "max_layer_reached": max_layer,
        "total_talismans": total_talismans,
        "participant_count": participant_count,
        "total_attempts": round(total_attempts, 2),
        "total_time_minutes": round(total_time, 2),
        "by_layer": by_layer,
    }

    if persist:
        row = db.query(RoundOutcome).filter(RoundOutcome.round_id == round_id).first()
        if row is None:
            row = RoundOutcome(round_id=round_id)
            db.add(row)
        row.max_layer_reached = max_layer
        row.total_talismans = total_talismans
        row.participant_count = participant_count
        row.total_attempts = result["total_attempts"]
        row.total_time_minutes = result["total_time_minutes"]
        row.by_layer_json = by_layer
        row.source = "auto"
        db.commit()
        result["outcome_id"] = row.id

    return result
