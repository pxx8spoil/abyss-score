"""符数推断编排：属性 -> 样本 -> D1 -> 单层方案 -> 三情景 DP -> 落库。"""
from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.abyss_round import AbyssRound
from app.models.round_layer_info import RoundLayerInfo
from app.models.season import Season
from app.models.talisman_forecast import TalismanForecast
from app.services import layer_config_service
from app.services.talisman_forecast import attributes, boss_matcher, sample_selection
from app.services.talisman_forecast.constants import (
    BASE_LOW_LAYER_MINUTES,
    DEFAULT_MAX_FAILURES,
    DEFAULT_PARTICIPANTS,
    DEFAULT_TALISMANS_PER_PERSON,
    FORECAST_LAYERS,
    FORECAST_MAX_LAYER,
    MAX_TOTAL_MINUTES,
    RULE_VERSION,
)
from app.services.talisman_forecast.d1_reverse import (
    get_round_sequences,
    reverse_all_samples,
)
from app.services.talisman_forecast.planner import layer_option_rows, solve_week
from app.services.talisman_forecast.season_strength import get_season_delta

_CONFIDENCE_RANK = {"low": 0, "medium": 1, "high": 2}
_RANK_CONFIDENCE = {0: "low", 1: "medium", 2: "high"}


def _as_date(value) -> date | None:
    if value is None or isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _downgrade(level: str, steps: int = 1) -> str:
    rank = _CONFIDENCE_RANK.get(level, 0)
    return _RANK_CONFIDENCE[max(0, rank - steps)]


def _overall_confidence(
    estimates: dict[int, dict],
    top_layer: int | None,
    low_top: int | None,
    high_top: int | None,
    attribute_recognized: bool,
    has_any_sample: bool,
) -> tuple[str, float]:
    if top_layer is None:
        return "low", 0.0
    layers = [l for l in FORECAST_LAYERS if l <= top_layer]
    levels = [estimates.get(l, {}).get("confidence", "low") for l in layers]
    scores = [estimates.get(l, {}).get("confidence_score", 0.0) for l in layers]
    level = _RANK_CONFIDENCE[min(_CONFIDENCE_RANK.get(x, 0) for x in levels)] if levels else "low"
    score = sum(scores) / len(scores) if scores else 0.0
    if not attribute_recognized or not has_any_sample:
        level = "low"
    elif low_top is not None and high_top is not None and low_top != high_top:
        level = _downgrade(level, 1)
    return level, round(score, 4)


def _comparison(rows: list[dict]) -> dict:
    by_attempts = {r["attempts"]: r for r in rows}
    a, b, c = by_attempts.get(1.0), by_attempts.get(1.5), by_attempts.get(2.0)

    def _save(x, y):
        if x is None or y is None or x["talismans"] is None or y["talismans"] is None:
            return None
        return x["talismans"] - y["talismans"]

    b_save = _save(a, b)
    c_save = _save(a, c)
    b_over_c = _save(b, c)
    return {
        "b_vs_a_save_talismans": b_save,
        "b_vs_a_extra_minutes": 2.5 if b_save is not None else None,
        "b_vs_a_talismans_per_failure": round(b_save / 0.5, 2) if b_save is not None else None,
        "b_vs_a_talismans_per_minute": round(b_save / 2.5, 2) if b_save is not None else None,
        "c_vs_a_save_talismans": c_save,
        "c_vs_a_extra_minutes": 2.5 if c_save is not None else None,
        "c_vs_a_talismans_per_failure": round(c_save / 1.0, 2) if c_save is not None else None,
        "c_vs_a_talismans_per_minute": round(c_save / 2.5, 2) if c_save is not None else None,
        "b_vs_c_extra_talismans": b_over_c,
        "b_vs_c_saved_failures": 0.5 if b_over_c is not None else None,
    }


def compute_forecast(
    db: Session,
    round_id: int,
    attribute: str | None = None,
    participants: int = DEFAULT_PARTICIPANTS,
    talismans_per_person: int = DEFAULT_TALISMANS_PER_PERSON,
    max_failures: float = DEFAULT_MAX_FAILURES,
    persist: bool = True,
    samples_pool: list[dict] | None = None,
    config_round_id: int | None = None,
    high_cost_mode: str | None = None,
) -> dict:
    high_cost_mode = (high_cost_mode or settings.HIGH_COST_MODE or "prefer_talisman").strip().lower()
    if high_cost_mode not in {"prefer_attempts", "prefer_talisman"}:
        raise ValueError("high_cost_mode 只能是 prefer_attempts 或 prefer_talisman")

    rnd = db.get(AbyssRound, round_id)
    if rnd is None:
        raise ValueError(f"轮次 {round_id} 不存在")

    if persist:
        boss_matcher.apply_boss_matches(db, round_id)
        db.refresh(rnd)

    raw_attribute = attribute or rnd.element or rnd.attribute_canonical
    attr_info = attributes.normalize_attribute(raw_attribute)
    canonical = attr_info["canonical"]
    level = attr_info["level"]
    attribute_recognized = bool(attr_info["recognized"])

    delta_info = get_season_delta(db, rnd.season_id)
    delta = float(delta_info["delta"])

    if config_round_id is None:
        cfg_round_id = round_id
    else:
        cfg_round_id = int(config_round_id)
    configs = layer_config_service.get_effective_configs(db, cfg_round_id)

    infos = {
        int(i.layer): i
        for i in db.query(RoundLayerInfo).filter(RoundLayerInfo.round_id == round_id).all()
    }

    pool = samples_pool
    if pool is None:
        pool = reverse_all_samples(db)["samples"]

    seq_map = get_round_sequences(db)
    target_date = _as_date(rnd.round_date)
    infos_for_estimate = {
        layer: {"boss_name": info.boss_name}
        for layer, info in infos.items()
    }

    estimates = sample_selection.estimate_layers(
        db=db,
        target_id=round_id,
        target_date=target_date,
        target_season_id=rnd.season_id,
        attribute_canonical=canonical,
        attribute_level=level,
        strength_delta=delta,
        samples_pool=pool,
        configs=configs,
        infos=infos_for_estimate,
        layers=FORECAST_LAYERS,
    )

    warnings: list[str] = []
    if delta_info["source"] == "carried_forward":
        warnings.append(f"目标赛季未配置 delta，已继承上一赛季：{delta_info['note']}")
    elif delta_info["source"] == "default_zero":
        warnings.append("目标赛季缺少 delta 记录，按 0 处理（置信度已降级）")
    if not attribute_recognized:
        warnings.append(f"属性「{raw_attribute or '空'}」无法识别，已按 other 处理，置信度强制 low")
    if attr_info.get("note"):
        warnings.append(f"属性归一：{attr_info['note']}（{canonical}）")

    has_any_sample = any(e.get("sample_count", 0) > 0 for e in estimates.values())
    if not has_any_sample:
        warnings.append("没有任何可用的历史反推样本：需要 round_layer_info.times>0，且轮次不在赛季前 3 轮")

    high_cost_layers = []
    unknown_boss_layers = []
    draft_boss_layers = []
    for layer, est in estimates.items():
        info = infos.get(layer)
        if info is not None and info.boss_name:
            match = {
                "match_type": info.boss_match_type,
                "canonical": info.boss_canonical,
                "score": info.boss_match_score,
                "note": info.boss_match_note,
            }
            if not match["match_type"]:
                match = boss_matcher.match_name(db, info.boss_name, rnd.season_id)
            est["boss_canonical"] = match.get("canonical")
            est["boss_match_type"] = match.get("match_type")
            est["boss_match_score"] = match.get("score")
            est["boss_match_note"] = match.get("note")
            if match.get("match_type") == "high_cost":
                high_cost_layers.append(layer)
                est["confidence"] = _downgrade(est["confidence"], 1)
                est["high_cost"] = True
            elif match.get("match_type") == "unknown":
                unknown_boss_layers.append(layer)
                if "草稿候选" in (match.get("note") or ""):
                    draft_boss_layers.append(layer)
                est["confidence"] = "low"
                est["unknown_boss"] = True
        else:
            est["boss_canonical"] = None
            est["boss_match_type"] = None
            est["boss_match_score"] = None
            est["boss_match_note"] = None

    if high_cost_layers:
        warnings.append(
            "高消耗名单命中：第 "
            + "、".join(str(x) for x in high_cost_layers)
            + " 层，主方案已改用 D1_low 保守值"
        )
    if draft_boss_layers:
        warnings.append(
            "草稿 Boss 名单候选：第 "
            + "、".join(str(x) for x in draft_boss_layers)
            + " 层，确认后才参与匹配"
        )
    if unknown_boss_layers:
        warnings.append(
            "未识别 Boss：第 "
            + "、".join(str(x) for x in unknown_boss_layers)
            + " 层，已按层先验估算，请确认是否加入赛季 Boss 名单"
        )

    N = max(1, int(participants) * max(1, int(talismans_per_person)))

    scenario_options: dict[str, dict[int, list[dict]]] = {"low": {}, "mid": {}, "high": {}}
    for layer in FORECAST_LAYERS:
        est = estimates.get(layer) or {}
        H = float(est.get("boss_hp") or 0)
        T = float(est.get("talisman_damage") or 0)
        d_low = float(est.get("d1_low") or 0)
        d_mid = float(est.get("d1_mid") or 0)
        d_high = float(est.get("d1_high") or 0)
        if est.get("high_cost"):
            d_mid = d_low
        for scenario, value in (("low", d_low), ("mid", d_mid), ("high", d_high)):
            scenario_options[scenario][layer] = (
                layer_option_rows(H, T, value, N) if H > 0 else []
            )

    prefer_single_layers = (
        {layer for layer, est in estimates.items() if est.get("high_cost")}
        if high_cost_mode == "prefer_talisman"
        else set()
    )
    solutions = {
        scenario: solve_week(
            opts,
            N,
            max_failures,
            base_minutes=BASE_LOW_LAYER_MINUTES,
            max_total_minutes=MAX_TOTAL_MINUTES,
            prefer_single_layers=prefer_single_layers,
        )
        for scenario, opts in scenario_options.items()
    }
    low_sol, mid_sol, high_sol = solutions["low"], solutions["mid"], solutions["high"]

    point_top = mid_sol["top_layer"]
    low_top = low_sol["top_layer"]
    high_top = high_sol["top_layer"]
    if low_top is not None:
        low_top = min(low_top, FORECAST_MAX_LAYER)
    if high_top is not None:
        high_top = min(high_top, FORECAST_MAX_LAYER)
    if point_top is not None:
        point_top = min(point_top, FORECAST_MAX_LAYER)
    if low_top is not None and high_top is not None and low_top > high_top:
        low_top, high_top = high_top, low_top

    mid_plan = {p["layer"]: p for p in mid_sol["plan"]}

    plan_rows = []
    for layer in FORECAST_LAYERS:
        est = estimates.get(layer) or {}
        options = scenario_options["mid"].get(layer, [])
        recommended = mid_plan.get(layer)
        row = {
            "layer": layer,
            "boss_hp": est.get("boss_hp"),
            "talisman_damage": est.get("talisman_damage"),
            "boss_name": est.get("boss_name"),
            "boss_canonical": est.get("boss_canonical"),
            "boss_match_type": est.get("boss_match_type"),
            "d1_mid": round(float(est.get("d1_mid") or 0), 2),
            "d1_low": round(float(est.get("d1_low") or 0), 2),
            "d1_high": round(float(est.get("d1_high") or 0), 2),
            "d1_ratio": round(float(est.get("d1_ratio") or 0), 4),
            "can_clear_once": bool(est.get("boss_hp")) and float(est.get("d1_mid") or 0) >= float(est.get("boss_hp") or 0),
            "options": [
                {
                    **o,
                    "damage": round(float(o["damage"]), 2),
                    "gap": round(float(o["gap"]), 2),
                }
                for o in options
            ],
            "recommended": (
                {
                    "attempts": recommended["attempts"],
                    "talismans": recommended["talismans"],
                    "time_minutes": recommended["time_minutes"],
                    "failure_cost": recommended["failure_cost"],
                }
                if recommended else None
            ),
            "reachable": recommended is not None,
            "comparison": _comparison(options),
            "confidence": est.get("confidence", "low"),
            "confidence_score": est.get("confidence_score", 0.0),
            "n_eff": est.get("n_eff", 0.0),
            "cv": est.get("cv", 0.0),
            "fallback_level": est.get("fallback_level"),
            "prior_kind": est.get("prior_kind"),
            "sample_count": est.get("sample_count", 0),
            "matched_rounds": est.get("matched_rounds", 0),
            "high_cost": bool(est.get("high_cost")),
            "unknown_boss": bool(est.get("unknown_boss")),
        }
        plan_rows.append(row)

    confidence, confidence_score = _overall_confidence(
        estimates, point_top, low_top, high_top, attribute_recognized, has_any_sample
    )
    if low_top is not None and high_top is not None and high_top - low_top >= 3:
        warnings.append("保守与乐观情景相差 3 层以上，区间较宽，仅供参考")

    matched_rounds = sorted({
        rid
        for est in estimates.values()
        for rid in est.get("matched_round_ids", [])
    })
    similar_rounds = []
    seen = set()
    for layer in FORECAST_LAYERS:
        for item in estimates.get(layer, {}).get("similar_rounds", []):
            key = (item["round_id"], item["layer"])
            if key in seen:
                continue
            seen.add(key)
            similar_rounds.append(item)

    reached = [r for r in FORECAST_LAYERS if r <= point_top] if point_top is not None else []
    n_eff_values = [estimates.get(l, {}).get("n_eff", 0.0) for l in reached]
    n_eff_avg = round(sum(n_eff_values) / len(n_eff_values), 4) if n_eff_values else 0.0

    total_talisman_values = [
        low_sol["total_talismans"],
        mid_sol["total_talismans"],
        high_sol["total_talismans"],
    ]
    total_time_values = [
        low_sol["total_time_minutes"],
        mid_sol["total_time_minutes"],
        high_sol["total_time_minutes"],
    ]
    season = db.get(Season, rnd.season_id)
    result = {
        "round_id": round_id,
        "week_key": rnd.week_key,
        "round_date": str(rnd.round_date),
        "season_code": season.season_code if season else None,
        "attribute": canonical,
        "attribute_raw": raw_attribute,
        "attribute_level": level,
        "attribute_note": attr_info.get("note"),
        "attribute_recognized": attribute_recognized,
        "strength_delta": delta,
        "delta_source": delta_info["source"],
        "prediction": {
            "top_layer": {"point": point_top, "low": low_top, "high": high_top},
            "total_talismans": mid_sol["total_talismans"],
            "total_talismans_range": [min(total_talisman_values), max(total_talisman_values)],
            "total_time_minutes": mid_sol["total_time_minutes"],
            "total_time_range": [min(total_time_values), max(total_time_values)],
            "failures_used": mid_sol["failures_used"],
            "confidence": confidence,
            "confidence_score": confidence_score,
            "n_eff": n_eff_avg,
            "matched_rounds": len(matched_rounds),
        },
        "plan": plan_rows,
        "similar_rounds": similar_rounds[:50],
        "warnings": warnings,
        "rule_version": RULE_VERSION,
        "high_cost_mode": high_cost_mode,
        "budget": {
            "participants": int(participants),
            "talismans_per_person": int(talismans_per_person),
            "total_talismans": N,
            "max_failures": max_failures,
            "max_total_minutes": MAX_TOTAL_MINUTES,
            "max_forecast_layer": FORECAST_MAX_LAYER,
            "base_low_layer_minutes": BASE_LOW_LAYER_MINUTES,
            "high_cost_mode": high_cost_mode,
        },
    }

    if persist:
        row = (
            db.query(TalismanForecast)
            .filter(
                TalismanForecast.round_id == round_id,
                TalismanForecast.rule_version == RULE_VERSION,
                TalismanForecast.status == "draft",
            )
            .order_by(TalismanForecast.id.desc())
            .first()
        )
        if row is None:
            row = TalismanForecast(round_id=round_id, rule_version=RULE_VERSION, status="draft")
            db.add(row)
        row.attribute_canonical = canonical
        row.attribute_level = level
        row.strength_delta = delta
        row.delta_source = delta_info["source"]
        row.predicted_top_layer = point_top
        row.top_layer_low = low_top
        row.top_layer_high = high_top
        row.total_talismans = mid_sol["total_talismans"]
        row.total_time_minutes = mid_sol["total_time_minutes"]
        row.failures_used = mid_sol["failures_used"]
        row.confidence = confidence
        row.confidence_score = confidence_score
        row.n_eff = n_eff_avg
        row.matched_rounds = len(matched_rounds)
        row.plan_json = {
            "scenarios": {
                k: {kk: vv for kk, vv in v.items() if kk != "plan"}
                for k, v in solutions.items()
            },
            "budget": result["budget"],
        }
        row.per_layer_json = plan_rows
        row.similar_rounds_json = similar_rounds
        row.warnings_json = warnings
        row.llm_status = "skipped"
        db.commit()
        result["forecast_id"] = row.id

    return result
