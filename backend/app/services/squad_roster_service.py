"""每周小队名单快照服务。

- 管理每周调整完小队后保存一次，作为下一周的比对基线；
- new：基线周不在任何小队（本周新进入小队）
- moved：基线周在别的小队（本周调整了队伍）
- normal：与上周一致
- 新一周保存后高亮自动重置（本周的新人到下周一律变 normal）。
"""
from __future__ import annotations

from collections import defaultdict

from sqlalchemy.orm import Session

from app.models.abyss_round import AbyssRound
from app.models.member import Member
from app.models.squad import Squad
from app.models.squad_roster_snapshot import (
    SquadRosterSnapshot, CHANGE_NEW, CHANGE_MOVED, CHANGE_NORMAL,
)


def _squad_id_map(db: Session) -> tuple[dict[int, int], dict[int, int]]:
    squads = db.query(Squad).all()
    no2id = {s.squad_no: s.id for s in squads if s.squad_no is not None}
    id2no = {s.id: s.squad_no for s in squads}
    return no2id, id2no


def current_assigned_members(db: Session) -> list[dict]:
    """当前花名册中已分配小队的成员（按小队号、队长、队内序号排序）。"""
    q = (
        db.query(Member, Squad.squad_no)
        .join(Squad, Squad.id == Member.squad_id)
        .filter(Squad.squad_no.isnot(None))
        .order_by(Squad.squad_no.asc(), Member.is_captain.desc(), Member.seq_no.asc())
    )
    out = []
    for m, sn in q.all():
        out.append({
            "uid": m.uid,
            "nickname": m.current_nickname,
            "squad_id": m.squad_id,
            "squad_no": sn,
            "seq_no": m.seq_no,
            "is_captain": bool(m.is_captain),
        })
    return out


def _baseline_snapshot(db: Session, round_id: int) -> dict[int, SquadRosterSnapshot] | None:
    """目标轮之前、最近一次已保存的周快照（uid -> 快照行）。无则 None。"""
    target = db.get(AbyssRound, round_id)
    q = (
        db.query(SquadRosterSnapshot.round_id)
        .join(AbyssRound, AbyssRound.id == SquadRosterSnapshot.round_id)
        .filter(SquadRosterSnapshot.round_id != round_id)
        .group_by(SquadRosterSnapshot.round_id, AbyssRound.round_date)
        .order_by(AbyssRound.round_date.desc(), SquadRosterSnapshot.round_id.desc())
    )
    if target is not None and target.round_date is not None:
        q = (
            db.query(SquadRosterSnapshot.round_id)
            .join(AbyssRound, AbyssRound.id == SquadRosterSnapshot.round_id)
            .filter(SquadRosterSnapshot.round_id != round_id,
                    AbyssRound.round_date < target.round_date)
            .group_by(SquadRosterSnapshot.round_id, AbyssRound.round_date)
            .order_by(AbyssRound.round_date.desc(), SquadRosterSnapshot.round_id.desc())
        )
    base_round_id = q.first()
    if not base_round_id:
        return None
    rows = db.query(SquadRosterSnapshot).filter(
        SquadRosterSnapshot.round_id == base_round_id[0]).all()
    return {r.uid: r for r in rows}


def _classify(members: list[dict], baseline: dict[int, SquadRosterSnapshot] | None) -> dict[int, str]:
    """按基线把成员分类为 new/moved/normal。无基线时全部 normal。"""
    out: dict[int, str] = {}
    for m in members:
        if baseline is None:
            out[m["uid"]] = CHANGE_NORMAL
        elif m["uid"] not in baseline:
            out[m["uid"]] = CHANGE_NEW
        elif baseline[m["uid"]].squad_id != m["squad_id"]:
            out[m["uid"]] = CHANGE_MOVED
        else:
            out[m["uid"]] = CHANGE_NORMAL
    return out


def get_display_order(db: Session, round_id: int) -> dict[int, tuple[bool, int]]:
    """深渊表队内显示顺序：uid -> (是否队长, 队内序号)。

    顺序与“小队管理表”一致（队长优先，其余按管理序号）：
    1) 该轮已保存周快照 → 用快照冻结的 is_captain/seq_no；
    2) 否则回退当前花名册（适用于尚无快照的最新轮）；
    3) 都查不到的 uid 不给序号，调用方按名次兜底。
    """
    snap_rows = db.query(SquadRosterSnapshot).filter(
        SquadRosterSnapshot.round_id == round_id).all()
    if snap_rows:
        return {
            r.uid: (bool(r.is_captain), r.seq_no if r.seq_no is not None else 99)
            for r in snap_rows
        }
    order: dict[int, tuple[bool, int]] = {}
    for m in current_assigned_members(db):
        order[m["uid"]] = (m["is_captain"], m["seq_no"] if m["seq_no"] is not None else 99)
    return order


def latest_round_id(db: Session) -> int | None:
    rnd = db.query(AbyssRound).order_by(AbyssRound.round_date.desc(), AbyssRound.id.desc()).first()
    return rnd.id if rnd else None


def save_round_roster(db: Session, round_id: int) -> dict:
    """把当前小队名单保存为该轮周快照，并按上一已保存周标记变化。"""
    if db.get(AbyssRound, round_id) is None:
        raise ValueError(f"轮次 {round_id} 不存在")

    members = current_assigned_members(db)
    baseline = _baseline_snapshot(db, round_id)
    changes = _classify(members, baseline)

    # 覆盖该轮旧快照
    db.query(SquadRosterSnapshot).filter(
        SquadRosterSnapshot.round_id == round_id).delete()

    for m in members:
        db.add(SquadRosterSnapshot(
            round_id=round_id,
            uid=m["uid"],
            squad_id=m["squad_id"],
            squad_no=m["squad_no"],
            seq_no=m["seq_no"],
            is_captain=1 if m["is_captain"] else 0,
            nickname_snapshot=m["nickname"],
            change_type=changes[m["uid"]],
        ))
    db.commit()
    return {
        "round_id": round_id,
        "saved": len(members),
        "new_count": sum(1 for v in changes.values() if v == CHANGE_NEW),
        "moved_count": sum(1 for v in changes.values() if v == CHANGE_MOVED),
    }


def seed_roster_from_results(db: Session, round_id: int) -> int:
    """从某轮战报结果（abyss_results 快照）生成一份全员 normal 的周快照。

    用于给历史周补基线（如功能上线前的 W38）。
    """
    if db.get(AbyssRound, round_id) is None:
        raise ValueError(f"轮次 {round_id} 不存在")
    from app.services.talisman_loss_service import get_round_roster
    no2id, _ = _squad_id_map(db)

    db.query(SquadRosterSnapshot).filter(
        SquadRosterSnapshot.round_id == round_id).delete()

    roster = get_round_roster(db, round_id)  # 按小队+当周名次排序，seq_no 为队内名次序
    cur_members = {m.uid: m for m in db.query(Member).all()}

    # 按小队分组，尽量还原“小队管理表”顺序：
    # - 当周与现在同队的留守成员：沿用花名册的 is_captain/seq_no
    # - 离队成员 / 从别队调进来的成员：按当周名次填入剩余空位
    by_squad: dict[int, list[dict]] = defaultdict(list)
    for m in roster:
        if m["squad_no"] is not None:
            by_squad[m["squad_no"]].append(m)

    n = 0
    for sn, ms in by_squad.items():
        place: dict[int, tuple[bool, int | None]] = {}
        used_seqs: set[int] = set()
        # 1) 同队留守成员
        for m in ms:
            cur = cur_members.get(int(m["uid"]))
            if cur is not None and cur.squad_id == no2id.get(sn) and cur.seq_no is not None \
                    and 0 <= cur.seq_no < len(ms) and cur.seq_no not in used_seqs:
                place[int(m["uid"])] = (bool(cur.is_captain), cur.seq_no)
                used_seqs.add(cur.seq_no)
        # 2) 其余成员（离队/调队/未定位队长）按当周名次顺序补剩余空位；
        #    留守队长若没拿到序号，排最前
        rest = [m for m in ms if int(m["uid"]) not in place]
        captains = [m for m in rest if (cur_members.get(int(m["uid"])) is not None
                                        and bool(cur_members[int(m["uid"])].is_captain)
                                        and cur_members[int(m["uid"])].squad_id == no2id.get(sn))]
        others = [m for m in rest if m not in captains]
        captains.sort(key=lambda m: m.get("seq_no", 99) or 99)
        others.sort(key=lambda m: m.get("seq_no", 99) or 99)
        ordered_rest = captains + others
        free_seqs = [i for i in range(len(ms)) if i not in used_seqs]
        for m, seq in zip(ordered_rest, free_seqs):
            cur = cur_members.get(int(m["uid"]))
            is_cap = cur is not None and bool(cur.is_captain) and cur.squad_id == no2id.get(sn)
            place[int(m["uid"])] = (is_cap, seq)
            used_seqs.add(seq)

        for m in ms:
            uid = int(m["uid"])
            is_cap, seq = place.get(uid, (False, m.get("seq_no") or 0))
            db.add(SquadRosterSnapshot(
                round_id=round_id,
                uid=uid,
                squad_id=no2id.get(sn),
                squad_no=sn,
                seq_no=seq,
                is_captain=1 if is_cap else 0,
                nickname_snapshot=m["current_nickname"],
                change_type=CHANGE_NORMAL,
            ))
            n += 1
    db.commit()
    return n


def get_status(db: Session, round_id: int) -> dict:
    """小队管理页状态：是否已保存 + 当前名单相对上周基线的变化（实时，含保存后的手动调队）。"""
    existing = db.query(SquadRosterSnapshot).filter(
        SquadRosterSnapshot.round_id == round_id).first()
    members = current_assigned_members(db)
    baseline = _baseline_snapshot(db, round_id)
    changes = _classify(members, baseline)

    new_members, moved_members = [], []
    for m in members:
        ct = changes[m["uid"]]
        item = {"uid": m["uid"], "nickname": m["nickname"], "squad_no": m["squad_no"]}
        if ct == CHANGE_NEW:
            new_members.append(item)
        elif ct == CHANGE_MOVED:
            item["from_squad_no"] = baseline[m["uid"]].squad_no
            moved_members.append(item)

    return {
        "round_id": round_id,
        "saved": existing is not None,
        "saved_at": str(existing.created_at) if existing and existing.created_at else None,
        "total": len(members),
        "new_count": len(new_members),
        "moved_count": len(moved_members),
        "new_members": new_members,
        "moved_members": moved_members,
        "changes": {str(m["uid"]): changes[m["uid"]] for m in members},
    }


def get_export_roster(db: Session, round_id: int | None = None) -> dict:
    """图片导出用：成员名单 + 需要黄色高亮的 uid 集合。

    - 最新一轮：用当前花名册（实时反映手动调队），与上一已保存周比对；
    - 历史轮：用该轮已保存快照（冻结），变化类型取保存时的记录；
      若历史轮恰好没保存过，回退当前花名册。
    """
    if round_id is None:
        round_id = latest_round_id(db)
    if round_id is None:
        return {"round_id": None, "squads": {}, "highlight_uids": set(), "total": 0}

    newest = latest_round_id(db)
    snapshot_rows = db.query(SquadRosterSnapshot).filter(
        SquadRosterSnapshot.round_id == round_id).all()

    if round_id != newest and snapshot_rows:
        # 历史轮：冻结快照
        squads: dict[int, list[dict]] = {}
        highlight = set()
        for r in snapshot_rows:
            if r.squad_no is None:
                continue
            squads.setdefault(r.squad_no, []).append({
                "uid": r.uid,
                "nickname": r.nickname_snapshot,
                "seq_no": r.seq_no if r.seq_no is not None else 99,
                "is_captain": bool(r.is_captain),
            })
            if r.change_type in (CHANGE_NEW, CHANGE_MOVED):
                highlight.add(r.uid)
        for sn in squads:
            squads[sn].sort(key=lambda m: (not m["is_captain"], m["seq_no"]))
    else:
        # 最新轮：实时名单
        members = current_assigned_members(db)
        baseline = _baseline_snapshot(db, round_id)
        changes = _classify(members, baseline)
        squads = {}
        highlight = set()
        for m in members:
            squads.setdefault(m["squad_no"], []).append({
                "uid": m["uid"],
                "nickname": m["nickname"],
                "seq_no": m["seq_no"] if m["seq_no"] is not None else 99,
                "is_captain": m["is_captain"],
            })
            if changes[m["uid"]] in (CHANGE_NEW, CHANGE_MOVED):
                highlight.add(m["uid"])
        for sn in squads:
            squads[sn].sort(key=lambda m: (not m["is_captain"], m["seq_no"]))

    rnd = db.get(AbyssRound, round_id)
    return {
        "round_id": round_id,
        "round_date": str(rnd.round_date) if rnd and rnd.round_date else None,
        "week_key": rnd.week_key if rnd else None,
        "squads": squads,
        "highlight_uids": highlight,
        "total": sum(len(v) for v in squads.values()),
    }
