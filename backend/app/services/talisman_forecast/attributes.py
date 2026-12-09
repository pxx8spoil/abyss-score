"""属性规范化、复合属性拆分与等级判定。"""
from __future__ import annotations

import re
import unicodedata

from sqlalchemy.orm import Session

from app.models.abyss_round import AbyssRound
from app.services.talisman_forecast.constants import top2_to_top1_threshold

TOP1 = {"愈战愈勇", "忍术"}
TOP2 = {"雷系", "风系", "水系", "火系", "武器", "同舟共济"}

ALIASES = {
    "雷": "雷系",
    "风": "风系",
    "水": "水系",
    "火": "火系",
    "雷系": "雷系",
    "风系": "风系",
    "水系": "水系",
    "火系": "火系",
    "愈战愈勇": "愈战愈勇",
    "忍术": "忍术",
    "武器": "武器",
    "同舟共济": "同舟共济",
}

# 复合属性分隔符：+、＋、顿号、中英文逗号/分号、斜杠、空白、以及“和”
_SPLIT_RE = re.compile(r"[+＋、,，;；/\s]+|和")
_PAREN_RE = re.compile(r"[（(][^）)]*[）)]")
# “强化/强化版”等价于同系本身；允许“·强化”“-强化版”等写法
_STRENGTHEN_SUFFIX_RE = re.compile(r"[·•・.\-_\s]*强化版?$")


def _clean_token(raw: str | None) -> str:
    if not raw:
        return ""
    s = unicodedata.normalize("NFKC", str(raw)).strip()
    return s.replace(" ", "").replace("\u3000", "")


def _canonical_token(token: str) -> str | None:
    """单个词元 -> 规范属性；无法识别返回 None，不做猜测。"""
    t = _clean_token(token)
    if not t:
        return None
    candidates = [t]
    stripped = _STRENGTHEN_SUFFIX_RE.sub("", t).strip()
    if stripped and stripped != t:
        candidates.append(stripped)
    for cand in candidates:
        if cand in ALIASES:
            return ALIASES[cand]
        # 去掉“系”后缀差异：雷/雷系、风/风系
        if cand.endswith("系") and cand[:-1] in ALIASES:
            return ALIASES[cand[:-1]]
    return None


def split_attribute(raw: str | None, top2_rules: dict | None = None) -> dict:
    """拆分复合属性，返回规范词元、等级和无法识别的原始词元。"""
    if not raw:
        return {
            "raw": raw,
            "components": [],
            "unrecognized": [],
            "canonical": "other",
            "level": "other",
            "note": None,
            "recognized": False,
        }
    s = unicodedata.normalize("NFKC", str(raw)).strip()
    s = _PAREN_RE.sub("", s)
    tokens = [t for t in _SPLIT_RE.split(s) if t.strip()]
    components: list[str] = []
    unrecognized: list[str] = []
    for token in tokens:
        canonical = _canonical_token(token)
        if canonical is None:
            unrecognized.append(token.strip())
        elif canonical not in components:
            components.append(canonical)
    if not components:
        return {
            "raw": raw,
            "components": [],
            "unrecognized": unrecognized,
            "canonical": "other",
            "level": "other",
            "note": None,
            "recognized": False,
        }
    canonical = "+".join(components)
    level = attribute_level(canonical)
    note = None
    # 按规则配置决定多少个 top2 折算 top1（默认 3 个及以上）
    threshold = top2_to_top1_threshold(top2_rules)
    top2_count = len(set(components) & TOP2)
    if threshold is not None and top2_count >= threshold and level != "top1":
        level = "top1"
        note = f"{top2_count}×top2 折算 top1"
    return {
        "raw": raw,
        "components": components,
        "unrecognized": unrecognized,
        "canonical": canonical,
        "level": level,
        "note": note,
        "recognized": True,
    }


def normalize_attribute(raw: str | None, top2_rules: dict | None = None) -> dict:
    """返回 {canonical, level, note, recognized, components, unrecognized, raw}。"""
    info = split_attribute(raw, top2_rules)
    info["recognized"] = info["level"] != "other"
    return info


def attribute_components(canonical: str | None) -> set[str]:
    if not canonical or canonical == "other":
        return set()
    return {p for p in str(canonical).split("+") if p and p != "other"}


def attribute_level(canonical: str | None) -> str:
    components = attribute_components(canonical)
    if not components:
        return "other"
    if components & TOP1:
        return "top1"
    if components & TOP2:
        return "top2"
    return "other"


def backfill_round_attributes(db: Session, top2_rules: dict | None = None) -> dict:
    """把已有 element 回填到 attribute_canonical / attribute_level。"""
    updated = 0
    changed = []
    for rnd in db.query(AbyssRound).all():
        info = normalize_attribute(rnd.element, top2_rules)
        if (
            rnd.attribute_canonical != info["canonical"]
            or rnd.attribute_level != info["level"]
            or rnd.attribute_note != info["note"]
        ):
            changed.append({
                "round_id": rnd.id,
                "week_key": rnd.week_key,
                "element": rnd.element,
                "old_canonical": rnd.attribute_canonical,
                "old_level": rnd.attribute_level,
                "old_note": rnd.attribute_note,
                "new_canonical": info["canonical"],
                "new_level": info["level"],
                "new_note": info["note"],
                "components": info["components"],
                "unrecognized": info["unrecognized"],
            })
            rnd.attribute_canonical = info["canonical"]
            rnd.attribute_level = info["level"]
            rnd.attribute_note = info["note"]
            updated += 1
    db.commit()
    return {"updated": updated, "changed": changed}
