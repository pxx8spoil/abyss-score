"""按轮次解析层配置（Boss 血量 + 丢符伤害比例）。

规则：
1. 本轮的显式配置（round_layer_configs）优先；
2. 本轮没有配置时，沿用同赛季上一轮的有效配置；
3. 赛季首轮或没有任何配置时，使用 talisman_damage_chart 的全局默认值。
这样比例可以按周演进，且修改某一轮的配置不会回溯影响其他历史轮次。
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.abyss_round import AbyssRound
from app.models.round_layer_config import RoundLayerConfig
from app.models.talisman_damage_chart import TalismanDamageChart

# 丢符统计涉及的层：0 表示未丢符，56-75 为深渊层
CONFIG_LAYERS = [0] + list(range(settings.ABYSS_LAYER_MIN, settings.ABYSS_LAYER_MAX + 1))


def _row_to_cfg(row) -> dict:
    # TalismanDamageChart 用 hp，RoundLayerConfig 用 boss_hp
    hp = row.boss_hp if hasattr(row, "boss_hp") else row.hp
    return {
        "layer": row.layer,
        "boss_hp": hp,
        "damage_ratio": row.damage_ratio,
        "talisman_damage": row.talisman_damage,
    }


def get_global_configs(db: Session) -> dict[int, dict]:
    """全局默认配置（talisman_damage_chart）。"""
    return {r.layer: _row_to_cfg(r) for r in db.query(TalismanDamageChart).all()}


def get_effective_configs(db: Session, round_id: int) -> dict[int, dict]:
    """返回某轮实际生效的层配置：{layer: {boss_hp, damage_ratio, talisman_damage}}。"""
    effective = dict(get_global_configs(db))
    rnd = db.get(AbyssRound, round_id)
    if rnd is None:
        return effective

    # 同赛季中不晚于该轮的轮次，按时间顺序叠加显式配置
    rounds = (
        db.query(AbyssRound)
        .filter(
            AbyssRound.season_id == rnd.season_id,
            AbyssRound.round_date <= rnd.round_date,
        )
        .order_by(AbyssRound.round_date.asc(), AbyssRound.id.asc())
        .all()
    )
    if not rounds:
        rounds = [rnd]

    round_ids = [r.id for r in rounds]
    rows = db.query(RoundLayerConfig).filter(RoundLayerConfig.round_id.in_(round_ids)).all()
    rows_by_round: dict[int, list[RoundLayerConfig]] = {}
    for row in rows:
        rows_by_round.setdefault(row.round_id, []).append(row)

    for r in rounds:
        if r.id in rows_by_round:
            effective = dict(effective)
            for row in rows_by_round[r.id]:
                effective[row.layer] = _row_to_cfg(row)
        if r.id == round_id:
            break
    return effective


def freeze_effective_configs(db: Session, round_id: int) -> bool:
    """把某轮当前生效的配置固化成显式快照。

    成绩一旦算出，该轮配置即被冻结：之后再改前面轮次的比例，
    不会悄悄改变这轮已有成绩。需要调整时，在界面上明确勾选该轮再保存。
    """
    has_config = (
        db.query(RoundLayerConfig).filter(RoundLayerConfig.round_id == round_id).first()
    )
    if has_config is not None:
        return False
    cfg = get_effective_configs(db, round_id)
    for layer, c in cfg.items():
        if layer not in CONFIG_LAYERS:
            continue
        db.add(RoundLayerConfig(
            round_id=round_id,
            layer=layer,
            boss_hp=c["boss_hp"],
            damage_ratio=c["damage_ratio"],
            talisman_damage=c["talisman_damage"],
        ))
    db.flush()
    return True


def save_round_configs(db: Session, round_ids: list[int], layers: list[dict]) -> dict:
    """把同一份层配置写入所选的每个轮次（显式快照）。

    layers: [{layer, boss_hp_wan, damage_ratio}]
    只写入选中的轮次，未选中的历史轮次配置与成绩保持不变。
    """
    if not round_ids:
        raise ValueError("请至少选择一个生效轮次")
    rounds = db.query(AbyssRound).filter(AbyssRound.id.in_(round_ids)).all()
    found = {r.id for r in rounds}
    missing = [rid for rid in round_ids if rid not in found]
    if missing:
        raise ValueError(f"轮次不存在：{missing}")

    saved = 0
    for round_id in found:
        for item in layers:
            layer = int(item["layer"])
            if layer not in CONFIG_LAYERS:
                continue
            hp = int(item.get("boss_hp_wan") or 0) * 10000
            try:
                ratio = float(item.get("damage_ratio", 0))
            except (TypeError, ValueError):
                ratio = 0
            row = db.query(RoundLayerConfig).filter_by(round_id=round_id, layer=layer).first()
            if row is None:
                row = RoundLayerConfig(round_id=round_id, layer=layer)
                db.add(row)
            row.boss_hp = hp
            row.damage_ratio = ratio
            row.talisman_damage = int(hp * ratio) if hp and ratio else 0
            saved += 1
    db.commit()
    return {"saved": saved, "round_ids": sorted(found)}
