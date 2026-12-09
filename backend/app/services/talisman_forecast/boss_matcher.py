"""Boss 名称规范化、两级名单匹配与赛季名单提取。"""
from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict

from sqlalchemy.orm import Session

from app.models.abyss_round import AbyssRound
from app.models.high_cost_boss import HighCostBoss
from app.models.round_layer_info import RoundLayerInfo
from app.models.season import Season
from app.models.season_boss import SeasonBoss
from app.services.talisman_forecast.constants import EDIT_DISTANCE_THRESHOLD

_PAREN_RE = re.compile(r"[（(][^）)]*[）)]")


def normalize_name(raw: str | None) -> str:
    if not raw:
        return ""
    s = unicodedata.normalize("NFKC", str(raw)).strip().lower()
    # 去掉空白、标点、装饰符，只保留文字/数字
    return "".join(ch for ch in s if ch.isalnum())


def _aliases(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value]
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, list):
                return [str(v) for v in parsed]
        except Exception:
            return [value]
    return []


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(
                prev[j] + 1,
                cur[j - 1] + 1,
                prev[j - 1] + (0 if ca == cb else 1),
            ))
        prev = cur
    return prev[-1]


def _similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return 1.0 - _levenshtein(a, b) / max(len(a), len(b))


def _score_name(raw_norm: str, candidate_norm: str) -> float:
    if not raw_norm or not candidate_norm:
        return 0.0
    if raw_norm == candidate_norm:
        return 1.0
    if len(candidate_norm) >= 2 and (candidate_norm in raw_norm or raw_norm in candidate_norm):
        return 0.85
    sim = _similarity(raw_norm, candidate_norm)
    return sim if sim >= EDIT_DISTANCE_THRESHOLD else 0.0


def _row_names(row: SeasonBoss) -> list[str]:
    return [row.canonical_name] + _aliases(row.aliases_json)


def _effective_name(row: SeasonBoss) -> str:
    return row.alias_of or row.canonical_name


def _load_candidates(db: Session, season_id: int | None) -> list[dict]:
    """只加载 confirmed 的赛季名单；high_cost 旧表作为兜底。"""
    out: list[dict] = []
    confirmed_names: set[str] = set()
    if season_id is not None:
        rows = (
            db.query(SeasonBoss)
            .filter(
                SeasonBoss.season_id == season_id,
                SeasonBoss.status == "confirmed",
                SeasonBoss.is_active == True,
            )
            .all()
        )
        by_name = {row.canonical_name: row for row in rows}
        for row in rows:
            parent = by_name.get(row.alias_of) if row.alias_of else None
            parent_high = bool(
                parent and parent.is_high_cost and parent.high_cost_status == "confirmed"
            )
            is_high = bool(
                (row.is_high_cost and row.high_cost_status == "confirmed") or parent_high
            )
            canonical = _effective_name(row)
            names = _row_names(row)
            if canonical not in names:
                names.append(canonical)
            confirmed_names.add(canonical)
            out.append({
                "canonical": canonical,
                "names": names,
                "type": "high_cost" if is_high else "season",
                "priority": 2 if is_high else 1,
                "status": "confirmed",
            })

    for row in db.query(HighCostBoss).filter(HighCostBoss.is_active == True).all():
        # 赛季名单已确认同名记录时，以赛季名单的 is_high_cost 为准
        if row.canonical_name in confirmed_names:
            continue
        out.append({
            "canonical": row.canonical_name,
            "names": [row.canonical_name] + _aliases(row.aliases_json),
            "type": "high_cost",
            "priority": 2,
            "status": "confirmed",
        })
    return out


def _draft_candidates(
    db: Session,
    season_id: int | None,
    raw_norm: str,
    raw_canonical: str,
) -> list[dict]:
    """draft 名单只做预览提示，不参与实际匹配。"""
    if season_id is None or not raw_norm:
        return []
    rows = (
        db.query(SeasonBoss)
        .filter(
            SeasonBoss.season_id == season_id,
            SeasonBoss.status == "draft",
            SeasonBoss.is_active == True,
        )
        .all()
    )
    out = []
    for row in rows:
        score = 0.0
        for name in _row_names(row):
            name_norm = normalize_name(name)
            score = max(score, _score_name(raw_norm, name_norm))
            if raw_canonical:
                score = max(score, _score_name(raw_canonical, name_norm))
        if score > 0:
            out.append({
                "canonical": _effective_name(row),
                "score": round(float(score), 4),
                "is_high_cost": bool(row.is_high_cost),
            })
    out.sort(key=lambda x: (-x["score"], -len(x["canonical"])))
    return out[:3]


def canonical_season_boss_name(raw: str | None) -> str:
    """赛季名单的规范名：去掉括号备注与空白，不合并不同 Boss。"""
    if not raw:
        return ""
    s = unicodedata.normalize("NFKC", str(raw))
    s = _PAREN_RE.sub("", s)
    s = re.sub(r"\s+", "", s)
    return s.strip()


def extract_season_bosses(db: Session, season_id: int) -> list[dict]:
    """从某赛季已录入的 round_layer_info 提取 Boss 名单与来源。"""
    rows = (
        db.query(RoundLayerInfo, AbyssRound)
        .join(AbyssRound, AbyssRound.id == RoundLayerInfo.round_id)
        .filter(AbyssRound.season_id == season_id)
        .order_by(AbyssRound.round_date.asc(), RoundLayerInfo.layer.asc())
        .all()
    )
    groups: dict[str, dict] = defaultdict(lambda: {"aliases": set(), "occ": defaultdict(set)})
    for info, rnd in rows:
        raw = (info.boss_name or "").strip()
        if not raw:
            continue
        canonical = canonical_season_boss_name(raw)
        if not canonical:
            continue
        group = groups[canonical]
        if raw != canonical:
            group["aliases"].add(raw)
        group["occ"][rnd.week_key].add(int(info.layer))

    items = []
    for canonical, group in sorted(groups.items()):
        parts = []
        for week in sorted(group["occ"]):
            layers = sorted(group["occ"][week])
            parts.append(f"{week} L{','.join(str(x) for x in layers)}")
        note = "来源：" + "; ".join(parts)
        items.append({
            "canonical_name": canonical,
            "aliases": sorted(group["aliases"]),
            "note": note[:255],
            "occurrences": [
                {"week_key": week, "layers": sorted(group["occ"][week])}
                for week in sorted(group["occ"])
            ],
        })
    return items


def seed_season_bosses(db: Session, season_code: str = "S17") -> dict:
    """把提取出的赛季 Boss 名单写入 season_boss。

    自动提取结果一律为 draft，用户确认后才参与匹配；已存在的记录不覆盖用户修改。
    """
    season = db.query(Season).filter(Season.season_code == season_code).first()
    if season is None:
        return {"season_code": season_code, "error": "赛季不存在"}

    high_cost_names = {
        row.canonical_name
        for row in db.query(HighCostBoss).filter(HighCostBoss.is_active == True).all()
    }
    items = extract_season_bosses(db, season.id)
    existing_rows = {
        row.canonical_name: row
        for row in db.query(SeasonBoss).filter(SeasonBoss.season_id == season.id).all()
    }
    created = []
    for item in items:
        if item["canonical_name"] in existing_rows:
            row = existing_rows[item["canonical_name"]]
            if row.status == "draft":
                row.is_high_cost = bool(row.is_high_cost or item["canonical_name"] in high_cost_names)
            continue
        db.add(SeasonBoss(
            season_id=season.id,
            canonical_name=item["canonical_name"],
            aliases_json=item["aliases"],
            is_active=True,
            status="draft",
            is_high_cost=item["canonical_name"] in high_cost_names,
            note=item["note"],
        ))
        created.append(item["canonical_name"])
    db.commit()
    return {
        "season_code": season_code,
        "season_id": season.id,
        "extracted": len(items),
        "created": len(created),
        "existing": len(items) - len(created),
        "created_names": created,
        "items": items,
    }


def seed_all_season_bosses(db: Session, season_codes: tuple[str, ...] = ("S17", "S16")) -> dict:
    return {
        code: seed_season_bosses(db, code)
        for code in season_codes
    }


def match_name(db: Session, raw_name: str | None, season_id: int | None) -> dict:
    """返回 {canonical, match_type, score, note, draft_candidates}。"""
    raw_norm = normalize_name(raw_name)
    raw_canonical = normalize_name(canonical_season_boss_name(raw_name))
    if not raw_norm:
        return {
            "canonical": None,
            "match_type": "unknown",
            "score": 0.0,
            "note": "未填写 Boss 名",
            "draft_candidates": [],
        }

    best = None
    candidates = _load_candidates(db, season_id)
    # 精确规范名优先于任何别名，避免“无心”这类独立 Boss 被别名抢走
    exact = [
        c for c in candidates
        if normalize_name(c["canonical"]) in {raw_norm, raw_canonical}
    ]
    if exact:
        chosen = max(exact, key=lambda c: len(c["canonical"]))
        drafts = _draft_candidates(db, season_id, raw_norm, raw_canonical)
        note = f"匹配 {chosen['canonical']}（{chosen['type']}）"
        return {
            "canonical": chosen["canonical"],
            "match_type": chosen["type"],
            "score": 1.0,
            "note": note,
            "draft_candidates": drafts,
        }

    for cand in candidates:
        score = 0.0
        for name in cand["names"]:
            name_norm = normalize_name(name)
            score = max(score, _score_name(raw_norm, name_norm))
            if raw_canonical:
                score = max(score, _score_name(raw_canonical, name_norm))
        if score <= 0:
            continue
        if best is None:
            best = {**cand, "score": score}
            continue
        if score > best["score"] + 1e-9:
            best = {**cand, "score": score}
        elif abs(score - best["score"]) <= 1e-9:
            if cand["priority"] > best["priority"]:
                best = {**cand, "score": score}
            elif cand["priority"] == best["priority"] and len(cand["canonical"]) > len(best["canonical"]):
                best = {**cand, "score": score}

    drafts = _draft_candidates(db, season_id, raw_norm, raw_canonical)
    # 原始名与 draft 记录精确一致时，不被 confirmed 的包含匹配抢走
    if best is not None and drafts and drafts[0]["score"] >= 1.0 and best["score"] < 1.0:
        names = "、".join(x["canonical"] for x in drafts)
        return {
            "canonical": None,
            "match_type": "unknown",
            "score": 0.0,
            "note": f"未识别：{raw_name}；草稿候选：{names}（待确认）",
            "draft_candidates": drafts,
        }
    if best is None:
        note = f"未识别：{raw_name}；可加入赛季 Boss 名单"
        if drafts:
            names = "、".join(x["canonical"] for x in drafts)
            note = f"未识别：{raw_name}；草稿候选：{names}（待确认）"
        return {
            "canonical": None,
            "match_type": "unknown",
            "score": 0.0,
            "note": note,
            "draft_candidates": drafts,
        }
    note = f"匹配 {best['canonical']}（{best['type']}）"
    if drafts and drafts[0]["score"] > best["score"] + 1e-9:
        note += f"；草稿候选：{drafts[0]['canonical']}（待确认）"
    return {
        "canonical": best["canonical"],
        "match_type": best["type"],
        "score": round(float(best["score"]), 4),
        "note": note,
        "draft_candidates": drafts,
    }


def apply_boss_matches(db: Session, round_id: int) -> dict:
    """把某轮每层的 Boss 名匹配结果写回 round_layer_info。"""
    from app.models.abyss_round import AbyssRound

    rnd = db.get(AbyssRound, round_id)
    if rnd is None:
        raise ValueError(f"轮次 {round_id} 不存在")
    rows = db.query(RoundLayerInfo).filter(RoundLayerInfo.round_id == round_id).all()
    matched = 0
    for row in rows:
        result = match_name(db, row.boss_name, rnd.season_id)
        row.boss_canonical = result["canonical"]
        row.boss_match_type = result["match_type"]
        row.boss_match_score = result["score"]
        row.boss_match_note = result["note"]
        if result["match_type"] != "unknown":
            matched += 1
    db.commit()
    return {"round_id": round_id, "rows": len(rows), "matched": matched}
