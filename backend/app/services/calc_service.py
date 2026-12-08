"""成绩计算引擎。

算法：
- 符伤害 = 该轮生效的层配置[lost_layer].talisman_damage（0 层 = 0）
- net_damage = raw_damage - talisman_damage
- net_rank = 按 net_damage 降序全员排名（1..N，并列时给同一名次）
- rank_delta = raw_rank - net_rank（正=去符后排名上升=进步，负=退步）
- is_bottom15 = net_rank 在后15名（即人数-N..N）
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.abyss_result import AbyssResult
from app.models.battle_report import BattleReport
from app.models.member import Member
from app.models.member_nickname_log import MemberNicknameLog
from app.models.talisman_loss import TalismanLoss
from app.services import layer_config_service


def compute_round(db: Session, round_id: int) -> int:
    """计算某轮成绩，写入 abyss_results（先删后插）。返回处理行数。"""
    # 1) 读取战报
    reports = db.query(BattleReport).filter(BattleReport.round_id == round_id).all()
    if not reports:
        return 0

    # 2) 读取丢符记录
    loss_map: dict[int, int] = {}
    for tl in db.query(TalismanLoss).filter(TalismanLoss.round_id == round_id).all():
        loss_map[tl.uid] = tl.lost_layer

    # 3) 读取该轮生效的层配置（按轮次隔离，未配置时继承上一轮/全局默认）
    chart = layer_config_service.get_effective_configs(db, round_id)
    talisman_damage_map: dict[int, int] = {
        layer: cfg["talisman_damage"] for layer, cfg in chart.items()
    }
    # 成绩一旦算出，就把本轮生效配置固化为快照，避免后续改比例时历史成绩被追溯改变
    layer_config_service.freeze_effective_configs(db, round_id)

    # 4) 读取成员（uid -> member）
    uid_set = {r.uid for r in reports}
    members = db.query(Member).filter(Member.uid.in_(uid_set)).all()
    member_map: dict[int, Member] = {m.uid: m for m in members}

    # 5) 计算净伤害
    calc_rows: list[dict] = []
    for r in reports:
        lost = loss_map.get(r.uid, 0)
        td = talisman_damage_map.get(lost, 0)
        net = r.raw_damage - td
        m = member_map.get(r.uid)
        squad_id = m.squad_id if m else None
        nickname = m.current_nickname if m else r.nickname_snapshot
        calc_rows.append({
            "uid": r.uid,
            "raw_rank": r.raw_rank,
            "raw_damage": r.raw_damage,
            "lost_layer": lost,
            "talisman_damage": td,
            "net_damage": net,
            "squad_id": squad_id,
            "nickname": nickname,
        })

    # 6) net_rank：按 net_damage 降序，并列同名次
    calc_rows.sort(key=lambda x: x["net_damage"], reverse=True)
    prev_net = None
    prev_rank = 0
    for i, row in enumerate(calc_rows, start=1):
        if prev_net is not None and row["net_damage"] == prev_net:
            row["net_rank"] = prev_rank
        else:
            row["net_rank"] = i
            prev_rank = i
            prev_net = row["net_damage"]

    n = len(calc_rows)
    bottom_n = settings.BOTTOM_N
    bottom_threshold = n - bottom_n  # net_rank > 此值即为后15名

    # 7) 删旧 results
    db.query(AbyssResult).filter(AbyssResult.round_id == round_id).delete(synchronize_session=False)

    # 8) 写新 results
    for row in calc_rows:
        db.add(AbyssResult(
            round_id=round_id,
            uid=row["uid"],
            raw_rank=row["raw_rank"],
            raw_damage=row["raw_damage"],
            lost_layer=row["lost_layer"],
            talisman_damage=row["talisman_damage"],
            net_damage=row["net_damage"],
            net_rank=row["net_rank"],
            rank_delta=row["raw_rank"] - row["net_rank"],
            is_bottom15=row["net_rank"] > bottom_threshold,
            squad_id=row["squad_id"],
            nickname_snapshot=row["nickname"],
        ))

    # 9) 更新 battle_reports.nickname_mismatch + 写昵称日志
    for r in reports:
        m = member_map.get(r.uid)
        if m is None:
            # 未匹配成员，跳过 mismatch 检测；昵称日志仍记录
            continue
        mismatch = m.current_nickname != r.nickname_snapshot
        r.nickname_mismatch = mismatch
        # 写昵称日志（战报来源）
        db.add(MemberNicknameLog(
            member_id=m.id,
            round_id=round_id,
            nickname=r.nickname_snapshot,
            source="battle_report",
        ))

    db.commit()
    return n
