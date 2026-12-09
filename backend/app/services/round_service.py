"""轮次推进与清空服务。"""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy.orm import Session

from app.models.abyss_result import AbyssResult
from app.models.abyss_round import AbyssRound
from app.models.member import Member
from app.models.season import Season
from app.models.squad import Squad
from app.models.talisman_loss import TalismanLoss


def _next_friday(d: date) -> date:
    """返回 d 之后的下一个周五（如果今天是周五则返回今天）。"""
    # weekday(): Mon=0 ... Fri=4 ... Sun=6
    days_to_friday = (4 - d.weekday()) % 7
    if days_to_friday == 0:
        return d
    return d + timedelta(days=days_to_friday)


def advance_round(db: Session, season_id: int, current_round_id: int) -> dict:
    """结束当前轮并进入下一轮（保留当前轮丢符数据）。

    流程：
    1. 不删除当前轮 talisman_loss —— 已填丢符作为历史数据永久保留
    2. 创建下一个 abyss_round：日期=下周五，week_key 取该周五的 ISO 自然周
    新一轮默认没有任何 talisman_loss 记录，天然是“空白待填”状态
    3. 返回新轮次信息（deleted_losses 恒为 0，仅为兼容旧前端字段）
    """
    from app.services import round_snapshot_service

    current_rnd = db.get(AbyssRound, current_round_id)
    if current_rnd is None:
        raise ValueError(f"轮次 {current_round_id} 不存在")
    # 校验轮次必须属于当前赛季，防止跨赛季误操作
    if current_rnd.season_id != season_id:
        raise ValueError(
            f"轮次 {current_rnd.week_key} 属于赛季 id={current_rnd.season_id}，"
            f"与当前赛季 id={season_id} 不匹配。请先确认轮次选择。"
        )
    if round_snapshot_service.is_locked(current_rnd):
        raise ValueError(
            f"轮次 {current_rnd.week_key} 已结算锁定，不能重复推进。"
            f"请选择当前未结算轮次。"
        )

    # 当前轮丢符记录数（仅统计，不删除）
    preserved = db.query(TalismanLoss).filter(TalismanLoss.round_id == current_round_id).count()

    # 创建下一轮
    season = db.get(Season, season_id)
    if season is None:
        raise ValueError(f"赛季 {season_id} 不存在")

    # 计算下一个 round_date
    if current_rnd.round_date:
        next_date = _next_friday(current_rnd.round_date + timedelta(days=1))
    else:
        next_date = _next_friday(date.today())

    # week_key 直接跟随自然周（ISO），与战报上传路径 abyss_service 保持一致：
    # 编号始终等于该轮日期所在的自然周，跳周/跨赛季都不会与真实周次脱节
    next_iso = next_date.isocalendar()
    next_week_key = f"{season.season_code}-W{next_iso.week:02d}"

    # 检查下一轮是否已存在
    existing = db.query(AbyssRound).filter(
        AbyssRound.season_id == season_id,
        AbyssRound.week_key == next_week_key,
    ).first()
    if existing:
        ex_iso = existing.round_date.isocalendar() if existing.round_date else None
        if ex_iso and (ex_iso.year, ex_iso.week) == (next_iso.year, next_iso.week):
            new_rnd = existing
        else:
            # 同一赛季跨年时 ISO 周号会回到 W01，与旧轮次重名，此时不静默复用
            raise ValueError(
                f"目标周次 {next_week_key} 在该赛季已存在（轮次 id={existing.id}，"
                f"日期 {existing.round_date}），与本次推进日期 {next_date} 不一致，请人工核对。"
            )
    else:
        new_rnd = AbyssRound(
            season_id=season_id,
            round_date=next_date,
            week_key=next_week_key,
            title=f"自动创建-{next_week_key}",
        )
        db.add(new_rnd)

    # 结算并锁定当前轮：固化成绩快照，之后普通编辑将被拒绝
    snapshot_meta = round_snapshot_service.settle_round(
        db,
        current_round_id,
        reason="advance_round",
        operator="advance_round",
        commit=False,
    )

    db.commit()
    db.refresh(new_rnd)

    return {
        "old_round_id": current_round_id,
        "preserved_losses": preserved,
        "deleted_losses": 0,
        "snapshot": snapshot_meta,
        "new_round": {
            "id": new_rnd.id,
            "round_date": str(new_rnd.round_date),
            "week_key": new_rnd.week_key,
        },
    }


def update_round_date_on_upload(db: Session, round_id: int, battle_report_date: date, title: str | None) -> None:
    """上传战报时，如果轮次的日期是自动创建的，更新为战报实际日期。"""
    rnd = db.get(AbyssRound, round_id)
    if rnd is None:
        return
    if title:
        rnd.title = title
    # 如果 round_date 与战报日期不同，更新（覆盖自动暂定的周五日期）
    if rnd.round_date != battle_report_date:
        rnd.round_date = battle_report_date
    db.commit()
