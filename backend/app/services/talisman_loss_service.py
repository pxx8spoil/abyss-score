"""队长填写丢符层数服务。"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.abyss_result import AbyssResult
from app.models.squad import Squad
from app.models.talisman_loss import TalismanLoss
from app.services import calc_service


def get_round_roster(db: Session, round_id: int, squad_no: int | None = None) -> list[dict]:
    """返回某轮有效的队员名单（按小队、队内序号排序）。

    优先使用该轮战报结果（abyss_results）里的快照：历史轮次的名单不随后续
    换人变动，保证每周名单独立、至多 100 人；尚无战报的轮次（如本周）
    回退到当前花名册。

    返回结构与 manage_service.list_members 对齐：
      {uid, current_nickname, squad_no, seq_no}
    """
    results = db.query(AbyssResult).filter(AbyssResult.round_id == round_id).all()
    if results:
        squad_no_map = {s.id: s.squad_no for s in db.query(Squad).all()}
        rows = []
        for r in results:
            sn = squad_no_map.get(r.squad_id)
            if sn is None:
                continue
            rows.append({
                "uid": r.uid,
                "current_nickname": r.nickname_snapshot,
                "squad_no": sn,
                "_rank": r.raw_rank,
            })
        # 排序与“小队管理”一致：小队号 → 队长优先 → 管理序号；
        # 不在管理名单里的 uid（如已离队但仍在当周战报）按当周名次兜底
        from app.services.squad_roster_service import get_display_order
        display = get_display_order(db, round_id)

        def _order_key(row: dict):
            is_cap, seq = display.get(int(row["uid"]), (False, 99))
            return (row["squad_no"], not is_cap, seq, row["_rank"])

        rows.sort(key=_order_key)
        counters: dict[int, int] = {}
        for row in rows:
            disp = display.get(int(row["uid"]))
            idx = counters.get(row["squad_no"], 0)
            row["seq_no"] = disp[1] if disp and disp[1] < 99 else idx
            counters[row["squad_no"]] = idx + 1
            row.pop("_rank", None)
        if squad_no is not None:
            rows = [r for r in rows if r["squad_no"] == squad_no]
        return rows

    # 该轮无战报快照：使用当前花名册
    from app.services import manage_service
    return manage_service.list_members(db, squad_no=squad_no)


def submit_losses(
    db: Session,
    round_id: int,
    items: list[dict],
    submitted_by: str | None = None,
    scope_squad_no: int | None = None,
    confirm_historical_edit: bool = False,
    source_ip: str | None = None,
) -> dict:
    """批量提交本队丢符层数。

    items: [{uid, lost_layer}]
    scope_squad_no: 若提供，校验每个 uid 必须属于该轮该小队（防止越权）。
    提交后自动重新计算该轮成绩。
    已结算轮次默认拒绝；历史编辑需 confirm_historical_edit=true 并写审计。
    """
    from app.services import round_snapshot_service
    rnd = round_snapshot_service.require_editable(db, round_id, confirm_historical_edit)
    locked = round_snapshot_service.is_locked(rnd)
    old_map: dict[int, int] = {}
    if locked:
        old_map = {
            int(tl.uid): int(tl.lost_layer or 0)
            for tl in db.query(TalismanLoss).filter(TalismanLoss.round_id == round_id).all()
        }

    # 校验小队成员（旧轮次按战报快照名单，当前轮按花名册）
    squad_members: set[int] | None = None
    if scope_squad_no is not None:
        roster = get_round_roster(db, round_id, squad_no=scope_squad_no)
        squad_members = {int(m["uid"]) for m in roster}

    upserted = 0
    skipped: list[dict] = []
    request_map: dict[int, int] = {}
    for it in items:
        uid = int(it["uid"])
        lost = int(it.get("lost_layer", 0))
        if lost < 0:
            lost = 0
        if lost > settings.ABYSS_LAYER_MAX:
            # 超出当前最高层（含新增层）视为无效录入，不写库
            skipped.append({"uid": uid, "reason": "layer_out_of_range"})
            continue
        if squad_members is not None and uid not in squad_members:
            skipped.append({"uid": uid, "reason": "not_in_squad"})
            continue
        tl = db.query(TalismanLoss).filter(
            TalismanLoss.round_id == round_id,
            TalismanLoss.uid == uid,
        ).first()
        if tl is None:
            tl = TalismanLoss(
                round_id=round_id,
                uid=uid,
                lost_layer=lost,
                submitted_by=submitted_by,
            )
            db.add(tl)
        else:
            tl.lost_layer = lost
            tl.submitted_by = submitted_by
        request_map[uid] = lost
        upserted += 1

    db.commit()

    # 重新计算
    computed = calc_service.compute_round(db, round_id)

    if locked:
        new_map = {
            int(tl.uid): int(tl.lost_layer or 0)
            for tl in db.query(TalismanLoss).filter(TalismanLoss.round_id == round_id).all()
        }
        changes = []
        for uid in sorted(set(old_map) | set(new_map)):
            if old_map.get(uid) != new_map.get(uid):
                changes.append({
                    "field": f"uid{uid}.lost_layer",
                    "old": old_map.get(uid),
                    "new": new_map.get(uid),
                })
        round_snapshot_service.refresh_locked_snapshot(
            db, rnd, "talisman_loss", changes, submitted_by, source_ip,
            request_summary={"items": request_map},
        )

    return {"round_id": round_id, "upserted": upserted, "skipped": skipped, "computed_results": computed}


def get_losses(db: Session, round_id: int, squad_no: int | None = None) -> list[dict]:
    """查询丢符填写情况。

    昵称/小队归属一律取该轮有效名单（旧轮为战报快照），
    不能用当前花名册 JOIN —— 否则已离队成员的历史丢符会被过滤掉。
    """
    rows = db.query(TalismanLoss).filter(TalismanLoss.round_id == round_id).all()
    roster = get_round_roster(db, round_id)
    info: dict[int, tuple] = {
        int(m["uid"]): (m["current_nickname"], m["squad_no"]) for m in roster
    }

    # 指定小队时，以该轮名单的 uid 集合为准（名单外记录不返回）
    allowed_uids: set[int] | None = None
    if squad_no is not None:
        allowed_uids = {int(m["uid"]) for m in roster if m["squad_no"] == squad_no}

    out = []
    for tl in rows:
        if allowed_uids is not None and tl.uid not in allowed_uids:
            continue
        nick, sn = info.get(tl.uid, ("", None))
        out.append({
            "uid": tl.uid,
            "nickname": nick or "",
            "squad_no": sn,
            "lost_layer": tl.lost_layer,
            "submitted_by": tl.submitted_by,
            "submitted_at": tl.submitted_at,
        })
    return out
