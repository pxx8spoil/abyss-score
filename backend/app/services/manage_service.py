"""小队/成员管理服务（管理端）。"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.member import Member
from app.models.member_nickname_log import MemberNicknameLog
from app.models.squad import Squad


def list_squads(db: Session) -> list[dict]:
    rows = db.query(Squad).order_by(Squad.squad_no.asc()).all()
    out = []
    for s in rows:
        cnt = db.query(Member).filter(Member.squad_id == s.id).count()
        out.append({
            "id": s.id,
            "squad_no": s.squad_no,
            "name": s.name,
            "member_count": cnt,
        })
    return out


def upsert_squad(db: Session, squad_no: int, name: str | None) -> dict:
    s = db.query(Squad).filter(Squad.squad_no == squad_no).first()
    if s is None:
        s = Squad(squad_no=squad_no, name=name)
        db.add(s)
    else:
        s.name = name
    db.commit()
    db.refresh(s)
    return {"id": s.id, "squad_no": s.squad_no, "name": s.name}


def list_members(db: Session, squad_no: int | None = None) -> list[dict]:
    q = db.query(Member, Squad.squad_no).outerjoin(Squad, Squad.id == Member.squad_id)
    if squad_no is not None:
        q = q.filter(Squad.squad_no == squad_no)
    q = q.order_by(
        Squad.squad_no.asc(),
        Member.is_captain.desc(),
        Member.seq_no.asc(),
    )
    out = []
    for m, sn in q.all():
        out.append({
            "id": m.id,
            "uid": m.uid,
            "squad_id": m.squad_id,
            "squad_no": sn,
            "seq_no": m.seq_no,
            "is_captain": bool(m.is_captain),
            "current_nickname": m.current_nickname,
        })
    return out


def create_member(db: Session, uid: int, squad_id: int | None, seq_no: int | None, current_nickname: str) -> dict:
    existing = db.query(Member).filter(Member.uid == uid).first()
    if existing:
        raise ValueError(f"uid {uid} 已存在（{existing.current_nickname}）")
    m = Member(uid=uid, squad_id=squad_id, seq_no=seq_no, current_nickname=current_nickname)
    db.add(m)
    db.commit()
    db.refresh(m)
    return {"id": m.id, "uid": m.uid, "current_nickname": m.current_nickname}


def update_member(db: Session, member_id: int, squad_id: int | None = None, seq_no: int | None = None, current_nickname: str | None = None) -> dict:
    m = db.get(Member, member_id)
    if m is None:
        raise ValueError(f"member {member_id} 不存在")
    old_nick = m.current_nickname
    if squad_id is not None:
        m.squad_id = squad_id
    if seq_no is not None:
        m.seq_no = seq_no
    if current_nickname is not None and current_nickname != old_nick:
        m.current_nickname = current_nickname
        db.add(MemberNicknameLog(member_id=m.id, round_id=None, nickname=current_nickname, source="admin_edit"))
    db.commit()
    db.refresh(m)
    return {"id": m.id, "uid": m.uid, "current_nickname": m.current_nickname, "squad_id": m.squad_id}


def delete_member(db: Session, member_id: int) -> bool:
    """从花名册彻底删除成员（成员管理用）。"""
    m = db.get(Member, member_id)
    if m is None:
        return False
    db.delete(m)
    db.commit()
    return True


def remove_from_squad(db: Session, member_id: int) -> dict:
    """仅从当前小队移出（小队管理用），不删除成员记录。自动重排序号。"""
    m = db.get(Member, member_id)
    if m is None:
        raise ValueError(f"member {member_id} 不存在")
    old_squad_id = m.squad_id
    m.squad_id = None
    m.seq_no = None
    m.is_captain = False
    db.commit()
    # 重排原小队序号
    if old_squad_id is not None:
        _renumber_squad(db, old_squad_id)
    db.refresh(m)
    return {"id": m.id, "uid": m.uid, "current_nickname": m.current_nickname, "squad_id": m.squad_id}


def set_captain(db: Session, member_id: int) -> dict:
    """设置指定成员为其所在小队的队长（每队最多1个队长，自动固定在序号0）。"""
    m = db.get(Member, member_id)
    if m is None:
        raise ValueError(f"member {member_id} 不存在")
    if m.squad_id is None:
        raise ValueError("未分配小队的成员不能设为队长")
    # 清除同队旧队长
    db.query(Member).filter(
        Member.squad_id == m.squad_id, Member.is_captain == True
    ).update({"is_captain": False})
    m.is_captain = True
    db.commit()
    _renumber_squad(db, m.squad_id)
    db.refresh(m)
    return {"id": m.id, "uid": m.uid, "is_captain": True, "current_nickname": m.current_nickname}


def unset_captain(db: Session, member_id: int) -> dict:
    """取消队长标记（不移出小队）。"""
    m = db.get(Member, member_id)
    if m is None:
        raise ValueError(f"member {member_id} 不存在")
    m.is_captain = False
    db.commit()
    if m.squad_id is not None:
        _renumber_squad(db, m.squad_id)
    db.refresh(m)
    return {"id": m.id, "uid": m.uid, "is_captain": False, "current_nickname": m.current_nickname}


def assign_squad_by_squad_no(db: Session, member_id: int, squad_no: int) -> dict:
    s = db.query(Squad).filter(Squad.squad_no == squad_no).first()
    if s is None:
        raise ValueError(f"小队 {squad_no} 不存在")
    m = db.get(Member, member_id)
    if m is None:
        raise ValueError(f"member {member_id} 不存在")
    old_squad_id = m.squad_id
    # 分配到新小队末尾
    count = db.query(Member).filter(Member.squad_id == s.id).count()
    m.squad_id = s.id
    m.seq_no = count
    db.commit()
    # 重排原小队和新小队序号
    if old_squad_id is not None and old_squad_id != s.id:
        _renumber_squad(db, old_squad_id)
    _renumber_squad(db, s.id)
    db.refresh(m)
    return {"id": m.id, "uid": m.uid, "current_nickname": m.current_nickname, "squad_id": m.squad_id}


def _renumber_squad(db: Session, squad_id: int) -> None:
    """重排指定小队内成员序号。队长固定在 seq_no=0，其余按 is_captain desc + seq_no asc 排。"""
    members = (
        db.query(Member)
        .filter(Member.squad_id == squad_id)
        .order_by(
            Member.is_captain.desc(),
            Member.seq_no.asc(),
        )
        .all()
    )
    for i, m in enumerate(members):
        m.seq_no = i
    db.commit()


def confirm_nickname(db: Session, member_id: int, new_nickname: str, round_id: int | None = None) -> dict:
    """管理确认修改昵称（用于战报昵称不一致时的确认）。"""
    return update_member(db, member_id, current_nickname=new_nickname)
