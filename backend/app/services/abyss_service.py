"""战报上传主流程 + 双匹配。

双匹配规则（用户决策#2/#3）：
1) uid 主匹配 members.uid
2) uid 未匹配 -> 按昵称匹配 members.current_nickname（模糊：包含/被包含）
3) 仍未匹配 -> 自动建 member（squad_id=NULL，标记未分配小队）
4) 匹配上后：检查战报昵称 vs current_nickname，不一致标记 nickname_mismatch 供管理确认
"""
from __future__ import annotations

from datetime import date
from sqlalchemy.orm import Session

from app.models.abyss_round import AbyssRound
from app.models.battle_report import BattleReport
from app.models.member import Member
from app.models.season import Season
from app.services.battle_report_parser import parse_report_bytes
from app.services import calc_service


def upload_battle_report(
    db: Session,
    file_bytes: bytes,
    season_id: int | None = None,
    week_key: str | None = None,
    confirm_historical_edit: bool = False,
) -> dict:
    """上传官方战报。

    已结算轮次默认拒绝覆盖；历史编辑需 confirm_historical_edit=true。
    返回 dict 给 router 组装响应。
    """
    parsed = parse_report_bytes(file_bytes)
    round_date = parsed.round_date

    # 1) 赛季
    if season_id is None:
        season = db.query(Season).filter(Season.is_active == True).order_by(Season.id.desc()).first()
        if season is None:
            # 自动建一个默认赛季
            season = Season(season_code=f"S{round_date.year}", is_active=True)
            db.add(season)
            db.flush()
        season_id = season.id
    else:
        season = db.get(Season, season_id)
        if season is None:
            raise ValueError(f"赛季 {season_id} 不存在")

    # 2) 周次 key
    if week_key is None:
        iso = round_date.isocalendar()
        week_key = f"{season.season_code}-W{iso.week:02d}"

    # 3) 建或复用 round（按 season_id + week_key 唯一）
    rnd = db.query(AbyssRound).filter(
        AbyssRound.season_id == season_id,
        AbyssRound.week_key == week_key,
    ).first()
    if rnd is None:
        rnd = AbyssRound(
            season_id=season_id,
            round_date=round_date,
            week_key=week_key,
            title=parsed.title,
        )
        db.add(rnd)
        db.flush()
    else:
        from app.services import round_snapshot_service
        round_snapshot_service.require_editable(db, rnd.id, confirm_historical_edit)
        # 复用：更新日期/标题
        rnd.round_date = round_date
        rnd.title = parsed.title
        # 删旧数据
        db.query(BattleReport).filter(BattleReport.round_id == rnd.id).delete(synchronize_session=False)

    round_id = rnd.id

    # 4) 双匹配 + 写 battle_reports
    # 查全部 members（不只按战报 uid，因为队长表填 member 时可能用临时 uid，需昵称匹配回填真实 uid）
    all_members = db.query(Member).all()
    member_by_uid: dict[int, Member] = {m.uid: m for m in all_members}

    # 按 current_nickname 建索引（用于昵称二次匹配）
    member_by_nick: dict[str, Member] = {m.current_nickname: m for m in all_members}

    matched = 0
    new_created = 0
    mismatches: list[dict] = []
    unassigned: list[int] = []

    for row in parsed.rows:
        m = member_by_uid.get(row.uid)

        if m is None:
            # uid 未匹配 -> 昵称匹配
            m = member_by_nick.get(row.nickname)
            if m is None:
                # 仍未匹配 -> 自动建 member，未分配小队
                m = Member(uid=row.uid, squad_id=None, seq_no=None, current_nickname=row.nickname)
                db.add(m)
                db.flush()
                member_by_uid[row.uid] = m
                member_by_nick[row.nickname] = m
                new_created += 1
                unassigned.append(row.uid)
            else:
                # 昵称匹配上：回填真实 uid（队长表填 member 时无 uid 用临时值，此处更新为战报真实 uid）
                if m.uid != row.uid:
                    old_uid = m.uid
                    m.uid = row.uid
                    # 更新索引
                    if old_uid in member_by_uid:
                        del member_by_uid[old_uid]
                    member_by_uid[row.uid] = m
                    mismatches.append({
                        "uid": row.uid,
                        "nickname_in_report": row.nickname,
                        "matched_member_old_uid": old_uid,
                        "reason": "nickname_matched_uid_backfilled",
                    })

        # 检查昵称一致性
        nickname_mismatch = m.current_nickname != row.nickname
        if nickname_mismatch:
            mismatches.append({
                "uid": row.uid,
                "nickname_in_report": row.nickname,
                "current_nickname": m.current_nickname,
                "reason": "nickname_changed",
            })

        db.add(BattleReport(
            round_id=round_id,
            uid=row.uid,
            nickname_snapshot=row.nickname,
            raw_rank=row.raw_rank,
            raw_damage=row.raw_damage,
            challenge_count=row.challenge_count,
            nickname_mismatch=nickname_mismatch,
        ))
        matched += 1

    db.flush()

    # 5) 触发计算
    computed = calc_service.compute_round(db, round_id)

    return {
        "round_id": round_id,
        "round_date": str(round_date),
        "week_key": week_key,
        "total_rows": len(parsed.rows),
        "matched_members": matched,
        "new_members_auto_created": new_created,
        "nickname_mismatches": len(mismatches),
        "unassigned_uids": unassigned,
        "mismatches_detail": mismatches[:50],
        "computed_results": computed,
    }
