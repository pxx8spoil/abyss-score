"""符数推断命令行：check / seed / backtest / forecast / selftest。

用法（cwd=backend，需设置 PYTHONPATH=backend）：
  python forecast_cli.py check
  python forecast_cli.py seed
  python forecast_cli.py backtest
  python forecast_cli.py forecast --round-id 4
  python forecast_cli.py forecast --round-id 4 --element 风系 --no-persist
  python forecast_cli.py selftest
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import date

from app.core.database import SessionLocal
from app.models.abyss_round import AbyssRound
from app.models.round_layer_info import RoundLayerInfo
from app.services.talisman_forecast import attributes, boss_matcher, sample_selection, season_strength
from app.services.talisman_forecast.backtest import (
    compare_level_schemes,
    compare_objectives,
    compare_time_models,
    run_backtest,
)
from app.services.talisman_forecast.constants import (
    DEFAULT_MAX_FAILURES,
    DEFAULT_PARTICIPANTS,
    DEFAULT_TALISMANS_PER_PERSON,
)
from app.services.talisman_forecast.d1_reverse import _interval_r0
from app.services.talisman_forecast.data_health import run_data_health
from app.services.talisman_forecast.outcome import compute_round_outcome
from app.services.talisman_forecast.constants import layer_time_minutes_map
from app.services.talisman_forecast.planner import layer_option_rows, solve_week
from app.services.talisman_forecast.service import compute_forecast


def _print(payload) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    try:
        sys.stdout.write(text + "\n")
    except UnicodeEncodeError:
        sys.stdout.write(json.dumps(payload, ensure_ascii=True, indent=2, default=str) + "\n")


def _latest_round(db) -> AbyssRound | None:
    return (
        db.query(AbyssRound)
        .order_by(AbyssRound.round_date.desc(), AbyssRound.id.desc())
        .first()
    )


def cmd_check(db, args) -> int:
    _print(run_data_health(db))
    return 0


def cmd_seed(db, args) -> int:
    created = season_strength.seed_defaults(db)
    backfilled = attributes.backfill_round_attributes(db)
    before = {
        (row.round_id, row.layer): row.boss_match_type
        for row in db.query(RoundLayerInfo).all()
    }
    season_seeds = {
        code: boss_matcher.seed_season_bosses(db, code)
        for code in ("S17", "S16")
    }
    rounds = db.query(AbyssRound).order_by(AbyssRound.id.asc()).all()
    boss_results = [boss_matcher.apply_boss_matches(db, r.id) for r in rounds]
    after_rows = db.query(RoundLayerInfo).all()
    after_counts = Counter(row.boss_match_type or "none" for row in after_rows)
    changes = []
    for row in after_rows:
        old = before.get((row.round_id, row.layer))
        if old != row.boss_match_type and row.boss_match_type:
            changes.append({
                "round_id": row.round_id,
                "layer": row.layer,
                "boss_name": row.boss_name,
                "from": old,
                "to": row.boss_match_type,
                "canonical": row.boss_canonical,
            })
    _print({
        "season_strength": created,
        "attribute_backfill": backfilled,
        "season_boss_seed": {
            code: {
                "season_code": item.get("season_code"),
                "extracted": item.get("extracted"),
                "created": item.get("created"),
                "existing": item.get("existing"),
                "created_names": item.get("created_names"),
                "items": item.get("items"),
            }
            for code, item in season_seeds.items()
        },
        "boss_match": boss_results,
        "boss_match_counts_after": dict(after_counts),
        "boss_rematch_changes": changes,
    })
    return 0


def cmd_backtest(db, args) -> int:
    if getattr(args, "compare_levels", False):
        _print(compare_level_schemes(db, high_cost_mode=args.high_cost_mode))
        return 0
    if getattr(args, "compare_objectives", False):
        _print(compare_objectives(db, high_cost_mode=args.high_cost_mode))
        return 0
    if getattr(args, "compare_time_models", False):
        _print(compare_time_models(db, high_cost_mode=args.high_cost_mode))
        return 0
    tier_config = None
    if getattr(args, "level_scheme", None):
        from app.services import attribute_config_service
        tier_config = {
            **attribute_config_service.get_config(db),
            "level_scheme": args.level_scheme,
            "fold_top2_enabled": args.level_scheme == "legacy" and bool(args.fold_top2),
            "min_samples_per_tier": int(args.min_samples),
            "level_window_default": int(args.level_window),
        }
    result = run_backtest(
        db,
        high_cost_mode=args.high_cost_mode,
        tier_config_override=tier_config,
        objective=getattr(args, "objective", "deaths_target"),
    )
    _print(result)
    return 0


def cmd_forecast(db, args) -> int:
    if args.round_id:
        round_id = int(args.round_id)
    else:
        rnd = _latest_round(db)
        if rnd is None:
            _print({"error": "没有任何轮次"})
            return 1
        round_id = rnd.id
    result = compute_forecast(
        db,
        round_id,
        attribute=args.element,
        participants=args.participants,
        talismans_per_person=args.talismans,
        max_failures=args.failures,
        high_cost_mode=args.high_cost_mode,
        persist=not args.no_persist,
        objective=getattr(args, "objective", "deaths_target"),
    )
    _print(result)
    return 0


def cmd_outcome(db, args) -> int:
    _print(compute_round_outcome(db, int(args.round_id), persist=not args.no_persist))
    return 0


def cmd_selftest(db, args) -> int:
    errors = []

    def check(name, actual, expected, tol=1e-6):
        ok = actual is not None and abs(float(actual) - float(expected)) <= tol
        if not ok:
            errors.append(f"{name}: actual={actual}, expected={expected}")
        return ok

    # 1) R>0 反推：(1000 - 100 - 10*5) / 2 = 425
    d1 = max(0.0, (1000.0 - 100.0 - 10 * 5.0) / 2.0)
    check("R>0 D1", d1, 425.0)

    # 2) R=0 区间
    iv = _interval_r0(1000.0, 5.0, 10, 1.0)
    check("R=0 a=1 low", iv["d1_low"], 950.0)
    check("R=0 a=1 high", iv["d1_high"], 1000.0)
    check("R=0 a=1 mid", iv["d1_mid"], 975.0)
    iv = _interval_r0(1000.0, 5.0, 10, 1.5)
    check("R=0 a=1.5 low", iv["d1_low"], 950.0 / 1.5)
    check("R=0 a=1.5 high", iv["d1_high"], 950.0)
    iv = _interval_r0(1000.0, 5.0, 10, 2.0)
    check("R=0 a=2 low", iv["d1_low"], 950.0 / 2.0)
    check("R=0 a=2 high", iv["d1_high"], 950.0 / 1.5)

    # 3) 文档 4.6 算例
    rows = layer_option_rows(97_550_000.0, 1_365_700.0, 72_000_000.0, 100)
    q1 = next(r["talismans"] for r in rows if r["attempts"] == 1.0)
    q15 = next(r["talismans"] for r in rows if r["attempts"] == 1.5)
    q2 = next(r["talismans"] for r in rows if r["attempts"] == 2.0)
    check("算例 q1", q1, 19)
    check("算例 q15", q15, 0)
    check("算例 q2", q2, 0)

    # 4) DP：两层，第一层 1 次免费，第二层 1 次需 40 符
    opts = {
        56: layer_option_rows(1_000.0, 10.0, 2_000.0, 100),
        57: layer_option_rows(5_000.0, 100.0, 1_000.0, 100),
    }
    sol = solve_week(opts, 100, 5)
    if sol["top_layer"] != 57 or sol["total_talismans"] != 40:
        errors.append(f"DP 期望 57 层/40 符，实际 {sol['top_layer']}/{sol['total_talismans']}")

    # 5) 单层符数超过 N 时不可行
    small = layer_option_rows(10_000.0, 1.0, 0.0, 100)
    if any(r["feasible"] for r in small):
        errors.append("单层 q>N 应判为不可行")

    # 6) 样本聚合：同赛季同属性桶、加权中位数、相邻层退化
    configs = {
        56: {"boss_hp": 1000.0, "talisman_damage": 10.0},
        57: {"boss_hp": 1100.0, "talisman_damage": 11.0},
    }
    infos = {56: {"boss_name": "测试A"}, 57: {"boss_name": "测试B"}}

    def _sample(round_id, season_id, day, value, layer=56, h=1000.0):
        return {
            "round_id": round_id,
            "week_key": f"W{round_id}",
            "season_id": season_id,
            "season_code": "S16" if season_id == 2 else "S15",
            "round_date": day,
            "seq": 4,
            "attribute_canonical": "风系",
            "attribute_level": "top2",
            "layer": layer,
            "boss_hp": h,
            "talisman_damage": h * 0.01,
            "times": 1.0,
            "talismans": 0,
            "participant_count": 100,
            "case": "R=0",
            "d1_mid": value,
            "d1_low": value * 0.9,
            "d1_high": value * 1.1,
            "d1_ratio": value / h,
        }

    same_season = [
        _sample(10 + i, 2, "2025-12-01", v)
        for i, v in enumerate([600.0, 630.0, 660.0, 690.0])
    ]
    est = sample_selection.estimate_layers(
        None, 99, date(2026, 1, 1), 2, "风系", "top2", 0.0,
        same_season, configs, infos, [56, 57],
    )
    if est[56]["fallback_level"] != "L0" or abs(est[56]["n_eff"] - 4.0) > 0.01:
        errors.append(f"样本桶/ n_eff 异常：L0={est[56]['fallback_level']} n_eff={est[56]['n_eff']}")
    if not (600.0 <= est[56]["d1_mid"] <= 690.0):
        errors.append(f"同层聚合 d1 异常：{est[56]['d1_mid']}")
    if est[57]["fallback_level"] != "L4":
        errors.append(f"无同层样本应退化到 L4，实际 {est[57]['fallback_level']}")

    cross_season = [
        _sample(20 + i, 1, "2025-11-01", 500.0)
        for i in range(4)
    ]
    est2 = sample_selection.estimate_layers(
        None, 99, date(2026, 1, 1), 2, "风系", "top2", 0.1,
        cross_season, configs, infos, [56],
    )
    if abs(est2[56]["d1_mid"] - 550.0) > 1e-6:
        errors.append(f"跨赛季 delta 未生效：{est2[56]['d1_mid']} != 550")

    # 7) 复合属性拆分 / 强化后缀 / 分值制分级（旧折算默认关闭）
    a1 = attributes.normalize_attribute("雷+水+风")
    if a1["canonical"] != "雷系+水系+风系" or a1["level"] != "top2" or a1["note"] is not None:
        errors.append(f"旧折算应默认关闭：{a1}")
    a2 = attributes.normalize_attribute("风系+愈战愈勇+忍术")
    if a2["level"] != "top1" or len(a2["components"]) != 3:
        errors.append(f"复合属性等级异常：{a2}")
    a3 = attributes.normalize_attribute("风系强化 水系强化")
    if not a3["recognized"] or a3["canonical"] != "风系+水系":
        errors.append(f"强化后缀应归一到同系：{a3}")
    a4 = attributes.normalize_attribute("风系·强化 / 雷系强化版")
    if a4["canonical"] != "风系+雷系" or len(a4["unrecognized"]) != 0:
        errors.append(f"强化后缀变体归一异常：{a4}")
    score_tier = {"level_scheme": "multi_tier"}
    if attributes.normalize_attribute("愈战愈勇+忍术", tier=score_tier)["level"] != "SS+":
        errors.append("分值制：2 top1 应归 SS+")
    if attributes.normalize_attribute("愈战愈勇+忍术+雷系", tier=score_tier)["level"] != "SS+":
        errors.append("分值制：2 top1 + 1 top2 应归 SS+")
    if attributes.normalize_attribute("雷+水+风", tier=score_tier)["level"] != "A":
        errors.append("分值制：3 top2（3 分）应归 A")
    if attributes.normalize_attribute("风系强化 水系强化", tier=score_tier)["level"] != "B":
        errors.append("分值制：2 top2（2 分）应归 B")
    overflow = attributes.normalize_attribute("雷+水+风+火", tier=score_tier)
    if not overflow["overflow"] or "超出上限" not in (overflow["overflow_message"] or ""):
        errors.append(f"超过 3 个属性应返回 overflow：{overflow}")

    # 8) 总耗时硬约束：base 6 分钟 + 每层 5 分钟，60 分钟最多 10 层
    opts_time = {
        layer: layer_option_rows(1_000.0, 1.0, 500.0, 100)
        for layer in range(56, 76)
    }
    sol_time = solve_week(opts_time, 100, 20, base_minutes=6.0, max_total_minutes=60.0)
    if sol_time["top_layer"] != 65 or abs(sol_time["total_time_minutes"] - 56.0) > 1e-6:
        errors.append(f"总耗时约束异常：{sol_time['top_layer']} / {sol_time['total_time_minutes']}")

    # 9) 高层起点：56–60 层单次仍 1 分钟，61 层起才 2.5 分钟；1.5/2 次仍 5 分钟
    t56 = layer_time_minutes_map(56, high_layer_start=60, high_layer_minutes=2.5, low_minutes=1.0)
    t60 = layer_time_minutes_map(60, high_layer_start=60, high_layer_minutes=2.5, low_minutes=1.0)
    t61 = layer_time_minutes_map(61, high_layer_start=60, high_layer_minutes=2.5, low_minutes=1.0)
    if abs(t56[1.0] - 1.0) > 1e-9 or abs(t60[1.0] - 1.0) > 1e-9 or abs(t61[1.0] - 2.5) > 1e-9:
        errors.append(f"高层起点耗时异常：56={t56[1.0]} 60={t60[1.0]} 61={t61[1.0]}")
    if abs(t61[1.5] - 5.0) > 1e-9 or abs(t61[2.0] - 5.0) > 1e-9:
        errors.append(f"1.5/2 次耗时不应随高层起点变化：{t61}")

    # 10) 新目标：最高层相同，优先把失败次数贴近 4（四层各打 2 次 = 4 次）
    free_opts = {
        layer: layer_option_rows(1_000.0, 100.0, 1_000.0, 100)
        for layer in range(56, 60)
    }
    sol_target = solve_week(
        free_opts, 100, 5, max_total_minutes=60, target_deaths=4, reserve_minutes=2.5
    )
    if sol_target["top_layer"] != 59 or abs(sol_target["deaths_used"] - 4.0) > 1e-9:
        errors.append(
            f"贴近 4 次目标异常：{sol_target['top_layer']} 层 / {sol_target['deaths_used']} 次"
        )
    if abs(sol_target["total_time_minutes"] - 20.0) > 1e-6:
        errors.append(f"贴近 4 次目标耗时异常：{sol_target['total_time_minutes']}")

    # 11) 4 次必超时则退 3 次：59 层打 2 次需 20 分钟，上限 18 分钟只能安排 3 次
    mixed_opts = {
        56: layer_option_rows(1_000.0, 100.0, 1_000.0, 100),
        57: layer_option_rows(1_000.0, 100.0, 1_000.0, 100),
        58: layer_option_rows(1_000.0, 100.0, 1_000.0, 100),
        59: layer_option_rows(1_000.0, 10.0, 600.0, 100),
    }
    sol_fallback = solve_week(
        mixed_opts, 100, 5, max_total_minutes=18, target_deaths=4
    )
    if sol_fallback["top_layer"] != 59 or abs(sol_fallback["deaths_used"] - 3.0) > 1e-9:
        errors.append(
            f"时间约束回退 3 次异常：{sol_fallback['top_layer']} 层 / "
            f"{sol_fallback['deaths_used']} 次"
        )

    # 12) 预留最后进场时间：上限 20 分钟时 4 次可行；预留 2.5 分钟后只剩 17.5 分钟
    sol_room = solve_week(mixed_opts, 100, 5, max_total_minutes=20, target_deaths=4)
    if abs(sol_room["deaths_used"] - 4.0) > 1e-9:
        errors.append(f"无预留时应安排 4 次，实际 {sol_room['deaths_used']}")
    sol_reserve = solve_week(
        mixed_opts, 100, 5, max_total_minutes=20, target_deaths=4, reserve_minutes=2.5
    )
    if abs(sol_reserve["deaths_used"] - 3.0) > 1e-9:
        errors.append(f"预留后应回退 3 次，实际 {sol_reserve['deaths_used']}")
    sol_validate = solve_week(
        mixed_opts, 100, 5, max_total_minutes=20, target_deaths=4,
        reserve_minutes=2.5, reserve_mode="validate_only",
    )
    if abs(sol_validate["deaths_used"] - 4.0) > 1e-9:
        errors.append(f"预留仅校验时应保留 4 次，实际 {sol_validate['deaths_used']}")

    if errors:
        _print({"selftest": "FAILED", "errors": errors})
        return 1
    _print({"selftest": "OK"})
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="符数推断 CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("check", help="数据体检")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("seed", help="写入 S17 delta、属性回填、Boss 匹配")
    p.set_defaults(func=cmd_seed)

    p = sub.add_parser("backtest", help="walk-forward 回测")
    p.add_argument("--high-cost-mode", choices=["prefer_attempts", "prefer_talisman"], default=None)
    p.add_argument("--level-scheme", choices=["legacy", "multi_tier"], default=None)
    p.add_argument("--fold-top2", action="store_true", help="legacy 方案下启用 3×top2 折算（默认关）")
    p.add_argument("--min-samples", type=int, default=8, help="同等级最小样本数，默认 8")
    p.add_argument("--level-window", type=int, default=1,
                   help="分值制样本池窗口（目标档 ±N，0=严格同档），默认 1")
    p.add_argument("--compare-levels", action="store_true",
                   help="A 严格同档 / B ±1 档 / C 旧方案 三套对比")
    p.add_argument("--compare-objectives", action="store_true",
                   help="对比新目标（贴近 4 次失败）与旧目标（耗时优先）")
    p.add_argument("--compare-time-models", action="store_true",
                   help="A high_layer_start=56 / B =60 / C =60 且预留仅校验")
    p.add_argument("--objective", choices=["deaths_target", "legacy"], default="deaths_target",
                   help="目标函数：deaths_target=贴近 4 次失败（默认）；legacy=旧目标")
    p.set_defaults(func=cmd_backtest)

    p = sub.add_parser("forecast", help="对指定轮次做推断")
    p.add_argument("--round-id", type=int, default=None)
    p.add_argument("--element", type=str, default=None, help="覆盖本周属性")
    p.add_argument("--participants", type=int, default=None)
    p.add_argument("--talismans", type=int, default=None)
    p.add_argument("--failures", type=float, default=None)
    p.add_argument("--high-cost-mode", choices=["prefer_attempts", "prefer_talisman"], default=None)
    p.add_argument("--objective", choices=["deaths_target", "legacy"], default="deaths_target",
                   help="deaths_target=贴近 4 次失败（默认）；legacy=旧目标")
    p.add_argument("--no-persist", action="store_true")
    p.set_defaults(func=cmd_forecast)

    p = sub.add_parser("outcome", help="重算某轮实际结果快照")
    p.add_argument("--round-id", type=int, required=True)
    p.add_argument("--no-persist", action="store_true")
    p.set_defaults(func=cmd_outcome)

    p = sub.add_parser("selftest", help="公式与 DP 自检")
    p.set_defaults(func=cmd_selftest)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    db = SessionLocal()
    try:
        return args.func(db, args)
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
