"""参照样本筛选、分层聚合、收缩与置信度。

按 docs/talisman_forecast_agent_design.md 1.2 / 3.3 / 3.4 / 5.2：
- 五级参照桶：当前赛季同属性 -> 当前赛季同等级 -> 其他赛季同属性 ->
  其他赛季同等级 -> 全局兜底；
- 每赛季前 3 轮不参与参考；
- 权重 = exp(-Δweeks/12) × match_weight；
- 跨赛季样本乘 (1 + 目标赛季 delta)；
- 加权中位数聚合，n_eff >= 4 停止加桶；
- 小样本收缩 k=5；同层无样本时按相邻层 / 全局比例退化。
"""
from __future__ import annotations

import math
from datetime import date

from app.services.talisman_forecast.constants import (
    DECAY,
    FIRST_N_ROUNDS_EXCLUDED,
    MATCH_WEIGHT,
    N_EFF_STOP,
    SHRINK_K,
    TIME_DECAY_WEEKS,
)
from app.services.talisman_forecast.attributes import attribute_components, tier_rank_map

# (桶标识, 权重键, 退化级别)
BUCKETS = [
    ("current_season_same_attr", "same_season_same_attr", "L0"),
    ("current_season_same_level", "same_season_same_level", "L1"),
    ("other_season_same_attr", "other_season_same_attr", "L2"),
    ("other_season_same_level", "other_season_same_level", "L3"),
    ("global", "global", "L5"),
]


def _sample_date(sample: dict) -> date | None:
    raw = sample.get("round_date")
    if not raw:
        return None
    try:
        return date.fromisoformat(str(raw)[:10])
    except ValueError:
        return None


def _weighted_median(pairs: list[tuple[float, float]]) -> float | None:
    pairs = [(float(v), float(w)) for v, w in pairs if w > 0 and v is not None]
    if not pairs:
        return None
    pairs.sort(key=lambda x: x[0])
    total = sum(w for _, w in pairs)
    if total <= 0:
        return None
    acc = 0.0
    for value, weight in pairs:
        acc += weight
        if acc >= total / 2.0:
            return value
    return pairs[-1][0]


def _weighted_stats(pairs: list[tuple[float, float]]) -> tuple[float | None, float | None, float]:
    pairs = [(float(v), float(w)) for v, w in pairs if w > 0 and v is not None]
    if not pairs:
        return None, None, 0.0
    total = sum(w for _, w in pairs)
    mean = sum(v * w for v, w in pairs) / total
    var = sum(w * (v - mean) ** 2 for v, w in pairs) / total
    n_eff = (total ** 2) / sum(w * w for _, w in pairs)
    return mean, math.sqrt(var), n_eff


class _Context:
    def __init__(
        self,
        target_id: int,
        target_date: date | None,
        target_season_id: int,
        attribute: str | None,
        level: str | None,
        delta: float,
        configs: dict[int, dict],
        infos: dict[int, dict],
        samples: list[dict],
        first_n_excluded: int = FIRST_N_ROUNDS_EXCLUDED,
        tier_config: dict | None = None,
    ):
        self.target_id = target_id
        self.target_date = target_date
        self.target_season_id = target_season_id
        self.attribute = attribute if attribute and attribute != "other" else None
        self.attribute_set = attribute_components(self.attribute)
        self.level = level if level and level not in ("other", "D") else None
        self.delta = float(delta or 0.0)
        self.configs = configs
        self.infos = infos
        self.first_n_excluded = int(first_n_excluded)
        self.tier_config = tier_config or {}
        self.min_samples = int(self.tier_config.get("min_samples_per_tier") or 0)
        self.level_ranks = tier_rank_map(self.tier_config)
        self.eligible = self._build_eligible(samples)
        (
            self.level_window,
            self.level_relax_steps,
            self.same_level_sample_count,
            self.level_sample_count,
            self.level_window_width,
            self.level_window_default,
            self.level_window_extended,
        ) = self._resolve_level_window()

    def _levels_within(self, target_rank: int, width: int) -> set[str]:
        return {
            name for name, rank in self.level_ranks.items()
            if abs(rank - target_rank) <= width
        }

    def _window_count(self, window: set[str]) -> int:
        return sum(1 for s in self.eligible if s.get("attribute_level") in window)

    def _resolve_level_window(self) -> tuple[set[str] | None, int, int, int, int, int, bool]:
        """确定样本池等级窗口，再用于整周所有层。

        分值制默认纳入目标档 ±level_window_default 档；若池内样本仍少于
        min_samples_per_tier，再按 rank 逐档继续放宽（第二层）。
        legacy 只有 top1/top2/other，窗口恒为 0（严格同档）。

        返回 (允许的等级集合, 额外放宽档数, 同档样本数, 池内样本数,
              实际窗口宽度, 默认窗口宽度, 是否发生额外放宽)。
        """
        if not self.level:
            return None, 0, 0, 0, 0, 0, False
        same_count = sum(
            1 for s in self.eligible if s.get("attribute_level") == self.level
        )
        scheme = str(self.tier_config.get("level_scheme") or "legacy")
        if scheme != "multi_tier":
            return {self.level}, 0, same_count, same_count, 0, 0, False
        target_rank = self.level_ranks.get(self.level)
        if target_rank is None:
            return {self.level}, 0, same_count, same_count, 0, 0, False

        default_width = max(0, int(self.tier_config.get("level_window_default") or 0))
        window = self._levels_within(target_rank, default_width)
        count = self._window_count(window)
        width = default_width
        steps = 0
        if self.min_samples > 0 and count < self.min_samples:
            max_width = max(abs(rank - target_rank) for rank in self.level_ranks.values())
            for k in range(1, max_width - default_width + 1):
                width = default_width + k
                window = self._levels_within(target_rank, width)
                count = self._window_count(window)
                steps = k
                if count >= self.min_samples:
                    break
        return window, steps, same_count, count, width, default_width, steps > 0

    def _build_eligible(self, samples: list[dict]) -> list[dict]:
        out = []
        for s in samples:
            if s.get("seq") is None or int(s["seq"]) <= self.first_n_excluded:
                continue
            d = _sample_date(s)
            if d is None:
                continue
            if self.target_date is not None and (d, int(s["round_id"])) >= (self.target_date, self.target_id):
                continue
            if not s.get("boss_hp") or not s.get("talisman_damage"):
                continue
            out.append(s)
        return out

    def weight(self, sample: dict, match_weight: float) -> float:
        d = _sample_date(sample)
        weeks = 0.0
        if self.target_date is not None and d is not None:
            weeks = max(0.0, (self.target_date - d).days / 7.0)
        return math.exp(-weeks / TIME_DECAY_WEEKS) * match_weight

    def adjust(self, sample: dict, kind: str) -> float:
        value = float(sample.get(f"d1_{kind}") or 0.0)
        if int(sample["season_id"]) != self.target_season_id:
            value *= (1.0 + self.delta)
        return value


def _bucket_samples(
    ctx: _Context,
    layer: int,
    level_window: set[str] | None = None,
) -> list[tuple[str, str, list[dict]]]:
    """返回 [(match_weight_key, fallback_level, samples)]，五级互不重复。

    level_window 非空时，只保留等级落在窗口内的候选样本；放宽由 rank 距离决定。
    """
    b1, b2, b3, b4 = [], [], [], []
    used_rounds: set[int] = set()
    for s in ctx.eligible:
        if int(s["layer"]) != layer:
            continue
        if level_window is not None and s.get("attribute_level") not in level_window:
            continue
        rid = int(s["round_id"])
        same_season = int(s["season_id"]) == ctx.target_season_id
        same_attr = bool(ctx.attribute_set & attribute_components(s.get("attribute_canonical")))
        same_level = bool(ctx.level) and s.get("attribute_level") == ctx.level
        if same_season and same_attr:
            b1.append(s)
            used_rounds.add(rid)
        elif same_season and same_level:
            b2.append(s)
            used_rounds.add(rid)
        elif (not same_season) and same_attr:
            b3.append(s)
            used_rounds.add(rid)
        elif (not same_season) and same_level:
            b4.append(s)
            used_rounds.add(rid)
    b5 = [
        s for s in ctx.eligible
        if int(s["layer"]) == layer
        and int(s["round_id"]) not in used_rounds
        and (level_window is None or s.get("attribute_level") in level_window)
    ]
    buckets = [b1, b2, b3, b4, b5]
    return [
        (BUCKETS[i][1], BUCKETS[i][2], buckets[i])
        for i in range(5)
    ]


def _layer_prior(ctx: _Context, layer: int, kind: str) -> tuple[float | None, str | None]:
    """同层全属性 -> 相邻层比例 -> 全局同层 -> 全局全层比例 -> r=0.5。"""
    cfg = ctx.configs.get(layer) or {}
    H_target = float(cfg.get("boss_hp") or 0)

    same_layer = [s for s in ctx.eligible if int(s["layer"]) == layer]
    if same_layer:
        value = _weighted_median([
            (ctx.adjust(s, kind), ctx.weight(s, 1.0)) for s in same_layer
        ])
        if value and value > 0:
            return value, "same_layer_all_attr"

    for pred in (
        lambda s: bool(ctx.attribute_set & attribute_components(s.get("attribute_canonical"))),
        lambda s: bool(ctx.level) and s.get("attribute_level") == ctx.level,
        lambda s: True,
    ):
        neighbor = [
            s for s in ctx.eligible
            if 0 < abs(int(s["layer"]) - layer) <= 2 and pred(s)
        ]
        if not neighbor:
            continue
        pairs = []
        for s in neighbor:
            ratio = ctx.adjust(s, kind) / float(s["boss_hp"])
            dl = abs(int(s["layer"]) - layer)
            value = ratio * H_target * (DECAY ** dl)
            if value > 0:
                pairs.append((value, ctx.weight(s, 1.0)))
        value = _weighted_median(pairs)
        if value and value > 0:
            return value, "neighbor_layer"

    pairs = []
    for s in ctx.eligible:
        ratio = ctx.adjust(s, kind) / float(s["boss_hp"])
        value = ratio * H_target
        if value > 0:
            pairs.append((value, ctx.weight(s, 1.0)))
    value = _weighted_median(pairs)
    if value and value > 0:
        return value, "global_layer_ratio"

    if H_target > 0:
        return 0.5 * H_target, "half_hp"
    return None, None


def _confidence(
    n_eff: float,
    cv: float,
    completeness: float,
    cross_layer: bool,
    pure_prior: bool,
) -> tuple[str, float]:
    score = (
        0.40 * min(1.0, n_eff / 8.0)
        + 0.25 * max(0.0, 1.0 - cv / 0.4)
        + 0.20 * completeness
        + 0.15 * (0.0 if cross_layer else 1.0)
    )
    if pure_prior or n_eff < 2:
        return "low", round(score, 4)
    if n_eff >= 8 and cv <= 0.25 and not cross_layer:
        return "high", round(score, 4)
    if n_eff >= 4 and cv <= 0.4:
        return "medium", round(score, 4)
    return "low", round(score, 4)


def estimate_layers(
    db,
    target_id: int,
    target_date: date | None,
    target_season_id: int,
    attribute_canonical: str | None,
    attribute_level: str | None,
    strength_delta: float,
    samples_pool: list[dict],
    configs: dict[int, dict],
    infos: dict[int, dict],
    layers: list[int],
    first_n_excluded: int = FIRST_N_ROUNDS_EXCLUDED,
    tier_config: dict | None = None,
) -> dict[int, dict]:
    ctx = _Context(
        target_id=target_id,
        target_date=target_date,
        target_season_id=target_season_id,
        attribute=attribute_canonical,
        level=attribute_level,
        delta=strength_delta,
        configs=configs,
        infos=infos,
        samples=samples_pool,
        first_n_excluded=first_n_excluded,
        tier_config=tier_config,
    )

    results: dict[int, dict] = {}
    for layer in layers:
        selected: list[tuple[dict, float]] = []
        fallback_level = None
        matched_bucket = None
        level_window = ctx.level_window
        relax_steps = ctx.level_relax_steps
        same_level_count = ctx.same_level_sample_count
        level_count = ctx.level_sample_count
        window_width = ctx.level_window_width
        window_default = ctx.level_window_default
        window_extended = ctx.level_window_extended
        for match_key, tag, bucket in _bucket_samples(ctx, layer, level_window):
            mw = MATCH_WEIGHT[match_key]
            selected.extend((s, ctx.weight(s, mw)) for s in bucket)
            if not selected:
                continue
            _, _, n_eff_now = _weighted_stats([
                (ctx.adjust(s, "mid"), w) for s, w in selected
            ])
            fallback_level = tag
            matched_bucket = match_key
            if n_eff_now >= N_EFF_STOP:
                break

        pairs_mid = [(ctx.adjust(s, "mid"), w) for s, w in selected]
        sample_mid = _weighted_median(pairs_mid)
        mean, std, n_eff = _weighted_stats(pairs_mid)
        cv = 0.0
        if mean and mean > 0:
            cv = (std or 0.0) / mean

        if not selected or not sample_mid or sample_mid <= 0:
            prior_values = {}
            prior_kinds = {}
            for kind in ("low", "mid", "high"):
                value, pk = _layer_prior(ctx, layer, kind)
                prior_values[kind] = value or 0.0
                prior_kinds[kind] = pk
            prior_kind = prior_kinds.get("mid")
            d1_low = prior_values["low"]
            d1_mid = prior_values["mid"]
            d1_high = prior_values["high"]
            n_eff = 0.0
            cv = 0.0
            if prior_kind == "neighbor_layer":
                fallback_level = "L4"
            elif prior_kind == "same_layer_all_attr":
                fallback_level = "L5"
            else:
                fallback_level = "L6"
            cross_layer = fallback_level in ("L4", "L6")
            pure_prior = True
        else:
            prior_values = {}
            prior_kinds = {}
            for kind in ("low", "mid", "high"):
                value, pk = _layer_prior(ctx, layer, kind)
                prior_values[kind] = value or 0.0
                prior_kinds[kind] = pk
            prior_kind = prior_kinds.get("mid")
            shrunk = {}
            for kind in ("low", "mid", "high"):
                base = _weighted_median([
                    (ctx.adjust(s, kind), w) for s, w in selected
                ]) or 0.0
                prior = prior_values[kind] if prior_values[kind] > 0 else base
                shrunk[kind] = (n_eff * base + SHRINK_K * prior) / (n_eff + SHRINK_K)
            d1_low, d1_mid, d1_high = shrunk["low"], shrunk["mid"], shrunk["high"]
            cross_layer = fallback_level in ("L4", "L6")
            pure_prior = False

        d1_low = max(0.0, min(d1_low, d1_mid))
        d1_high = max(d1_high, d1_mid)

        info = ctx.infos.get(layer) or {}
        cfg = ctx.configs.get(layer) or {}
        completeness = (
            (1.0 if (cfg.get("boss_hp") or 0) > 0 else 0.0)
            + (1.0 if (cfg.get("talisman_damage") or 0) > 0 else 0.0)
            + (1.0 if info.get("boss_name") else 0.0)
        ) / 3.0

        confidence, confidence_score = _confidence(
            n_eff, cv, completeness, cross_layer, pure_prior
        )

        round_ids = sorted({int(s["round_id"]) for s, _ in selected})
        similar = []
        for s, w in selected:
            similar.append({
                "round_id": s["round_id"],
                "week_key": s.get("week_key"),
                "season_code": s.get("season_code"),
                "layer": s["layer"],
                "times": s.get("times"),
                "weight": round(w, 4),
                "d1_mid": round(ctx.adjust(s, "mid"), 2),
                "source": s.get("case"),
            })
        similar.sort(key=lambda x: -x["weight"])

        results[layer] = {
            "layer": layer,
            "boss_hp": cfg.get("boss_hp") or 0,
            "talisman_damage": cfg.get("talisman_damage") or 0,
            "boss_name": info.get("boss_name"),
            "d1_mid": d1_mid,
            "d1_low": d1_low,
            "d1_high": d1_high,
            "d1_ratio": (d1_mid / cfg["boss_hp"]) if cfg.get("boss_hp") else None,
            "n_eff": round(n_eff, 4),
            "cv": round(cv, 4),
            "sample_count": len(selected),
            "matched_rounds": len(round_ids),
            "matched_round_ids": round_ids,
            "fallback_level": fallback_level,
            "matched_bucket": matched_bucket,
            "level_used": sorted({
                s.get("attribute_level") for s, _ in selected if s.get("attribute_level")
            }),
            "level_relax_steps": relax_steps,
            "level_window": window_width,
            "level_window_default": window_default,
            "level_window_extended": window_extended,
            "same_level_sample_count": same_level_count,
            "level_sample_count": level_count,
            "prior_kind": prior_kind,
            "cross_layer": cross_layer,
            "pure_prior": pure_prior,
            "confidence": confidence,
            "confidence_score": confidence_score,
            "similar_rounds": similar[:20],
        }
    return results
