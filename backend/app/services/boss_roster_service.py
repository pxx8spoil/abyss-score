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
from app.models.season_boss import SeasonBoss, SeasonBossMergeLog
from app.services.talisman_forecast.boss_matcher import (
    apply_boss_matches,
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


def _roster_name_lookup(db: Session, season_id: int) -> tuple[dict[str, str], dict[str, str]]:
    """返回 (规范名归一映射, 别名归一映射)，用于把出现记录归到规范名。"""
    rows = db.query(SeasonBoss).filter(SeasonBoss.season_id == season_id).all()
    canonical: dict[str, str] = {}
    aliases: dict[str, str] = {}
    for row in rows:
        if row.alias_of is None:
            key = normalize_name(row.canonical_name)
            if key:
                canonical[key] = row.canonical_name
    for row in rows:
        effective = row.alias_of or row.canonical_name
        names: list[str] = []
        if row.alias_of:
            names.append(row.canonical_name)
        names.extend(_as_aliases(row.aliases_json))
        for name in names:
            key = normalize_name(name)
            if key:
                aliases.setdefault(key, effective)
    return canonical, aliases


def _occurrence_records(db: Session, season_id: int | None = None) -> list[dict]:
    """逐条出现记录：赛季-周次-层-原始写法-匹配类型。"""
    q = (
        db.query(RoundLayerInfo, AbyssRound, Season)
        .join(AbyssRound, AbyssRound.id == RoundLayerInfo.round_id)
        .join(Season, Season.id == AbyssRound.season_id)
    )
    if season_id is not None:
        q = q.filter(AbyssRound.season_id == season_id)
    rows = q.order_by(AbyssRound.round_date.asc(), RoundLayerInfo.layer.asc()).all()
    lookups: dict[int, tuple[dict[str, str], dict[str, str]]] = {}
    out: list[dict] = []
    for info, rnd, season in rows:
        raw = (info.boss_name or "").strip()
        if not raw:
            continue
        if season.id not in lookups:
            lookups[season.id] = _roster_name_lookup(db, season.id)
        canonical_map, alias_map = lookups[season.id]
        raw_norm = normalize_name(raw)
        stripped = canonical_season_boss_name(raw)
        stripped_norm = normalize_name(stripped)
        canonical = None
        match_type = "unmatched"
        if raw_norm in canonical_map:
            canonical, match_type = canonical_map[raw_norm], "canonical"
        elif raw_norm in alias_map:
            canonical, match_type = alias_map[raw_norm], "alias"
        elif stripped_norm in canonical_map:
            canonical, match_type = canonical_map[stripped_norm], "canonical_stripped"
        elif stripped_norm in alias_map:
            canonical, match_type = alias_map[stripped_norm], "alias_stripped"
        else:
            canonical = stripped or raw
        out.append({
            "id": info.id,
            "round_id": rnd.id,
            "season_id": season.id,
            "season_code": season.season_code,
            "week_key": rnd.week_key,
            "layer": int(info.layer),
            "raw_name": raw,
            "canonical": canonical,
            "match_type": match_type,
        })
    return out


def _occurrence_summary(records: list[dict]) -> list[dict]:
    grouped: dict[tuple[str, str], dict[str, set]] = defaultdict(lambda: {"layers": set(), "raw_names": set()})
    for item in records:
        key = (item["season_code"], item["week_key"])
        grouped[key]["layers"].add(item["layer"])
        grouped[key]["raw_names"].add(item["raw_name"])
    return [
        {
            "season_code": season_code,
            "week_key": week_key,
            "layers": sorted(value["layers"]),
            "raw_names": sorted(value["raw_names"]),
        }
        for (season_code, week_key), value in sorted(grouped.items())
    ]


def list_bosses_grouped(
    db: Session,
    season_id: int | None = None,
    status: str | None = None,
    keyword: str | None = None,
) -> dict:
    """按规范名归并的列表：别名行折叠进主行，并附带逐条出现记录。"""
    q = db.query(SeasonBoss, Season).join(Season, Season.id == SeasonBoss.season_id)
    if season_id is not None:
        q = q.filter(SeasonBoss.season_id == season_id)
    rows = q.order_by(SeasonBoss.season_id.asc(), SeasonBoss.canonical_name.asc()).all()

    grouped: dict[tuple[int, str], list[tuple[SeasonBoss, Season]]] = defaultdict(list)
    for row, season in rows:
        canonical = row.alias_of or row.canonical_name
        grouped[(row.season_id, canonical)].append((row, season))

    occurrences = _occurrence_records(db, season_id)
    by_canonical: dict[str, list[dict]] = defaultdict(list)
    for item in occurrences:
        by_canonical[normalize_name(item["canonical"])].append(item)

    kw = normalize_name(keyword or "")
    status_filter = _status(status, "draft") if status else None
    out: list[dict] = []
    for (sid, canonical), members in grouped.items():
        members.sort(key=lambda x: (x[0].alias_of is not None, x[0].id))
        primary = members[0][0]
        season_code = members[0][1].season_code
        aliases: list[str] = []
        for row, _season in members:
            if row.canonical_name != canonical:
                aliases.append(row.canonical_name)
            aliases.extend(_as_aliases(row.aliases_json))
        aliases = sorted({a for a in aliases if a and a != canonical})
        occ = by_canonical.get(normalize_name(canonical), [])
        summary = _occurrence_summary(occ)
        if kw and kw not in normalize_name(canonical) and not any(kw in normalize_name(a) for a in aliases):
            continue
        if status_filter and primary.status != status_filter:
            continue
        source = "; ".join(
            f"{o['season_code']} {o['week_key']} L" + ",".join(str(x) for x in o["layers"])
            for o in summary
        )
        out.append({
            "id": primary.id,
            "keep_id": primary.id,
            "row_ids": [row.id for row, _season in members],
            "season_id": sid,
            "season_code": season_code,
            "canonical_name": canonical,
            "aliases": aliases,
            "status": primary.status,
            "alias_of": primary.alias_of,
            "is_high_cost": bool(primary.is_high_cost or any(r.is_high_cost for r, _s in members)),
            "high_cost_status": primary.high_cost_status,
            "confirmed_by": primary.confirmed_by,
            "confirmed_at": str(primary.confirmed_at) if primary.confirmed_at else None,
            "is_active": bool(primary.is_active),
            "note": primary.note,
            "occurrences": occ,
            "occurrence_summary": summary,
            "source": ("来源：" + source) if source else None,
            "source_rows": [
                {
                    "id": row.id,
                    "canonical_name": row.canonical_name,
                    "alias_of": row.alias_of,
                    "status": row.status,
                    "aliases": _as_aliases(row.aliases_json),
                    "is_high_cost": bool(row.is_high_cost),
                    "high_cost_status": row.high_cost_status,
                    "is_active": bool(row.is_active),
                    "note": row.note,
                }
                for row, _season in members
            ],
            "duplicate": False,
            "duplicate_reasons": [],
        })

    # 重复检测：同名规范名、别名冲突、别名与其它规范名重名；按赛季分别判断
    canonical_to_group: dict[tuple[int, str], str] = {}
    for group in out:
        canonical_to_group[(group["season_id"], normalize_name(group["canonical_name"]))] = group["canonical_name"]
    alias_owners: dict[tuple[int, str], set[str]] = defaultdict(set)
    for group in out:
        for alias in group["aliases"]:
            alias_owners[(group["season_id"], normalize_name(alias))].add(group["canonical_name"])

    duplicates: list[dict] = []
    for group in out:
        reasons: list[str] = []
        same_name_rows = [r for r in group["source_rows"] if r["canonical_name"] == group["canonical_name"]]
        if len(same_name_rows) > 1:
            reasons.append(f"存在 {len(same_name_rows)} 条同名规范名记录")
            duplicates.append({
                "type": "same_canonical",
                "name": group["canonical_name"],
                "season_id": group["season_id"],
                "season_code": group["season_code"],
                "row_ids": [r["id"] for r in same_name_rows],
            })
        for alias in group["aliases"]:
            key = normalize_name(alias)
            owners = alias_owners.get((group["season_id"], key), set())
            if len(owners) > 1:
                reasons.append(f"别名「{alias}」同时归属：{'、'.join(sorted(owners))}")
                duplicates.append({
                    "type": "alias_conflict",
                    "name": alias,
                    "season_id": group["season_id"],
                    "season_code": group["season_code"],
                    "canonicals": sorted(owners),
                })
            other = canonical_to_group.get((group["season_id"], key))
            if other and other != group["canonical_name"]:
                reasons.append(f"别名「{alias}」与其它规范名重复")
        group["duplicate"] = bool(reasons)
        group["duplicate_reasons"] = sorted(set(reasons))

    stats = {
        "confirmed": sum(1 for g in out if g["status"] == "confirmed"),
        "draft": sum(1 for g in out if g["status"] == "draft"),
        "disabled": sum(1 for g in out if g["status"] == "disabled"),
        "total": len(out),
    }
    return {
        "rows": out,
        "duplicates": duplicates,
        "stats": stats,
        "scope": "season" if season_id is not None else "all",
        "season_id": season_id,
        "scope_label": "单赛季视图" if season_id is not None else "全量视图（跨赛季）",
        "unmatched_occurrences": sum(1 for x in occurrences if x["match_type"] == "unmatched"),
    }


def rematch_season(db: Session, season_id: int) -> dict:
    """重新匹配某赛季所有轮的 Boss 历史记录。"""
    rounds = db.query(AbyssRound).filter(AbyssRound.season_id == int(season_id)).all()
    rows = matched = 0
    for rnd in rounds:
        result = apply_boss_matches(db, rnd.id)
        rows += result["rows"]
        matched += result["matched"]
    return {
        "season_id": int(season_id),
        "rounds": len(rounds),
        "rows": rows,
        "matched": matched,
        "unknown": rows - matched,
    }


def rematch_all(db: Session) -> dict:
    season_ids = [
        row[0]
        for row in db.query(AbyssRound.season_id).distinct().order_by(AbyssRound.season_id.asc()).all()
    ]
    by_season = [rematch_season(db, sid) for sid in season_ids]
    return {
        "seasons": len(by_season),
        "rounds": sum(x["rounds"] for x in by_season),
        "rows": sum(x["rows"] for x in by_season),
        "matched": sum(x["matched"] for x in by_season),
        "unknown": sum(x["unknown"] for x in by_season),
        "by_season": by_season,
    }


def merge_bosses(
    db: Session,
    keep_id: int,
    merge_ids: list[int],
    changed_by: str = "admin",
) -> dict:
    """把重复行并入保留行：别名/高消耗合并，被合并行标 disabled 并留日志。"""
    keep = db.get(SeasonBoss, int(keep_id))
    if keep is None:
        raise ValueError("保留的 Boss 记录不存在")
    if keep.alias_of:
        raise ValueError("请选择规范名行作为保留行，不能保留别名行")
    ids = [int(x) for x in (merge_ids or []) if int(x) != keep.id]
    if not ids:
        raise ValueError("请选择要合并的记录")
    rows = db.query(SeasonBoss).filter(SeasonBoss.id.in_(ids)).all()
    if len(rows) != len(set(ids)):
        raise ValueError("部分被合并记录不存在")
    if any(row.season_id != keep.season_id for row in rows):
        raise ValueError("只能合并同一赛季的 Boss 记录")

    aliases = set(_as_aliases(keep.aliases_json))
    before = {
        "keep_id": keep.id,
        "canonical_name": keep.canonical_name,
        "aliases": sorted(aliases),
        "is_high_cost": bool(keep.is_high_cost),
        "merged_ids": sorted(ids),
    }
    for row in rows:
        if row.canonical_name != keep.canonical_name:
            aliases.add(row.canonical_name)
        aliases.update(_as_aliases(row.aliases_json))
        # 被合并行的别名子行转挂到保留行
        db.query(SeasonBoss).filter(
            SeasonBoss.season_id == keep.season_id,
            SeasonBoss.alias_of == row.canonical_name,
        ).update({SeasonBoss.alias_of: keep.canonical_name})
        row.status = "disabled"
        row.is_active = False
        row.alias_of = keep.canonical_name
        row.note = ((row.note or "") + f"；已合并到 {keep.canonical_name}").strip("；")
        if row.is_high_cost:
            keep.is_high_cost = True
            if row.high_cost_status == "confirmed":
                keep.high_cost_status = "confirmed"

    keep.aliases_json = sorted(a for a in aliases if a and a != keep.canonical_name)
    db.add(SeasonBossMergeLog(
        season_id=keep.season_id,
        keep_id=keep.id,
        merged_ids=sorted(ids),
        changed_by=(changed_by or "admin")[:64],
        before_json=before,
        after_json={
            "keep_id": keep.id,
            "canonical_name": keep.canonical_name,
            "aliases": keep.aliases_json,
            "is_high_cost": bool(keep.is_high_cost),
            "status": keep.status,
        },
    ))
    db.commit()
    db.refresh(keep)
    rematch = rematch_season(db, keep.season_id)
    return {
        "keep_id": keep.id,
        "canonical_name": keep.canonical_name,
        "merged_ids": sorted(ids),
        "aliases": keep.aliases_json,
        "is_high_cost": bool(keep.is_high_cost),
        "rematch": rematch,
    }


def high_cost_marker_lookup(db: Session, season_id: int) -> dict[str, dict]:
    """本赛季已确认名单的归一化名称 -> 高消耗标记。

    只读取 season_boss 中 status=confirmed、is_active=true 的行；
    高消耗生效条件与规则引擎一致：is_high_cost=true 且 high_cost_status=confirmed。
    别名行会归一到其 alias_of 指向的规范行。
    """
    rows = (
        db.query(SeasonBoss)
        .filter(
            SeasonBoss.season_id == int(season_id),
            SeasonBoss.status == "confirmed",
            SeasonBoss.is_active == True,  # noqa: E712
        )
        .all()
    )
    by_name = {row.canonical_name: row for row in rows}
    lookup: dict[str, dict] = {}
    for row in rows:
        parent = by_name.get(row.alias_of) if row.alias_of else None
        parent_high = bool(
            parent and parent.is_high_cost and parent.high_cost_status == "confirmed"
        )
        effective_high = bool(
            (row.is_high_cost and row.high_cost_status == "confirmed") or parent_high
        )
        meta = {
            "canonical_name": row.alias_of or row.canonical_name,
            "is_high_cost": bool(row.is_high_cost),
            "high_cost_status": row.high_cost_status,
            "high_cost": effective_high,
        }
        names = [row.canonical_name] + _as_aliases(row.aliases_json)
        for name in names:
            key = normalize_name(name)
            if key:
                lookup[key] = meta
    return lookup


def season_roster_by_layer(db: Session, season_id: int, min_layer: int) -> dict:
    """本赛季 min_layer 及以上、每层最近一次录入的 Boss 名与高消耗标记。

    数据来源：round_layer_info.boss_name（原始名）+ season_boss 的已确认高消耗标记。
    同一层优先取最近轮次；最近轮次该层为空时回退到更早轮次。不生成/猜测任何名字。
    """
    rows = (
        db.query(RoundLayerInfo, AbyssRound)
        .join(AbyssRound, AbyssRound.id == RoundLayerInfo.round_id)
        .filter(
            AbyssRound.season_id == int(season_id),
            RoundLayerInfo.layer >= int(min_layer),
        )
        .order_by(
            AbyssRound.round_date.desc(),
            AbyssRound.id.desc(),
            RoundLayerInfo.layer.asc(),
        )
        .all()
    )
    markers = high_cost_marker_lookup(db, season_id)
    by_layer: dict[int, dict] = {}
    for info, rnd in rows:
        raw = (info.boss_name or "").strip()
        layer = int(info.layer)
        if not raw or layer in by_layer:
            continue
        canonical = canonical_season_boss_name(raw)
        meta = (
            markers.get(normalize_name(raw))
            or markers.get(normalize_name(canonical))
            or {}
        )
        by_layer[layer] = {
            "layer": layer,
            "boss_name": raw,
            "boss_canonical": meta.get("canonical_name") or canonical or None,
            "is_high_cost": bool(meta.get("is_high_cost")),
            "high_cost_status": meta.get("high_cost_status"),
            "high_cost": bool(meta.get("high_cost")),
            "source_round_id": rnd.id,
            "source_week_key": rnd.week_key,
            "source_round_date": str(rnd.round_date) if rnd.round_date else None,
        }
    roster = [by_layer[layer] for layer in sorted(by_layer)]
    if roster:
        note = (
            f"来源：本赛季 round_layer_info.boss_name（按层取最近一次非空记录），"
            f"高消耗标记来自 season_boss（is_high_cost + high_cost_status）；"
            f"共 {len(roster)} 层。"
        )
    else:
        note = (
            f"数据库中本赛季没有 {int(min_layer)} 层及以上的 round_layer_info.boss_name，"
            "未向模型提供 Boss 名单。"
        )
    return {"roster": roster, "source_note": note}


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


def update_boss(
    db: Session,
    boss_id: int,
    payload: dict,
    rematch: bool = True,
) -> dict:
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
    if row.canonical_name != old_canonical:
        # 改名时自动把旧规范名保留为别名，避免历史记录失配
        aliases = set(_as_aliases(row.aliases_json))
        aliases.add(old_canonical)
        aliases.discard(row.canonical_name)
        row.aliases_json = sorted(aliases)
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
    rematch_result = None
    if rematch and any(k in payload for k in ("canonical_name", "aliases", "status", "alias_of", "is_active")):
        rematch_result = rematch_season(db, row.season_id)
    result = _serialize(
        row,
        season.season_code if season else None,
        _occurrence_index(db).get(row.canonical_name, []),
    )
    result["rematch"] = rematch_result
    return result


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
    season_ids = set()
    for row in rows:
        row.status = "confirmed"
        row.confirmed_by = confirmed_by or "admin"
        row.confirmed_at = now
        season_ids.add(row.season_id)
    db.commit()
    rematch = [rematch_season(db, sid) for sid in sorted(season_ids)]
    return {
        "confirmed": len(rows),
        "ids": [r.id for r in rows],
        "rematch": {
            "seasons": len(rematch),
            "rows": sum(x["rows"] for x in rematch),
            "matched": sum(x["matched"] for x in rematch),
            "unknown": sum(x["unknown"] for x in rematch),
        },
    }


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
                }, rematch=False)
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
    rematch = None
    if created or updated:
        rematch = rematch_season(db, int(season_id))
    return {"created": created, "updated": updated, "skipped": skipped, "rematch": rematch}


def preview_match(db: Session, raw_name: str, season_id: int) -> dict:
    return match_name(db, raw_name, season_id)
