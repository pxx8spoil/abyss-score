"""管理端 + 队长端 API（无登录，靠网址保密）。

身份选择是前端状态：管理可访问全部；队长携带 squad_no 参数仅操作本队。
后端不做鉴权，但队长相关接口接受 squad_no 参数做范围约束。
"""
import os

from fastapi import APIRouter, Depends, File, UploadFile, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import issue_admin_token, require_admin
from app.models.abyss_round import AbyssRound
from app.models.battle_report import BattleReport
from app.models.season import Season
from app.services import abyss_service, boss_roster_service, high_cost_analysis, manage_service, query_service, talisman_loss_service

router = APIRouter(prefix="/admin", tags=["admin"])
# 需要管理端 token 的接口统一挂在这个 router 上
admin_router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])


def _client_ip(request: Request | None) -> str:
    """取来源 IP；反向代理场景优先 X-Forwarded-For 第一个地址。"""
    if request is None:
        return ""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    return (request.client.host if request.client else "")[:64]


# ===== 身份选择说明（前端用）=====
@router.get("/identity/info")
def identity_info():
    """身份选择页说明：管理/队长，队长需选小队 0-9。"""
    return {
        "roles": [
            {"role": "admin", "label": "管理", "need_squad": False},
            {"role": "captain", "label": "队长", "need_squad": True, "squad_range": [0, 9]},
        ],
        "note": "无登录，靠网址保密。队长操作需携带 squad_no。",
    }


# ===== 赛季 Boss 名单（可编辑/确认）=====
@admin_router.get("/season-bosses/field-spec")
def season_boss_field_spec():
    """可导入字段说明（管理页面后续接入）。"""
    return {
        "fields": boss_roster_service.FIELD_SPEC,
        "status_rule": "只有 status=confirmed 且 is_active=true 的记录参与匹配；draft 只做预览提示；disabled 不参与。",
        "import_endpoint": "POST /api/admin/season-bosses/import",
        "example": {
            "season_id": 4,
            "default_status": "draft",
            "rows": [
                {"canonical_name": "优子", "aliases": ["优子（未翻车队伍速2）"],
                 "is_high_cost": True, "note": "来源：S17-W46 L66,69"},
                {"canonical_name": "残心 优子", "aliases": ["残心 优子"],
                 "alias_of": "残心优子", "is_high_cost": False},
            ],
        },
    }


@admin_router.get("/season-bosses")
def list_season_bosses(
    season_id: int | None = None,
    status: str | None = None,
    keyword: str | None = None,
    db: Session = Depends(get_db),
):
    """查询 Boss 名单；返回出现过的赛季/周/层，便于定稿。"""
    return boss_roster_service.list_bosses(db, season_id=season_id, status=status, keyword=keyword)


@admin_router.post("/season-bosses")
def create_season_boss(payload: dict, db: Session = Depends(get_db)):
    try:
        return boss_roster_service.create_boss(db, payload)
    except (KeyError, ValueError) as e:
        raise HTTPException(400, str(e))


@admin_router.post("/season-bosses/batch-confirm")
def batch_confirm_season_bosses(payload: dict, db: Session = Depends(get_db)):
    """批量确认。payload: {ids:[...]} 或 {season_id:4}；可带 confirmed_by。"""
    try:
        return boss_roster_service.batch_confirm(
            db,
            ids=payload.get("ids"),
            season_id=payload.get("season_id"),
            confirmed_by=payload.get("confirmed_by", "admin"),
        )
    except (KeyError, ValueError) as e:
        raise HTTPException(400, str(e))


@admin_router.post("/season-bosses/import")
def import_season_bosses(payload: dict, db: Session = Depends(get_db)):
    """批量导入/更新。payload: {season_id, default_status, rows:[...]}"""
    try:
        return boss_roster_service.import_bosses(
            db,
            season_id=int(payload["season_id"]),
            rows=payload.get("rows", []),
            default_status=payload.get("default_status", "draft"),
            overwrite_confirmed=bool(payload.get("overwrite_confirmed", False)),
        )
    except (KeyError, ValueError) as e:
        raise HTTPException(400, str(e))


@admin_router.get("/season-bosses/match-preview")
def preview_season_boss_match(
    name: str,
    season_id: int,
    db: Session = Depends(get_db),
):
    """预览一个原始 Boss 名的匹配结果；draft 只作为候选提示。"""
    return boss_roster_service.preview_match(db, name, season_id)


@admin_router.get("/season-bosses/grouped")
def list_season_bosses_grouped(
    season_id: int | None = None,
    status: str | None = None,
    keyword: str | None = None,
    db: Session = Depends(get_db),
):
    """按规范名归并的名单：别名折叠、出现记录聚合、重复检测。"""
    return boss_roster_service.list_bosses_grouped(
        db, season_id=season_id, status=status, keyword=keyword
    )


@admin_router.post("/season-bosses/merge")
def merge_season_bosses(payload: dict, db: Session = Depends(get_db)):
    """合并重复记录。payload: {keep_id, merge_ids:[...], changed_by}"""
    try:
        return boss_roster_service.merge_bosses(
            db,
            keep_id=int(payload["keep_id"]),
            merge_ids=payload.get("merge_ids") or [],
            changed_by=payload.get("changed_by") or "admin",
        )
    except (KeyError, ValueError) as e:
        raise HTTPException(400, str(e))


@admin_router.post("/season-bosses/rematch")
def rematch_season_bosses(payload: dict | None = None, db: Session = Depends(get_db)):
    """重新匹配历史 Boss 记录；payload 传 season_id 只跑该赛季，否则全量。"""
    season_id = (payload or {}).get("season_id")
    if season_id:
        return boss_roster_service.rematch_season(db, int(season_id))
    return boss_roster_service.rematch_all(db)


@admin_router.put("/season-bosses/{boss_id}")
def update_season_boss(boss_id: int, payload: dict, db: Session = Depends(get_db)):
    payload = dict(payload)
    should_rematch = payload.pop("rematch", True)
    try:
        return boss_roster_service.update_boss(db, boss_id, payload, rematch=bool(should_rematch))
    except ValueError as e:
        raise HTTPException(400, str(e))


@admin_router.delete("/season-bosses/{boss_id}")
def delete_season_boss(boss_id: int, db: Session = Depends(get_db)):
    try:
        return boss_roster_service.delete_boss(db, boss_id)
    except ValueError as e:
        raise HTTPException(400, str(e))


# ===== 数据驱动的高消耗候选 =====
@admin_router.get("/high-cost-candidates")
def get_high_cost_candidates(
    abs_threshold: float = 10.0,
    ratio_threshold: float = 0.5,
    db: Session = Depends(get_db),
):
    """按历史丢符统计高消耗候选；只给建议，不自动确认。"""
    return high_cost_analysis.analyze_high_cost(
        db, abs_threshold=abs_threshold, ratio_threshold=ratio_threshold
    )


@admin_router.post("/high-cost-candidates/refresh")
def refresh_high_cost_candidates(
    abs_threshold: float = 10.0,
    ratio_threshold: float = 0.5,
    db: Session = Depends(get_db),
):
    """重新计算并把候选写回 season_boss；is_high_cost 保留建议，high_cost_status 保持 draft。"""
    analysis = high_cost_analysis.analyze_high_cost(
        db, abs_threshold=abs_threshold, ratio_threshold=ratio_threshold
    )
    flags = high_cost_analysis.refresh_high_cost_flags(db, analysis)
    return {"flags": flags, "candidates": analysis["candidates"]}


# ===== 赛季 =====
def _deactivate_other_seasons(db: Session, except_id: int | None = None) -> None:
    """保证同一时间只有一个活跃赛季。"""
    q = db.query(Season).filter(Season.is_active == True)  # noqa: E712
    if except_id is not None:
        q = q.filter(Season.id != except_id)
    for s in q.all():
        s.is_active = False


@admin_router.post("/seasons")
def create_season(payload: dict, db: Session = Depends(get_db)):
    """创建新赛季。若设为活跃赛季，自动创建第一轮（日期=下周五，week_key 取该日的 ISO 自然周）。"""
    code = (payload.get("season_code") or "").strip()
    if not code:
        raise HTTPException(status_code=400, detail="赛季名称不能为空")
    if len(code) > 16:
        raise HTTPException(status_code=400, detail="赛季名称最长 16 个字符")
    if db.query(Season).filter(Season.season_code == code).first():
        raise HTTPException(status_code=400, detail=f"赛季 {code} 已存在")
    is_active = payload.get("is_active", True)
    if is_active:
        _deactivate_other_seasons(db)
    s = Season(
        season_code=code,
        start_date=payload.get("start_date"),
        end_date=payload.get("end_date"),
        is_active=bool(is_active),
    )
    db.add(s)
    db.commit()
    db.refresh(s)

    # 若为活跃赛季，自动创建第一轮 AbyssRound，避免前端轮次列表为空
    if is_active:
        from datetime import date, timedelta
        from app.services.round_service import _next_friday
        from app.models.abyss_round import AbyssRound
        # 跳过可能的占位测试赛季 id=1（season_code 如 "测试"）
        existing_count = db.query(AbyssRound).filter(AbyssRound.season_id == s.id).count()
        if existing_count == 0:
            today = date.today()
            rd = _next_friday(today)
            # week_key 跟随自然周（ISO），与战报上传路径一致，避免新赛季固定从 W01 开始
            wk = f"{s.season_code}-W{rd.isocalendar().week:02d}"
            # 若该周次已存在（防御性，如跨年周号回绕），顺延到下一个自然周
            while db.query(AbyssRound).filter_by(season_id=s.id, week_key=wk).first():
                rd = rd + timedelta(days=7)
                wk = f"{s.season_code}-W{rd.isocalendar().week:02d}"
            db.add(AbyssRound(
                season_id=s.id,
                round_date=rd,
                week_key=wk,
                title=f"自动创建-{wk}",
            ))
            db.commit()

    return {"id": s.id, "season_code": s.season_code, "is_active": s.is_active}


@admin_router.put("/seasons/{season_id}")
def update_season(season_id: int, payload: dict, db: Session = Depends(get_db)):
    """修改赛季：season_code 改名；is_active 切换当前赛季（同时唯一化）。"""
    s = db.get(Season, season_id)
    if s is None:
        raise HTTPException(status_code=404, detail="赛季不存在")
    if "season_code" in payload:
        code = (payload.get("season_code") or "").strip()
        if not code:
            raise HTTPException(status_code=400, detail="赛季名称不能为空")
        if len(code) > 16:
            raise HTTPException(status_code=400, detail="赛季名称最长 16 个字符")
        exists = db.query(Season).filter(
            Season.season_code == code, Season.id != season_id
        ).first()
        if exists:
            raise HTTPException(status_code=400, detail=f"赛季 {code} 已存在")
        s.season_code = code
    if "is_active" in payload:
        if payload["is_active"]:
            _deactivate_other_seasons(db, except_id=s.id)
        s.is_active = bool(payload["is_active"])
    db.commit()
    db.refresh(s)
    return {"id": s.id, "season_code": s.season_code, "is_active": s.is_active}


# ===== 小队 =====
@admin_router.get("/squads")
def list_squads(db: Session = Depends(get_db)):
    return manage_service.list_squads(db)


@admin_router.put("/squads/{squad_no}")
def upsert_squad(squad_no: int, payload: dict, db: Session = Depends(get_db)):
    return manage_service.upsert_squad(db, squad_no=squad_no, name=payload.get("name"))


# ===== 成员 =====
@router.get("/members")
def list_members(squad_no: int | None = None, db: Session = Depends(get_db)):
    return manage_service.list_members(db, squad_no=squad_no)


@admin_router.post("/members")
def create_member(payload: dict, db: Session = Depends(get_db)):
    try:
        return manage_service.create_member(
            db,
            uid=int(payload["uid"]),
            squad_id=payload.get("squad_id"),
            seq_no=payload.get("seq_no"),
            current_nickname=payload["current_nickname"],
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@admin_router.put("/members/{member_id}")
def update_member(member_id: int, payload: dict, db: Session = Depends(get_db)):
    try:
        return manage_service.update_member(
            db, member_id=member_id,
            squad_id=payload.get("squad_id"),
            seq_no=payload.get("seq_no"),
            current_nickname=payload.get("current_nickname"),
        )
    except ValueError as e:
        raise HTTPException(404, str(e))


@admin_router.delete("/members/{member_id}")
def delete_member(member_id: int, db: Session = Depends(get_db)):
    """从花名册彻底删除成员（成员管理用）。"""
    ok = manage_service.delete_member(db, member_id)
    return {"deleted": ok}


@admin_router.put("/members/{member_id}/remove-from-squad")
def remove_from_squad(member_id: int, db: Session = Depends(get_db)):
    """仅从当前小队移出（小队管理用），不删除成员记录。"""
    try:
        return manage_service.remove_from_squad(db, member_id)
    except ValueError as e:
        raise HTTPException(404, str(e))


@admin_router.put("/members/{member_id}/set-captain")
def set_captain(member_id: int, db: Session = Depends(get_db)):
    """设为队长（自动固定在 seq_no=0）。"""
    try:
        return manage_service.set_captain(db, member_id)
    except ValueError as e:
        raise HTTPException(400, str(e))


@admin_router.put("/members/{member_id}/unset-captain")
def unset_captain(member_id: int, db: Session = Depends(get_db)):
    """取消队长标记（不移出小队）。"""
    try:
        return manage_service.unset_captain(db, member_id)
    except ValueError as e:
        raise HTTPException(404, str(e))


@admin_router.put("/members/{member_id}/assign-squad/{squad_no}")
def assign_squad(member_id: int, squad_no: int, db: Session = Depends(get_db)):
    try:
        return manage_service.assign_squad_by_squad_no(db, member_id, squad_no)
    except ValueError as e:
        raise HTTPException(400, str(e))


@admin_router.put("/members/{member_id}/confirm-nickname")
def confirm_nickname(member_id: int, payload: dict, db: Session = Depends(get_db)):
    """管理确认修改昵称（处理战报昵称不一致）。"""
    try:
        return manage_service.confirm_nickname(db, member_id, payload["current_nickname"])
    except ValueError as e:
        raise HTTPException(404, str(e))


@admin_router.post("/members/import")
def import_members(payload: dict, db: Session = Depends(get_db)):
    """批量导入成员。payload: {squad_no, members: [{uid, current_nickname, seq_no?}]}"""
    squad_no = payload["squad_no"]
    s = db.query(__import__("app.models.squad", fromlist=["Squad"]).Squad).filter_by(squad_no=squad_no).first()
    if s is None:
        raise HTTPException(400, f"小队 {squad_no} 不存在")
    created, skipped = [], []
    for m in payload.get("members", []):
        try:
            r = manage_service.create_member(
                db, uid=int(m["uid"]), squad_id=s.id,
                seq_no=m.get("seq_no"), current_nickname=m["current_nickname"],
            )
            created.append(r)
        except ValueError as e:
            skipped.append({"uid": m.get("uid"), "reason": str(e)})
    return {"created": len(created), "skipped": skipped}


# ===== 轮次推进 =====
@admin_router.post("/rounds/{round_id}/settle")
def settle_round_endpoint(
    round_id: int,
    request: Request,
    operator: str | None = Query(None),
    db: Session = Depends(get_db),
):
    """手动结算并锁定某轮：生成成绩快照，之后普通编辑返回 400。"""
    from app.services import round_snapshot_service
    try:
        return round_snapshot_service.settle_round(
            db, round_id, reason="manual", operator=operator or "admin"
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@admin_router.get("/rounds/{round_id}/snapshot")
def get_round_snapshot(round_id: int, db: Session = Depends(get_db)):
    """查看某轮结算快照与锁定状态。"""
    from app.services import round_snapshot_service
    rnd = db.get(AbyssRound, round_id)
    if rnd is None:
        raise HTTPException(404, f"轮次 {round_id} 不存在")
    return {
        "round_id": rnd.id,
        "season_id": rnd.season_id,
        "week_key": rnd.week_key,
        "is_locked": round_snapshot_service.is_locked(rnd),
        "snapshot_at": str(rnd.snapshot_at) if rnd.snapshot_at else None,
        "snapshot_edited_at": str(rnd.snapshot_edited_at) if rnd.snapshot_edited_at else None,
        "snapshot": rnd.snapshot_payload,
    }


@admin_router.post("/advance-round")
def advance_round(payload: dict, db: Session = Depends(get_db)):
    """结束当前轮并进入下一轮（保留当前轮丢符历史，不做删除）。

    payload: { season_id, current_round_id }
    """
    from app.services import round_service
    try:
        return round_service.advance_round(db, int(payload["season_id"]), int(payload["current_round_id"]))
    except KeyError as e:
        raise HTTPException(400, f"缺少参数 {e}")
    except ValueError as e:
        raise HTTPException(400, str(e))


# ===== 每周小队名单快照 =====
@admin_router.post("/squad-roster/save")
def save_squad_roster(payload: dict, db: Session = Depends(get_db)):
    """保存当前小队名单为某轮周快照（作为下一周比对基线）。"""
    from app.services import squad_roster_service
    try:
        return squad_roster_service.save_round_roster(db, int(payload["round_id"]))
    except KeyError as e:
        raise HTTPException(400, f"缺少参数 {e}")
    except ValueError as e:
        raise HTTPException(400, str(e))


@admin_router.get("/squad-roster/status")
def squad_roster_status(round_id: int, db: Session = Depends(get_db)):
    """该轮小队是否已保存 + 当前名单相对上周的新入/调队情况。"""
    from app.services import squad_roster_service
    return squad_roster_service.get_status(db, round_id)


# ===== 战报上传 =====
@admin_router.post("/battle-reports/upload")
async def upload_battle_report(
    request: Request,
    file: UploadFile = File(...),
    season_id: int | None = Query(None),
    week_key: str | None = Query(None),
    confirm_historical_edit: bool = Query(False),
    operator: str | None = Query(None),
    db: Session = Depends(get_db),
):
    """上传官方战报 xlsx。自动解析→双匹配→建轮次→计算。

    已结算轮次默认拒绝覆盖；确认后可覆盖，并刷新快照 + 写审计。
    """
    data = await file.read()
    try:
        result = abyss_service.upload_battle_report(
            db, data, season_id=season_id, week_key=week_key,
            confirm_historical_edit=confirm_historical_edit,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    if confirm_historical_edit:
        from app.services import round_snapshot_service
        rnd = db.get(AbyssRound, result["round_id"])
        if rnd is not None and round_snapshot_service.is_locked(rnd):
            round_snapshot_service.refresh_locked_snapshot(
                db, rnd, "upload_battle_report",
                [{"field": "battle_report", "old": None,
                  "new": {"total_rows": result.get("total_rows"),
                          "computed_results": result.get("computed_results")}}],
                operator or "admin", _client_ip(request),
            )
    return result


@admin_router.get("/battle-reports")
def get_battle_reports(round_id: int, db: Session = Depends(get_db)):
    rows = db.query(BattleReport).filter(BattleReport.round_id == round_id).all()
    return [{"uid": r.uid, "nickname_snapshot": r.nickname_snapshot, "raw_rank": r.raw_rank,
             "raw_damage": r.raw_damage, "challenge_count": r.challenge_count,
             "nickname_mismatch": r.nickname_mismatch} for r in rows]


# ===== 队长填写丢符 =====
@router.post("/talisman-loss")
def submit_talisman_loss(payload: dict, request: Request, db: Session = Depends(get_db)):
    """队长批量提交本队丢符层数。
    payload: {round_id, squad_no(队长身份), items: [{uid, lost_layer}],
              confirm_historical_edit?, operator?}
    """
    try:
        return talisman_loss_service.submit_losses(
            db,
            round_id=int(payload["round_id"]),
            items=payload["items"],
            submitted_by=payload.get("submitted_by", f"captain-{payload.get('squad_no')}"),
            scope_squad_no=payload.get("squad_no"),
            confirm_historical_edit=bool(payload.get("confirm_historical_edit")),
            source_ip=_client_ip(request),
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/talisman-loss")
def get_talisman_loss(round_id: int, squad_no: int | None = None, db: Session = Depends(get_db)):
    return talisman_loss_service.get_losses(db, round_id=round_id, squad_no=squad_no)


@router.get("/round-roster")
def get_round_roster(round_id: int, squad_no: int | None = None, db: Session = Depends(get_db)):
    """某轮的有效队员名单：旧轮次取战报快照，新轮次取当前花名册。"""
    return talisman_loss_service.get_round_roster(db, round_id=round_id, squad_no=squad_no)


@admin_router.post("/talisman-loss/import-upload")
async def import_loss_table_upload(
    request: Request,
    round_id: int = Query(...),
    file: UploadFile = File(...),
    confirm_historical_edit: bool = Query(False),
    operator: str | None = Query(None),
    db: Session = Depends(get_db),
):
    """上传队长填写表 xlsx，自动解析+按昵称匹配+写入丢符层数。

    队长表格式：左半 B-G 列(队伍5-9)，右半 H-L 列(队伍0-4)。
    日期由表内标题提取，但写入以 round_id 指定的轮次为准。
    已结算轮次需确认后才能导入。
    """
    from app.services import loss_table_service
    data = await file.read()
    try:
        return loss_table_service.import_loss_table(
            db, data, round_id=round_id,
            confirm_historical_edit=confirm_historical_edit,
            operator=operator, source_ip=_client_ip(request),
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


# ===== 完整成绩查询（管理/队长）=====
@router.get("/results/full")
def get_full_results(round_id: int, db: Session = Depends(get_db)):
    return query_service.get_full_results(db, round_id)


@router.get("/results/abyss-table")
def get_admin_abyss_table(round_id: int, db: Session = Depends(get_db)):
    """管理版深渊表（含丢符细节）。"""
    return query_service.get_abyss_table(db, round_id, public=False)


@admin_router.get("/results/bottom15")
def get_bottom15_stats(season_id: int | None = None, min_count: int = 1, db: Session = Depends(get_db)):
    """后15名劝退预警统计（管理可见）。"""
    return query_service.get_bottom15_stats(db, season_id=season_id, min_count=min_count)


@router.post("/results/recompute")
def recompute(
    request: Request,
    round_id: int,
    confirm_historical_edit: bool = Query(False),
    operator: str | None = Query(None),
    db: Session = Depends(get_db),
):
    """手动重新计算某轮（如改了丢符或符伤害表后）。

    已结算轮次默认拒绝；确认后重算并刷新快照 + 写审计。
    """
    from app.services import round_snapshot_service
    try:
        n = round_snapshot_service.recompute_and_refresh(
            db, round_id,
            confirm_historical_edit=confirm_historical_edit,
            operator=operator or "admin", source_ip=_client_ip(request),
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"round_id": round_id, "computed": n}


# ===== 家族花名册同步 =====
@admin_router.post("/roster/sync-upload")
async def sync_roster_upload(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """上传家族花名册 xlsx，按 UID 同步成员：
    - 保留：花名册+DB 都有，昵称若变则更新
    - 新增：花名册有 DB 没有，自动按 0-9 队顺序填入（每队最多 10 人）
    - 移除：DB 有花名册没有，删除 member（后15名历史数据按 uid 保留）
    """
    from app.services import roster_service
    data = await file.read()
    try:
        return roster_service.sync_roster(db, data)
    except ValueError as e:
        raise HTTPException(400, str(e))


# ===== 导出深渊表为 CSV =====
@router.get("/export/abyss-table")
def export_abyss_table(round_id: int, db: Session = Depends(get_db)):
    """导出深渊表为 CSV（便于管理分享到家族群）。"""
    import csv, io
    from fastapi.responses import StreamingResponse

    table = query_service.get_abyss_table(db, round_id, public=False)
    buf = io.StringIO()
    buf.write("\ufeff")  # BOM for Excel
    writer = csv.writer(buf)
    writer.writerow([f"深渊表 {table['round_date']} ({table['week_key']})"])
    writer.writerow(["小队", "队内序号", "去符后名次", "原始名次", "UID", "昵称", "原始伤害",
                     "丢符层数", "符伤害", "去符后伤害", "名次波动", "是否后15名"])
    for sq in table["squads"]:
        squad_label = "未分配" if sq["squad_no"] is None else f"第{sq['squad_no']}队"
        for i, m in enumerate(sq["members"], 1):
            writer.writerow([
                squad_label, i, m["net_rank"], m["raw_rank"], m["uid"], m["nickname"],
                m["raw_damage"], m.get("lost_layer", 0), m.get("talisman_damage", 0),
                m["net_damage"], m["rank_delta"], "是" if m.get("is_bottom15") else "",
            ])
        writer.writerow([squad_label, "", "", "", "", "平均排名", "", "", "", "", f"{sq['avg_rank']}", ""])
        writer.writerow([])
    buf.seek(0)
    fname = f"abyss_table_{table['round_date']}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"},
    )


# ===== 导出高清图片（PIL）=====
@admin_router.get("/export/squad-table-image")
def export_squad_table_image(round_id: int | None = None, db: Session = Depends(get_db)):
    """导出小队管理表为高清 PNG（新入/调队成员黄色高亮）。"""
    from app.services import image_export_service
    from fastapi.responses import Response
    img_bytes = image_export_service.render_squad_table_image(db, round_id=round_id)
    fname = f"squad_table_{round_id}.png" if round_id else "squad_table.png"
    return Response(
        content=img_bytes, media_type="image/png",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/export/abyss-table-image")
def export_abyss_table_image(round_id: int, db: Session = Depends(get_db)):
    """导出深渊表为高清 PNG（公开版，隐藏丢符细节，给队员看）。"""
    from app.services import image_export_service
    from fastapi.responses import Response
    img_bytes = image_export_service.render_abyss_table_image(db, round_id, public=True)
    return Response(
        content=img_bytes, media_type="image/png",
        headers={"Content-Disposition": f'attachment; filename="abyss_table_{round_id}.png"'},
    )


# ===== 管理端密码校验 =====
# 从环境变量读取（见 .env.example）；未配置时一律拒绝
ADMIN_PASSWORD = os.getenv("ABYSS_ADMIN_PASSWORD", "")


@router.post("/verify-password")
def verify_password(payload: dict):
    """校验管理端密码。"""
    ok = bool(ADMIN_PASSWORD) and (payload.get("password") or "") == ADMIN_PASSWORD
    return {"ok": ok}


@router.post("/login")
def admin_login(payload: dict):
    """校验管理端密码并签发带过期时间的 HMAC token。"""
    if not ADMIN_PASSWORD or (payload.get("password") or "") != ADMIN_PASSWORD:
        raise HTTPException(401, "管理密码错误")
    try:
        return issue_admin_token()
    except RuntimeError as e:
        raise HTTPException(503, str(e))


# ===== 符数推断（规则配置 + 本周结果 + 逐层明细）=====
def _current_forecast_lock_status(db: Session, cfg: dict | None = None) -> dict | None:
    """当前轮次的锁定期状态，供设置页展示；没有轮次时返回 None。"""
    from app.services.talisman_forecast import service as forecast_service
    try:
        rnd = forecast_service.resolve_current_round(db)
    except ValueError:
        return None
    return forecast_service.forecast_lock_status(db, rnd, cfg)


@admin_router.get("/forecast/settings")
def get_forecast_settings(db: Session = Depends(get_db)):
    """推断规则配置：当前值、默认值、最近变更日志、当前锁定状态。"""
    from app.services import forecast_settings_service
    cfg = forecast_settings_service.get_settings(db)
    return {
        "settings": cfg,
        "defaults": forecast_settings_service.defaults(),
        "logs": forecast_settings_service.list_logs(db, limit=20),
        "lock_status": _current_forecast_lock_status(db, cfg),
    }


@admin_router.put("/forecast/settings")
def update_forecast_settings(payload: dict, db: Session = Depends(get_db)):
    """保存推断规则；只影响之后的运行，不改历史推断记录。"""
    from app.services import forecast_settings_service
    try:
        settings_data = forecast_settings_service.update_settings(
            db, payload, changed_by=payload.get("updated_by") or "admin"
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {
        "settings": settings_data,
        "defaults": forecast_settings_service.defaults(),
        "logs": forecast_settings_service.list_logs(db, limit=20),
        "lock_status": _current_forecast_lock_status(db, settings_data),
    }


@admin_router.get("/forecast/current")
def get_forecast_current(round_id: int | None = None, db: Session = Depends(get_db)):
    """当前周次的推断结果；尚未运行时自动跑一次并落库。"""
    from app.services.talisman_forecast import service as forecast_service
    try:
        return forecast_service.get_current_forecast(db, round_id)
    except ValueError as e:
        raise HTTPException(400, str(e))


@admin_router.post("/forecast/rounds/ensure-current")
def ensure_current_forecast_round(created_by: str | None = None, db: Session = Depends(get_db)):
    """幂等确保本周五那一场存在；只新建当周轮次，不改历史轮次。"""
    from app.services.talisman_forecast import service as forecast_service
    try:
        return forecast_service.ensure_current_week_round(db, created_by=created_by)
    except ValueError as e:
        raise HTTPException(400, str(e))


@admin_router.get("/forecast/current/layers")
def get_forecast_current_layers(round_id: int | None = None, db: Session = Depends(get_db)):
    """当前周次的逐层方案明细（含预算余量）。"""
    from app.services.talisman_forecast import service as forecast_service
    try:
        return forecast_service.get_current_layers(db, round_id)
    except ValueError as e:
        raise HTTPException(400, str(e))


@admin_router.post("/forecast/run")
def run_forecast(
    round_id: int | None = None,
    created_by: str | None = None,
    attribute_raw: str | None = None,
    attribute: str | None = None,
    save_attribute: bool = False,
    db: Session = Depends(get_db),
):
    """按当前规则重新推断；锁定期返回 403。

    attribute_raw（或 attribute）传入时覆盖本轮属性用于本次推断；
    默认不回写 abyss_rounds.element，传 save_attribute=true 才回写。
    """
    from app.services.talisman_forecast import service as forecast_service
    raw_attribute = attribute_raw if attribute_raw is not None else attribute
    try:
        return forecast_service.run_forecast(
            db,
            round_id,
            created_by=created_by,
            attribute_raw=raw_attribute,
            save_attribute=bool(save_attribute),
        )
    except forecast_service.ForecastLockedError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@admin_router.post("/forecast/similar-weeks")
def query_similar_weeks(payload: dict | None = None, db: Session = Depends(get_db)):
    """相似周查询：按属性等级匹配历史周次（同档优先，其次相差 1 档）。

    payload: { round_id?, attribute_raw?, save_attribute?, season_ids?,
               levels?, attributes?, created_by? }
    逐层丢符数据由前端展开时复用 /admin/loss-stats/layer-info。
    """
    from app.services.talisman_forecast import similar_weeks
    payload = payload or {}
    try:
        return similar_weeks.query_similar_weeks(
            db,
            round_id=payload.get("round_id") or None,
            attribute_raw=payload.get("attribute_raw"),
            save_attribute=bool(payload.get("save_attribute")),
            season_ids=payload.get("season_ids"),
            levels=payload.get("levels"),
            attributes_filter=payload.get("attributes"),
            created_by=payload.get("created_by") or "admin",
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@admin_router.get("/forecast/records")
def list_forecast_records(
    week_key: str | None = None,
    round_id: int | None = None,
    limit: int = 50,
    db: Session = Depends(get_db),
):
    """推断记录列表：支持按 week_key / round_id 查询。"""
    from app.services.talisman_forecast import service as forecast_service
    try:
        return {"records": forecast_service.list_forecast_records(db, week_key, round_id, limit)}
    except ValueError as e:
        raise HTTPException(400, str(e))


# ===== Agent 推断（大模型，与规则引擎并排对比）=====
@admin_router.get("/forecast/agent/models")
def get_agent_models(db: Session = Depends(get_db)):
    """可用模型列表（只返回启用项），has_key 表示对应环境变量是否已配置。"""
    from app.services import agent_forecast_service
    return agent_forecast_service.list_models(db)


@admin_router.patch("/forecast/agent/models/{model_id}")
def update_agent_model(model_id: str, payload: dict, db: Session = Depends(get_db)):
    """更新模型参数（当前仅支持 enable_thinking 开关）。"""
    from app.services import agent_forecast_service
    try:
        return agent_forecast_service.update_model_params(
            db, model_id, enable_thinking=payload.get("enable_thinking")
        )
    except agent_forecast_service.AgentError as e:
        raise HTTPException(e.status_code, str(e))


@admin_router.post("/forecast/agent/run")
def submit_agent_forecast(payload: dict, db: Session = Depends(get_db)):
    """异步提交推断任务，立即返回 task_id；用 /task/{task_id} 轮询结果。

    payload: {round_id, attribute_raw, model_id, created_by?}
    """
    from app.services import agent_forecast_service
    if payload.get("round_id") is None:
        raise HTTPException(400, "缺少 round_id")
    if payload.get("model_id") in (None, ""):
        raise HTTPException(400, "缺少 model_id")
    try:
        return agent_forecast_service.submit_agent_task(
            db,
            round_id=int(payload["round_id"]),
            attribute_raw=payload.get("attribute_raw"),
            model_id=payload["model_id"],
            created_by=payload.get("created_by") or "admin",
        )
    except agent_forecast_service.AgentError as e:
        raise HTTPException(e.status_code, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@admin_router.post("/forecast/agent/run-sync")
def run_agent_forecast_sync(payload: dict, db: Session = Depends(get_db)):
    """同步调试接口：阻塞等待模型返回，仅供排查使用。"""
    from app.services import agent_forecast_service
    if payload.get("round_id") is None:
        raise HTTPException(400, "缺少 round_id")
    if payload.get("model_id") in (None, ""):
        raise HTTPException(400, "缺少 model_id")
    try:
        return agent_forecast_service.run_agent_forecast(
            db,
            round_id=int(payload["round_id"]),
            attribute_raw=payload.get("attribute_raw"),
            model_id=payload["model_id"],
            created_by=payload.get("created_by") or "admin",
        )
    except agent_forecast_service.AgentError as e:
        raise HTTPException(e.status_code, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@admin_router.get("/forecast/agent/task/latest")
def get_latest_agent_task(db: Session = Depends(get_db)):
    """返回最近一条 pending/running 任务，供刷新后恢复进度。"""
    from app.services import agent_forecast_service
    return agent_forecast_service.get_latest_active_task(db)


@admin_router.get("/forecast/agent/task/{task_id}")
def get_agent_task(task_id: int, db: Session = Depends(get_db)):
    """查询任务状态与结果（pending/running/success/error/interrupted）。"""
    from app.services import agent_forecast_service
    try:
        return agent_forecast_service.get_agent_task(db, task_id)
    except agent_forecast_service.AgentError as e:
        raise HTTPException(e.status_code, str(e))


@admin_router.get("/forecast/agent/history")
def list_agent_forecast_history(
    page: int = 1,
    page_size: int = 20,
    db: Session = Depends(get_db),
):
    """Agent 推断历史（分页，新→旧）。"""
    from app.services import agent_forecast_service
    return agent_forecast_service.list_agent_history(db, page=page, page_size=page_size)


@admin_router.get("/forecast/agent/prompt")
def get_agent_prompt(db: Session = Depends(get_db)):
    """当前生效提示词、历史版本与默认内容。"""
    from app.services import agent_forecast_service
    return agent_forecast_service.get_prompt_payload(db)


@admin_router.put("/forecast/agent/prompt")
def save_agent_prompt(payload: dict, db: Session = Depends(get_db)):
    """保存为新版本；传 rollback_version 可把历史版本复制为最新版本。"""
    from app.services import agent_forecast_service
    try:
        return agent_forecast_service.save_prompt_version(
            db, payload, updated_by=payload.get("updated_by") or "admin"
        )
    except agent_forecast_service.AgentError as e:
        raise HTTPException(e.status_code, str(e))


# ===== 属性等级 / 别名配置 =====
@admin_router.get("/forecast/attributes")
def get_attribute_config(db: Session = Depends(get_db)):
    """属性等级配置：当前值、默认值、最近变更日志。"""
    from app.services import attribute_config_service
    return {
        "config": attribute_config_service.get_config(db),
        "defaults": attribute_config_service.defaults(),
        "logs": attribute_config_service.list_logs(db, limit=20),
    }


@admin_router.put("/forecast/attributes")
def update_attribute_config(payload: dict, db: Session = Depends(get_db)):
    """保存属性配置；下次推断立即生效，历史推断记录不变。"""
    from app.services import attribute_config_service
    try:
        cfg = attribute_config_service.update_config(
            db, payload, changed_by=payload.get("updated_by") or "admin"
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {
        "config": cfg,
        "defaults": attribute_config_service.defaults(),
        "logs": attribute_config_service.list_logs(db, limit=20),
    }


@admin_router.post("/forecast/attributes/preview")
def preview_attribute_config(payload: dict, db: Session = Depends(get_db)):
    """按当前或表单中的配置试算一段属性原文，不写库。"""
    from app.services import attribute_config_service
    from app.services.talisman_forecast import attributes
    raw = str(payload.get("raw") or "").strip()
    if not raw:
        raise HTTPException(400, "请输入属性原文")
    try:
        tier = (
            attribute_config_service.validate_config(payload["config"])
            if payload.get("config") is not None
            else attribute_config_service.get_config(db)
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    info = attributes.normalize_attribute(raw, tier=tier)
    legacy_info = attributes.normalize_attribute(raw, tier={**tier, "level_scheme": "legacy"})
    scored_info = attributes.normalize_attribute(raw, tier={**tier, "level_scheme": "multi_tier"})
    level_counts = _level_sample_counts(db, tier)
    min_samples = int(tier.get("min_samples_per_tier") or 0)
    same_count = level_counts.get(info["level"], 0)
    multi = attributes.level_scheme(tier) == "multi_tier"
    window_default = int(tier.get("level_window_default") or 0) if multi else 0
    target_rank = attributes.tier_rank_map(tier).get(info["level"])
    window_levels = []
    if multi and target_rank is not None:
        window_levels = sorted(
            name for name, rank in attributes.tier_rank_map(tier).items()
            if abs(rank - target_rank) <= window_default
        )
    window_count = (
        sum(int(level_counts.get(name, 0)) for name in window_levels)
        if window_levels else same_count
    )
    return {
        **info,
        "folded": bool(info.get("note")),
        "level_label": {"other": "无法识别（other）"}.get(info["level"], info["level"]),
        "level_legacy": legacy_info.get("level"),
        "level_scored": scored_info.get("level"),
        "scored_score": scored_info.get("score"),
        "level_counts": level_counts,
        "level_scheme": attributes.level_scheme(tier),
        "min_samples_per_tier": min_samples,
        "level_window_default": window_default,
        "window_levels": window_levels,
        "window_sample_count": window_count,
        "will_relax": bool(
            multi
            and info["level"] != "other"
            and min_samples > 0
            and window_count < min_samples
        ),
        "same_level_sample_count": same_count,
    }


def _level_sample_counts(db: Session, tier: dict) -> dict:
    """按当前配置重算全库样本等级，用于试算页提示“是否会放宽”。"""
    from collections import Counter
    from app.services.talisman_forecast import attributes as attr_module
    from app.services.talisman_forecast.d1_reverse import reverse_all_samples

    counter: Counter = Counter()
    for sample in reverse_all_samples(db)["samples"]:
        info = attr_module.split_attribute(sample.get("attribute_canonical"), tier=tier)
        counter[info["level"]] += 1
    return dict(counter)


# ===== 小队管理导出 CSV =====
@admin_router.get("/export/squads-csv")
def export_squads_csv(db: Session = Depends(get_db)):
    """导出小队成员表为 CSV：序号、UID、昵称、小队。"""
    import csv, io
    from fastapi.responses import StreamingResponse
    from app.services import manage_service
    members = manage_service.list_members(db)
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow(["序号", "UID", "昵称", "小队"])
    for m in members:
        seq = f"{m['squad_no']}.{m['seq_no']}" if m["squad_no"] is not None and m["seq_no"] is not None else "-"
        squad = f"第{m['squad_no']}队" if m["squad_no"] is not None else "未分配"
        writer.writerow([seq, m["uid"], m["current_nickname"], squad])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename*=UTF-8\'\'squads.csv'},
    )


# ===== 丢符层数导出 CSV（合并所有小队）=====
@admin_router.get("/export/talisman-loss-csv")
def export_talisman_loss_csv(round_id: int, db: Session = Depends(get_db)):
    """导出所有小队丢符层数为 CSV：序号(0.1 形式)、昵称、丢符层数。"""
    import csv, io
    from fastapi.responses import StreamingResponse
    from app.services import manage_service, talisman_loss_service

    # 名单按轮次快照：导出的是该轮实际参赛的人
    all_members = talisman_loss_service.get_round_roster(db, round_id)
    loss_map: dict[int, int] = {}
    try:
        losses = talisman_loss_service.get_losses(db, round_id=round_id, squad_no=None)
        for l in losses:
            loss_map[int(l["uid"])] = l["lost_layer"]
    except Exception:
        pass

    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow(["序号", "昵称", "丢符层数"])
    for m in all_members:
        if m["squad_no"] is None:
            continue
        seq = f"{m['squad_no']}.{m['seq_no']}" if m["seq_no"] is not None else f"{m['squad_no']}.-"
        lost = loss_map.get(int(m["uid"]), 0)
        writer.writerow([seq, m["current_nickname"], lost])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename*=UTF-8\'\'talisman_loss_{round_id}.csv'},
    )


# ===== 丢符统计 =====
@admin_router.get("/loss-stats/matrix")
def get_loss_stats_matrix(round_id: int, db: Session = Depends(get_db)):
    """丢符统计第一张表：小队×层数丢符人数矩阵。"""
    from app.services import loss_stats_service
    return loss_stats_service.get_loss_matrix(db, round_id)


@admin_router.get("/loss-stats/layer-info")
def get_loss_stats_layer_info(round_id: int, db: Session = Depends(get_db)):
    """丢符统计第二张表：层数/血量/Boss/次数/丢符数。"""
    from app.services import loss_stats_service
    return loss_stats_service.get_layer_info(db, round_id)


@admin_router.put("/loss-stats/round-info")
def save_loss_stats_round_info(payload: dict, request: Request, db: Session = Depends(get_db)):
    """保存轮次属性与各层 Boss/属性/次数。
    payload: { round_id, element, layers: [{layer, boss_name, boss_attribute, times, remaining_hp}],
              confirm_historical_edit?, operator? }
    """
    from app.services import loss_stats_service
    try:
        return loss_stats_service.save_round_info(
            db,
            round_id=int(payload["round_id"]),
            element=payload.get("element"),
            layers=payload.get("layers", []),
            confirm_historical_edit=bool(payload.get("confirm_historical_edit")),
            operator=payload.get("operator") or "admin",
            source_ip=_client_ip(request),
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


# ===== 全局层配置（每层 Boss 血量 + 伤害比例）=====
@admin_router.get("/layer-configs")
def get_layer_configs(
    round_id: int | None = None,
    season_id: int | None = None,
    db: Session = Depends(get_db),
):
    """读取层配置（血量、伤害比例、丢符伤害）。

    round_id 指定时返回该轮实际生效的配置（含继承结果）；
    season_id 用于校验轮次归属，防止跨赛季读取。
    """
    from app.services import loss_stats_service
    try:
        return loss_stats_service.get_layer_configs(
            db, round_id=round_id, season_id=season_id
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@admin_router.put("/layer-configs")
def save_layer_configs(payload: dict, request: Request, db: Session = Depends(get_db)):
    """按所选轮次保存层配置快照。

    payload: { season_id, layers: [{layer, boss_hp_wan, damage_ratio}],
               round_ids: [10, 11], confirm_historical_edit?, operator? }
    - season_id 必填，round_ids 必须全部属于该赛季，禁止跨赛季写入；
    - 已结算轮次需 confirm_historical_edit=true，并写审计日志；
    - 每行更新校验影响行数，异常回滚。
    """
    from app.services import loss_stats_service
    try:
        return loss_stats_service.save_layer_configs(
            db,
            payload.get("layers", []),
            round_ids=[int(r) for r in (payload.get("round_ids") or [])],
            season_id=payload.get("season_id"),
            confirm_historical_edit=bool(payload.get("confirm_historical_edit")),
            operator=payload.get("operator") or "admin",
            source_ip=_client_ip(request),
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@admin_router.get("/export/loss-stats-csv")
def export_loss_stats_csv(round_id: int, db: Session = Depends(get_db)):
    """导出丢符统计两张表为 CSV。"""
    import csv, io
    from fastapi.responses import StreamingResponse
    from app.services import loss_stats_service
    matrix = loss_stats_service.get_loss_matrix(db, round_id)
    info = loss_stats_service.get_layer_info(db, round_id)

    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)

    # 表1
    writer.writerow(["小队"] + [str(l) for l in matrix["layers"]] + ["空"])
    for sq in matrix["squads"]:
        c = sq["counts"]
        writer.writerow([f"第{sq['squad_no']}队"] + [c[str(l)] for l in matrix["layers"]] + [c["zero"]])
    totals = matrix["totals"]
    writer.writerow(["合计"] + [totals[str(l)] for l in matrix["layers"]] + [totals["zero"]])
    writer.writerow([])

    # 表2
    writer.writerow([f"赛季/轮次：{info['round_date']} ({info['week_key']})  属性：{info['element'] or ''}"])
    writer.writerow(["层数", "血量", "Boss", "属性", "次数", "丢符数", "剩余血量", "人均血量"])
    for r in info["rows"]:
        writer.writerow([r["layer"], r["hp"], r["boss_name"], r["boss_attribute"], r["times"],
                         r["lost_count"], r["remaining_hp"], r["avg_hp"]])
    writer.writerow(["合计", "", "", "", "", info["total_lost"], "", ""])

    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename*=UTF-8\'\'loss_stats_{round_id}.csv'},
    )


@admin_router.get("/export/loss-stats-image")
def export_loss_stats_image(round_id: int, db: Session = Depends(get_db)):
    """导出丢符统计两张表为高清 PNG。"""
    from app.services import image_export_service
    from fastapi.responses import Response
    img_bytes = image_export_service.render_loss_stats_image(db, round_id)
    return Response(
        content=img_bytes, media_type="image/png",
        headers={"Content-Disposition": f'attachment; filename="loss_stats_{round_id}.png"'},
    )
