"""队员端 API（无登录，公开查看，隐藏丢符细节）。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.services import query_service

router = APIRouter(prefix="/member", tags=["member"])


@router.get("/results/public")
def get_public_results(round_id: int, db: Session = Depends(get_db)):
    """公开成绩列表（去符后，隐藏丢符层数）。"""
    return query_service.get_public_results(db, round_id)


@router.get("/abyss-table")
def get_public_abyss_table(round_id: int, db: Session = Depends(get_db)):
    """公开深渊表（按小队分块 + 平均排名，隐藏丢符细节）。"""
    return query_service.get_abyss_table(db, round_id, public=True)


@router.get("/personal")
def get_personal(uid: int, season_id: int | None = None, db: Session = Depends(get_db)):
    """个人历史成绩（公开版）。"""
    rows = query_service.get_personal_history(db, uid=uid, season_id=season_id)
    if not rows:
        raise HTTPException(404, f"未找到 uid={uid} 的成绩记录")
    return rows
