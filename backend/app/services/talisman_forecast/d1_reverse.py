"""从历史「周 × 层」反推满员一次伤害 D1。

口径（docs/talisman_forecast_agent_design.md 3.2）：
- H、T、R 统一使用原始值；remaining_hp 是「万」，R_raw = remaining_hp * 10000；
- R > 0：D1 = max(0, (H - R - q*T) / a)
- R = 0：B = max(0, H - q*T)，按次数给区间，点估计取中点
- 人数归一：D1_per100 = D1 * 100 / N_history
- 跨赛季强度修正不在这里做，留给 sample_selection 按目标赛季 delta 处理。
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from sqlalchemy.orm import Session

from app.models.abyss_result import AbyssResult
from app.models.abyss_round import AbyssRound
from app.models.round_layer_info import RoundLayerInfo
from app.models.season import Season
from app.models.talisman_loss import TalismanLoss
from app.services import layer_config_service
from app.services.talisman_forecast.constants import LAYERS

VALID_TIMES = (1.0, 1.5, 2.0)


def _as_date(value) -> date | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def get_round_sequences(db: Session) -> dict[int, dict]:
    """每个轮次在所属赛季内的序号（按 round_date、id 升序，从 1 开始）。"""
    rounds = (
        db.query(AbyssRound)
        .order_by(AbyssRound.season_id.asc(), AbyssRound.round_date.asc(), AbyssRound.id.asc())
        .all()
    )
    season_codes = {s.id: s.season_code for s in db.query(Season).all()}
    out: dict[int, dict] = {}
    counter: dict[int, int] = defaultdict(int)
    for rnd in rounds:
        counter[rnd.season_id] += 1
        out[rnd.id] = {
            "round_id": rnd.id,
            "season_id": rnd.season_id,
            "season_code": season_codes.get(rnd.season_id),
            "seq": counter[rnd.season_id],
            "round_date": _as_date(rnd.round_date),
            "week_key": rnd.week_key,
            "element": rnd.element,
            "attribute_canonical": rnd.attribute_canonical,
            "attribute_level": rnd.attribute_level,
        }
    return out


def _participant_count(db: Session, round_id: int, loss_rows: int) -> int:
    n = db.query(AbyssResult).filter(AbyssResult.round_id == round_id).count()
    if n > 0:
        return n
    if loss_rows > 0:
        return loss_rows
    return 100


def _talisman_counts(db: Session, round_id: int) -> tuple[dict[int, int], int]:
    counts: dict[int, int] = defaultdict(int)
    rows = db.query(TalismanLoss).filter(TalismanLoss.round_id == round_id).all()
    for row in rows:
        counts[int(row.lost_layer or 0)] += 1
    return counts, len(rows)


def _interval_r0(H: float, T: float, q: int, a: float) -> dict:
    B = max(0.0, H - q * T)
    if a == 1.0:
        low, high = B, H
    elif a == 1.5:
        low, high = B / 1.5, B
    else:
        low, high = B / 2.0, B / 1.5
    return {"d1_low": low, "d1_high": high, "d1_mid": (low + high) / 2.0, "b": B}


def reverse_round_samples(db: Session, round_id: int, seq_map: dict[int, dict] | None = None) -> dict:
    """反推某一轮逐层 D1（已按 100 人归一）。

    返回 {"round": {...}, "samples": [...], "anomalies": [...]}。
    """
    rnd = db.get(AbyssRound, round_id)
    if rnd is None:
        raise ValueError(f"轮次 {round_id} 不存在")
    seq_map = seq_map or get_round_sequences(db)
    meta = seq_map.get(round_id, {})
    cfg_map = layer_config_service.get_effective_configs(db, round_id)
    infos = {
        int(i.layer): i
        for i in db.query(RoundLayerInfo).filter(RoundLayerInfo.round_id == round_id).all()
    }
    loss_counts, loss_rows = _talisman_counts(db, round_id)
    n_history = _participant_count(db, round_id, loss_rows)
    norm = 100.0 / n_history if n_history > 0 else 1.0

    samples: list[dict] = []
    anomalies: list[dict] = []

    def _anomaly(layer: int | None, reason: str, **extra):
        anomalies.append({
            "round_id": round_id,
            "week_key": rnd.week_key,
            "season_code": meta.get("season_code"),
            "layer": layer,
            "reason": reason,
            **extra,
        })

    for layer in LAYERS:
        info = infos.get(layer)
        if info is None:
            continue
        try:
            a = float(info.times or 0)
        except (TypeError, ValueError):
            a = 0.0
        if a <= 0:
            continue
        if a not in VALID_TIMES:
            _anomaly(layer, "times 不是 1/1.5/2", times=a)
            continue

        cfg = cfg_map.get(layer) or {}
        H = float(cfg.get("boss_hp") or 0)
        T = float(cfg.get("talisman_damage") or 0)
        if H <= 0 or T <= 0:
            _anomaly(layer, "缺少有效层配置（boss_hp/talisman_damage）", boss_hp=H, talisman_damage=T)
            continue

        try:
            R_wan = float(info.remaining_hp or 0)
        except (TypeError, ValueError):
            R_wan = 0.0
        if R_wan < 0:
            _anomaly(layer, "remaining_hp 为负", remaining_hp_wan=R_wan)
            continue
        R = R_wan * 10000.0
        if R > H:
            _anomaly(layer, "remaining_hp 大于 boss_hp", remaining_hp_wan=R_wan, boss_hp=H)
            continue

        q = int(loss_counts.get(layer, 0))
        if R > 0:
            raw = (H - R - q * T) / a
            if raw <= 0:
                _anomaly(
                    layer, "反推 D1 <= 0", times=a, talismans=q,
                    remaining_hp_wan=R_wan, boss_hp=H, talisman_damage=T,
                )
                continue
            low = mid = high = raw
            case = "R>0"
        else:
            interval = _interval_r0(H, T, q, a)
            if interval["b"] <= 0:
                _anomaly(
                    layer, "符伤害已超过血量，D1 下界为 0，区间无信息",
                    times=a, talismans=q, boss_hp=H, talisman_damage=T,
                )
                continue
            low, mid, high = interval["d1_low"], interval["d1_mid"], interval["d1_high"]
            case = "R=0"

        samples.append({
            "round_id": round_id,
            "week_key": rnd.week_key,
            "season_id": rnd.season_id,
            "season_code": meta.get("season_code"),
            "round_date": str(meta.get("round_date") or rnd.round_date),
            "seq": meta.get("seq"),
            "attribute_canonical": rnd.attribute_canonical or rnd.element,
            "attribute_level": rnd.attribute_level,
            "layer": layer,
            "boss_hp": H,
            "talisman_damage": T,
            "times": a,
            "talismans": q,
            "remaining_hp_wan": R_wan,
            "remaining_hp_raw": R,
            "participant_count": n_history,
            "case": case,
            "d1_mid": mid * norm,
            "d1_low": low * norm,
            "d1_high": high * norm,
            "d1_ratio": (mid * norm) / H if H > 0 else None,
        })

    # 有丢符但没有任何次数字段，无法反推，明确记录
    for layer, count in loss_counts.items():
        if layer <= 0:
            continue
        if layer in infos and float(infos[layer].times or 0) > 0:
            continue
        _anomaly(layer, "该层有丢符记录但缺少 times，无法反推", talismans=count)

    return {
        "round": {
            "round_id": round_id,
            "week_key": rnd.week_key,
            "season_id": rnd.season_id,
            "season_code": meta.get("season_code"),
            "round_date": str(meta.get("round_date") or rnd.round_date),
            "seq": meta.get("seq"),
            "attribute_canonical": rnd.attribute_canonical or rnd.element,
            "attribute_level": rnd.attribute_level,
            "participant_count": n_history,
        },
        "samples": samples,
        "anomalies": anomalies,
    }


def reverse_all_samples(db: Session) -> dict:
    """反推所有轮次，返回合并后的样本池与异常清单。"""
    seq_map = get_round_sequences(db)
    rounds = (
        db.query(AbyssRound)
        .order_by(AbyssRound.round_date.asc(), AbyssRound.id.asc())
        .all()
    )
    samples: list[dict] = []
    anomalies: list[dict] = []
    per_round: list[dict] = []
    for rnd in rounds:
        result = reverse_round_samples(db, rnd.id, seq_map=seq_map)
        samples.extend(result["samples"])
        anomalies.extend(result["anomalies"])
        per_round.append({
            "round_id": rnd.id,
            "week_key": rnd.week_key,
            "season_code": result["round"]["season_code"],
            "seq": result["round"]["seq"],
            "round_date": result["round"]["round_date"],
            "participant_count": result["round"]["participant_count"],
            "sample_count": len(result["samples"]),
            "anomaly_count": len(result["anomalies"]),
        })
    return {"samples": samples, "anomalies": anomalies, "rounds": per_round, "seq_map": seq_map}
