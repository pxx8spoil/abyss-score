"""Walk-forward 回测：只用目标轮次之前的数据，输出最高层/总符/次数决策指标。"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.abyss_round import AbyssRound
from app.models.round_layer_info import RoundLayerInfo
from app.services.talisman_forecast.constants import FIRST_N_ROUNDS_EXCLUDED
from app.services.talisman_forecast.d1_reverse import get_round_sequences, reverse_all_samples
from app.services.talisman_forecast.outcome import compute_round_outcome
from app.services.talisman_forecast.service import compute_forecast


def _previous_round(db: Session, rnd: AbyssRound) -> AbyssRound | None:
    return (
        db.query(AbyssRound)
        .filter(
            AbyssRound.season_id == rnd.season_id,
            AbyssRound.round_date < rnd.round_date,
        )
        .order_by(AbyssRound.round_date.desc(), AbyssRound.id.desc())
        .first()
    ) or (
        db.query(AbyssRound)
        .filter(
            AbyssRound.season_id == rnd.season_id,
            AbyssRound.round_date == rnd.round_date,
            AbyssRound.id < rnd.id,
        )
        .order_by(AbyssRound.id.desc())
        .first()
    )


def run_backtest(db: Session, high_cost_mode: str | None = None) -> dict:
    high_cost_mode = (high_cost_mode or settings.HIGH_COST_MODE or "prefer_talisman").strip().lower()
    if high_cost_mode not in {"prefer_attempts", "prefer_talisman"}:
        raise ValueError("high_cost_mode 只能是 prefer_attempts 或 prefer_talisman")
    rounds = (
        db.query(AbyssRound)
        .order_by(AbyssRound.round_date.asc(), AbyssRound.id.asc())
        .all()
    )
    seq_map = get_round_sequences(db)
    all_samples = reverse_all_samples(db)["samples"]

    skipped = []
    details = []
    top_errors = []
    total_abs_error = 0.0
    total_actual = 0
    interval_hits = 0
    top_interval_hits = 0
    attempt_correct = 0
    attempt_compared = 0
    time_abs_error = 0.0
    time_compared = 0

    for rnd in rounds:
        meta = seq_map.get(rnd.id, {})
        seq = meta.get("seq")
        info_rows = (
            db.query(RoundLayerInfo)
            .filter(RoundLayerInfo.round_id == rnd.id, RoundLayerInfo.times > 0)
            .all()
        )
        if seq is None or int(seq) <= FIRST_N_ROUNDS_EXCLUDED:
            skipped.append({
                "round_id": rnd.id,
                "week_key": rnd.week_key,
                "season_code": meta.get("season_code"),
                "seq": seq,
                "reason": f"所在赛季第 {seq} 轮，按口径前 {FIRST_N_ROUNDS_EXCLUDED} 轮不参与参考，也不做回测",
            })
            continue
        if not info_rows:
            skipped.append({
                "round_id": rnd.id,
                "week_key": rnd.week_key,
                "season_code": meta.get("season_code"),
                "seq": seq,
                "reason": "round_layer_info 中没有 times>0 的层，缺少逐层实际次数",
            })
            continue

        earlier = (
            db.query(AbyssRound)
            .filter(
                AbyssRound.round_date < rnd.round_date,
            )
            .count()
        )
        if earlier == 0:
            skipped.append({
                "round_id": rnd.id,
                "week_key": rnd.week_key,
                "season_code": meta.get("season_code"),
                "seq": seq,
                "reason": "没有任何更早的轮次，无法形成 walk-forward 训练集",
            })
            continue

        prev = _previous_round(db, rnd)
        try:
            pred = compute_forecast(
                db,
                rnd.id,
                persist=False,
                samples_pool=all_samples,
                config_round_id=(prev.id if prev else 0),
                high_cost_mode=high_cost_mode,
            )
        except Exception as exc:  # 单轮失败不阻断整体回测
            skipped.append({
                "round_id": rnd.id,
                "week_key": rnd.week_key,
                "season_code": meta.get("season_code"),
                "seq": seq,
                "reason": f"预测失败：{exc}",
            })
            continue

        actual = compute_round_outcome(db, rnd.id, persist=False)
        actual_top = actual["max_layer_reached"]
        pred_top = pred["prediction"]["top_layer"]["point"]
        if actual_top is None or pred_top is None:
            skipped.append({
                "round_id": rnd.id,
                "week_key": rnd.week_key,
                "season_code": meta.get("season_code"),
                "seq": seq,
                "reason": "实际或预测最高层为空",
            })
            continue

        top_error = abs(int(pred_top) - int(actual_top))
        top_errors.append(top_error)
        total_abs_error += abs(
            pred["prediction"]["total_talismans"] - actual["total_talismans"]
        )
        total_actual += actual["total_talismans"]
        low_top = pred["prediction"]["top_layer"]["low"]
        high_top = pred["prediction"]["top_layer"]["high"]
        if low_top is not None and high_top is not None and low_top <= actual_top <= high_top:
            top_interval_hits += 1
        low_total, high_total = pred["prediction"]["total_talismans_range"]
        if low_total is not None and high_total is not None and low_total <= actual["total_talismans"] <= high_total:
            interval_hits += 1

        if actual.get("total_time_minutes") is not None:
            time_abs_error += abs(
                pred["prediction"]["total_time_minutes"] - actual["total_time_minutes"]
            )
            time_compared += 1

        plan = {row["layer"]: row for row in pred["plan"]}
        actual_by_layer = actual["by_layer"]
        for layer_key, actual_layer in actual_by_layer.items():
            layer = int(layer_key)
            if float(actual_layer.get("times") or 0) <= 0:
                continue
            recommended = plan.get(layer, {}).get("recommended")
            if not recommended:
                continue
            attempt_compared += 1
            if abs(float(recommended["attempts"]) - float(actual_layer["times"])) <= 0.5:
                attempt_correct += 1

        details.append({
            "round_id": rnd.id,
            "week_key": rnd.week_key,
            "season_code": meta.get("season_code"),
            "seq": seq,
            "attribute": pred["attribute"],
            "attribute_level": pred.get("attribute_level"),
            "attribute_note": pred.get("attribute_note"),
            "config_round_id": prev.id if prev else "global",
            "pred_top_layer": pred_top,
            "actual_top_layer": actual_top,
            "top_error": top_error,
            "pred_total_talismans": pred["prediction"]["total_talismans"],
            "actual_total_talismans": actual["total_talismans"],
            "pred_time_minutes": pred["prediction"]["total_time_minutes"],
            "actual_time_minutes": actual["total_time_minutes"],
            "confidence": pred["prediction"]["confidence"],
            "n_eff": pred["prediction"]["n_eff"],
            "pred_top_range": [low_top, high_top],
            "pred_total_range": [low_total, high_total],
        })

    folds = len(details)
    if folds == 0:
        metrics = {
            "top_layer_exact_rate": None,
            "top_layer_pm1_rate": None,
            "top_layer_mae": None,
            "total_talismans_wape": None,
            "total_talismans_mae": None,
            "total_talismans_interval_coverage": None,
            "top_layer_interval_coverage": None,
            "attempt_accuracy": None,
            "attempt_layers_compared": 0,
            "time_mae_minutes": None,
            "note": "N/A：没有满足条件的 fold",
        }
    else:
        exact = sum(1 for e in top_errors if e == 0) / folds
        pm1 = sum(1 for e in top_errors if e <= 1) / folds
        metrics = {
            "top_layer_exact_rate": round(exact, 4),
            "top_layer_pm1_rate": round(pm1, 4),
            "top_layer_mae": round(sum(top_errors) / folds, 3),
            "total_talismans_wape": round(total_abs_error / total_actual, 4) if total_actual > 0 else None,
            "total_talismans_mae": round(total_abs_error / folds, 3),
            "total_talismans_interval_coverage": round(interval_hits / folds, 4),
            "top_layer_interval_coverage": round(top_interval_hits / folds, 4),
            "attempt_accuracy": round(attempt_correct / attempt_compared, 4) if attempt_compared else None,
            "attempt_layers_compared": attempt_compared,
            "time_mae_minutes": round(time_abs_error / time_compared, 3) if time_compared else None,
        }

    notes = []
    if not any(
        db.query(RoundLayerInfo)
        .filter(RoundLayerInfo.times > 0)
        .limit(1)
        .all()
    ):
        notes.append("全库 round_layer_info 没有任何 times>0 的记录，回测无法形成 fold。")
    notes.append(
        "防泄漏：每折只用 round_date/id 严格更早的样本，层配置取同赛季上一轮生效值（无上一轮则全局默认）。"
    )

    return {
        "folds": folds,
        "metrics": metrics,
        "details": details,
        "skipped": skipped,
        "notes": notes,
        "high_cost_mode": high_cost_mode,
        "sample_rounds": sum(
            1 for r in all_samples
            if r.get("seq") is not None and int(r["seq"]) > FIRST_N_ROUNDS_EXCLUDED
        ),
    }
