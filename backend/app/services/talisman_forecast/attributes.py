"""属性规范化、复合属性拆分与等级判定。

默认名单与别名保持原有行为；传入 tier 配置时以配置表为准。
"""
from __future__ import annotations

import re
import unicodedata

from sqlalchemy.orm import Session

from app.models.abyss_round import AbyssRound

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

# 多档分值制默认规则：1 个 top1 = 3 分，1 个 top2 = 1 分
DEFAULT_TOP1_SCORE = 3
DEFAULT_TOP2_SCORE = 1
DEFAULT_TIER_RULES = [
    {"name": "SS+", "rank": 0, "score_min": 6, "score_max": 999},
    {"name": "SS", "rank": 1, "score_min": 5, "score_max": 5},
    {"name": "S", "rank": 2, "score_min": 4, "score_max": 4},
    {"name": "A", "rank": 3, "score_min": 3, "score_max": 3},
    {"name": "B", "rank": 4, "score_min": 2, "score_max": 2},
    {"name": "C", "rank": 5, "score_min": 1, "score_max": 1},
    {"name": "D", "rank": 6, "score_min": 0, "score_max": 0, "fallback": True},
]
# 旧分值制档名 → 新档名，用于已有配置的一次性迁移
TIER_NAME_MIGRATION = {
    "top0": "SS+",
    "top1": "SS",
    "top2": "S",
    "top3": "A",
    "top4": "B",
    "top5": "C",
    "other": "D",
}
DEFAULT_MIN_SAMPLES_PER_TIER = 8
# 分值制默认纳入目标档上下各一档（±1）；legacy 不生效，始终严格同档
DEFAULT_LEVEL_WINDOW = 1
LEVEL_SCHEMES = ("legacy", "multi_tier")
# 游戏规则：一队最多 3 个属性，分值上限 2×top1 + 1×top2 = 7
MAX_ATTRIBUTES = 3
MAX_LEVEL_SCORE = DEFAULT_TOP1_SCORE * 2 + DEFAULT_TOP2_SCORE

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
    no_level = "D" if level_scheme(tier) == "multi_tier" else "other"
    if not raw:
        return {
            "raw": raw,
            "components": [],
            "unrecognized": [],
            "canonical": "other",
            "level": no_level,
            "note": None,
            "recognized": False,
            "top2_count": 0,
            "score": 0,
            "overflow": False,
            "overflow_message": None,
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
            "level": no_level,
            "note": None,
            "recognized": False,
            "top2_count": 0,
            "score": 0,
            "overflow": False,
            "overflow_message": None,
        }
    overflow = len(components) > MAX_ATTRIBUTES
    overflow_message = (
        f"检测到 {len(components)} 个属性，超出上限 {MAX_ATTRIBUTES} 个"
        if overflow else None
    )
    canonical = "+".join(components)
    level = level_from_components(components, tier)
    note = None
    scheme = level_scheme(tier)
    top2_count = len(set(components) & top2)
    # 旧规则：top2 折算 top1。保留开关，默认关闭；仅 legacy 方案且显式启用时生效
    fold_enabled = bool(tier.get("fold_top2_enabled")) if tier is not None else False
    if fold_enabled and scheme == "legacy":
        threshold = int(tier.get("top2_to_top1_threshold") or DEFAULT_THRESHOLD)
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
        "score": level_score(components, tier),
        "overflow": overflow,
        "overflow_message": overflow_message,
    }


def normalize_attribute(
    raw: str | None,
    top2_rules: dict | None = None,
    tier: dict | None = None,
) -> dict:
    """返回 {canonical, level, note, recognized, components, unrecognized, raw}。"""
    info = split_attribute(raw, top2_rules, tier=tier)
    info["recognized"] = bool(info.get("components")) and info["level"] != "other"
    return info


def attribute_components(canonical: str | None) -> set[str]:
    if not canonical or canonical == "other":
        return set()
    return {p for p in str(canonical).split("+") if p and p != "other"}


def level_scheme(tier: dict | None) -> str:
    scheme = str((tier or {}).get("level_scheme") or "legacy").strip()
    return scheme if scheme in LEVEL_SCHEMES else "legacy"


def _tier_rules(tier: dict | None) -> list[dict]:
    rules = (tier or {}).get("tier_rules") or DEFAULT_TIER_RULES
    out = []
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        out.append({
            "name": str(rule.get("name") or "").strip(),
            "rank": int(rule.get("rank") if rule.get("rank") is not None else len(out)),
            "score_min": int(rule.get("score_min") if rule.get("score_min") is not None else 0),
            "score_max": int(rule.get("score_max") if rule.get("score_max") is not None else 999),
            "fallback": bool(rule.get("fallback")),
        })
    return out


def tier_rank_map(tier: dict | None) -> dict[str, int]:
    return {rule["name"]: rule["rank"] for rule in _tier_rules(tier) if rule["name"]}


def level_score(components: list[str] | set[str], tier: dict | None = None) -> int:
    """分值制：top1 计 top1_score，top2 计 top2_score，其它 0 分。"""
    values = set(components or [])
    top1, top2, _aliases, _suffixes = _tier_parts(tier)
    w1 = int((tier or {}).get("top1_score") if (tier or {}).get("top1_score") is not None else DEFAULT_TOP1_SCORE)
    w2 = int((tier or {}).get("top2_score") if (tier or {}).get("top2_score") is not None else DEFAULT_TOP2_SCORE)
    return len(values & top1) * w1 + len(values & top2) * w2


def level_from_components(components: list[str] | set[str], tier: dict | None = None) -> str:
    """按配置方案把已解析组件映射为等级名（默认 legacy）。"""
    values = set(components or [])
    if not values:
        return "other"
    top1, top2, _aliases, _suffixes = _tier_parts(tier)
    if level_scheme(tier) == "legacy":
        if values & top1:
            return "top1"
        if values & top2:
            return "top2"
        return "other"
    score = level_score(values, tier)
    rules = _tier_rules(tier)
    fallback = next((r["name"] for r in rules if r.get("fallback")), "other")
    for rule in sorted(rules, key=lambda r: r["rank"]):
        if rule.get("fallback"):
            continue
        if rule["score_min"] <= score <= rule["score_max"]:
            return rule["name"]
    return fallback


def attribute_level(canonical: str | None, tier: dict | None = None) -> str:
    return level_from_components(attribute_components(canonical), tier)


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
