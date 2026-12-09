"""单层三方案与全周动态规划。

口径（docs/talisman_forecast_agent_design.md 4.1 / 4.3）：
- 1 次 2.5 分钟；1.5 / 2 次都是 5 分钟；
- 1.5 次记 0.5 次失败，2 次记 1 次失败；
- 全周符数共享 N 张，单层 q <= N；失败预算 5 次（10 个 0.5 单位）；
- 目标：最高层 -> 最短耗时 -> 最少失败 -> 最少符。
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


def _prune(options: list[dict]) -> list[dict]:
    feasible = [o for o in options if o["feasible"]]
    kept = []
    for opt in feasible:
        dominated = False
        for other in feasible:
            if other is opt:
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
) -> dict:
    """在整周共享符数、失败预算与总耗时约束下求最优逐层方案。

    base_minutes 为 50-55 层固定低层耗时；总耗时包含这部分。
    prefer_single_layers 中的层优先用 1 次 + 补符；剩余符预算不够时回退到 1.5/2 次。
    返回 {top_layer, total_talismans, total_time_minutes, failures_used, plan}。
    """
    N = int(total_talismans)
    max_units = int(round(max_failures * 2))
    prefer_single_layers = prefer_single_layers or set()
    states: dict[tuple[int, int], tuple[float, tuple]] = {(0, 0): (float(base_minutes), ())}
    best_by_layer: dict[int, tuple[tuple[int, int], float, tuple]] = {}

    for layer in sorted(layer_options):
        pruned = _prune(layer_options[layer])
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
                if max_total_minutes is not None and total_time > max_total_minutes + 1e-9:
                    continue
                key = (nt, nf)
                previous = new_states.get(key)
                if previous is None or total_time < previous[0] - 1e-9:
                    new_states[key] = (total_time, path + ((layer, opt),))
        if not new_states:
            break
        states = new_states
        best_key, (best_time, best_path) = min(
            states.items(),
            key=lambda kv: (kv[1][0], kv[0][1], kv[0][0]),
        )
        best_by_layer[layer] = (best_key, best_time, best_path)

    if not best_by_layer:
        return {
            "top_layer": None,
            "total_talismans": 0,
            "total_time_minutes": 0.0,
            "failures_used": 0.0,
            "plan": [],
        }

    top = max(best_by_layer)
    key, time_minutes, path = best_by_layer[top]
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
        "failures_used": key[1] * 0.5,
        "plan": plan,
    }
