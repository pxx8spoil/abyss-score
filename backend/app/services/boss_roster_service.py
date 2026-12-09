"""赛季 Boss 名单管理：可编辑、可确认、可导入。

只有 status=confirmed 且 is_active=true 的记录参与匹配；
draft 仅用于预览提示，disabled 不参与。
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime

from sqlalchemy.orm import Session

from app.models.abyss_round import AbyssRound
from app.models.round_layer_info import RoundLayerInfo
from app.models.season import Season
from app.models.season_boss import SeasonBoss
from app.services.talisman_forecast.boss_matcher import (
    canonical_season_boss_name,
    match_name,
    normalize_name,
)

STATUSES = {"draft", "confirmed", "disabled"}

FIELD_SPEC = [
    {"name": "canonical_name", "type": "string(64)", "required": True,
     "desc": "规范 Boss 名；同一赛季内唯一"},
    {"name": "aliases", "type": "string[] 或分隔字符串", "required": False,
     "desc": "别名/原始写法；支持 JSON 数组、逗号/分号/竖线分隔"},
    {"name": "status", "type": "draft/confirmed/disabled", "required": False,
     "desc": "默认 draft；只有 confirmed 参与匹配"},
    {"name": "alias_of", "type": "string(64)", "required": False,
     "desc": "本行是别名时，指向同赛季已存在的规范名；为空表示自身为规范名"},
    {"name": "is_high_cost", "type": "boolean", "required": False,
     "desc": "是否建议按高消耗处理；需 high_cost_status=confirmed 才生效"},
    {"name": "high_cost_status", "type": "draft/confirmed/disabled", "required": False,
     "desc": "高消耗标记的确认状态；数据统计候选默认 draft"},
    {"name": "confirmed_by", "type": "string(64)", "required": False,
     "desc": "确认人；status=confirmed 时未填则记为 admin"},
    {"name": "note", "type": "string(255)", "required": False,
     "desc": "备注；自动提取时写入来源周/层"},
]


def _as_aliases(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(x).strip() for x in value if str(x).strip()]
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except Exception:
            pass
        for sep in ("|", ";", "；", ",", "，"):
            raw = raw.replace(sep, "\n")
        return [x.strip() for x in raw.splitlines() if x.strip()]
    return []


def _status(value: str | None, default: str = "draft") -> str:
    status = (value or default).strip().lower()
    if status not in STATUSES:
        raise ValueError(f"status 只能是 {'/'.join(sorted(STATUSES))}")
    return status


def _occurrence_index(db: Session) -> dict[str, list[dict]]:
    """规范名 -> 出现过的赛季/周/层，跨赛季合并。"""
    index: dict[str, dict[str, set[int]]] = defaultdict(lambda: defaultdict(set))
    rows = (
        db.query(RoundLayerInfo, AbyssRound, Season)
        .join(AbyssRound, AbyssRound.id == RoundLayerInfo.round_id)
        .join(Season, Season.id == AbyssRound.season_id)
        .order_by(AbyssRound.round_date.asc(), RoundLayerInfo.layer.asc())
        .all()
    )
    for info, rnd, season in rows:
        raw = (info.boss_name or "").strip()
        if not raw:
            continue
        canonical = canonical_season_boss_name(raw)
        if not canonical:
            continue
        index[canonical][f"{season.season_code}|{rnd.week_key}"].add(int(info.layer))
    out: dict[str, list[dict]] = {}
    for canonical, weeks in index.items():
        items = []
        for key in sorted(weeks):
            season_code, week_key = key.split("|", 1)
            items.append({
                "season_code": season_code,
                "week_key": week_key,
                "layers": sorted(weeks[key]),
            })
        out[canonical] = items
    return out


def _serialize(row: SeasonBoss, season_code: str | None, occurrences: list[dict]) -> dict:
    source = "; ".join(
        f"{o['season_code']} {o['week_key']} L" + ",".join(str(x) for x in o["layers"])
        for o in occurrences
    )
    return {
        "id": row.id,
        "season_id": row.season_id,
        "season_code": season_code,
        "canonical_name": row.canonical_name,
        "aliases": row.aliases_json or [],
        "status": row.status,
        "alias_of": row.alias_of,
        "is_high_cost": bool(row.is_high_cost),
        "high_cost_status": row.high_cost_status,
        "confirmed_by": row.confirmed_by,
        "confirmed_at": str(row.confirmed_at) if row.confirmed_at else None,
        "is_active": bool(row.is_active),
        "note": row.note,
        "occurrences": occurrences,
        "source": ("来源：" + source) if source else None,
    }


def list_bosses(
    db: Session,
    season_id: int | None = None,
    status: str | None = None,
    keyword: str | None = None,
) -> list[dict]:
    q = db.query(SeasonBoss, Season).join(Season, Season.id == SeasonBoss.season_id)
    if season_id is not None:
        q = q.filter(SeasonBoss.season_id == season_id)
    if status:
        q = q.filter(SeasonBoss.status == _status(status, "draft"))
    rows = q.order_by(SeasonBoss.season_id.asc(), SeasonBoss.canonical_name.asc()).all()
    idx = _occurrence_index(db)
    out = []
    kw = normalize_name(keyword or "")
    for row, season in rows:
        names = [row.canonical_name] + _as_aliases(row.aliases_json)
        if kw and not any(kw in normalize_name(n) for n in names):
            continue
        out.append(_serialize(row, season.season_code, idx.get(row.canonical_name, [])))
    return out


def _check_alias_of(db: Session, season_id: int, canonical: str, alias_of: str | None) -> None:
    if not alias_of:
        return
    if alias_of == canonical:
        raise ValueError("alias_of 不能指向自身")
    parent = (
        db.query(SeasonBoss)
        .filter(SeasonBoss.season_id == season_id, SeasonBoss.canonical_name == alias_of)
        .first()
    )
    if parent is None:
        raise ValueError(f"alias_of 指向的规范名不存在：{alias_of}")
    seen = {canonical}
    cur = parent
    while cur is not None and cur.alias_of:
        if cur.alias_of in seen:
            raise ValueError("alias_of 存在循环引用")
        seen.add(cur.alias_of)
        cur = (
            db.query(SeasonBoss)
            .filter(SeasonBoss.season_id == season_id, SeasonBoss.canonical_name == cur.alias_of)
            .first()
        )


def create_boss(db: Session, payload: dict) -> dict:
    season_id = int(payload["season_id"])
    if db.get(Season, season_id) is None:
        raise ValueError("赛季不存在")
    canonical = (payload.get("canonical_name") or "").strip()
    if not canonical:
        raise ValueError("canonical_name 不能为空")
    if len(canonical) > 64:
        raise ValueError("canonical_name 最长 64 个字符")
    if db.query(SeasonBoss).filter(
        SeasonBoss.season_id == season_id, SeasonBoss.canonical_name == canonical
    ).first():
        raise ValueError("该赛季已存在同名 Boss")
    alias_of = (payload.get("alias_of") or "").strip() or None
    _check_alias_of(db, season_id, canonical, alias_of)
    status = _status(payload.get("status"), "draft")
    high_cost_status = _status(payload.get("high_cost_status"), "draft")
    now = datetime.now()
    row = SeasonBoss(
        season_id=season_id,
        canonical_name=canonical,
        aliases_json=_as_aliases(payload.get("aliases")),
        status=status,
        alias_of=alias_of,
        is_high_cost=bool(payload.get("is_high_cost", False)),
        high_cost_status=high_cost_status,
        confirmed_by=(payload.get("confirmed_by") or ("admin" if status == "confirmed" else None)),
        confirmed_at=(now if status == "confirmed" else None),
        is_active=bool(payload.get("is_active", True)),
        note=payload.get("note"),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _serialize(row, db.get(Season, season_id).season_code, _occurrence_index(db).get(canonical, []))


def update_boss(db: Session, boss_id: int, payload: dict) -> dict:
    row = db.get(SeasonBoss, boss_id)
    if row is None:
        raise ValueError("Boss 记录不存在")

    old_canonical = row.canonical_name
    if "canonical_name" in payload:
        canonical = (payload.get("canonical_name") or "").strip()
        if not canonical:
            raise ValueError("canonical_name 不能为空")
        if len(canonical) > 64:
            raise ValueError("canonical_name 最长 64 个字符")
        dup = db.query(SeasonBoss).filter(
            SeasonBoss.season_id == row.season_id,
            SeasonBoss.canonical_name == canonical,
            SeasonBoss.id != row.id,
        ).first()
        if dup:
            raise ValueError("该赛季已存在同名 Boss")
        row.canonical_name = canonical
        # 同步其他别名行的 alias_of
        if canonical != old_canonical:
            db.query(SeasonBoss).filter(
                SeasonBoss.season_id == row.season_id,
                SeasonBoss.alias_of == old_canonical,
            ).update({SeasonBoss.alias_of: canonical})

    if "aliases" in payload:
        row.aliases_json = _as_aliases(payload.get("aliases"))
    if "alias_of" in payload:
        alias_of = (payload.get("alias_of") or "").strip() or None
        _check_alias_of(db, row.season_id, row.canonical_name, alias_of)
        row.alias_of = alias_of
    if "is_high_cost" in payload:
        row.is_high_cost = bool(payload.get("is_high_cost"))
    if "high_cost_status" in payload:
        row.high_cost_status = _status(payload.get("high_cost_status"), "draft")
    if "is_active" in payload:
        row.is_active = bool(payload.get("is_active"))
    if "note" in payload:
        row.note = payload.get("note")
    if "status" in payload:
        status = _status(payload.get("status"), row.status)
        row.status = status
        if status == "confirmed":
            row.confirmed_by = payload.get("confirmed_by") or row.confirmed_by or "admin"
            row.confirmed_at = row.confirmed_at or datetime.now()
        elif status == "draft":
            row.confirmed_by = None
            row.confirmed_at = None

    db.commit()
    db.refresh(row)
    season = db.get(Season, row.season_id)
    return _serialize(row, season.season_code if season else None, _occurrence_index(db).get(row.canonical_name, []))


def delete_boss(db: Session, boss_id: int) -> dict:
    row = db.get(SeasonBoss, boss_id)
    if row is None:
        raise ValueError("Boss 记录不存在")
    children = (
        db.query(SeasonBoss)
        .filter(
            SeasonBoss.season_id == row.season_id,
            SeasonBoss.alias_of == row.canonical_name,
        )
        .all()
    )
    if children:
        names = "、".join(c.canonical_name for c in children)
        raise ValueError(f"仍有别名指向该规范名，请先调整：{names}")
    db.delete(row)
    db.commit()
    return {"deleted": True, "id": boss_id}


def batch_confirm(db: Session, ids: list[int] | None, season_id: int | None,
                  confirmed_by: str | None = "admin") -> dict:
    q = db.query(SeasonBoss)
    if ids:
        q = q.filter(SeasonBoss.id.in_([int(x) for x in ids]))
    elif season_id is not None:
        q = q.filter(SeasonBoss.season_id == int(season_id), SeasonBoss.status == "draft")
    else:
        raise ValueError("需要 ids 或 season_id")
    rows = q.all()
    now = datetime.now()
    for row in rows:
        row.status = "confirmed"
        row.confirmed_by = confirmed_by or "admin"
        row.confirmed_at = now
    db.commit()
    return {"confirmed": len(rows), "ids": [r.id for r in rows]}


def import_bosses(db: Session, season_id: int, rows: list[dict],
                  default_status: str = "draft", overwrite_confirmed: bool = False) -> dict:
    if db.get(Season, int(season_id)) is None:
        raise ValueError("赛季不存在")
    status = _status(default_status, "draft")
    created, updated, skipped = [], [], []
    for item in rows:
        canonical = (item.get("canonical_name") or "").strip()
        if not canonical:
            skipped.append({"canonical_name": "", "reason": "canonical_name 为空"})
            continue
        existing = db.query(SeasonBoss).filter(
            SeasonBoss.season_id == int(season_id),
            SeasonBoss.canonical_name == canonical,
        ).first()
        if existing is not None:
            if existing.status == "confirmed" and not overwrite_confirmed:
                skipped.append({"canonical_name": canonical, "reason": "已确认，未覆盖"})
                continue
            try:
                update_boss(db, existing.id, {
                    "aliases": item.get("aliases"),
                    "alias_of": item.get("alias_of"),
                    "is_high_cost": item.get("is_high_cost", False),
                    "high_cost_status": item.get("high_cost_status", "draft"),
                    "status": item.get("status") or status,
                    "confirmed_by": item.get("confirmed_by"),
                    "note": item.get("note"),
                })
                updated.append(canonical)
            except ValueError as exc:
                skipped.append({"canonical_name": canonical, "reason": str(exc)})
            continue
        try:
            create_boss(db, {
                "season_id": int(season_id),
                "canonical_name": canonical,
                "aliases": item.get("aliases"),
                "alias_of": item.get("alias_of"),
                "is_high_cost": item.get("is_high_cost", False),
                "high_cost_status": item.get("high_cost_status", "draft"),
                "status": item.get("status") or status,
                "confirmed_by": item.get("confirmed_by"),
                "note": item.get("note"),
            })
            created.append(canonical)
        except ValueError as exc:
            skipped.append({"canonical_name": canonical, "reason": str(exc)})
    return {"created": created, "updated": updated, "skipped": skipped}


def preview_match(db: Session, raw_name: str, season_id: int) -> dict:
    return match_name(db, raw_name, season_id)
