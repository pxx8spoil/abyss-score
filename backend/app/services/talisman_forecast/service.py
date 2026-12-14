"""符数推断编排：属性 -> 样本 -> D1 -> 单层方案 -> 三情景 DP -> 落库。"""
from __future__ import annotations

from datetime import date, datetime, time as dt_time, timedelta

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.abyss_result import AbyssResult
from app.models.abyss_round import AbyssRound
from app.models.round_attribute_log import RoundAttributeLog
from app.models.round_layer_info import RoundLayerInfo
from app.models.season import Season
from app.models.talisman_forecast import TalismanForecast
from app.services import attribute_config_service, forecast_settings_service, layer_config_service
from app.services.talisman_forecast import attributes, boss_matcher, sample_selection
from app.services.talisman_forecast.constants import (
    DEFAULT_HIGH_LAYER_START,
    DEFAULT_MAX_FAILURES,
    DEFAULT_PARTICIPANTS,
    DEFAULT_RESERVE_LAST_ATTEMPT_TIME,
    DEFAULT_TALISMANS_PER_PERSON,
    DEFAULT_TARGET_DEATHS,
    LAYERS,
    RULE_VERSION,
    base_low_layer_minutes as _base_low_layer_minutes,
    forecast_layers as _forecast_layers,
    layer_time_minutes_map as _layer_time_minutes_map,
    time_minutes_map as _time_minutes_map,
)
from app.services.talisman_forecast.d1_reverse import (
    get_round_sequences,
    reverse_all_samples,
)
from app.services.talisman_forecast.interpreter import get_interpreter
from app.services.talisman_forecast.planner import layer_option_rows, solve_week
from app.services.talisman_forecast.season_strength import get_season_delta

_CONFIDENCE_RANK = {"low": 0, "medium": 1, "high": 2}
_RANK_CONFIDENCE = {0: "low", 1: "medium", 2: "high"}


class ForecastLockedError(Exception):
    """周五截止后到下一轮切换前，禁止创建新推断。"""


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
    layers: list[int],
) -> tuple[str, float]:
    if top_layer is None:
        return "low", 0.0
    layers = [l for l in layers if l <= top_layer]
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

    def _pair(x, y):
        """返回 (省符数, 多花时间, 多花失败次数)。"""
        save = _save(x, y)
        if save is None:
            return None, None, None
        extra_time = round(float(y["time_minutes"]) - float(x["time_minutes"]), 2)
        extra_failures = round(float(y["failure_cost"]) - float(x["failure_cost"]), 2)
        return save, extra_time, extra_failures

    b_save, b_time, b_fail = _pair(a, b)
    c_save, c_time, c_fail = _pair(a, c)
    b_over_c = _save(b, c)
    return {
        "b_vs_a_save_talismans": b_save,
        "b_vs_a_extra_minutes": b_time,
        "b_vs_a_talismans_per_failure": round(b_save / b_fail, 2) if b_save is not None and b_fail else None,
        "b_vs_a_talismans_per_minute": round(b_save / b_time, 2) if b_save is not None and b_time else None,
        "c_vs_a_save_talismans": c_save,
        "c_vs_a_extra_minutes": c_time,
        "c_vs_a_talismans_per_failure": round(c_save / c_fail, 2) if c_save is not None and c_fail else None,
        "c_vs_a_talismans_per_minute": round(c_save / c_time, 2) if c_save is not None and c_time else None,
        "b_vs_c_extra_talismans": b_over_c,
        "b_vs_c_saved_failures": round(float(c["failure_cost"]) - float(b["failure_cost"]), 2) if b_over_c is not None else None,
    }


def _plan_reason(rec: dict | None, fallback: dict | None) -> str | None:
    """单层推荐理由（含回退说明）。"""
    if not rec:
        return "未纳入本周方案（层数或资源不足）"
    attempts = float(rec["attempts"])
    talismans = int(rec["talismans"])
    if attempts == 1.0:
        text = "一次打满，无需补符" if talismans == 0 else f"补 {talismans} 张符保持 1 次，节省失败与时间"
    elif attempts == 1.5:
        text = f"1.5 次（补 {talismans} 张），比 2 次少记 0.5 次失败"
    else:
        text = f"2 次（补 {talismans} 张），用失败次数换取输出"
    if fallback:
        text += f"；{fallback['label']}：{fallback['note']}"
    return text


def _mark_fallbacks(plan_rows: list[dict], N: int, max_total_minutes: float, base_minutes: float,
                    high_cost_mode: str) -> None:
    """给逐层方案补充推荐理由与预算/时间回退标记（修改 plan_rows 原对象）。"""
    used_talismans = 0
    used_time = float(base_minutes)
    for row in plan_rows:
        rec = row.get("recommended")
        fallback = None
        if rec:
            single = next((o for o in row.get("options", []) if float(o["attempts"]) == 1.0), None)
            if float(rec["attempts"]) > 1.0 and single and single.get("feasible"):
                if used_talismans + int(single["talismans"]) > N:
                    fallback = {"type": "budget", "label": "预算回退", "note": "单次方案超出剩余周符预算"}
                elif used_time + float(single["time_minutes"]) > max_total_minutes + 1e-9:
                    fallback = {"type": "time", "label": "时间回退", "note": "单次方案会超出总时长上限"}
                elif row.get("high_cost") and high_cost_mode == "prefer_talisman":
                    fallback = {"type": "budget", "label": "预算回退", "note": "高消耗层补符后周符不足"}
                else:
                    fallback = {"type": "budget", "label": "预算回退", "note": "周符/失败预算限制，改用多次"}
            used_talismans += int(rec["talismans"])
            used_time += float(rec["time_minutes"])
        row["fallback"] = fallback
        row["reason"] = _plan_reason(rec, fallback)


def compute_forecast(
    db: Session,
    round_id: int,
    attribute: str | None = None,
    participants: int | None = None,
    talismans_per_person: int | None = None,
    max_failures: float | None = None,
    persist: bool = True,
    samples_pool: list[dict] | None = None,
    config_round_id: int | None = None,
    high_cost_mode: str | None = None,
    settings_override: dict | None = None,
    trigger: str = "auto",
    created_by: str | None = None,
    tier_config_override: dict | None = None,
    objective: str = "deaths_target",
    reserve_mode: str = "cap",
) -> dict:
    cfg = settings_override or forecast_settings_service.get_settings(db)
    high_cost_mode = (
        high_cost_mode or cfg.get("high_cost_mode") or settings.HIGH_COST_MODE or "prefer_talisman"
    ).strip().lower()
    if high_cost_mode not in {"prefer_attempts", "prefer_talisman"}:
        raise ValueError("high_cost_mode 只能是 prefer_attempts 或 prefer_talisman")
    objective = (objective or "deaths_target").strip().lower()
    if objective not in {"deaths_target", "legacy"}:
        raise ValueError("objective 只能是 deaths_target 或 legacy")
    reserve_mode = (reserve_mode or "cap").strip().lower()
    if reserve_mode not in {"cap", "validate_only"}:
        raise ValueError("reserve_mode 只能是 cap 或 validate_only")

    participants = int(participants) if participants is not None else DEFAULT_PARTICIPANTS
    talismans_per_person = (
        int(talismans_per_person) if talismans_per_person is not None else int(cfg["talismans_per_person"])
    )
    max_failures = float(cfg["max_failures"] if max_failures is None else max_failures)
    max_forecast_layer = int(cfg["max_forecast_layer"])
    forecast_layers = _forecast_layers(max_forecast_layer)
    time_settings = _time_minutes_map(cfg["deep_layer_minutes"], cfg["multi_attempt_minutes"])
    high_layer_start = int(cfg.get("high_layer_start", DEFAULT_HIGH_LAYER_START))
    base_minutes = _base_low_layer_minutes(cfg["low_layer_start"], cfg["low_layer_minutes"])
    max_total_minutes = float(cfg["max_total_minutes"])
    target_deaths = float(cfg.get("target_deaths", DEFAULT_TARGET_DEATHS))
    reserve_minutes = float(
        cfg.get("reserve_last_attempt_time", DEFAULT_RESERVE_LAST_ATTEMPT_TIME)
    )
    objective_target = target_deaths if objective == "deaths_target" else None
    objective_reserve = reserve_minutes if objective == "deaths_target" else 0.0
    # 整周符预算同时受「总预算」和「每人上限 × 参战人数」约束
    weekly_budget = max(1, min(
        int(cfg["weekly_talisman_budget"]),
        participants * max(1, int(talismans_per_person)),
    ))
    first_n_excluded = int(cfg["exclude_first_n_rounds"])

    rnd = db.get(AbyssRound, round_id)
    if rnd is None:
        raise ValueError(f"轮次 {round_id} 不存在")

    if persist:
        boss_matcher.apply_boss_matches(db, round_id)
        db.refresh(rnd)

    raw_attribute = attribute or rnd.element or rnd.attribute_canonical
    tier_config = tier_config_override or attribute_config_service.get_config(db)
    attr_info = attributes.normalize_attribute(raw_attribute, cfg, tier=tier_config)
    canonical = attr_info["canonical"]
    level = attr_info["level"]
    attribute_recognized = bool(attr_info["recognized"])
    scored_info = attributes.normalize_attribute(
        raw_attribute, cfg, tier={**tier_config, "level_scheme": "multi_tier"}
    )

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
        layers=forecast_layers,
        first_n_excluded=first_n_excluded,
        tier_config=tier_config,
    )

    warnings: list[str] = []
    if objective_target is not None and objective_target > max_failures + 1e-9:
        warnings.append(
            f"目标失败次数 {objective_target:g} 高于上限 {max_failures:g}，已按上限处理"
        )
        objective_target = max_failures
    if objective_reserve >= max_total_minutes:
        warnings.append(
            f"最后进场预留 {objective_reserve:g} 分钟不小于总时长上限 "
            f"{max_total_minutes:g} 分钟，无法安排任何层"
        )
    if delta_info["source"] == "carried_forward":
        warnings.append(f"目标赛季未配置 delta，已继承上一赛季：{delta_info['note']}")
    elif delta_info["source"] == "default_zero":
        warnings.append("目标赛季缺少 delta 记录，按 0 处理（置信度已降级）")
    if not attribute_recognized:
        warnings.append(f"属性「{raw_attribute or '空'}」无法识别，已按 other 处理，置信度强制 low")
    if attr_info.get("note"):
        warnings.append(f"属性归一：{attr_info['note']}（{canonical}）")
    relaxed_layers = [
        est for est in estimates.values()
        if int(est.get("level_relax_steps") or 0) > 0
    ]
    if relaxed_layers:
        steps = sorted({int(est.get("level_relax_steps") or 0) for est in relaxed_layers})
        widths = sorted({int(est.get("level_window") or 0) for est in relaxed_layers})
        default_width = int(relaxed_layers[0].get("level_window_default") or 0)
        used_levels = sorted({
            level for est in relaxed_layers for level in (est.get("level_used") or [])
        })
        same_count = min(int(est.get("same_level_sample_count") or 0) for est in relaxed_layers)
        warnings.append(
            f"同等级（{level}）样本仅 {same_count} 条，样本池窗口从 ±{default_width} "
            f"放宽到 ±{'、±'.join(str(x) for x in widths)}（额外放宽 "
            f"{'、'.join(str(x) for x in steps)} 档；实际使用等级：{'、'.join(used_levels) or '—'}）"
        )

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

    N = weekly_budget

    scenario_options: dict[str, dict[int, list[dict]]] = {"low": {}, "mid": {}, "high": {}}
    for layer in forecast_layers:
        est = estimates.get(layer) or {}
        H = float(est.get("boss_hp") or 0)
        T = float(est.get("talisman_damage") or 0)
        d_low = float(est.get("d1_low") or 0)
        d_mid = float(est.get("d1_mid") or 0)
        d_high = float(est.get("d1_high") or 0)
        if est.get("high_cost"):
            d_mid = d_low
        # 只有超过 high_layer_start 的层，单次才按 2.5 分钟计
        layer_times = _layer_time_minutes_map(
            layer,
            high_layer_start=high_layer_start,
            high_layer_minutes=time_settings[1.0],
            multi_minutes=time_settings[1.5],
            low_minutes=float(cfg["low_layer_minutes"]),
        )
        for scenario, value in (("low", d_low), ("mid", d_mid), ("high", d_high)):
            scenario_options[scenario][layer] = (
                layer_option_rows(H, T, value, N, time_minutes=layer_times) if H > 0 else []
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
            base_minutes=base_minutes,
            max_total_minutes=max_total_minutes,
            prefer_single_layers=prefer_single_layers,
            target_deaths=objective_target,
            reserve_minutes=objective_reserve,
            reserve_mode=reserve_mode,
            exact_deaths=objective_target is not None,
        )
        for scenario, opts in scenario_options.items()
    }
    low_sol, mid_sol, high_sol = solutions["low"], solutions["mid"], solutions["high"]

    point_top = mid_sol["top_layer"]
    low_top = low_sol["top_layer"]
    high_top = high_sol["top_layer"]
    if low_top is not None:
        low_top = min(low_top, max_forecast_layer)
    if high_top is not None:
        high_top = min(high_top, max_forecast_layer)
    if point_top is not None:
        point_top = min(point_top, max_forecast_layer)
    if low_top is not None and high_top is not None and low_top > high_top:
        low_top, high_top = high_top, low_top

    mid_plan = {p["layer"]: p for p in mid_sol["plan"]}

    if objective_target is not None and point_top is not None:
        deaths_used = float(mid_sol["deaths_used"])
        target_now = float(mid_sol["deaths_target"])
        if deaths_used < target_now - 1e-9:
            warnings.append(
                f"受符数/时间约束，本周只能安排 {deaths_used:g} 次失败"
                f"（目标 {target_now:g} 次，已为最后进场预留 {objective_reserve:g} 分钟）"
            )
        elif not mid_sol.get("two_challenge_exact", True):
            warnings.append(
                f"两次挑战折算次数 {deaths_used:g} 未能凑到目标 {target_now:g} 次"
                f"（1.5 次记 0.5、2 次记 1）"
            )
        elif (
            mid_sol.get("top_layer_without_exact") is not None
            and int(mid_sol["top_layer_without_exact"]) > (point_top or 0)
        ):
            warnings.append(
                f"为满足两次挑战折算次数正好 {target_now:g} 次，最高层由 "
                f"{int(mid_sol['top_layer_without_exact'])} 下调到 {point_top}"
            )
        elif deaths_used >= max_failures - 1e-9 and target_now < max_failures - 1e-9:
            warnings.append(
                f"为达到第 {point_top} 层已用满 {max_failures:g} 次失败"
                f"（目标 {target_now:g} 次），没有保留失败余量"
            )
    if (
        reserve_mode == "validate_only"
        and objective_reserve > 0
        and float(mid_sol["total_time_minutes"]) + objective_reserve
        > max_total_minutes + 1e-9
    ):
        warnings.append(
            f"方案耗时 {mid_sol['total_time_minutes']:g} 分钟，加上最后进场预留 "
            f"{objective_reserve:g} 分钟后超过总时长上限 {max_total_minutes:g} 分钟"
        )

    plan_rows = []
    for layer in forecast_layers:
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
            "level_used": est.get("level_used") or [],
            "level_relax_steps": int(est.get("level_relax_steps") or 0),
            "level_window": int(est.get("level_window") or 0),
            "level_window_default": int(est.get("level_window_default") or 0),
            "level_window_extended": bool(est.get("level_window_extended")),
            "level_sample_count": int(est.get("level_sample_count") or 0),
            "same_level_sample_count": int(est.get("same_level_sample_count") or 0),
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

    # 逐层累计失败次数，便于对照「目标 4 次」看进度
    cumulative_deaths = 0.0
    for row in plan_rows:
        rec = row.get("recommended")
        if not rec or objective_target is None:
            row["deaths_used"] = None
            row["deaths_target"] = objective_target
            row["deaths_gap"] = None
            continue
        cumulative_deaths += float(rec["failure_cost"])
        row["deaths_used"] = round(cumulative_deaths, 2)
        row["deaths_target"] = objective_target
        row["deaths_gap"] = round(abs(cumulative_deaths - objective_target), 2)

    fallback_time_cap = (
        max_total_minutes - objective_reserve
        if reserve_mode == "cap"
        else max_total_minutes
    )
    _mark_fallbacks(
        plan_rows,
        N,
        fallback_time_cap,
        base_minutes,
        high_cost_mode,
    )

    confidence, confidence_score = _overall_confidence(
        estimates, point_top, low_top, high_top, attribute_recognized, has_any_sample, forecast_layers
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
    for layer in forecast_layers:
        for item in estimates.get(layer, {}).get("similar_rounds", []):
            key = (item["round_id"], item["layer"])
            if key in seen:
                continue
            seen.add(key)
            similar_rounds.append(item)

    reached = [r for r in forecast_layers if r <= point_top] if point_top is not None else []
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
        "attribute_norm": canonical,
        "attribute_level": level,
        "attribute_level_scored": scored_info.get("level"),
        "attribute_score": attr_info.get("score"),
        "attribute_overflow": bool(attr_info.get("overflow")),
        "level_scheme": attributes.level_scheme(tier_config),
        "attribute_note": attr_info.get("note"),
        "attribute_unrecognized": attr_info.get("unrecognized") or [],
        "attribute_recognized": attribute_recognized,
        "strength_delta": delta,
        "delta_source": delta_info["source"],
        "trigger": trigger,
        "created_by": created_by,
        "status": "draft",
        "settings_snapshot": dict(cfg),
        "prediction": {
            "top_layer": {"point": point_top, "low": low_top, "high": high_top},
            "total_talismans": mid_sol["total_talismans"],
            "total_talismans_range": [min(total_talisman_values), max(total_talisman_values)],
            "total_time_minutes": mid_sol["total_time_minutes"],
            "total_time_range": [min(total_time_values), max(total_time_values)],
            "failures_used": mid_sol["failures_used"],
            "deaths_used": mid_sol.get("deaths_used", mid_sol["failures_used"]),
            "deaths_target": mid_sol.get("deaths_target"),
            "deaths_gap": mid_sol.get("deaths_gap"),
            "two_challenge_units": mid_sol.get(
                "two_challenge_units", mid_sol["failures_used"]
            ),
            "two_challenge_target": mid_sol.get("two_challenge_target"),
            "two_challenge_exact": mid_sol.get("two_challenge_exact"),
            "two_challenge_fallback": mid_sol.get("exact_fallback"),
            "top_layer_without_exact": mid_sol.get("top_layer_without_exact"),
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
        "objective": {
            "mode": objective,
            "order": (
                [
                    "top_layer_max",
                    "two_challenge_exact",
                    "deaths_gap_min",
                    "time_min",
                    "talismans_min",
                ]
                if objective_target is not None
                else ["top_layer_max", "time_min", "deaths_min", "talismans_min"]
            ),
            "target_deaths": objective_target,
            "max_deaths": max_failures,
            "reserve_last_attempt_time": objective_reserve,
            "reserve_mode": reserve_mode,
        },
        "level_relaxation": {
            "window_default": int(tier_config.get("level_window_default") or 0),
            "window_used": sorted({
                int(e.get("level_window") or 0) for e in estimates.values()
            }),
            "window_extended_layers": len(relaxed_layers),
            "steps": max((int(e.get("level_relax_steps") or 0) for e in estimates.values()), default=0),
            "same_level_sample_count": (
                min(int(e.get("same_level_sample_count") or 0)
                    for e in estimates.values() if int(e.get("level_relax_steps") or 0) > 0)
                if relaxed_layers else None
            ),
            "level_used": sorted({
                lv for e in estimates.values() for lv in (e.get("level_used") or [])
            }),
        },
        "settings": dict(cfg),
        "budget": {
            "participants": int(participants),
            "talismans_per_person": int(talismans_per_person),
            "total_talismans": N,
            "max_failures": max_failures,
            "max_total_minutes": max_total_minutes,
            "max_forecast_layer": max_forecast_layer,
            "base_low_layer_minutes": base_minutes,
            "low_layer_start": int(cfg["low_layer_start"]),
            "low_layer_minutes": float(cfg["low_layer_minutes"]),
            "deep_layer_minutes": time_settings[1.0],
            "high_layer_start": high_layer_start,
            "high_layer_minutes": time_settings[1.0],
            "multi_attempt_minutes": time_settings[1.5],
            "exclude_first_n_rounds": first_n_excluded,
            "high_cost_mode": high_cost_mode,
            "talismans_used": mid_sol["total_talismans"],
            "talismans_remaining": N - mid_sol["total_talismans"],
            "failures_used": mid_sol["failures_used"],
            "failures_remaining": round(max_failures - float(mid_sol["failures_used"]), 2),
            "deaths_used": mid_sol.get("deaths_used", mid_sol["failures_used"]),
            "deaths_target": mid_sol.get("deaths_target"),
            "deaths_gap": mid_sol.get("deaths_gap"),
            "two_challenge_units": mid_sol.get(
                "two_challenge_units", mid_sol["failures_used"]
            ),
            "two_challenge_target": mid_sol.get("two_challenge_target"),
            "two_challenge_exact": mid_sol.get("two_challenge_exact"),
            "reserve_last_attempt_time": objective_reserve,
            "reserve_mode": reserve_mode,
            "time_available_for_plan": round(
                max_total_minutes
                - (objective_reserve if reserve_mode == "cap" else 0.0),
                2,
            ),
            "time_used": mid_sol["total_time_minutes"],
            "time_remaining": round(max_total_minutes - float(mid_sol["total_time_minutes"]), 2),
            "time_remaining_after_reserve": round(
                max_total_minutes - objective_reserve - float(mid_sol["total_time_minutes"]), 2
            ),
        },
    }

    interpreter = get_interpreter(cfg)
    interpretation = interpreter.interpret(result)
    interpretation["enabled"] = bool(cfg.get("llm_enabled"))
    result["interpreter"] = interpretation

    if persist:
        # 每次运行新增一条草稿记录，历史推断记录保持不变
        row = TalismanForecast(round_id=round_id, rule_version=RULE_VERSION, status="draft")
        db.add(row)
        row.week_key = rnd.week_key
        row.attribute_raw = raw_attribute
        row.attribute_norm = canonical
        row.settings_snapshot = dict(cfg)
        row.trigger = trigger if trigger in {"manual", "auto"} else "auto"
        row.created_by = created_by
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
            "settings": dict(cfg),
        }
        row.per_layer_json = plan_rows
        row.similar_rounds_json = similar_rounds
        row.warnings_json = warnings
        row.llm_status = interpretation["status"] if cfg.get("llm_enabled") else "disabled"
        row.llm_summary = interpretation.get("summary")
        db.commit()
        db.refresh(row)
        result["forecast_id"] = row.id
        result["last_run_at"] = row.created_at.isoformat() if row.created_at else None

    return result


def _round_info(db: Session, rnd: AbyssRound) -> dict:
    season = db.get(Season, rnd.season_id)
    return {
        "round_id": rnd.id,
        "season_id": rnd.season_id,
        "season_code": season.season_code if season else None,
        "week_key": rnd.week_key,
        "round_date": str(rnd.round_date),
        "element": rnd.element,
        "attribute_canonical": rnd.attribute_canonical,
        "attribute_level": rnd.attribute_level,
    }


def forecast_lock_status(
    db: Session,
    rnd: AbyssRound,
    cfg: dict | None = None,
    now: datetime | None = None,
) -> dict:
    """锁定期判断：同一自然周内 [开始时间, 结束时间) 禁止新建推断。

    以 round_date 所在周的周一为锚点，加 lock_weekday/lock_end_weekday 天数偏移，
    默认即「周五 21:00 ≤ 当前时间 < 周日 05:00」，到周日 5 点自动解锁。
    """
    cfg = cfg or forecast_settings_service.get_settings(db)
    if not cfg.get("lock_enabled", True):
        return {"locked": False, "lock_at": None, "unlock_at": None, "next_round_at": None, "message": None}
    round_date = _as_date(rnd.round_date)
    monday = round_date - timedelta(days=round_date.weekday())
    lock_at = datetime.combine(
        monday + timedelta(days=int(cfg.get("lock_weekday", 4))),
        dt_time(int(cfg.get("lock_hour", 21)), int(cfg.get("lock_minute", 0))),
    )
    unlock_at = datetime.combine(
        monday + timedelta(days=int(cfg.get("lock_end_weekday", 6))),
        dt_time(int(cfg.get("lock_end_hour", 5)), int(cfg.get("lock_end_minute", 0))),
    )
    now = now or datetime.now()

    next_round = (
        db.query(AbyssRound)
        .filter(
            AbyssRound.season_id == rnd.season_id,
            AbyssRound.round_date > round_date,
        )
        .order_by(AbyssRound.round_date.asc())
        .first()
    )
    next_round_at = (
        datetime.combine(_as_date(next_round.round_date), dt_time(0, 0))
        if next_round is not None
        else None
    )
    locked = lock_at <= now < unlock_at
    return {
        "locked": locked,
        "lock_at": lock_at.isoformat(),
        "unlock_at": unlock_at.isoformat(),
        "next_round_at": next_round_at.isoformat() if next_round_at else None,
        "message": "本周已结束，等待真实数据比对" if locked else None,
    }


def current_week_friday(now: datetime | None = None) -> date:
    """当前自然周的周五；周三/周五/周六/周日都稳定落在同一周，不会跳到下一周。"""
    today = (now or datetime.now()).date()
    return today - timedelta(days=today.weekday()) + timedelta(days=4)


def _season_for_current_week(db: Session) -> Season | None:
    active = (
        db.query(Season)
        .filter(Season.is_active == True)  # noqa: E712
        .order_by(Season.id.desc())
        .first()
    )
    if active is not None:
        return active
    latest_round = (
        db.query(AbyssRound)
        .order_by(AbyssRound.round_date.desc(), AbyssRound.id.desc())
        .first()
    )
    if latest_round is not None:
        return db.get(Season, latest_round.season_id)
    return db.query(Season).order_by(Season.id.desc()).first()


def find_current_week_round(
    db: Session, now: datetime | None = None
) -> tuple[AbyssRound | None, date]:
    """按 round_date == 本周五 定位轮次；找不到返回 (None, 本周五)。"""
    friday = current_week_friday(now)
    season = _season_for_current_week(db)
    if season is None:
        return None, friday
    rnd = (
        db.query(AbyssRound)
        .filter(
            AbyssRound.season_id == season.id,
            AbyssRound.round_date == friday,
        )
        .order_by(AbyssRound.id.desc())
        .first()
    )
    return rnd, friday


def ensure_current_week_round(db: Session, created_by: str | None = None) -> dict:
    """幂等确保本周五轮次存在；只允许新建，不修改任何历史轮次。"""
    friday = current_week_friday()
    season = _season_for_current_week(db)
    if season is None:
        raise ValueError("没有任何赛季，无法创建本周轮次")
    rnd, _ = find_current_week_round(db)
    if rnd is not None:
        return {
            "round": _round_info(db, rnd),
            "created": False,
            "expected_date": str(friday),
            "is_current_week": True,
            "message": None,
        }
    iso = friday.isocalendar()
    week_key = f"{season.season_code}-W{iso.week:02d}"
    existing = (
        db.query(AbyssRound)
        .filter(AbyssRound.season_id == season.id, AbyssRound.week_key == week_key)
        .first()
    )
    if existing is not None:
        if existing.round_date == friday:
            return {
                "round": _round_info(db, existing),
                "created": False,
                "expected_date": str(friday),
                "is_current_week": True,
                "message": None,
            }
        raise ValueError(
            f"本周次 {week_key} 已存在但日期为 {existing.round_date}（不是本周五 {friday}），"
            "请人工核对后再操作"
        )
    rnd = AbyssRound(
        season_id=season.id,
        round_date=friday,
        week_key=week_key,
        title=f"自动创建-{week_key}",
    )
    db.add(rnd)
    try:
        db.commit()
    except Exception:
        db.rollback()
        rnd, _ = find_current_week_round(db)
        if rnd is None:
            raise
        return {
            "round": _round_info(db, rnd),
            "created": False,
            "expected_date": str(friday),
            "is_current_week": True,
            "message": None,
        }
    db.refresh(rnd)
    return {
        "round": _round_info(db, rnd),
        "created": True,
        "expected_date": str(friday),
        "is_current_week": True,
        "message": f"已自动开始本周轮次（{week_key} · {friday}）",
        "created_by": created_by,
    }


def resolve_current_round(db: Session, round_id: int | None = None) -> AbyssRound:
    """指定轮次优先；否则优先本周五那场，缺失时回退活跃赛季最近一轮。"""
    if round_id:
        rnd = db.get(AbyssRound, int(round_id))
        if rnd is None:
            raise ValueError(f"轮次 {round_id} 不存在")
        return rnd
    week_round, _ = find_current_week_round(db)
    if week_round is not None:
        return week_round
    active = db.query(Season).filter(Season.is_active == True).first()  # noqa: E712
    q = db.query(AbyssRound)
    if active is not None:
        q = q.filter(AbyssRound.season_id == active.id)
    rnd = q.order_by(AbyssRound.round_date.desc(), AbyssRound.id.desc()).first()
    if rnd is None:
        rnd = (
            db.query(AbyssRound)
            .order_by(AbyssRound.round_date.desc(), AbyssRound.id.desc())
            .first()
        )
    if rnd is None:
        raise ValueError("没有任何轮次，无法推断")
    return rnd


def resolve_current_round_detail(db: Session, round_id: int | None = None) -> dict:
    """返回轮次与“是否本周五”定位信息，用于页面显式提示。"""
    friday = current_week_friday()
    rnd = resolve_current_round(db, round_id)
    is_current = _as_date(rnd.round_date) == friday
    reason = None
    if not is_current:
        if round_id:
            reason = f"指定轮次不是本周五（{friday}）那一场"
        else:
            reason = f"未找到本周五（{friday}）的轮次，已回退到最近一轮"
    return {
        "round": rnd,
        "is_current_week": is_current,
        "expected_date": str(friday),
        "fallback_reason": reason,
    }


def round_end_status(
    db: Session,
    rnd: AbyssRound,
    cfg: dict | None = None,
    now: datetime | None = None,
) -> dict:
    """轮次是否已结束：已有真实结果，或已过该轮解锁时间（周日 5 点）。"""
    cfg = cfg or forecast_settings_service.get_settings(db)
    now = now or datetime.now()
    lock = forecast_lock_status(db, rnd, cfg, now=now)
    if lock.get("unlock_at"):
        unlock_at = datetime.fromisoformat(lock["unlock_at"])
    else:
        round_date = _as_date(rnd.round_date)
        monday = round_date - timedelta(days=round_date.weekday())
        unlock_at = datetime.combine(
            monday + timedelta(days=int(cfg.get("lock_end_weekday", 6))),
            dt_time(int(cfg.get("lock_end_hour", 5)), int(cfg.get("lock_end_minute", 0))),
        )
    has_results = (
        db.query(AbyssResult).filter(AbyssResult.round_id == rnd.id).count() > 0
    )
    has_layer_info = (
        db.query(RoundLayerInfo).filter(RoundLayerInfo.round_id == rnd.id).count() > 0
    )
    past_unlock = unlock_at is not None and now >= unlock_at
    ended = bool(has_results or has_layer_info or past_unlock)
    if has_results or has_layer_info:
        reason = "该轮已有真实战报数据，不能修改属性"
    elif past_unlock:
        reason = f"该轮已于 {unlock_at.strftime('%Y-%m-%d %H:%M')} 结束，不能修改属性"
    else:
        reason = None
    return {
        "ended": ended,
        "reason": reason,
        "unlock_at": lock.get("unlock_at"),
        "has_results": bool(has_results or has_layer_info),
    }


def latest_forecast_row(db: Session, round_id: int) -> TalismanForecast | None:
    return (
        db.query(TalismanForecast)
        .filter(
            TalismanForecast.round_id == int(round_id),
            TalismanForecast.status == "draft",
        )
        .order_by(TalismanForecast.id.desc())
        .first()
    )


def serialize_forecast_row(db: Session, row: TalismanForecast) -> dict:
    """把落库的推断记录还原成与 compute_forecast 相同的响应结构。"""
    rnd = db.get(AbyssRound, row.round_id)
    plan_json = row.plan_json or {}
    scenarios = plan_json.get("scenarios") or {}
    budget = plan_json.get("budget") or {}
    settings_snapshot = row.settings_snapshot or plan_json.get("settings") or forecast_settings_service.get_settings(db)
    week_key = row.week_key or (rnd.week_key if rnd else None)
    attribute_raw = row.attribute_raw or (rnd.element if rnd else None)
    attribute_norm = row.attribute_norm or row.attribute_canonical

    # 兼容升级前落库的旧记录：补齐新增的预算余量字段
    snap = settings_snapshot
    max_layer = int(snap.get("max_forecast_layer") or 74)
    low_start = int(snap.get("low_layer_start") or 50)
    low_minutes = float(snap.get("low_layer_minutes") or 1.0)
    base_minutes = max(0.0, (settings.ABYSS_LAYER_MIN - low_start) * low_minutes)
    max_failures = float(snap.get("max_failures") or 5.0)
    max_total_minutes = float(snap.get("max_total_minutes") or 60.0)
    target_value = budget.get("deaths_target")
    if target_value is None:
        target_value = snap.get("target_deaths")
    if target_value is None:
        target_value = DEFAULT_TARGET_DEATHS
    target_deaths = float(target_value)
    reserve_minutes = float(
        budget.get("reserve_last_attempt_time")
        if budget.get("reserve_last_attempt_time") is not None
        else snap.get("reserve_last_attempt_time", DEFAULT_RESERVE_LAST_ATTEMPT_TIME)
    )
    high_layer_start = int(budget.get("high_layer_start") or snap.get("high_layer_start") or 60)
    reserve_mode = budget.get("reserve_mode") or "cap"
    total_budget = int(snap.get("weekly_talisman_budget") or 100)
    used_deaths = float(row.failures_used or 0)
    derived_budget = {
        "participants": DEFAULT_PARTICIPANTS,
        "talismans_per_person": int(snap.get("talismans_per_person") or 1),
        "total_talismans": total_budget,
        "max_failures": max_failures,
        "max_total_minutes": max_total_minutes,
        "max_forecast_layer": max_layer,
        "base_low_layer_minutes": base_minutes,
        "low_layer_start": low_start,
        "low_layer_minutes": low_minutes,
        "deep_layer_minutes": float(snap.get("deep_layer_minutes") or 2.5),
        "high_layer_start": high_layer_start,
        "high_layer_minutes": float(snap.get("deep_layer_minutes") or 2.5),
        "multi_attempt_minutes": float(snap.get("multi_attempt_minutes") or 5.0),
        "exclude_first_n_rounds": int(snap.get("exclude_first_n_rounds") or 3),
        "high_cost_mode": snap.get("high_cost_mode") or "prefer_talisman",
        "talismans_used": row.total_talismans or 0,
        "talismans_remaining": total_budget - int(row.total_talismans or 0),
        "failures_used": row.failures_used or 0,
        "failures_remaining": round(max_failures - float(row.failures_used or 0), 2),
        "deaths_used": used_deaths,
        "deaths_target": target_deaths,
        "deaths_gap": round(abs(used_deaths - target_deaths), 2),
        "reserve_last_attempt_time": reserve_minutes,
        "reserve_mode": reserve_mode,
        "time_available_for_plan": round(
            max_total_minutes - (reserve_minutes if reserve_mode == "cap" else 0.0), 2
        ),
        "time_used": row.total_time_minutes or 0,
        "time_remaining": round(max_total_minutes - float(row.total_time_minutes or 0), 2),
        "time_remaining_after_reserve": round(
            max_total_minutes - reserve_minutes - float(row.total_time_minutes or 0), 2
        ),
    }
    derived_budget.update(budget)
    budget = derived_budget

    def _scenario_value(name: str, key: str, default=None):
        return (scenarios.get(name) or {}).get(key, default)

    talisman_values = [
        _scenario_value("low", "total_talismans", row.total_talismans),
        row.total_talismans,
        _scenario_value("high", "total_talismans", row.total_talismans),
    ]
    time_values = [
        _scenario_value("low", "total_time_minutes", row.total_time_minutes),
        row.total_time_minutes,
        _scenario_value("high", "total_time_minutes", row.total_time_minutes),
    ]
    talisman_values = [v for v in talisman_values if v is not None]
    time_values = [v for v in time_values if v is not None]
    canonical = row.attribute_canonical
    tier_config = attribute_config_service.get_config(db)
    scored_info = attributes.normalize_attribute(
        attribute_raw, None, tier={**tier_config, "level_scheme": "multi_tier"}
    )

    return {
        "round_id": row.round_id,
        "week_key": week_key,
        "round_date": str(rnd.round_date) if rnd else None,
        "season_code": (db.get(Season, rnd.season_id).season_code if rnd else None),
        "attribute": attribute_norm,
        "attribute_raw": attribute_raw,
        "attribute_norm": attribute_norm,
        "attribute_level": row.attribute_level,
        "attribute_level_scored": scored_info.get("level"),
        "attribute_score": scored_info.get("score"),
        "level_scheme": attributes.level_scheme(tier_config),
        "attribute_note": (rnd.attribute_note if rnd else None),
        "attribute_recognized": bool(attribute_norm) and attribute_norm != "other",
        "strength_delta": row.strength_delta,
        "delta_source": row.delta_source,
        "trigger": row.trigger or "auto",
        "created_by": row.created_by,
        "status": row.status,
        "settings_snapshot": settings_snapshot,
        "prediction": {
            "top_layer": {
                "point": row.predicted_top_layer,
                "low": row.top_layer_low,
                "high": row.top_layer_high,
            },
            "total_talismans": row.total_talismans,
            "total_talismans_range": [min(talisman_values), max(talisman_values)] if talisman_values else None,
            "total_time_minutes": row.total_time_minutes,
            "total_time_range": [min(time_values), max(time_values)] if time_values else None,
            "failures_used": row.failures_used,
            "deaths_used": budget.get("deaths_used", used_deaths),
            "deaths_target": budget.get("deaths_target", target_deaths),
            "deaths_gap": budget.get("deaths_gap"),
            "confidence": row.confidence,
            "confidence_score": row.confidence_score,
            "n_eff": row.n_eff,
            "matched_rounds": row.matched_rounds,
        },
        "plan": row.per_layer_json or [],
        "similar_rounds": row.similar_rounds_json or [],
        "warnings": row.warnings_json or [],
        "rule_version": row.rule_version,
        "high_cost_mode": budget.get("high_cost_mode"),
        "settings": settings_snapshot,
        "interpreter": {
            "enabled": bool(settings_snapshot.get("llm_enabled")),
            "provider": "rules",
            "status": row.llm_status,
            "summary": row.llm_summary,
        },
        "budget": budget,
        "forecast_id": row.id,
        "last_run_at": row.created_at.isoformat() if row.created_at else None,
    }


def get_current_forecast(db: Session, round_id: int | None = None) -> dict:
    """本周推断结果：有落库记录用最新一条；没有且未锁定时现场跑一次。

    缺少当日配置快照的旧记录按当前规则临时重算展示，不写库、不新增记录，
    因此锁定期内也能看到内容。
    """
    detail = resolve_current_round_detail(db, round_id)
    rnd = detail["round"]
    round_info = {
        **_round_info(db, rnd),
        "is_current_week": detail["is_current_week"],
        "expected_date": detail["expected_date"],
        "fallback_reason": detail["fallback_reason"],
        "ended": round_end_status(db, rnd)["ended"],
    }
    cfg = forecast_settings_service.get_settings(db)
    lock = forecast_lock_status(db, rnd, cfg)
    if not (rnd.element or rnd.attribute_canonical or "").strip():
        return {
            "round": round_info,
            "generated": False,
            "locked": lock["locked"],
            "lock": lock,
            "forecast": None,
            "recomputed": False,
            "recomputed_note": None,
            "source_record_id": None,
            "reason": "attribute_missing",
            "message": "本周属性为空，请先填写本周属性后再推断（例如：雷+水+风）",
        }
    row = latest_forecast_row(db, rnd.id)
    if row is not None:
        stale = not row.settings_snapshot and not (row.plan_json or {}).get("settings")
        if stale:
            result = compute_forecast(
                db, rnd.id, persist=False, settings_override=cfg, trigger="auto"
            )
            return {
                "round": round_info,
                "generated": False,
                "locked": lock["locked"],
                "lock": lock,
                "forecast": result,
                "recomputed": True,
                "recomputed_note": "按当前规则重算，非当日快照",
                "source_record_id": row.id,
            }
        return {
            "round": round_info,
            "generated": False,
            "locked": lock["locked"],
            "lock": lock,
            "forecast": serialize_forecast_row(db, row),
            "recomputed": False,
            "recomputed_note": None,
            "source_record_id": row.id,
        }
    if lock["locked"]:
        return {
            "round": round_info,
            "generated": False,
            "locked": True,
            "lock": lock,
            "forecast": None,
            "recomputed": False,
            "recomputed_note": None,
            "source_record_id": None,
        }
    result = compute_forecast(db, rnd.id, persist=True, settings_override=cfg, trigger="auto")
    return {
        "round": round_info,
        "generated": True,
        "locked": False,
        "lock": lock,
        "forecast": result,
        "recomputed": False,
        "recomputed_note": None,
        "source_record_id": None,
    }


def get_current_layers(db: Session, round_id: int | None = None) -> dict:
    """逐层明细：与本周推断同源；锁定期内无记录时返回空表但保持可查询。"""
    payload = get_current_forecast(db, round_id)
    forecast = payload.get("forecast") or {}
    return {
        "round": payload["round"],
        "generated": payload["generated"],
        "locked": payload.get("locked", False),
        "lock": payload.get("lock"),
        "recomputed": payload.get("recomputed", False),
        "recomputed_note": payload.get("recomputed_note"),
        "source_record_id": payload.get("source_record_id"),
        "reason": payload.get("reason"),
        "message": payload.get("message"),
        "settings": forecast.get("settings") or forecast_settings_service.get_settings(db),
        "budget": forecast.get("budget") or {},
        "last_run_at": forecast.get("last_run_at"),
        "layers": forecast.get("plan") or [],
    }


def run_forecast(
    db: Session,
    round_id: int | None = None,
    created_by: str | None = None,
    attribute_raw: str | None = None,
    save_attribute: bool = False,
) -> dict:
    """手动重跑：锁定期内拒绝；否则新增一条 manual 推断记录。

    attribute_raw 传入时覆盖本轮属性用于本次推断；save_attribute=True 才回写
    abyss_rounds.element（默认不回写）。
    """
    rnd = resolve_current_round(db, round_id)
    cfg = forecast_settings_service.get_settings(db)
    lock = forecast_lock_status(db, rnd, cfg)
    if lock["locked"]:
        raise ForecastLockedError(lock["message"])
    attribute = None
    missing_message = "本周属性为空，请输入本周属性后再推断（例如：雷+水+风）"
    if attribute_raw is not None:
        attribute = str(attribute_raw).strip()
        if not attribute:
            raise ValueError(missing_message)
        info = attributes.normalize_attribute(
            attribute, cfg, tier=attribute_config_service.get_config(db)
        )
        if info.get("overflow"):
            raise ValueError(info.get("overflow_message") or "属性数量超出上限 3 个")
    elif not (rnd.element or rnd.attribute_canonical or "").strip():
        raise ValueError(missing_message)
    if attribute and save_attribute:
        if round_id is None:
            raise ValueError("回写属性必须指定当前轮次 round_id")
        end = round_end_status(db, rnd, cfg)
        if end["ended"]:
            raise ValueError(end["reason"] or "该轮已结束，不能修改属性")
    old_attribute = {
        "element": rnd.element,
        "attribute_canonical": rnd.attribute_canonical,
        "attribute_level": rnd.attribute_level,
        "attribute_note": rnd.attribute_note,
    }
    result = compute_forecast(
        db,
        rnd.id,
        attribute=attribute,
        persist=True,
        settings_override=cfg,
        trigger="manual",
        created_by=created_by,
    )
    attribute_saved = False
    attribute_old = None
    if attribute and save_attribute:
        rnd.element = attribute
        rnd.attribute_canonical = result.get("attribute_norm")
        rnd.attribute_level = result.get("attribute_level")
        rnd.attribute_note = result.get("attribute_note")
        db.add(RoundAttributeLog(
            round_id=rnd.id,
            old_element=old_attribute["element"],
            new_element=attribute,
            old_canonical=old_attribute["attribute_canonical"],
            new_canonical=rnd.attribute_canonical,
            old_level=old_attribute["attribute_level"],
            new_level=rnd.attribute_level,
            changed_by=created_by or "admin",
        ))
        db.commit()
        db.refresh(rnd)
        attribute_saved = True
        attribute_old = old_attribute
    result["attribute_saved"] = attribute_saved
    result["attribute_old"] = attribute_old
    result["lock"] = lock
    detail = resolve_current_round_detail(db, rnd.id)
    return {
        "round": {
            **_round_info(db, rnd),
            "is_current_week": detail["is_current_week"],
            "expected_date": detail["expected_date"],
            "fallback_reason": detail["fallback_reason"],
            "ended": round_end_status(db, rnd, cfg)["ended"],
        },
        "generated": True,
        "locked": False,
        "lock": lock,
        "forecast": result,
        "unrecognized": result.get("attribute_unrecognized") or [],
        "attribute_overflow": result.get("attribute_overflow"),
        "attribute_saved": attribute_saved,
        "attribute_old": attribute_old,
        "recomputed": False,
        "recomputed_note": None,
        "source_record_id": result.get("forecast_id"),
    }


def list_forecast_records(
    db: Session,
    week_key: str | None = None,
    round_id: int | None = None,
    limit: int = 50,
) -> list[dict]:
    """推断记录列表，支持按周次或轮次查询（新→旧）。"""
    q = db.query(TalismanForecast)
    if week_key:
        q = q.filter(TalismanForecast.week_key == week_key)
    if round_id is not None:
        q = q.filter(TalismanForecast.round_id == int(round_id))
    rows = q.order_by(TalismanForecast.id.desc()).limit(max(1, min(int(limit), 500))).all()
    out = []
    for row in rows:
        rnd = db.get(AbyssRound, row.round_id)
        out.append({
            "id": row.id,
            "round_id": row.round_id,
            "week_key": row.week_key or (rnd.week_key if rnd else None),
            "round_date": str(rnd.round_date) if rnd else None,
            "season_code": (db.get(Season, rnd.season_id).season_code if rnd else None),
            "attribute_raw": row.attribute_raw or (rnd.element if rnd else None),
            "attribute_norm": row.attribute_norm or row.attribute_canonical,
            "attribute_level": row.attribute_level,
            "trigger": row.trigger or "auto",
            "created_by": row.created_by,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "status": row.status,
            "predicted_top_layer": row.predicted_top_layer,
            "total_talismans": row.total_talismans,
            "total_time_minutes": row.total_time_minutes,
            "confidence": row.confidence,
            "settings_snapshot": row.settings_snapshot,
        })
    return out
