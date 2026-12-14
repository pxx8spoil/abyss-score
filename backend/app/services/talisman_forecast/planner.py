"""单层三方案与全周动态规划。

口径（docs/talisman_forecast_agent_design.md 4.1 / 4.3）：
- 1 次 2.5 分钟；1.5 / 2 次都是 5 分钟；
- 1.5 次记 0.5 次失败，2 次记 1 次失败；
- 「两次挑战折算次数」与失败次数同源：1.5 次记 0.5、2 次记 1，
  两次 1.5 次 = 一次 2 次；全周合计目标为 target_deaths（默认 4），硬上限 5 次
  （10 个 0.5 单位）；
- 全周符数共享 N 张，单层 q <= N；
- 目标为字典序：
  1) 最高层最大化；
  2) exact_deaths=True 时优先让两次挑战折算次数正好等于 target_deaths；
  3) 失败次数尽量贴近 target_deaths，|deaths - target| 越小越好；
     差距相同时优先少于 5 次，不把 5 次用满；
  4) 总耗时最小（硬约束：总耗时 + reserve_minutes <= max_total_minutes，
     为最后一次进场预留时间）；
  5) 总符数最少。
- target_deaths=None 时退回旧目标：最高层 -> 最短耗时 -> 最少失败 -> 最少符。
"""
from __future__ import annotations

import math

from app.services.talisman_forecast.constants import (
    FAILURE_COUNT,
    TIME_MINUTES,
)

ATTEMPTS = (1.0, 1.5, 2.0)


def _ceil_talismans(gap: float, talisman_damage: float) -> int:
    return int(math.ceil(gap / talisman_damage - 1e-9))


def layer_option_rows(
    H: float,
    T: float,
    D1: float,
    N: int,
    time_minutes: dict[float, float] | None = None,
    failure_count: dict[float, float] | None = None,
) -> list[dict]:
    """单层 1 / 1.5 / 2 次三种方案（包含不可行方案，便于展示）。

    time_minutes / failure_count 由推断配置传入；缺省用默认口径。
    """
    time_minutes = time_minutes or TIME_MINUTES
    failure_count = failure_count or FAILURE_COUNT
    rows = []
    for a in ATTEMPTS:
        damage = a * D1
        if damage >= H:
            q = 0
        elif T > 0:
            q = _ceil_talismans(H - damage, T)
        else:
            q = None
        feasible = q is not None and q <= N
        time_minutes_a = float(time_minutes[a])
        failure = float(failure_count[a])
        rows.append({
            "attempts": a,
            "damage": damage,
            "gap": max(0.0, H - damage),
            "talismans": q,
            "time_minutes": time_minutes_a,
            "failure_cost": failure,
            "failure_units": int(round(failure * 2)),
            "feasible": feasible,
        })
    return rows


def _prune(options: list[dict], keep_failure_variants: bool = False) -> list[dict]:
    """去掉被支配方案。

    keep_failure_variants=True 时（贴近目标失败次数的新目标），
    不同失败次数的方案互不支配：失败次数本身是目标而非成本，
    不能因为「耗时更短/失败更少」就把能凑近 4 次的方案删掉。
    """
    feasible = [o for o in options if o["feasible"]]
    kept = []
    for opt in feasible:
        dominated = False
        for other in feasible:
            if other is opt:
                continue
            if keep_failure_variants and abs(
                float(other["failure_cost"]) - float(opt["failure_cost"])
            ) > 1e-9:
                continue
            no_worse = (
                other["talismans"] <= opt["talismans"]
                and other["time_minutes"] <= opt["time_minutes"]
                and other["failure_cost"] <= opt["failure_cost"]
            )
            strictly_better = (
                other["talismans"] < opt["talismans"]
                or other["time_minutes"] < opt["time_minutes"]
                or other["failure_cost"] < opt["failure_cost"]
            )
            if no_worse and strictly_better:
                dominated = True
                break
            if no_worse and not strictly_better and other["attempts"] < opt["attempts"]:
                # 完全等价时保留次数更小的方案
                dominated = True
                break
        if not dominated:
            kept.append(opt)
    return kept


def solve_week(
    layer_options: dict[int, list[dict]],
    total_talismans: int,
    max_failures: float = 5.0,
    base_minutes: float = 0.0,
    max_total_minutes: float | None = None,
    prefer_single_layers: set[int] | None = None,
    target_deaths: float | None = None,
    reserve_minutes: float = 0.0,
    reserve_mode: str = "cap",
    exact_deaths: bool = False,
) -> dict:
    """在整周共享符数、失败预算与总耗时约束下求最优逐层方案。

    base_minutes 为 50-55 层固定低层耗时；总耗时包含这部分。
    target_deaths 非空时启用新目标：最高层 -> 失败次数贴近目标 -> 最短耗时 -> 最少符。
    reserve_minutes 为最后进场预留时间；reserve_mode="cap" 时硬约束为
    「累计耗时 + reserve_minutes <= max_total_minutes」；
    reserve_mode="validate_only" 时只做最后进场校验，不压缩 DP 可用时长。
    exact_deaths=True 时（target_deaths 非空），优先让两次挑战折算次数 /
    失败次数正好等于目标（默认 4），不可达时才退化为最接近的值。
    prefer_single_layers 中的层优先用 1 次 + 补符；剩余符预算不够时回退到 1.5/2 次。
    返回 {top_layer, total_talismans, total_time_minutes, failures_used,
    deaths_used, deaths_target, deaths_gap, two_challenge_units,
    two_challenge_target, two_challenge_exact, plan}。
    """
    N = int(total_talismans)
    max_units = int(round(max_failures * 2))
    max_failures = float(max_failures)
    exact_deaths = bool(exact_deaths)
    reserve_minutes = max(0.0, float(reserve_minutes or 0.0))
    reserve_mode = "validate_only" if reserve_mode == "validate_only" else "cap"
    # cap：预留时间算进硬约束，避免最后一次来不及进场；
    # validate_only：不压缩可用时长，只在结果里校验是否还放得下最后一次。
    effective_cap = None
    if max_total_minutes is not None:
        effective_cap = float(max_total_minutes)
        if reserve_mode == "cap":
            effective_cap -= reserve_minutes
    effective_target = None
    if target_deaths is not None:
        effective_target = min(max(0.0, float(target_deaths)), max_failures)

    def _state_key(used_f: int, time_used: float, used_t: int):
        """字典序比较键；越小越优。"""
        if effective_target is None:
            # 旧目标：最短耗时 -> 最少失败 -> 最少符
            return (time_used, used_f, used_t)
        deaths = used_f * 0.5
        gap = abs(deaths - effective_target)
        # exact_deaths 时先保证正好等于目标，再比差距
        exact_miss = 0 if (not exact_deaths or gap <= 1e-9) else 1
        # 差距相同时优先少于上限，避免把 5 次用满
        at_cap = 1 if deaths >= max_failures - 1e-9 else 0
        return (exact_miss, gap, at_cap, time_used, used_t)

    prefer_single_layers = prefer_single_layers or set()
    exact_units = (
        int(round(effective_target * 2))
        if exact_deaths and effective_target is not None
        else None
    )
    states: dict[tuple[int, int], tuple[float, tuple]] = {(0, 0): (float(base_minutes), ())}
    best_by_layer: dict[int, tuple[tuple[int, int], float, tuple]] = {}
    best_any_by_layer: dict[int, tuple[tuple[int, int], float, tuple]] = {}

    for layer in sorted(layer_options):
        pruned = _prune(
            layer_options[layer],
            keep_failure_variants=effective_target is not None,
        )
        if not pruned:
            break
        new_states: dict[tuple[int, int], tuple[float, tuple]] = {}
        for (used_t, used_f), (time_so_far, path) in states.items():
            options = pruned
            if layer in prefer_single_layers:
                single = next(
                    (o for o in pruned if float(o["attempts"]) == 1.0),
                    None,
                )
                if single is not None and used_t + int(single["talismans"]) <= N:
                    options = [single]
                else:
                    options = [
                        o for o in pruned if float(o["attempts"]) > 1.0
                    ]
            for opt in options:
                nt = used_t + int(opt["talismans"])
                nf = used_f + int(opt["failure_units"])
                if nt > N or nf > max_units:
                    continue
                total_time = time_so_far + float(opt["time_minutes"])
                if effective_cap is not None and total_time > effective_cap + 1e-9:
                    continue
                key = (nt, nf)
                previous = new_states.get(key)
                if previous is None or total_time < previous[0] - 1e-9:
                    new_states[key] = (total_time, path + ((layer, opt),))
        if not new_states:
            break
        states = new_states
        best_any_key, (best_any_time, best_any_path) = min(
            states.items(),
            key=lambda kv: _state_key(kv[0][1], kv[1][0], kv[0][0]),
        )
        best_any_by_layer[layer] = (best_any_key, best_any_time, best_any_path)
        if exact_units is None:
            best_by_layer[layer] = best_any_by_layer[layer]
        else:
            # 硬约束：只把「两次挑战折算次数正好等于目标」的状态作为候选 top；
            # 该层没有精确解时继续向后推进，但不会成为最终最高层。
            exact_states = {
                key: value for key, value in states.items() if key[1] == exact_units
            }
            if exact_states:
                best_key, (best_time, best_path) = min(
                    exact_states.items(),
                    key=lambda kv: _state_key(kv[0][1], kv[1][0], kv[0][0]),
                )
                best_by_layer[layer] = (best_key, best_time, best_path)

    exact_fallback = False
    if not best_by_layer and best_any_by_layer:
        # 任何层都凑不到精确目标时，才退回「最接近目标」的方案
        best_by_layer = best_any_by_layer
        exact_fallback = True

    if not best_by_layer:
        return {
            "top_layer": None,
            "total_talismans": 0,
            "total_time_minutes": 0.0,
            "failures_used": 0.0,
            "deaths_used": 0.0,
            "deaths_target": effective_target,
            "deaths_gap": (
                abs(effective_target) if effective_target is not None else None
            ),
            "two_challenge_units": 0.0,
            "two_challenge_target": effective_target,
            "two_challenge_exact": (
                abs(effective_target) <= 1e-9 if effective_target is not None else None
            ),
            "exact_deaths": exact_deaths,
            "exact_fallback": False,
            "top_layer_without_exact": None,
            "reserve_minutes": reserve_minutes,
            "reserve_mode": reserve_mode,
            "effective_max_total_minutes": effective_cap,
            "plan": [],
        }

    top = max(best_by_layer)
    key, time_minutes, path = best_by_layer[top]
    deaths_used = key[1] * 0.5
    plan = []
    for layer, opt in path:
        plan.append({
            "layer": layer,
            "attempts": opt["attempts"],
            "talismans": int(opt["talismans"]),
            "time_minutes": opt["time_minutes"],
            "failure_cost": opt["failure_cost"],
        })
    return {
        "top_layer": top,
        "total_talismans": int(key[0]),
        "total_time_minutes": round(float(time_minutes), 2),
        "failures_used": deaths_used,
        "deaths_used": deaths_used,
        "deaths_target": effective_target,
        "deaths_gap": (
            round(abs(deaths_used - effective_target), 2)
            if effective_target is not None else None
        ),
        "two_challenge_units": deaths_used,
        "two_challenge_target": effective_target,
        "two_challenge_exact": (
            abs(deaths_used - effective_target) <= 1e-9
            if effective_target is not None else None
        ),
        "exact_deaths": exact_deaths,
        "exact_fallback": exact_fallback,
        "top_layer_without_exact": (
            max(best_any_by_layer) if best_any_by_layer else None
        ),
        "reserve_minutes": reserve_minutes,
        "reserve_mode": reserve_mode,
        "effective_max_total_minutes": (
            None if effective_cap is None else round(effective_cap, 2)
        ),
        "plan": plan,
    }
