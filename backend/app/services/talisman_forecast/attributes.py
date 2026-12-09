"""属性规范化、复合属性拆分与等级判定。

默认名单与别名保持原有行为；传入 tier 配置时以配置表为准。
"""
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

DEFAULT_SUFFIX_RULES = ["强化", "·强化", "强化版"]
DEFAULT_THRESHOLD = 3

# 复合属性分隔符：+、＋、顿号、中英文逗号/分号、斜杠、空白、以及“和”
_SPLIT_RE = re.compile(r"[+＋、,，;；/\s]+|和")
_PAREN_RE = re.compile(r"[（(][^）)]*[）)]")


def _clean_token(raw: str | None) -> str:
    if not raw:
        return ""
    s = unicodedata.normalize("NFKC", str(raw)).strip()
    return s.replace(" ", "").replace("\u3000", "")


def _tier_parts(tier: dict | None):
    """把配置表内容整理为 (top1, top2, alias_map, suffixes)。"""
    if not tier:
        return TOP1, TOP2, ALIASES, DEFAULT_SUFFIX_RULES
    top1 = {str(x).strip() for x in (tier.get("top1_names") or TOP1) if str(x).strip()} or TOP1
    top2 = {str(x).strip() for x in (tier.get("top2_names") or TOP2) if str(x).strip()} or TOP2
    aliases: dict[str, str] = {}
    for canonical, variants in (tier.get("aliases") or {}).items():
        canonical = str(canonical).strip()
        if not canonical:
            continue
        for value in [canonical] + list(variants or []):
            alias = str(value).strip()
            if alias:
                aliases[alias] = canonical
    if not aliases:
        aliases = ALIASES
    if "suffix_rules" in tier and tier.get("suffix_rules") is not None:
        suffixes = [str(s).strip() for s in tier["suffix_rules"] if str(s).strip()]
    else:
        suffixes = DEFAULT_SUFFIX_RULES
    return top1, top2, aliases, suffixes


def _strip_suffix(token: str, suffixes: list[str]) -> str:
    for suffix in sorted(suffixes, key=len, reverse=True):
        if suffix and token.endswith(suffix):
            prefix = token[: -len(suffix)]
            return re.sub(r"[·•・.\-_\s]+$", "", prefix).strip()
    return token


def _canonical_token(
    token: str,
    aliases: dict[str, str],
    suffixes: list[str],
    known: set[str] | None = None,
) -> str | None:
    """单个词元 -> 规范属性；优先精确规范名，其次别名。"""
    t = _clean_token(token)
    if not t:
        return None
    candidates = [t]
    stripped = _strip_suffix(t, suffixes)
    if stripped and stripped != t:
        candidates.append(stripped)
    for cand in candidates:
        if known and cand in known:
            return cand
        if cand in aliases:
            return aliases[cand]
        # 去掉“系”后缀差异：雷/雷系、风/风系
        if cand.endswith("系") and known and cand[:-1] in known:
            return cand[:-1]
        if cand.endswith("系") and cand[:-1] in aliases:
            return aliases[cand[:-1]]
    return None


def split_attribute(raw: str | None, top2_rules: dict | None = None, tier: dict | None = None) -> dict:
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
            "top2_count": 0,
        }
    _top1, top2, aliases, suffixes = _tier_parts(tier)
    known = _top1 | top2
    s = unicodedata.normalize("NFKC", str(raw)).strip()
    s = _PAREN_RE.sub("", s)
    tokens = [t for t in _SPLIT_RE.split(s) if t.strip()]
    components: list[str] = []
    unrecognized: list[str] = []
    for token in tokens:
        canonical = _canonical_token(token, aliases, suffixes, known)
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
            "top2_count": 0,
        }
    canonical = "+".join(components)
    level = attribute_level(canonical, tier=tier)
    note = None
    # 按配置决定多少个 top2 折算 top1（默认 3 个及以上）
    if tier is not None:
        threshold = int(tier.get("top2_to_top1_threshold") or DEFAULT_THRESHOLD)
    else:
        threshold = top2_to_top1_threshold(top2_rules)
    top2_count = len(set(components) & top2)
    if threshold and top2_count >= threshold and level != "top1":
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
        "top2_count": top2_count,
    }


def normalize_attribute(
    raw: str | None,
    top2_rules: dict | None = None,
    tier: dict | None = None,
) -> dict:
    """返回 {canonical, level, note, recognized, components, unrecognized, raw}。"""
    info = split_attribute(raw, top2_rules, tier=tier)
    info["recognized"] = info["level"] != "other"
    return info


def attribute_components(canonical: str | None) -> set[str]:
    if not canonical or canonical == "other":
        return set()
    return {p for p in str(canonical).split("+") if p and p != "other"}


def attribute_level(canonical: str | None, tier: dict | None = None) -> str:
    components = attribute_components(canonical)
    if not components:
        return "other"
    top1, top2, _aliases, _suffixes = _tier_parts(tier)
    if components & top1:
        return "top1"
    if components & top2:
        return "top2"
    return "other"


def backfill_round_attributes(
    db: Session,
    top2_rules: dict | None = None,
    tier: dict | None = None,
) -> dict:
    """把已有 element 回填到 attribute_canonical / attribute_level。"""
    updated = 0
    changed = []
    for rnd in db.query(AbyssRound).all():
        info = normalize_attribute(rnd.element, top2_rules, tier=tier)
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
