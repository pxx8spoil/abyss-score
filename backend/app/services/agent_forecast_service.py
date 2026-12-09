"""Agent 推断：模型注册、提示词版本、调用 Qwen 与结果落库。

约束：
- API Key 只从环境变量读取，不落库、不回显；
- Agent 失败不影响规则引擎；规则结果始终单独计算并返回；
- 上游错误、超时、返回不合规都抛带 HTTP 状态码的异常，不吞异常。
"""
from __future__ import annotations

import json
import os
import socket
import time
import urllib.error
import urllib.request
from datetime import date

from sqlalchemy.orm import Session

from app.core.config import settings as app_settings
from app.models.abyss_round import AbyssRound
from app.models.agent_forecast import AgentForecast, AgentModelConfig, AgentPromptTemplate
from app.models.season import Season
from app.services import attribute_config_service, forecast_settings_service
from app.services.talisman_forecast import attributes
from app.services.talisman_forecast.constants import (
    DEFAULT_HIGH_LAYER_START,
    DEFAULT_MAX_FAILURES,
    DEFAULT_PARTICIPANTS,
    DEFAULT_TALISMANS_PER_PERSON,
    DEFAULT_TARGET_DEATHS,
    FAILURE_COUNT,
    FORECAST_MAX_LAYER,
    LOW_LAYER_MINUTES,
    LOW_LAYER_START,
    MAX_TOTAL_MINUTES,
)
from app.services.talisman_forecast.d1_reverse import reverse_all_samples
from app.services.talisman_forecast.service import compute_forecast

DEFAULT_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DEFAULT_TIMEOUT_SECONDS = 180
MAX_HISTORY_ROUNDS = 6
MAX_LAYERS_PER_ROUND = 12

PROVIDERS = ("dashscope", "openai-compatible")


class AgentError(Exception):
    """带 HTTP 状态码的业务错误。"""

    status_code = 400

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code


class AgentModelNotFound(AgentError):
    status_code = 404


class AgentModelDisabled(AgentError):
    status_code = 400


class AgentKeyMissing(AgentError):
    status_code = 400


class AgentUpstreamError(AgentError):
    status_code = 502


class AgentTimeout(AgentUpstreamError):
    status_code = 502


class AgentInvalidResponse(AgentUpstreamError):
    status_code = 502


# ===== 默认数据 =====
def _default_models() -> list[dict]:
    return [
        {
            "display_name": "Qwen3.8-max",
            "provider": "dashscope",
            "model_id": "qwen3.8-max",
            "base_url": DEFAULT_BASE_URL,
            "api_key_env": "DASHSCOPE_API_KEY",
            "enabled": True,
            "is_default": True,
            "params": {"temperature": 0.3, "top_p": 0.9, "max_tokens": 2400},
            "sort_order": 1,
            "note": "显示名 Qwen3.8-max；真实 model_id=qwen3.8-max（DashScope 实测可用）。",
        },
        {
            "display_name": "Qwen4-max",
            "provider": "dashscope",
            "model_id": "qwen4-max",
            "base_url": DEFAULT_BASE_URL,
            "api_key_env": "DASHSCOPE_API_KEY",
            "enabled": True,
            "is_default": False,
            "params": {"temperature": 0.3, "top_p": 0.9, "max_tokens": 3200},
            "sort_order": 2,
            "note": "显示名 Qwen4-max；真实 model_id=qwen4-max（DashScope 实测可用，reasoning 模型需给足 max_tokens）。",
        },
    ]


def default_system_prompt() -> str:
    abyss_min = int(app_settings.ABYSS_LAYER_MIN)
    low_end = abyss_min - 1
    return f"""你是《忍者必须死3》深渊家族的符数推算助手。你的任务不是从零预测，而是在给定历史数据和规则引擎结果的基础上做小幅调整，并说明理由。

【游戏与资源规则（固定口径，不得违反）】
1. 全周共享符预算上限 {DEFAULT_PARTICIPANTS * DEFAULT_TALISMANS_PER_PERSON} 张（默认 {DEFAULT_PARTICIPANTS} 人 × 每人 {DEFAULT_TALISMANS_PER_PERSON} 张）。
2. 全周额外失败次数上限 {DEFAULT_MAX_FAILURES:g} 次；目标是用满 {DEFAULT_TARGET_DEATHS:g} 次、尽量保留 1 次不用。
3. 全周总耗时上限 {MAX_TOTAL_MINUTES:g} 分钟，并需为最后进场预留约 2.5 分钟。
4. 本季最高规划到 {FORECAST_MAX_LAYER} 层。
5. 时间模型：{LOW_LAYER_START}–{low_end} 层每层按 {LOW_LAYER_MINUTES:g} 分钟计（低层固定 {(abyss_min - LOW_LAYER_START) * LOW_LAYER_MINUTES:g} 分钟）；{abyss_min}–{DEFAULT_HIGH_LAYER_START} 层单次 {LOW_LAYER_MINUTES:g} 分钟；{DEFAULT_HIGH_LAYER_START + 1} 层及以后单次 2.5 分钟。1.5 次和 2 次统一按 5 分钟计。
6. 单层三种打法：1 次 = 全员各打一次，额外失败 0；1.5 次 = 5 队打两次、5 队打一次，额外失败 0.5；2 次 = 全员各打两次，额外失败 1。补符用于补足当次伤害缺口。
7. 属性分档：1 个 top1 属性 = 3 分，1 个 top2 = 1 分，其它 0 分；分值对应 SS+≥6、SS=5、S=4、A=3、B=2、C=1、D=0。属性越强，同层所需补符越少。
8. 丢符规则：玩家在某层丢符后，按剩余血量与挑战次数反推满员伤害；历史样本已按 100 人归一。

【输入结构】
你会收到一个 JSON，包含 target（本周轮次与属性）、rule_engine_reference（现有规则引擎结论）、historical_samples（按相关性挑选的历史周样本），可能包含 clipping_note 说明裁剪了什么。

【输出要求】
只输出一个严格 JSON 对象，不要 markdown、不要代码块、不要额外文字。字段必须齐全：
{{"top_layer": <整数，{int(app_settings.ABYSS_LAYER_MIN)} - {FORECAST_MAX_LAYER}>, "total_talismans": <整数，0 - 100>, "total_time_minutes": <数字，0 - {MAX_TOTAL_MINUTES:g}>, "failures_used": <数字，0 - {DEFAULT_MAX_FAILURES:g}>, "reason": "<不超过 200 字的中文理由>"}}

要求：
- 必须在规则引擎结果基础上做小幅调整；没有充分依据时保持接近规则结果。
- 不得违反上述硬上限。
- reason 指出主要参考了哪些历史周、为什么上调或下调。"""


def default_data_note() -> str:
    return (
        "历史样本按「同属性 → 同等级 → 同赛季 → 时间更近」排序后取前若干周；"
        "每周包含周次、赛季、属性、最高层、总符、总耗时、失败次数和逐层摘要"
        "（层号、挑战次数、补符数、剩余血量、反推 D1）。超出上限会按相关性裁剪，"
        "并在 clipping_note 中说明裁掉的周数/层数；被裁掉的样本不应被你引用。"
    )


# ===== 初始化 =====
def ensure_defaults(db: Session) -> None:
    """模型与提示词为空时写默认值；幂等，不覆盖已有配置。"""
    existing = {m.model_id for m in db.query(AgentModelConfig).all()}
    for item in _default_models():
        if item["model_id"] in existing:
            continue
        db.add(AgentModelConfig(**item))
    if db.query(AgentPromptTemplate).count() == 0:
        db.add(
            AgentPromptTemplate(
                version=1,
                system_prompt=default_system_prompt(),
                data_note=default_data_note(),
                is_active=True,
                updated_by="system",
            )
        )
    db.commit()


# ===== 模型 =====
def _has_key(model: AgentModelConfig) -> bool:
    return bool((os.getenv(model.api_key_env or "") or "").strip())


def _model_dict(model: AgentModelConfig) -> dict:
    return {
        "id": model.id,
        "display_name": model.display_name,
        "provider": model.provider,
        "model_id": model.model_id,
        "base_url": model.base_url,
        "api_key_env": model.api_key_env,
        "enabled": bool(model.enabled),
        "is_default": bool(model.is_default),
        "params": model.params or {},
        "sort_order": model.sort_order,
        "note": model.note,
        "has_key": _has_key(model),
    }


def list_models(db: Session) -> dict:
    ensure_defaults(db)
    rows = (
        db.query(AgentModelConfig)
        .filter(AgentModelConfig.enabled == True)  # noqa: E712
        .order_by(AgentModelConfig.sort_order.asc(), AgentModelConfig.id.asc())
        .all()
    )
    default = next((m for m in rows if m.is_default), rows[0] if rows else None)
    return {
        "models": [_model_dict(m) for m in rows],
        "default_model_id": default.id if default else None,
    }


def resolve_model(db: Session, model_id) -> AgentModelConfig:
    ensure_defaults(db)
    row = None
    text = str(model_id).strip() if model_id is not None else ""
    if text.isdigit():
        row = db.get(AgentModelConfig, int(text))
    if row is None and text:
        row = (
            db.query(AgentModelConfig)
            .filter(AgentModelConfig.model_id == text)
            .order_by(AgentModelConfig.id.asc())
            .first()
        )
    if row is None:
        raise AgentModelNotFound(f"模型 {model_id} 不存在")
    if not row.enabled:
        raise AgentModelDisabled(f"模型 {row.display_name} 已禁用")
    return row


# ===== 提示词 =====
def _prompt_dict(row: AgentPromptTemplate) -> dict:
    return {
        "id": row.id,
        "version": row.version,
        "system_prompt": row.system_prompt,
        "data_note": row.data_note,
        "is_active": bool(row.is_active),
        "updated_by": row.updated_by,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def get_active_prompt(db: Session) -> AgentPromptTemplate:
    ensure_defaults(db)
    row = (
        db.query(AgentPromptTemplate)
        .filter(AgentPromptTemplate.is_active == True)  # noqa: E712
        .order_by(AgentPromptTemplate.version.desc())
        .first()
    )
    if row is None:
        row = db.query(AgentPromptTemplate).order_by(AgentPromptTemplate.version.desc()).first()
    if row is None:
        raise AgentError("提示词模板为空", 500)
    return row


def get_prompt_payload(db: Session) -> dict:
    ensure_defaults(db)
    versions = (
        db.query(AgentPromptTemplate)
        .order_by(AgentPromptTemplate.version.desc())
        .limit(50)
        .all()
    )
    active = next((v for v in versions if v.is_active), None)
    return {
        "active": _prompt_dict(active) if active else None,
        "versions": [_prompt_dict(v) for v in versions],
        "defaults": {
            "system_prompt": default_system_prompt(),
            "data_note": default_data_note(),
        },
    }


def save_prompt_version(db: Session, payload: dict, updated_by: str = "admin") -> dict:
    """保存为新版本（不覆盖历史）；rollback_version 表示复制指定版本为最新。"""
    ensure_defaults(db)
    rollback_version = payload.get("rollback_version")
    if rollback_version is not None:
        try:
            src = (
                db.query(AgentPromptTemplate)
                .filter(AgentPromptTemplate.version == int(rollback_version))
                .first()
            )
        except (TypeError, ValueError):
            raise AgentError("回滚版本号无效")
        if src is None:
            raise AgentError(f"提示词版本 {rollback_version} 不存在", 404)
        system_prompt = src.system_prompt
        data_note = src.data_note
    else:
        system_prompt = str(payload.get("system_prompt") or "").strip()
        data_note = str(payload.get("data_note") or "").strip()
        if not system_prompt:
            raise AgentError("系统提示词不能为空")
        if len(system_prompt) > 20000:
            raise AgentError("系统提示词过长（上限 20000 字符）")
        if len(data_note) > 5000:
            raise AgentError("数据说明过长（上限 5000 字符）")

    max_version = db.query(AgentPromptTemplate).order_by(AgentPromptTemplate.version.desc()).first()
    next_version = (max_version.version if max_version else 0) + 1
    db.query(AgentPromptTemplate).filter(
        AgentPromptTemplate.is_active == True  # noqa: E712
    ).update({AgentPromptTemplate.is_active: False})
    row = AgentPromptTemplate(
        version=next_version,
        system_prompt=system_prompt,
        data_note=data_note or default_data_note(),
        is_active=True,
        updated_by=(updated_by or "admin").strip()[:64],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"active": _prompt_dict(row), "versions": get_prompt_payload(db)["versions"]}


# ===== 历史样本与请求数据 =====
def _as_date(value) -> date | None:
    if value is None or isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _layer_minutes(layer: int, times: float, cfg: dict) -> float:
    high_start = int(cfg.get("high_layer_start", DEFAULT_HIGH_LAYER_START))
    single = float(cfg.get("deep_layer_minutes", 2.5)) if layer > high_start else float(
        cfg.get("low_layer_minutes", LOW_LAYER_MINUTES)
    )
    return single if float(times) == 1.0 else float(cfg.get("multi_attempt_minutes", 5.0))


def _weekly_samples(db: Session, round_id: int, canonical: str | None, level: str | None) -> tuple[list[dict], str]:
    cfg = forecast_settings_service.get_settings(db)
    base_minutes = max(
        0.0,
        (int(app_settings.ABYSS_LAYER_MIN) - int(cfg.get("low_layer_start", LOW_LAYER_START)))
        * float(cfg.get("low_layer_minutes", LOW_LAYER_MINUTES)),
    )
    target = db.get(AbyssRound, round_id)
    target_date = _as_date(target.round_date) if target else None
    target_components = set(attributes.attribute_components(canonical)) if canonical else set()

    grouped: dict[int, list[dict]] = {}
    for sample in reverse_all_samples(db)["samples"]:
        rid = int(sample["round_id"])
        if rid == round_id:
            continue
        grouped.setdefault(rid, []).append(sample)

    season_codes = {s.id: s.season_code for s in db.query(Season).all()}
    rounds: dict[int, AbyssRound] = {
        r.id: r for r in db.query(AbyssRound).filter(AbyssRound.id.in_(grouped.keys())).all()
    } if grouped else {}

    scored: list[tuple[float, int, dict]] = []
    for rid, rows in grouped.items():
        rnd = rounds.get(rid)
        if rnd is None:
            continue
        round_date = _as_date(rnd.round_date)
        sample_attr = rnd.attribute_canonical or rnd.element
        comps = set(attributes.attribute_components(sample_attr)) if sample_attr else set()
        overlap = len(comps & target_components) / len(comps | target_components) if comps | target_components else 0.0

        score = overlap * 3.0
        if canonical and sample_attr == canonical:
            score += 5.0
        if target is not None and rnd.season_id == target.season_id:
            score += 3.0
        if level and rnd.attribute_level == level:
            score += 2.0
        if target_date and round_date:
            weeks = max(0.0, (target_date - round_date).days / 7.0)
            score += max(0.0, 3.0 - weeks / 8.0)

        total_talismans = sum(int(r["talismans"] or 0) for r in rows)
        failures = sum(float(FAILURE_COUNT.get(float(r["times"]), 0.0)) for r in rows)
        total_time = base_minutes + sum(
            _layer_minutes(int(r["layer"]), float(r["times"]), cfg) for r in rows
        )
        layer_rows = sorted(rows, key=lambda r: int(r["layer"]), reverse=True)
        kept_layers = layer_rows[:MAX_LAYERS_PER_ROUND]
        summary = {
            "week_key": rnd.week_key,
            "season_code": season_codes.get(rnd.season_id),
            "round_date": str(rnd.round_date),
            "attribute": sample_attr,
            "attribute_level": rnd.attribute_level,
            "top_layer": max(int(r["layer"]) for r in rows),
            "total_talismans": total_talismans,
            "total_time_minutes": round(total_time, 2),
            "failures_used": round(failures, 2),
            "layers": [
                {
                    "layer": int(r["layer"]),
                    "times": float(r["times"]),
                    "talismans": int(r["talismans"] or 0),
                    "remaining_hp_wan": float(r.get("remaining_hp_wan") or 0),
                    "d1_mid": round(float(r.get("d1_mid") or 0), 2),
                }
                for r in kept_layers
            ],
        }
        scored.append((score, rid, summary))

    scored.sort(key=lambda x: (x[0], x[2]["round_date"]), reverse=True)
    kept = scored[:MAX_HISTORY_ROUNDS]
    dropped_rounds = max(0, len(scored) - len(kept))
    dropped_layers = sum(
        len(grouped[rid]) - MAX_LAYERS_PER_ROUND
        for _, rid, _ in kept
        if len(grouped[rid]) > MAX_LAYERS_PER_ROUND
    )
    notes = []
    if dropped_rounds:
        notes.append(f"共 {len(scored)} 个历史周，按相关性保留前 {len(kept)} 个，裁掉 {dropped_rounds} 个周样本")
    if dropped_layers:
        notes.append(f"每周逐层只保留最高 {MAX_LAYERS_PER_ROUND} 层，共裁掉 {dropped_layers} 条层明细")
    if not notes:
        notes.append("未发生裁剪")
    return [item for _, _, item in kept], "；".join(notes) + "。"


def _round_target(db: Session, rnd: AbyssRound, attribute_raw: str, canonical: str | None, level: str | None) -> dict:
    season = db.get(Season, rnd.season_id)
    return {
        "round_id": rnd.id,
        "week_key": rnd.week_key,
        "round_date": str(rnd.round_date),
        "season_code": season.season_code if season else None,
        "attribute_raw": attribute_raw,
        "attribute": canonical,
        "attribute_level": level,
    }


def _rule_snapshot(result: dict) -> dict:
    prediction = result.get("prediction") or {}
    top = prediction.get("top_layer") or {}
    budget = result.get("budget") or {}
    return {
        "round_id": result.get("round_id"),
        "week_key": result.get("week_key"),
        "attribute_raw": result.get("attribute_raw"),
        "attribute": result.get("attribute_norm") or result.get("attribute"),
        "attribute_level": result.get("attribute_level"),
        "top_layer": top.get("point"),
        "top_layer_low": top.get("low"),
        "top_layer_high": top.get("high"),
        "total_talismans": prediction.get("total_talismans"),
        "total_time_minutes": prediction.get("total_time_minutes"),
        "failures_used": prediction.get("deaths_used", prediction.get("failures_used")),
        "deaths_target": prediction.get("deaths_target"),
        "deaths_gap": prediction.get("deaths_gap"),
        "confidence": prediction.get("confidence"),
        "warnings": result.get("warnings") or [],
        "rule_version": result.get("rule_version"),
        "budget": budget,
    }


# ===== 调用模型 =====
def _post_chat(model: AgentModelConfig, messages: list[dict], timeout: int) -> tuple[dict, int]:
    key = (os.getenv(model.api_key_env or "") or "").strip()
    if not key:
        raise AgentKeyMissing(f"未配置环境变量 {model.api_key_env}，无法调用模型")
    base = (model.base_url or DEFAULT_BASE_URL).rstrip("/")
    url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
    params = {
        name: value
        for name, value in (model.params or {}).items()
        if name != "timeout_seconds"
    }
    body = {
        "model": model.model_id,
        "messages": messages,
        **params,
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise AgentUpstreamError(f"上游 HTTP {exc.code}：{detail or exc.reason}")
    except (TimeoutError, socket.timeout) as exc:
        raise AgentTimeout(f"上游超时（{timeout} 秒）：{exc}")
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (TimeoutError, socket.timeout)):
            raise AgentTimeout(f"上游超时（{timeout} 秒）：{exc.reason}")
        raise AgentUpstreamError(f"上游连接失败：{exc.reason}")
    latency_ms = int((time.monotonic() - started) * 1000)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise AgentInvalidResponse(f"上游返回非 JSON：{raw[:300]}")
    return data, latency_ms


def _extract_json(text: str) -> dict:
    content = (text or "").strip()
    if content.startswith("```"):
        lines = content.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        content = "\n".join(lines).strip()
    start = content.find("{")
    end = content.rfind("}")
    if start < 0 or end <= start:
        raise AgentInvalidResponse(f"模型返回不合规：未找到 JSON 对象（{text[:200]}）")
    try:
        parsed = json.loads(content[start : end + 1])
    except json.JSONDecodeError as exc:
        raise AgentInvalidResponse(f"模型返回不合规：JSON 解析失败（{exc}）")
    if not isinstance(parsed, dict):
        raise AgentInvalidResponse("模型返回不合规：顶层不是 JSON 对象")
    return parsed


def _number(value, label: str) -> float:
    if isinstance(value, bool) or value is None:
        raise AgentInvalidResponse(f"模型返回不合规：{label} 不是数字")
    try:
        return float(value)
    except (TypeError, ValueError):
        raise AgentInvalidResponse(f"模型返回不合规：{label} 不是数字")


def _parse_agent_output(text: str) -> dict:
    parsed = _extract_json(text)
    required = ("top_layer", "total_talismans", "total_time_minutes", "failures_used", "reason")
    missing = [k for k in required if k not in parsed]
    if missing:
        raise AgentInvalidResponse(f"模型返回不合规：缺少字段 {', '.join(missing)}")

    top_layer = _number(parsed["top_layer"], "top_layer")
    total_talismans = _number(parsed["total_talismans"], "total_talismans")
    total_time = _number(parsed["total_time_minutes"], "total_time_minutes")
    failures = _number(parsed["failures_used"], "failures_used")
    reason = str(parsed.get("reason") or "").strip()
    if not reason:
        raise AgentInvalidResponse("模型返回不合规：reason 为空")

    if top_layer != int(top_layer) or not (app_settings.ABYSS_LAYER_MIN <= top_layer <= FORECAST_MAX_LAYER):
        raise AgentInvalidResponse(
            f"模型返回不合规：top_layer 必须是 {app_settings.ABYSS_LAYER_MIN}-{FORECAST_MAX_LAYER} 的整数"
        )
    if total_talismans != int(total_talismans) or not (0 <= total_talismans <= 100):
        raise AgentInvalidResponse("模型返回不合规：total_talismans 必须是 0-100 的整数")
    if not (0 <= total_time <= MAX_TOTAL_MINUTES):
        raise AgentInvalidResponse(f"模型返回不合规：total_time_minutes 必须在 0-{MAX_TOTAL_MINUTES:g}")
    if not (0 <= failures <= DEFAULT_MAX_FAILURES):
        raise AgentInvalidResponse(f"模型返回不合规：failures_used 必须在 0-{DEFAULT_MAX_FAILURES:g}")

    return {
        "top_layer": int(top_layer),
        "total_talismans": int(total_talismans),
        "total_time_minutes": round(total_time, 2),
        "failures_used": round(failures, 2),
        "reason": reason[:1000],
    }


def _build_messages(prompt: AgentPromptTemplate, payload: dict) -> list[dict]:
    data_note = (prompt.data_note or default_data_note()).strip()
    system = f"{prompt.system_prompt.strip()}\n\n【本次数据说明】\n{data_note}"
    return [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": "以下是本周数据（JSON）：\n" + json.dumps(payload, ensure_ascii=False),
        },
    ]


def _diff(agent_value, rule_value):
    if agent_value is None or rule_value is None:
        return None
    return round(float(agent_value) - float(rule_value), 2)


def _save_row(
    db: Session,
    *,
    rnd: AbyssRound,
    attribute_raw: str,
    model: AgentModelConfig,
    prompt_version: int | None,
    request_payload: dict | None,
    raw_response: str | None,
    parsed: dict | None,
    rule: dict,
    latency_ms: int | None,
    tokens_in: int | None,
    tokens_out: int | None,
    status: str,
    error: str | None,
    created_by: str | None,
) -> AgentForecast:
    row = AgentForecast(
        round_id=rnd.id,
        week_key=rnd.week_key,
        attribute_raw=attribute_raw,
        model_id=model.model_id,
        model_config_id=model.id,
        prompt_version=prompt_version,
        request_payload=request_payload,
        raw_response=raw_response,
        parsed_top_layer=(parsed or {}).get("top_layer"),
        parsed_total_talismans=(parsed or {}).get("total_talismans"),
        parsed_total_time_minutes=(parsed or {}).get("total_time_minutes"),
        parsed_failures_used=(parsed or {}).get("failures_used"),
        parsed_reason=(parsed or {}).get("reason"),
        rule_result=rule,
        latency_ms=latency_ms,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        status=status,
        error=error,
        created_by=created_by,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


# ===== 主流程 =====
def run_agent_forecast(
    db: Session,
    round_id: int,
    attribute_raw: str | None,
    model_id,
    created_by: str | None = None,
) -> dict:
    rnd = db.get(AbyssRound, int(round_id))
    if rnd is None:
        raise AgentError(f"轮次 {round_id} 不存在", 404)
    attribute = (attribute_raw or rnd.element or rnd.attribute_canonical or "").strip()
    if not attribute:
        raise AgentError("本周属性为空，请先填写本周属性后再推断", 400)

    model = resolve_model(db, model_id)
    if not _has_key(model):
        raise AgentKeyMissing(f"未配置环境变量 {model.api_key_env}，无法调用模型")

    prompt = get_active_prompt(db)
    tier = attribute_config_service.get_config(db)
    attr_info = attributes.normalize_attribute(attribute, tier=tier)
    canonical = attr_info.get("canonical")
    level = attr_info.get("level")

    rule_result = compute_forecast(db, rnd.id, attribute=attribute, persist=False)
    rule = _rule_snapshot(rule_result)

    weekly, clipping_note = _weekly_samples(db, rnd.id, canonical, level)
    payload = {
        "target": _round_target(db, rnd, attribute, canonical, level),
        "rule_engine_reference": rule,
        "historical_samples": weekly,
        "clipping_note": clipping_note,
    }
    messages = _build_messages(prompt, payload)
    request_payload = {
        "model": model.model_id,
        "params": model.params or {},
        "messages": messages,
    }
    timeout = int((model.params or {}).get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS)

    tokens_in = tokens_out = None
    latency_ms = None
    raw_text = None
    try:
        data, latency_ms = _post_chat(model, messages, timeout)
        usage = data.get("usage") or {}
        tokens_in = usage.get("prompt_tokens")
        tokens_out = usage.get("completion_tokens")
        choices = data.get("choices") or []
        if not choices:
            raise AgentInvalidResponse("模型返回不合规：缺少 choices")
        message = (choices[0] or {}).get("message") or {}
        raw_text = message.get("content")
        if isinstance(raw_text, list):
            raw_text = "".join(
                part.get("text", "") if isinstance(part, dict) else str(part) for part in raw_text
            )
        if not raw_text:
            raise AgentInvalidResponse("模型返回不合规：content 为空")
        parsed = _parse_agent_output(str(raw_text))
    except AgentError as exc:
        _save_row(
            db,
            rnd=rnd,
            attribute_raw=attribute,
            model=model,
            prompt_version=prompt.version,
            request_payload=request_payload,
            raw_response=raw_text,
            parsed=None,
            rule=rule,
            latency_ms=latency_ms,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            status="error",
            error=str(exc),
            created_by=created_by,
        )
        raise

    row = _save_row(
        db,
        rnd=rnd,
        attribute_raw=attribute,
        model=model,
        prompt_version=prompt.version,
        request_payload=request_payload,
        raw_response=raw_text,
        parsed=parsed,
        rule=rule,
        latency_ms=latency_ms,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        status="success",
        error=None,
        created_by=created_by,
    )

    return {
        "agent_forecast_id": row.id,
        "status": "success",
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "model": {
            "config_id": model.id,
            "display_name": model.display_name,
            "model_id": model.model_id,
            "provider": model.provider,
        },
        "prompt_version": prompt.version,
        "attribute": {
            "raw": attribute,
            "canonical": canonical,
            "level": level,
            "score": attr_info.get("score"),
        },
        "result": parsed,
        "rule": rule,
        "diff": {
            "top_layer": _diff(parsed["top_layer"], rule.get("top_layer")),
            "total_talismans": _diff(parsed["total_talismans"], rule.get("total_talismans")),
            "total_time_minutes": _diff(parsed["total_time_minutes"], rule.get("total_time_minutes")),
            "failures_used": _diff(parsed["failures_used"], rule.get("failures_used")),
        },
        "latency_ms": latency_ms,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "raw_response": raw_text,
        "clipping_note": clipping_note,
        "historical_samples": weekly,
    }


def list_agent_history(db: Session, page: int = 1, page_size: int = 20) -> dict:
    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or 20), 100))
    total = db.query(AgentForecast).count()
    rows = (
        db.query(AgentForecast)
        .order_by(AgentForecast.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    display = {
        m.model_id: m.display_name for m in db.query(AgentModelConfig).all()
    }
    items = [
        {
            "id": r.id,
            "round_id": r.round_id,
            "week_key": r.week_key,
            "attribute_raw": r.attribute_raw,
            "model_id": r.model_id,
            "model_display_name": display.get(r.model_id),
            "prompt_version": r.prompt_version,
            "top_layer": r.parsed_top_layer,
            "total_talismans": r.parsed_total_talismans,
            "total_time_minutes": r.parsed_total_time_minutes,
            "failures_used": r.parsed_failures_used,
            "reason": r.parsed_reason,
            "latency_ms": r.latency_ms,
            "tokens_in": r.tokens_in,
            "tokens_out": r.tokens_out,
            "status": r.status,
            "error": r.error,
            "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "request_payload": r.request_payload,
            "raw_response": r.raw_response,
            "rule_result": r.rule_result,
        }
        for r in rows
    ]
    return {"items": items, "total": total, "page": page, "page_size": page_size}
