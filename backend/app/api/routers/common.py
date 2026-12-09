"""通用接口：赛季、轮次列表（两端共用）。"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.abyss_round import AbyssRound
from app.models.season import Season

router = APIRouter(prefix="/common", tags=["common"])


@router.get("/seasons")
def list_seasons(db: Session = Depends(get_db)):
    rows = db.query(Season).order_by(Season.id.desc()).all()
    return [{"id": s.id, "season_code": s.season_code, "is_active": s.is_active,
             "start_date": str(s.start_date) if s.start_date else None,
             "end_date": str(s.end_date) if s.end_date else None} for s in rows]


@router.get("/seasons/active")
def get_active_season(db: Session = Depends(get_db)):
    s = db.query(Season).filter(Season.is_active == True).order_by(Season.id.desc()).first()
    if s is None:
        return None
    return {"id": s.id, "season_code": s.season_code}


@router.get("/rounds")
def list_rounds(season_id: int | None = None, db: Session = Depends(get_db)):
    q = db.query(AbyssRound)
    if season_id is not None:
        q = q.filter(AbyssRound.season_id == season_id)
    rows = q.order_by(AbyssRound.round_date.desc()).all()
    return [{
        "id": r.id,
        "season_id": r.season_id,
        "round_date": str(r.round_date),
        "week_key": r.week_key,
        "title": r.title,
        "is_locked": bool(r.is_locked or r.snapshot_at),
        "snapshot_at": str(r.snapshot_at) if r.snapshot_at else None,
        "snapshot_edited_at": str(r.snapshot_edited_at) if r.snapshot_edited_at else None,
    } for r in rows]
