"""家族花名册同步服务。

按 UID 匹配现有 members：
- 保留：DB 有且花名册有 → 更新昵称（若变化，写 member_nicknames_log）
- 新增：花名册有但 DB 没有 → 按 0-9 队顺序填入，每队最多 10 人
- 移除：DB 有但花名册没有 → 删除 member 记录（abyss_results/bottom15 按 uid 保留）

后15名历史数据保留：abyss_results 表按 uid + nickname_snapshot 存历史成绩，
删除 member 不影响该表数据。
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.member import Member
from app.models.member_nickname_log import MemberNicknameLog
from app.models.squad import Squad
from app.services.roster_parser import parse_roster_bytes


def sync_roster(db: Session, file_bytes: bytes) -> dict:
    """上传花名册 xlsx 后同步 members 表。直接应用，返回结果摘要。"""
    entries = parse_roster_bytes(file_bytes)
    if not entries:
        raise ValueError("花名册为空或解析失败")

    roster_uids = {e.uid for e in entries}
    roster_nick = {e.uid: e.nickname for e in entries}

    all_members = db.query(Member).all()
    member_by_uid: dict[int, Member] = {m.uid: m for m in all_members}

    # 各队当前人数 + squad_no -> Squad 映射（用于新成员分配）
    squad_by_no: dict[int, Squad] = {s.squad_no: s for s in db.query(Squad).all() if s.squad_no is not None}
    squad_count: dict[int, int] = {i: 0 for i in range(10)}
    for m in all_members:
        if m.squad_id is not None:
            s = db.get(Squad, m.squad_id)
            if s and s.squad_no is not None and s.squad_no in squad_count:
                squad_count[s.squad_no] += 1

    added: list[dict] = []
    removed: list[dict] = []
    kept = 0
    nick_updated: list[dict] = []

    # 移除：DB 有但花名册没有
    for m in all_members:
        if m.uid not in roster_uids:
            removed.append({"uid": m.uid, "nickname": m.current_nickname})
            db.delete(m)

    # 保留 + 新增
    for e in entries:
        m = member_by_uid.get(e.uid)
        if m is not None:
            kept += 1
            if m.current_nickname != e.nickname and e.nickname:
                old = m.current_nickname
                m.current_nickname = e.nickname
                db.add(MemberNicknameLog(
                    member_id=m.id, round_id=None,
                    nickname=e.nickname, source="roster_sync",
                ))
                nick_updated.append({"uid": e.uid, "old": old, "new": e.nickname})
        else:
            # 新成员：找第一个未满 10 人的队
            target_no = next((i for i in range(10) if squad_count[i] < 10), None)
            sq = squad_by_no.get(target_no) if target_no is not None else None
            seq = squad_count[target_no] if target_no is not None else None
            m = Member(
                uid=e.uid,
                squad_id=sq.id if sq else None,
                seq_no=seq,
                current_nickname=e.nickname,
            )
            db.add(m)
            db.flush()
            if target_no is not None:
                squad_count[target_no] += 1
            added.append({"uid": e.uid, "nickname": e.nickname, "squad_no": target_no})

    db.commit()
    # 重排所有小队序号，确保无 None/无间隙
    from app.services.manage_service import _renumber_squad
    for squad in squad_by_no.values():
        _renumber_squad(db, squad.id)

    return {
        "total_in_roster": len(entries),
        "kept": kept,
        "added": added,
        "removed": removed,
        "nickname_updated": nick_updated,
    }
