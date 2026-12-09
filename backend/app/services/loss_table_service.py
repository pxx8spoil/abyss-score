"""队长填写表导入服务：解析 xlsx → 按昵称匹配 member → 写入 talisman_loss。"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.member import Member
from app.services import calc_service
from app.services.loss_table_parser import parse_loss_table_bytes


def import_loss_table(
    db: Session,
    file_bytes: bytes,
    round_id: int,
    confirm_historical_edit: bool = False,
    operator: str | None = None,
    source_ip: str | None = None,
) -> dict:
    """导入队长填写表。

    按昵称匹配 members.current_nickname（精确 + 包含两种）。
    匹配上的写入/更新 talisman_loss；未匹配的返回让管理处理。
    最后重新计算该轮；历史轮次需显式确认。
    """
    parsed = parse_loss_table_bytes(file_bytes)
    # 拉全部成员建昵称索引
    all_members = db.query(Member).all()
    nick_exact: dict[str, Member] = {}
    for m in all_members:
        nick_exact.setdefault(m.current_nickname.strip(), m)

    matched: list[dict] = []
    unmatched: list[dict] = []
    used_uids: set[int] = set()

    for row in parsed.rows:
        nick = row.nickname.strip()
        m = nick_exact.get(nick)
        if m is None:
            # 模糊：member 昵称包含队长昵称 或反之
            for mk, mv in nick_exact.items():
                if mv.uid in used_uids: continue
                if nick and (nick in mk or mk in nick) and len(nick) >= 2:
                    m = mv
                    break
        if m is None:
            unmatched.append({"nickname": nick, "squad_no": row.squad_no, "lost_layer": row.lost_layer})
            continue
        used_uids.add(m.uid)
        matched.append({"uid": m.uid, "nickname": m.current_nickname, "lost_layer": row.lost_layer,
                        "squad_no": row.squad_no})

    # 用 talisman_loss_service 批量写入
    from app.services import talisman_loss_service
    items = [{"uid": x["uid"], "lost_layer": x["lost_layer"]} for x in matched]
    upsert = talisman_loss_service.submit_losses(
        db,
        round_id=round_id,
        items=items,
        submitted_by=operator or "loss_table_import",
        scope_squad_no=None,
        confirm_historical_edit=confirm_historical_edit,
        source_ip=source_ip,
    )

    return {
        "round_id": round_id,
        "table_date": str(parsed.round_date) if parsed.round_date else None,
        "title": parsed.title,
        "total_rows": len(parsed.rows),
        "matched": len(matched),
        "unmatched_count": len(unmatched),
        "unmatched": unmatched[:50],
        "upserted": upsert["upserted"],
        "computed_results": upsert["computed_results"],
    }
