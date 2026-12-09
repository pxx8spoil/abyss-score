"""Walk-forward 回测：只用目标轮次之前的数据，输出最高层/总符/次数决策指标。"""
from __future__ import annotations

from collections import Counter

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.abyss_round import AbyssRound
from app.models.round_layer_info import RoundLayerInfo
from app.services import attribute_config_service, forecast_settings_service
from app.services.talisman_forecast import attributes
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


def run_backtest(
    db: Session,
    high_cost_mode: str | None = None,
    tier_config_override: dict | None = None,
    samples_pool_override: list[dict] | None = None,
    objective: str = "deaths_target",
    settings_override: dict | None = None,
    reserve_mode: str = "cap",
) -> dict:
    high_cost_mode = (high_cost_mode or settings.HIGH_COST_MODE or "prefer_talisman").strip().lower()
    if high_cost_mode not in {"prefer_attempts", "prefer_talisman"}:
        raise ValueError("high_cost_mode 只能是 prefer_attempts 或 prefer_talisman")
    objective = (objective or "deaths_target").strip().lower()
    if objective not in {"deaths_target", "legacy"}:
        raise ValueError("objective 只能是 deaths_target 或 legacy")
    reserve_mode = (reserve_mode or "cap").strip().lower()
    if reserve_mode not in {"cap", "validate_only"}:
        raise ValueError("reserve_mode 只能是 cap 或 validate_only")
    cfg = settings_override or forecast_settings_service.get_settings(db)
    max_total_minutes = float(cfg["max_total_minutes"])
    reserve_minutes = float(cfg.get("reserve_last_attempt_time") or 0.0)
    rounds = (
        db.query(AbyssRound)
        .order_by(AbyssRound.round_date.asc(), AbyssRound.id.asc())
        .all()
    )
    seq_map = get_round_sequences(db)
    all_samples = samples_pool_override or reverse_all_samples(db)["samples"]
    tier_config = tier_config_override or attribute_config_service.get_config(db)
    level_counts = Counter(s.get("attribute_level") or "other" for s in all_samples)
    level_rounds: dict[str, set[int]] = {}
    for s in all_samples:
        level_rounds.setdefault(s.get("attribute_level") or "other", set()).add(int(s["round_id"]))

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
    relax_counter: Counter = Counter()
    window_counter: Counter = Counter()
    relaxed_folds = 0
    total_plan_layers = 0
    sample_count_sum = 0
    sample_count_layers = 0
    deaths_sum = 0.0
    deaths_target_hits = 0
    timeout_count = 0
    last_attempt_miss_count = 0
    top_sum = 0
    talisman_sum = 0
    time_sum = 0.0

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
                tier_config_override=tier_config,
                objective=objective,
                settings_override=cfg,
                reserve_mode=reserve_mode,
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
        fold_relax_layers = [
            int(row.get("level_relax_steps") or 0)
            for row in pred["plan"]
            if int(row.get("level_relax_steps") or 0) > 0
        ]
        total_plan_layers += len(pred["plan"])
        for row in pred["plan"]:
            sample_count_sum += int(row.get("sample_count") or 0)
            sample_count_layers += 1
            window_counter[int(row.get("level_window") or 0)] += 1
        for steps in fold_relax_layers:
            relax_counter[steps] += 1
        if fold_relax_layers:
            relaxed_folds += 1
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

        pred_deaths = pred["prediction"].get("deaths_used")
        pred_target = pred["prediction"].get("deaths_target")
        pred_gap = pred["prediction"].get("deaths_gap")
        pred_time = pred["prediction"]["total_time_minutes"]
        top_sum += int(pred_top)
        talisman_sum += int(pred["prediction"]["total_talismans"])
        if pred_time is not None:
            time_sum += float(pred_time)
        if pred_deaths is not None:
            deaths_sum += float(pred_deaths)
        if pred_gap is not None and abs(float(pred_gap)) <= 1e-9:
            deaths_target_hits += 1
        time_plus_reserve = None
        if pred_time is not None:
            time_plus_reserve = float(pred_time) + reserve_minutes
            if float(pred_time) > max_total_minutes + 1e-9:
                timeout_count += 1
            if time_plus_reserve > max_total_minutes + 1e-9:
                last_attempt_miss_count += 1

        details.append({
            "round_id": rnd.id,
            "week_key": rnd.week_key,
            "season_code": meta.get("season_code"),
            "seq": seq,
            "attribute": pred["attribute"],
            "attribute_level": pred.get("attribute_level"),
            "attribute_score": pred.get("attribute_score"),
            "level_scheme": pred.get("level_scheme"),
            "level_relax_layers": len(fold_relax_layers),
            "level_relax_max": max(fold_relax_layers) if fold_relax_layers else 0,
            "attribute_note": pred.get("attribute_note"),
            "config_round_id": prev.id if prev else "global",
            "pred_top_layer": pred_top,
            "actual_top_layer": actual_top,
            "top_error": top_error,
            "pred_total_talismans": pred["prediction"]["total_talismans"],
            "actual_total_talismans": actual["total_talismans"],
            "pred_time_minutes": pred["prediction"]["total_time_minutes"],
            "pred_time_plus_reserve": (
                round(time_plus_reserve, 2) if time_plus_reserve is not None else None
            ),
            "actual_time_minutes": actual["total_time_minutes"],
            "pred_deaths_used": pred_deaths,
            "pred_deaths_target": pred_target,
            "pred_deaths_gap": pred_gap,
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
            "avg_top_layer": None,
            "avg_total_talismans": None,
            "avg_total_time_minutes": None,
            "avg_failures_used": None,
            "deaths_target_hit_rate": None,
            "timeout_rate": None,
            "last_attempt_miss_rate": None,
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
            "avg_top_layer": round(top_sum / folds, 2),
            "avg_total_talismans": round(talisman_sum / folds, 2),
            "avg_total_time_minutes": round(time_sum / folds, 2),
            "avg_failures_used": round(deaths_sum / folds, 3),
            "deaths_target_hit_rate": round(deaths_target_hits / folds, 4),
            "timeout_rate": round(timeout_count / folds, 4),
            "last_attempt_miss_rate": round(last_attempt_miss_count / folds, 4),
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
        "objective": objective,
        "reserve_mode": reserve_mode,
        "high_layer_start": int(cfg.get("high_layer_start") or 60),
        "high_cost_mode": high_cost_mode,
        "level_scheme": attributes.level_scheme(tier_config),
        "sample_level_counts": dict(sorted(level_counts.items())),
        "sample_level_rounds": {
            level: len(round_ids) for level, round_ids in sorted(level_rounds.items())
        },
        "level_relaxation": {
            "window_default": int(tier_config.get("level_window_default") or 0),
            "window_distribution": dict(sorted(window_counter.items())),
            "steps_distribution": dict(sorted(relax_counter.items())),
            "relaxed_layers": sum(relax_counter.values()),
            "total_plan_layers": total_plan_layers,
            "relaxed_folds": relaxed_folds,
            "relaxed_fold_rate": round(relaxed_folds / folds, 4) if folds else None,
        },
        "sample_stats": {
            "avg_sample_count": round(sample_count_sum / sample_count_layers, 3) if sample_count_layers else None,
            "total_plan_layers": sample_count_layers,
        },
        "sample_rounds": sum(
            1 for r in all_samples
            if r.get("seq") is not None and int(r["seq"]) > FIRST_N_ROUNDS_EXCLUDED
        ),
    }


def compare_objectives(
    db: Session,
    high_cost_mode: str | None = None,
    tier_config_override: dict | None = None,
    samples_pool_override: list[dict] | None = None,
) -> dict:
    """同一批 fold 下对比新目标（贴近 4 次失败）与旧目标（最短耗时优先）。"""
    new = run_backtest(
        db,
        high_cost_mode=high_cost_mode,
        tier_config_override=tier_config_override,
        samples_pool_override=samples_pool_override,
        objective="deaths_target",
    )
    old = run_backtest(
        db,
        high_cost_mode=high_cost_mode,
        tier_config_override=tier_config_override,
        samples_pool_override=samples_pool_override,
        objective="legacy",
    )
    old_by_round = {d["round_id"]: d for d in old["details"]}
    folds = []
    for d in new["details"]:
        o = old_by_round.get(d["round_id"]) or {}
        folds.append({
            "round_id": d["round_id"],
            "week_key": d["week_key"],
            "seq": d["seq"],
            "actual_top": d["actual_top_layer"],
            "new_top": d["pred_top_layer"],
            "old_top": o.get("pred_top_layer"),
            "new_deaths": d.get("pred_deaths_used"),
            "old_deaths": o.get("pred_deaths_used"),
            "new_talismans": d.get("pred_total_talismans"),
            "old_talismans": o.get("pred_total_talismans"),
            "new_time": d.get("pred_time_minutes"),
            "old_time": o.get("pred_time_minutes"),
        })
    return {
        "folds": new["folds"],
        "metrics": {
            "deaths_target": new["metrics"],
            "legacy": old["metrics"],
        },
        "fold_details": folds,
    }


def compare_time_models(
    db: Session,
    high_cost_mode: str | None = None,
    tier_config_override: dict | None = None,
    samples_pool_override: list[dict] | None = None,
) -> dict:
    """同一批 fold 对比三种时间模型。

    A：high_layer_start=56，预留压缩可用时长（接近旧行为）
    B：high_layer_start=60，预留压缩可用时长（本次默认）
    C：high_layer_start=60，预留只做最后进场校验，不压缩可用时长
    """
    base = forecast_settings_service.get_settings(db)
    configs = {
        "A_56": ({**base, "high_layer_start": 56}, "cap"),
        "B_60": ({**base, "high_layer_start": 60}, "cap"),
        "C_60_validate": ({**base, "high_layer_start": 60}, "validate_only"),
    }
    results = {
        name: run_backtest(
            db,
            high_cost_mode=high_cost_mode,
            tier_config_override=tier_config_override,
            samples_pool_override=samples_pool_override,
            settings_override=cfg,
            reserve_mode=mode,
        )
        for name, (cfg, mode) in configs.items()
    }
    by_round = {
        name: {d["round_id"]: d for d in result["details"]}
        for name, result in results.items()
    }
    fold_details = []
    for round_id, a in by_round["A_56"].items():
        b = by_round["B_60"].get(round_id) or {}
        c = by_round["C_60_validate"].get(round_id) or {}
        fold_details.append({
            "round_id": round_id,
            "week_key": a.get("week_key"),
            "seq": a.get("seq"),
            "actual_top": a.get("actual_top_layer"),
            "A_top": a.get("pred_top_layer"),
            "B_top": b.get("pred_top_layer"),
            "C_top": c.get("pred_top_layer"),
            "A_deaths": a.get("pred_deaths_used"),
            "B_deaths": b.get("pred_deaths_used"),
            "C_deaths": c.get("pred_deaths_used"),
            "A_talismans": a.get("pred_total_talismans"),
            "B_talismans": b.get("pred_total_talismans"),
            "C_talismans": c.get("pred_total_talismans"),
            "A_time": a.get("pred_time_minutes"),
            "B_time": b.get("pred_time_minutes"),
            "C_time": c.get("pred_time_minutes"),
        })
    return {
        "folds": {name: result["folds"] for name, result in results.items()},
        "configs": {
            "A_56": {"high_layer_start": 56, "reserve_mode": "cap"},
            "B_60": {"high_layer_start": 60, "reserve_mode": "cap"},
            "C_60_validate": {"high_layer_start": 60, "reserve_mode": "validate_only"},
        },
        "metrics": {name: result["metrics"] for name, result in results.items()},
        "fold_details": fold_details,
    }


def _relabel_samples(samples: list[dict], tier_config: dict) -> list[dict]:
    """按指定方案重算样本等级，历史库字段保持不变。"""
    out = []
    for sample in samples:
        info = attributes.split_attribute(sample.get("attribute_canonical"), tier=tier_config)
        out.append({**sample, "attribute_level": info["level"]})
    return out


def _component_distribution(db: Session, tier_config: dict) -> dict:
    """历史属性组件数量分布，重点统计超过 3 个的原始写法。"""
    seq_map = get_round_sequences(db)
    round_counter: Counter = Counter()
    overflow_examples: Counter = Counter()
    for meta in seq_map.values():
        info = attributes.split_attribute(meta.get("element"), tier=tier_config)
        count = len(info["components"])
        round_counter[">3" if count > attributes.MAX_ATTRIBUTES else str(count)] += 1
        if count > attributes.MAX_ATTRIBUTES:
            overflow_examples[str(meta.get("element") or "")] += 1
    sample_counter: Counter = Counter()
    for sample in reverse_all_samples(db)["samples"]:
        info = attributes.split_attribute(sample.get("attribute_canonical"), tier=tier_config)
        count = len(info["components"])
        sample_counter[">3" if count > attributes.MAX_ATTRIBUTES else str(count)] += 1
    return {
        "max_attributes": attributes.MAX_ATTRIBUTES,
        "rounds": dict(sorted(round_counter.items())),
        "samples": dict(sorted(sample_counter.items())),
        "overflow_round_count": sum(overflow_examples.values()),
        "overflow_examples": [
            {"element": text, "count": n}
            for text, n in overflow_examples.most_common(10)
        ],
    }


def compare_level_schemes(db: Session, high_cost_mode: str | None = None) -> dict:
    """A 严格同档 / B 上下各一档 / C 旧方案：同一批 fold 各跑一遍并对比。"""
    base = attribute_config_service.get_config(db)
    raw_samples = reverse_all_samples(db)["samples"]
    min_samples = int(base.get("min_samples_per_tier") or 8)
    configs = {
        # A：分值制，严格同档；样本不足时仍按第二层逻辑逐档放宽
        "A_strict": {
            **base,
            "level_scheme": "multi_tier",
            "fold_top2_enabled": False,
            "min_samples_per_tier": min_samples,
            "level_window_default": 0,
        },
        # B：分值制，默认目标档 ±1 档进池；不足时继续放宽
        "B_window1": {
            **base,
            "level_scheme": "multi_tier",
            "fold_top2_enabled": False,
            "min_samples_per_tier": min_samples,
            "level_window_default": 1,
        },
        # C：旧方案 top1/top2/other + 3×top2 折算；窗口仅在 multi_tier 生效
        "C_legacy": {
            **base,
            "level_scheme": "legacy",
            "fold_top2_enabled": True,
            "min_samples_per_tier": 0,
            "level_window_default": 0,
        },
    }
    results: dict[str, dict] = {}
    for name, cfg in configs.items():
        pool = _relabel_samples(raw_samples, cfg)
        results[name] = run_backtest(
            db,
            high_cost_mode=high_cost_mode,
            tier_config_override=cfg,
            samples_pool_override=pool,
        )

    metrics = {name: results[name]["metrics"] for name in configs}
    counts = {name: results[name]["sample_level_counts"] for name in configs}
    stats = {name: results[name]["sample_stats"] for name in configs}
    relax = {name: results[name]["level_relaxation"] for name in configs}

    a, b, c = metrics["A_strict"], metrics["B_window1"], metrics["C_legacy"]
    key_levels = ["SS+", "SS", "S", "A", "B", "C"]
    thin_levels = [name for name in key_levels if int(counts["B_window1"].get(name, 0)) < 5]
    relax_rate = relax["B_window1"].get("relaxed_fold_rate")

    def _better(better_metrics: dict, reference: dict) -> bool:
        """B 在 ±1 不降、WAPE 更低、精确命中不降时视为更优。"""
        try:
            return (
                float(better_metrics["top_layer_pm1_rate"]) >= float(reference["top_layer_pm1_rate"])
                and float(better_metrics["total_talismans_wape"]) < float(reference["total_talismans_wape"])
                and float(better_metrics["top_layer_exact_rate"]) >= float(reference["top_layer_exact_rate"])
            )
        except (TypeError, ValueError):
            return False

    better_than_a = _better(b, a)
    better_than_c = _better(b, c)
    clearly_better = (
        better_than_a and better_than_c
        and not (thin_levels and relax_rate is not None and relax_rate > 0.5)
    )
    reasons = []
    if clearly_better:
        reasons.append("B（±1 档）在 ±1 命中率不降的前提下 WAPE 低于 A 与 C")
    else:
        if not better_than_a:
            reasons.append("B 相对 A 未同时满足 ±1 不降且 WAPE 更低")
        if not better_than_c:
            reasons.append("B 相对 C 未同时满足 ±1 不降且 WAPE 更低")
        if thin_levels and relax_rate is not None and relax_rate > 0.5:
            reasons.append(
                f"B 仍有样本量 <5 的等级（{'、'.join(thin_levels)}），"
                f"且 {relax_rate * 100:.0f}% 的 fold 发生额外放宽"
            )
    verdict = "multi_tier+window1" if clearly_better else "legacy"

    return {
        "folds": {name: results[name]["folds"] for name in configs},
        "configs": {
            name: {
                "level_scheme": cfg["level_scheme"],
                "level_window_default": cfg["level_window_default"],
                "min_samples_per_tier": cfg["min_samples_per_tier"],
                "fold_top2_enabled": cfg["fold_top2_enabled"],
            }
            for name, cfg in configs.items()
        },
        "metrics": metrics,
        "sample_stats": stats,
        "level_relaxation": relax,
        "sample_level_counts": counts,
        "sample_level_rounds": {
            name: results[name]["sample_level_rounds"] for name in configs
        },
        "thin_levels": thin_levels,
        "better_than_A": better_than_a,
        "better_than_C": better_than_c,
        "component_distribution": _component_distribution(db, configs["B_window1"]),
        "recommended": verdict,
        "reasons": reasons or ["未触发否决条件"],
    }
