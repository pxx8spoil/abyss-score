"""查询服务：完整版/公开版/深渊表/后15名预警。"""
from __future__ import annotations

from collections import defaultdict
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.models.abyss_result import AbyssResult
from app.models.abyss_round import AbyssRound
from app.models.member import Member
from app.models.squad import Squad
from app.models.talisman_loss import TalismanLoss


def _join_member_squad(db: Session, round_id: int) -> list[dict]:
    """取 round 的 results，小队号/昵称一律用成绩记录里的当周快照。

    不能 JOIN 当前花名册：历史轮次中已离队的成员会因 member 被删/换队
    而丢失小队归属（被错误归入“未分配”）。AbyssResult 冗余存了
    squad_id（当周小队）与 nickname_snapshot（当周昵称），直接使用即可。
    """
    squad_no_map = {s.id: s.squad_no for s in db.query(Squad).all()}
    rows = db.execute(
        select(AbyssResult)
        .where(AbyssResult.round_id == round_id)
        .order_by(AbyssResult.net_rank.asc())
    ).scalars().all()
    out = []
    for r in rows:
        out.append({
            "uid": r.uid,
            "nickname": r.nickname_snapshot,
            "squad_no": squad_no_map.get(r.squad_id),
            "raw_rank": r.raw_rank,
            "raw_damage": r.raw_damage,
            "lost_layer": r.lost_layer,
            "talisman_damage": r.talisman_damage,
            "net_damage": r.net_damage,
            "net_rank": r.net_rank,
            "rank_delta": r.rank_delta,
            "is_bottom15": r.is_bottom15,
        })
    return out


def _snapshot_payload(db: Session, round_id: int) -> tuple[dict | None, AbyssRound | None]:
    rnd = db.get(AbyssRound, round_id)
    if rnd is not None and isinstance(rnd.snapshot_payload, dict):
        return rnd.snapshot_payload, rnd
    return None, rnd


def _snapshot_results(payload: dict | None) -> list[dict] | None:
    if not payload:
        return None
    rows = payload.get("results")
    if not isinstance(rows, list):
        return None
    return [dict(r) for r in rows]


def get_full_results(db: Session, round_id: int) -> list[dict]:
    """管理/队长端：完整数据含丢符细节。

    已结算轮次优先返回 snapshot_payload 中冻结的成绩，不再实时重算。
    """
    payload, _rnd = _snapshot_payload(db, round_id)
    snap = _snapshot_results(payload)
    if snap is not None:
        return snap
    return _join_member_squad(db, round_id)


def get_public_results(db: Session, round_id: int) -> list[dict]:
    """队员端：隐藏 lost_layer 与 talisman_damage。"""
    rows = get_full_results(db, round_id)
    for r in rows:
        r.pop("lost_layer", None)
        r.pop("talisman_damage", None)
    return rows


def get_personal_history(db: Session, uid: int, season_id: int | None = None) -> list[dict]:
    """某成员历史成绩（公开版，去丢符细节）。小队号取各轮成绩快照。"""
    squad_no_map = {s.id: s.squad_no for s in db.query(Squad).all()}
    q = (
        select(AbyssResult, AbyssRound.round_date, AbyssRound.week_key, AbyssRound.snapshot_payload)
        .join(AbyssRound, AbyssRound.id == AbyssResult.round_id)
        .where(AbyssResult.uid == uid)
    )
    if season_id is not None:
        q = q.where(AbyssRound.season_id == season_id)
    q = q.order_by(AbyssRound.round_date.desc())
    rows = db.execute(q).all()

    out = []
    for r, rd, wk, snap in rows:
        frozen = None
        if isinstance(snap, dict) and isinstance(snap.get("results"), list):
            frozen = next((x for x in snap["results"] if int(x.get("uid", -1)) == int(uid)), None)
        if frozen is not None:
            out.append({
                "round_id": r.round_id,
                "round_date": str(rd),
                "week_key": wk,
                "uid": frozen.get("uid", uid),
                "nickname": frozen.get("nickname"),
                "squad_no": frozen.get("squad_no"),
                "raw_rank": frozen.get("raw_rank"),
                "raw_damage": frozen.get("raw_damage"),
                "net_damage": frozen.get("net_damage"),
                "net_rank": frozen.get("net_rank"),
                "rank_delta": frozen.get("rank_delta"),
                "is_bottom15": frozen.get("is_bottom15"),
            })
            continue
        out.append({
            "round_id": r.round_id,
            "round_date": str(rd),
            "week_key": wk,
            "uid": r.uid,
            "nickname": r.nickname_snapshot,
            "squad_no": squad_no_map.get(r.squad_id),
            "raw_rank": r.raw_rank,
            "raw_damage": r.raw_damage,
            "net_damage": r.net_damage,
            "net_rank": r.net_rank,
            "rank_delta": r.rank_delta,
            "is_bottom15": r.is_bottom15,
        })
    return out


def _build_abyss_table(
    db: Session,
    round_id: int,
    rows: list[dict],
    pending_squads: list[int],
    public: bool,
    display_order: dict[int, tuple[bool, int]],
) -> dict:
    """把成绩行按小队分块；rows 可以来自实时表，也可以来自结算快照。"""
    groups: dict[int | None, list[dict]] = defaultdict(list)
    for r in rows:
        groups[r.get("squad_no")].append(dict(r))

    # 预加载全部小队（0-9），确保都显示
    all_squads = db.query(Squad).order_by(Squad.squad_no.asc()).all()
    for s in all_squads:
        if s.squad_no is not None and s.squad_no not in groups:
            groups[s.squad_no] = []

    squads_out = []
    for squad_no in groups.keys():
        members = groups[squad_no]
        for m in members:
            uid = int(m["uid"])
            if "is_captain" not in m:
                is_cap, _seq = display_order.get(uid, (False, 99))
                m["is_captain"] = bool(is_cap)
            m["red_bottom15"] = bool(m.get("is_bottom15")) and not bool(m.get("is_captain"))
        members.sort(key=lambda m: (
            not bool(m.get("is_captain")),
            m.get("seq_no") if m.get("seq_no") is not None else display_order.get(int(m["uid"]), (False, 99))[1],
            m.get("net_rank", 9999),
        ))
        if public:
            members = [{k: v for k, v in m.items() if k not in ("lost_layer", "talisman_damage")} for m in members]
        ranks = [m["net_rank"] for m in members]
        avg = round(sum(ranks) / len(ranks), 2) if ranks else 0
        # 卡片标题“后15名”统计按实际标红口径（队长除外）
        bottom15_in_squad = sum(1 for m in members if m.get("red_bottom15"))
        squads_out.append({
            "squad_no": squad_no,
            "member_count": len(members),
            "avg_rank": avg,
            "bottom15_count": bottom15_in_squad,
            "members": members,
        })

    squads_out.sort(key=lambda x: (x["squad_no"] is None, x["squad_no"] if x["squad_no"] is not None else 0))
    rnd = db.get(AbyssRound, round_id)
    return {
        "round_id": round_id,
        "round_date": str(rnd.round_date) if rnd else None,
        "week_key": rnd.week_key if rnd else None,
        "is_locked": bool(rnd.is_locked or rnd.snapshot_at) if rnd else False,
        "snapshot_at": str(rnd.snapshot_at) if rnd and rnd.snapshot_at else None,
        "snapshot_edited_at": str(rnd.snapshot_edited_at) if rnd and rnd.snapshot_edited_at else None,
        "pending_squads": sorted(pending_squads),
        "squads": squads_out,
    }


def get_abyss_table(db: Session, round_id: int, public: bool = True) -> dict:
    """深渊表：按小队分块展示，队内顺序 = 小队管理顺序（队长优先 + seq_no）。

    已结算轮次优先使用 snapshot_payload 中冻结的成绩与小队信息。
    """
    payload, _rnd = _snapshot_payload(db, round_id)
    snap = _snapshot_results(payload)
    if snap is not None:
        pending = payload.get("pending_squads") if isinstance(payload, dict) else None
        return _build_abyss_table(
            db, round_id, snap,
            pending if isinstance(pending, list) else [],
            public, {},
        )

    rows = _join_member_squad(db, round_id)

    # 该轮有效名单（旧轮=战报快照，新轮=当前花名册），用于“未填丢符”判断
    from app.services.talisman_loss_service import get_round_roster
    roster = get_round_roster(db, round_id)
    squad_roster_uids: dict[int, set[int]] = defaultdict(set)
    for m in roster:
        if m["squad_no"] is not None:
            squad_roster_uids[m["squad_no"]].add(int(m["uid"]))

    # 队内显示顺序 = 小队管理表顺序（队长优先 + 管理序号），来源为周快照/当前花名册
    from app.services.squad_roster_service import get_display_order
    display_order = get_display_order(db, round_id)

    all_squads = db.query(Squad).order_by(Squad.squad_no.asc()).all()
    pending_squads: list[int] = []
    for s in all_squads:
        if s.squad_no is None:
            continue
        member_uids = squad_roster_uids.get(s.squad_no, set())
        if not member_uids:
            continue  # 该轮此队无人，不检查
        loss_count = db.query(TalismanLoss).filter(
            TalismanLoss.round_id == round_id,
            TalismanLoss.uid.in_(member_uids),
        ).count()
        if loss_count == 0:
            pending_squads.append(s.squad_no)

    return _build_abyss_table(db, round_id, rows, pending_squads, public, display_order)


def get_bottom15_stats(db: Session, season_id: int | None = None, min_count: int = 1) -> list[dict]:
    """后15名劝退预警：累计后15名次数统计（管理可见）。"""
    q = (
        select(
            AbyssResult.uid,
            AbyssResult.nickname_snapshot,
            Squad.squad_no,
            func.count(AbyssResult.id).label("bottom15_count"),
            func.count(AbyssResult.id).label("total_rounds"),
            func.group_concat(AbyssRound.week_key).label("bottom15_rounds"),
        )
        .join(AbyssRound, AbyssRound.id == AbyssResult.round_id)
        .outerjoin(Member, Member.uid == AbyssResult.uid)
        .outerjoin(Squad, Squad.id == Member.squad_id)
        .where(AbyssResult.is_bottom15 == True)
        .group_by(AbyssResult.uid, AbyssResult.nickname_snapshot, Squad.squad_no)
    )
    if season_id is not None:
        q = q.where(AbyssRound.season_id == season_id)

    # 注意 group_concat 是 MySQL 函数；用 SQLAlchemy func.group_concat
    rows = db.execute(q).all()

    # 同时拉取每个 uid 在赛季内总轮数（用于计算占比）
    uid_total: dict[int, int] = {}
    if rows:
        uid_list = [r[0] for r in rows]
        total_q = (
            select(AbyssResult.uid, func.count(AbyssResult.id))
            .join(AbyssRound, AbyssRound.id == AbyssResult.round_id)
            .where(AbyssResult.uid.in_(uid_list))
            .group_by(AbyssResult.uid)
        )
        if season_id is not None:
            total_q = total_q.where(AbyssRound.season_id == season_id)
        for uid, cnt in db.execute(total_q).all():
            uid_total[uid] = cnt

    out = []
    for uid, nick, squad_no, bcnt, _tot, rounds_csv in rows:
        if bcnt < min_count:
            continue
        rounds_list = (rounds_csv or "").split(",") if rounds_csv else []
        out.append({
            "uid": uid,
            "nickname": nick,
            "squad_no": squad_no,
            "bottom15_count": int(bcnt),
            "bottom15_rounds": rounds_list,
            "total_rounds": int(uid_total.get(uid, bcnt)),
        })
    out.sort(key=lambda x: x["bottom15_count"], reverse=True)
    return out
