"""赛季属性强度修正（delta）读取、写入与种子。"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.high_cost_boss import HighCostBoss
from app.models.season import Season
from app.models.season_strength_delta import SeasonStrengthDelta, SeasonStrengthDeltaLog

DEFAULT_S17_DELTA = 0.10
HIGH_COST_SEEDS = [
    ("血影", [], "自定义高消耗 Boss"),
    ("绫翼", [], "自定义高消耗 Boss"),
    ("优子", [], "自定义高消耗 Boss"),
]


def get_season_delta(db: Session, season_id: int) -> dict:
    """读取目标赛季 delta：本赛季 -> 上一赛季 -> 0。"""
    row = db.query(SeasonStrengthDelta).filter(SeasonStrengthDelta.season_id == season_id).first()
    if row is not None:
        return {"delta": float(row.delta or 0.0), "source": "season", "note": row.note}

    prev = (
        db.query(Season)
        .filter(Season.id < season_id)
        .order_by(Season.id.desc())
        .first()
    )
    if prev is not None:
        prev_row = (
            db.query(SeasonStrengthDelta)
            .filter(SeasonStrengthDelta.season_id == prev.id)
            .first()
        )
        if prev_row is not None:
            return {
                "delta": float(prev_row.delta or 0.0),
                "source": "carried_forward",
                "note": f"继承 {prev.season_code}",
            }

    return {"delta": 0.0, "source": "default_zero", "note": None}


def set_season_delta(
    db: Session,
    season_id: int,
    delta: float,
    note: str | None = None,
    changed_by: str | None = None,
) -> dict:
    """写入/更新 delta，并追加一条留痕日志。"""
    row = db.query(SeasonStrengthDelta).filter(SeasonStrengthDelta.season_id == season_id).first()
    old = None
    if row is None:
        row = SeasonStrengthDelta(season_id=season_id, delta=delta, note=note, updated_by=changed_by)
        db.add(row)
    else:
        old = float(row.delta or 0.0)
        row.delta = delta
        row.note = note
        row.updated_by = changed_by
    db.add(SeasonStrengthDeltaLog(
        season_id=season_id,
        old_delta=old,
        new_delta=delta,
        note=note,
        changed_by=changed_by,
    ))
    db.commit()
    return {"season_id": season_id, "old_delta": old, "new_delta": delta}


def ensure_season(db: Session, season_code: str, is_active: bool = False) -> Season:
    season = db.query(Season).filter(Season.season_code == season_code).first()
    if season is None:
        season = Season(season_code=season_code, is_active=is_active)
        db.add(season)
        db.commit()
    return season


def seed_defaults(db: Session) -> dict:
    """幂等种子：S17=+10%、自定义高消耗 Boss 名单。"""
    created = {}
    s17 = db.query(Season).filter(Season.season_code == "S17").first()
    if s17 is None:
        s17 = Season(season_code="S17", is_active=False)
        db.add(s17)
        db.commit()
        created["season_s17"] = True
    else:
        created["season_s17"] = False

    if db.query(SeasonStrengthDelta).filter(SeasonStrengthDelta.season_id == s17.id).first() is None:
        set_season_delta(
            db, s17.id, DEFAULT_S17_DELTA,
            note="S17 初始强度：属性比上赛季强 10%",
            changed_by="seed",
        )
        created["s17_delta"] = DEFAULT_S17_DELTA
    else:
        created["s17_delta"] = "exists"

    for name, aliases, note in HIGH_COST_SEEDS:
        row = db.query(HighCostBoss).filter(HighCostBoss.canonical_name == name).first()
        if row is None:
            db.add(HighCostBoss(canonical_name=name, aliases_json=aliases, is_active=True, note=note))
    db.commit()
    return created
