"""按轮次解析层配置（Boss 血量 + 丢符伤害比例）。

规则：
1. 本轮的显式配置（round_layer_configs）优先；
2. 本轮没有配置时，沿用同赛季上一轮的有效配置；
3. 赛季首轮或没有任何配置时，使用 talisman_damage_chart 的全局默认值。
这样比例可以按周演进，且修改某一轮的配置不会回溯影响其他历史轮次。
"""
from __future__ import annotations

from sqlalchemy import select, update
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


def execute_guarded_update(
    db: Session,
    stmt,
    expected_max_rows: int = 1,
    label: str = "血量更新",
) -> int:
    """执行更新语句并校验影响行数，超过预期立即回滚。"""
    result = db.execute(stmt.execution_options(synchronize_session=False))
    if result.rowcount > expected_max_rows:
        db.rollback()
        raise ValueError(
            f"{label}影响行数异常：最多允许 {expected_max_rows} 行，"
            f"实际 {result.rowcount} 行，已回滚"
        )
    return result.rowcount


def guarded_layer_update(
    db: Session,
    season_id: int,
    round_id: int,
    layer: int,
    values: dict,
) -> int:
    """按 (赛季, 轮次, 层) 更新一行血量配置，并校验影响行数。

    - 更新语句额外通过子查询限定 round 必须属于目标赛季，避免跨赛季 UPDATE；
    - 更新前要求目标 (round_id, layer) 恰好存在 1 行；
    - 若 UPDATE 返回 rowcount > 1，立即回滚并报错。
    """
    matched = (
        db.query(RoundLayerConfig)
        .filter(
            RoundLayerConfig.round_id == round_id,
            RoundLayerConfig.layer == layer,
        )
        .count()
    )
    if matched != 1:
        db.rollback()
        raise ValueError(
            f"血量更新行数异常：目标轮次 {round_id} 第 {layer} 层期望 1 行，实际 {matched} 行，已回滚"
        )

    season_round_ids = select(AbyssRound.id).where(
        AbyssRound.season_id == int(season_id)
    )
    stmt = (
        update(RoundLayerConfig)
        .where(
            RoundLayerConfig.round_id == round_id,
            RoundLayerConfig.layer == layer,
            RoundLayerConfig.round_id.in_(season_round_ids),
        )
        .values(**values)
    )
    return execute_guarded_update(db, stmt, expected_max_rows=1)


def save_round_configs(
    db: Session,
    season_id: int | None,
    round_ids: list[int],
    layers: list[dict],
    confirm_historical_edit: bool = False,
    operator: str | None = None,
    source_ip: str | None = None,
) -> dict:
    """把同一份层配置写入目标赛季所选的每个轮次（显式快照）。

    - season_id 必填：缺失直接 400，禁止不区分赛季的全表写入；
    - round_ids 必须全部属于该赛季，混入其他赛季直接拒绝；
    - 已结算锁定轮次必须传 confirm_historical_edit=true，并写审计日志；
    - 每行更新都校验影响行数，异常立即回滚。
    """
    if season_id is None:
        raise ValueError("缺少 season_id，禁止跨赛季写入 Boss 血量")
    if not round_ids:
        raise ValueError("请至少选择一个生效轮次")

    season_id = int(season_id)
    unique_round_ids = sorted({int(r) for r in round_ids})
    rounds = (
        db.query(AbyssRound)
        .filter(
            AbyssRound.id.in_(unique_round_ids),
            AbyssRound.season_id == season_id,
        )
        .all()
    )
    found = {r.id for r in rounds}
    missing = [rid for rid in unique_round_ids if rid not in found]
    if missing:
        raise ValueError(f"轮次不属于赛季 {season_id} 或不存在：{missing}")

    from app.services import round_snapshot_service
    locked_rounds = [r for r in rounds if round_snapshot_service.is_locked(r)]
    if locked_rounds and not confirm_historical_edit:
        raise ValueError(round_snapshot_service.LOCKED_MESSAGE)

    valid_layers: list[dict] = []
    for item in layers:
        layer = int(item["layer"])
        if layer not in CONFIG_LAYERS:
            continue
        hp = int(item.get("boss_hp_wan") or 0) * 10000
        try:
            ratio = float(item.get("damage_ratio", 0))
        except (TypeError, ValueError):
            ratio = 0
        valid_layers.append({
            "layer": layer,
            "boss_hp": hp,
            "damage_ratio": ratio,
            "talisman_damage": int(hp * ratio) if hp and ratio else 0,
        })
    if not valid_layers:
        raise ValueError("没有可保存的层")

    expected_ops = len(rounds) * len(valid_layers)
    ops = 0
    inserted = 0
    updated = 0
    changes_by_round: dict[int, list[dict]] = {}
    request_by_round: dict[int, dict[str, dict]] = {}

    for rnd in rounds:
        for cfg in valid_layers:
            layer = cfg["layer"]
            row = db.query(RoundLayerConfig).filter_by(round_id=rnd.id, layer=layer).first()
            old = None if row is None else {
                "boss_hp": row.boss_hp,
                "damage_ratio": row.damage_ratio,
                "talisman_damage": row.talisman_damage,
            }
            if row is None:
                db.add(RoundLayerConfig(
                    round_id=rnd.id,
                    layer=layer,
                    boss_hp=cfg["boss_hp"],
                    damage_ratio=cfg["damage_ratio"],
                    talisman_damage=cfg["talisman_damage"],
                ))
                inserted += 1
            else:
                guarded_layer_update(
                    db, season_id, rnd.id, layer,
                    {
                        "boss_hp": cfg["boss_hp"],
                        "damage_ratio": cfg["damage_ratio"],
                        "talisman_damage": cfg["talisman_damage"],
                    },
                )
                updated += 1
            ops += 1

            new = {
                "boss_hp": cfg["boss_hp"],
                "damage_ratio": cfg["damage_ratio"],
                "talisman_damage": cfg["talisman_damage"],
            }
            request_by_round.setdefault(rnd.id, {})[str(layer)] = new
            if old != new:
                changes_by_round.setdefault(rnd.id, []).append({
                    "field": f"layer{layer}.boss_hp/damage_ratio",
                    "old": old,
                    "new": new,
                })

    if ops != expected_ops:
        db.rollback()
        raise ValueError(f"血量保存行数异常：期望 {expected_ops} 行，实际 {ops} 行，已回滚")

    if locked_rounds:
        for rnd in locked_rounds:
            round_snapshot_service.record_audit(
                db, rnd, "historical_edit",
                changes_by_round.get(rnd.id, []),
                operator, source_ip,
                request_summary={"layers": request_by_round.get(rnd.id, {})},
            )

    db.commit()
    return {
        "saved": ops,
        "inserted": inserted,
        "updated": updated,
        "season_id": season_id,
        "round_ids": sorted(found),
        "locked_rounds": sorted(r.id for r in locked_rounds),
        "need_recompute": bool(locked_rounds),
    }
