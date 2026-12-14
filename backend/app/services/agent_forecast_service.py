"""Agent 推断：模型注册、提示词版本、调用 Qwen 与结果落库。

约束：
- API Key 只从环境变量读取，不落库、不回显；
- Agent 失败不影响规则引擎；规则结果始终单独计算并返回；
- 上游错误、超时、返回不合规都抛带 HTTP 状态码的异常，不吞异常。
"""
from __future__ import annotations

import json
import logging
import math
import os
import socket
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime
from statistics import median

from sqlalchemy.orm import Session

from app.core.config import settings as app_settings
from app.core.database import SessionLocal
from app.models.abyss_round import AbyssRound
from app.models.agent_forecast import AgentForecast, AgentModelConfig, AgentPromptTemplate
from app.models.round_layer_info import RoundLayerInfo
from app.models.season import Season
from app.services import (
    attribute_config_service,
    boss_roster_service,
    forecast_settings_service,
    layer_config_service,
)
from app.services.talisman_forecast import attributes
from app.services.talisman_forecast.constants import (
    BASE_LOW_LAYER_MINUTES,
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
    STATS_LAYERS,
    STATS_START_LAYER,
    layer_time_minutes_map,
)
from app.services.talisman_forecast.d1_reverse import reverse_all_samples
from app.services.talisman_forecast.service import compute_forecast

DEFAULT_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DEFAULT_TIMEOUT_SECONDS = int(os.getenv("ABYSS_AGENT_TIMEOUT", "480"))
MAX_HISTORY_ROUNDS = 6
MAX_LAYERS_PER_ROUND = 12
MAX_MODEL_WORKERS = max(1, int(os.getenv("ABYSS_AGENT_MAX_WORKERS", "4")))
_AGENT_SEMAPHORE = threading.BoundedSemaphore(MAX_MODEL_WORKERS)
ALLOWED_ATTEMPTS = ("1次", "1.5次", "2次")
ATTEMPTS_VALUE = {"1次": 1.0, "1.5次": 1.5, "2次": 2.0}
ATTEMPT_FAILURES = {1.0: 0.0, 1.5: 0.5, 2.0: 1.0}
WRAPPER_KEYS = ("plan", "data", "result")
logger = logging.getLogger(__name__)
RETRY_MAX_TOKENS = 16384
RETRY_INSTRUCTION = "直接输出 JSON 结果，不要输出推理过程，不要解释"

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
            "params": {
                "temperature": 0.3,
                "top_p": 0.9,
                "max_tokens": 4096,
                "json_mode": True,
                "response_format": {"type": "json_object"},
                "enable_thinking": False,
            },
            "sort_order": 1,
            "note": (
                "显示名 Qwen3.8-max；真实 model_id=qwen3.8-max（DashScope 实测可用）；"
                "reasoning token 计数口径与 max_tokens 不一致，实测 tokens_out 可达 8394；"
                "已开启 structured output（json_mode=true）；默认关闭内部思考（enable_thinking=false），"
                "关闭思考可避免 reasoning 吃满输出额度。"
            ),
        },
        {
            "display_name": "Qwen4-max",
            "provider": "dashscope",
            "model_id": "qwen4-max",
            "base_url": DEFAULT_BASE_URL,
            "api_key_env": "DASHSCOPE_API_KEY",
            "enabled": True,
            "is_default": False,
            "params": {
                "temperature": 0.3,
                "top_p": 0.9,
                "max_tokens": 12288,
                "json_mode": True,
                "response_format": {"type": "json_object"},
                "enable_thinking": False,
            },
            "sort_order": 2,
            "note": (
                "显示名 Qwen4-max；真实 model_id=qwen4-max（DashScope 实测可用）；"
                "reasoning 模型，空正文会自动提额重试（上限 16384）；"
                "已开启 structured output（json_mode=true）；默认关闭内部思考（enable_thinking=false），"
                "关闭思考可避免 reasoning 吃满输出额度。"
            ),
        },
    ]


def boss_rules_prompt_section() -> str:
    """v9 新增段落：Boss 名单使用说明 + 高消耗 Boss 折减规则。"""
    stats_start = int(STATS_START_LAYER)
    discount_pct = int(round(app_settings.agent_high_cost_discount * 100))
    return f"""【Boss 名单与高消耗折减】
1. 输入 JSON 的 boss_roster 给出本赛季 {stats_start} 层及以上每层的 Boss 名（layer / boss_name / boss_canonical / high_cost / source_week_key），并附 boss_roster_note 说明来源；某层没有录入名字时名单里不会出现，不要编造或猜测 Boss 名。
2. layer_metrics 每层也带 boss_name / boss_canonical / high_cost；其中 high_cost 直接取自赛季 Boss 名单：
   - high_cost=false：按 d1_full_team 推算次数与补符；
   - high_cost=true：该层 Boss 被标记为高消耗，满员单次人均伤害已按低约 {discount_pct}% 折算为 d1_full_team_adjusted，必须使用折算后的伤害值（以及基于它算出的 attempts_estimate）推算次数与补符，并在该层 note 中标注“高消耗”。
3. 高消耗标记以赛季 Boss 名单的 is_high_cost=true 且 high_cost_status=confirmed 为准；未命中的 Boss 不得自行当作高消耗。"""


def append_boss_rules(system_prompt: str) -> str:
    """在已有提示词末尾追加 v9 段落；已包含时不重复追加。"""
    section = boss_rules_prompt_section()
    if section in (system_prompt or ""):
        return system_prompt
    return (system_prompt or "").rstrip() + "\n\n" + section


TWO_CHALLENGE_MARKER = "【两次挑战折算口径"


def two_challenge_prompt_section() -> str:
    """两次挑战折算次数与失败次数同源的口径说明（追加，不覆盖线上手改内容）。"""
    target = float(DEFAULT_TARGET_DEATHS)
    max_failures = float(DEFAULT_MAX_FAILURES)
    return f"""{TWO_CHALLENGE_MARKER}：与失败次数同源，以本段为准】
1. 「两次挑战折算次数」和 failures_used 是同一个计数，不是两笔独立预算：全周累计硬上限 {max_failures:g} 次，本周要求正好等于 {target:g} 次（用满 {target:g} 次、保留 {max_failures - target:g} 次不用）。
2. 折算方法：1 次记 0，1.5 次记 0.5，2 次记 1；因此「两次 1.5 次 = 一次 2 次 = 1」。即
   sum(layers 中每个 1.5 次的 0.5 + 每个 2 次的 1) 必须正好等于 {target:g}，failures_used 也按这个合计填写。
3. 合法组合示例：4 层 2 次 + 其余 1 次 = {target:g}；8 层 1.5 次 = {target:g}；3 层 2 次 + 2 层 1.5 次 = {target:g}。
   不得出现合计 5.5 这类超过上限 {max_failures:g} 的组合。
4. 如果前文把「失败次数上限 {max_failures:g} 次」和「可以两次挑战的层数次数合计 {target:g}」写成两条独立规则，请按本段合并理解：同源计数、目标 {target:g}、上限 {max_failures:g}，不要相加、不要理解为额外额度。"""


def append_two_challenge_rules(system_prompt: str) -> str:
    """追加两次挑战折算口径；已包含时不重复追加，原文保持不变。"""
    if TWO_CHALLENGE_MARKER in (system_prompt or ""):
        return system_prompt
    return (system_prompt or "").rstrip() + "\n\n" + two_challenge_prompt_section()


def default_system_prompt() -> str:
    stats_start = int(STATS_START_LAYER)
    abyss_min = int(app_settings.ABYSS_LAYER_MIN)
    low_end = abyss_min - 1
    low_fixed_minutes = (abyss_min - LOW_LAYER_START) * LOW_LAYER_MINUTES
    return f"""你是《忍者必须死3》深渊家族的符数推算助手。你的任务不是从零预测，而是在给定历史数据和规则引擎结果的基础上做小幅调整，并说明理由。

【游戏与资源规则（固定口径，不得违反）】
1. 全周共享符预算上限 {DEFAULT_PARTICIPANTS * DEFAULT_TALISMANS_PER_PERSON} 张（默认 {DEFAULT_PARTICIPANTS} 人 × 每人 {DEFAULT_TALISMANS_PER_PERSON} 张）。
2. 全周失败次数上限 {DEFAULT_MAX_FAILURES:g} 次，本周要求正好用掉 {DEFAULT_TARGET_DEATHS:g} 次、保留 1 次不用。「可以两次挑战的层数」按 1.5 次记 0.5、2 次记 1 折算（两次 1.5 次 = 一次 2 次 = 1），折算合计必须正好等于 {DEFAULT_TARGET_DEATHS:g}，且它与 failures_used 是同一个计数，不是两笔独立预算，全周累计不得超过 {DEFAULT_MAX_FAILURES:g} 次。
3. 全周总耗时上限 {MAX_TOTAL_MINUTES:g} 分钟，并需为最后进场预留约 2.5 分钟。
4. 本季最高规划到 {FORECAST_MAX_LAYER} 层。
5. 统计与推断从 {stats_start} 层起，{stats_start} 层以下不逐层输出、不计入总符。时间模型：{LOW_LAYER_START}–{low_end} 层每层按 {LOW_LAYER_MINUTES:g} 分钟计（低层固定 {low_fixed_minutes:g} 分钟）；{abyss_min}–{DEFAULT_HIGH_LAYER_START} 层单次 {LOW_LAYER_MINUTES:g} 分钟；{DEFAULT_HIGH_LAYER_START + 1} 层及以后单次 2.5 分钟。1.5 次和 2 次统一按 5 分钟计。
6. 单层三种打法：1 次 = 全员各打一次，额外失败 0；1.5 次 = 5 队打两次、5 队打一次，额外失败 0.5；2 次 = 全员各打两次，额外失败 1。补符用于补足当次伤害缺口。
7. 属性分档：1 个 top1 属性 = 3 分，1 个 top2 = 1 分，其它 0 分；分值对应 SS+≥6、SS=5、S=4、A=3、B=2、C=1、D=0。属性越强，同层所需补符越少。
8. 系统已经根据历史数据算好 layer_metrics（仅包含 {stats_start} 层起的每层 boss_hp、talisman_damage、d1_full_team、attempts_estimate 等），你必须直接使用这些数值，不要重新推导血量或伤害。
9. 历史样本只保留 {stats_start} 层及以上的逐层数据；rule_engine_reference / rule_layer_plan 同样从 {stats_start} 层起，不得把 {stats_start} 层以下计入你的总符或 layers。

【输入结构】
你会收到一个 JSON，包含 target（本周轮次与属性）、rule_engine_reference（现有规则引擎结论，含逐层方案 layers）、rule_layer_plan（规则引擎逐层方案参考）、two_challenge_rule（两次挑战折算与 failures_used 同源的约束：目标 {DEFAULT_TARGET_DEATHS:g}、上限 {DEFAULT_MAX_FAILURES:g}）、layer_metrics（系统算好的逐层数值）、boss_roster（本赛季 {stats_start} 层及以上的 Boss 名单）、historical_samples（按相关性挑选的历史周样本），可能包含 boss_roster_note / clipping_note 说明数据来源与裁剪。

【输出要求】
先给 JSON 结论，理由写在 reason 字段里，不要展开推导过程，不要输出推理过程，不要解释。只输出一个严格 JSON 对象，不要 markdown、不要代码块、不要额外文字。字段必须齐全：
{{"top_layer": <整数，{stats_start} - {FORECAST_MAX_LAYER}>, "total_talismans": <整数，0 - 100>, "total_time_minutes": <数字，0 - {MAX_TOTAL_MINUTES:g}>, "failures_used": <数字，必须等于 {DEFAULT_TARGET_DEATHS:g} 且不超过 {DEFAULT_MAX_FAILURES:g}>, "reason": "<不超过 200 字的中文理由>", "layers": [{{"layer": <整数>, "attempts": "1次|1.5次|2次", "talismans": <整数>, "hp_remaining": <数字>, "note": "<简短说明>"}}]}}

逐层方案要求：
- layers 必须从 {stats_start} 层覆盖到 top_layer，层号连续、不重复，共 top_layer - {stats_start - 1} 层。
- attempts 只能是 "1次"、"1.5次"、"2次" 三个值之一。
- sum(layers 的 talismans) 必须等于 total_talismans（允许 ±1，但应尽量精确）。
- 层数、总符、耗时、失败次数必须自洽；耗时按规则模型的时间口径估算。
- 两次挑战折算次数（1.5 次记 0.5、2 次记 1）必须正好等于 {DEFAULT_TARGET_DEATHS:g}，且不得超过 {DEFAULT_MAX_FAILURES:g} 次。
- 可以参考 rule_layer_plan，但允许根据历史样本做调整；{stats_start} 层以下的部分直接忽略。
- layer_metrics 已经由系统算好，直接使用，不要重新推导；每层 note 里引用你使用的 layer_metrics 数值（如 d1_full_team、attempts_estimate），便于核对。

要求：
- 必须在规则引擎结果基础上做小幅调整；没有充分依据时保持接近规则结果。
- 不得违反上述硬上限。
- reason 指出主要参考了哪些历史周、为什么上调或下调。

{boss_rules_prompt_section()}

{two_challenge_prompt_section()}"""


def default_data_note() -> str:
    return (
        "历史样本按「同属性 → 同等级 → 同赛季 → 时间更近」排序后取前若干周；"
        "每周包含周次、赛季、属性、最高层、总符、总耗时、失败次数和逐层摘要"
        "（层号、挑战次数、补符数、剩余血量、反推 D1）。超出上限会按相关性裁剪，"
        "并在 clipping_note 中说明裁掉的周数/层数；被裁掉的样本不应被你引用。"
    )


# ===== 初始化 =====
def ensure_defaults(db: Session) -> None:
    """模型与提示词为空时写默认值；幂等，不覆盖用户主动修改。

    升级兼容：
    - 内置模型同步 max_tokens 默认值（Qwen4-max=12288）；
    - 内置模型补开 response_format=json_object（实测 DashScope 两个模型均支持）；
    - 内置模型 note 同步为最新的实测说明；
    - 内置提示词（updated_by=system）缺少 v4 前置约束时，自动生成 v4 版本；
    - 缺少「统一起始层（默认 60）」口径时，在现有最大版本之后新增版本（线上 v5 -> v6）；
    - 时间口径回退为原口径时，在线上 v6 之后新增 v7；
    - 缺少 Boss 名单/高消耗说明时，在线上 v8 之后追加并发布 v9；均不覆盖旧版本。
    - 缺少「两次挑战折算口径」时，追加并发布新版本；即使当前版本由管理员手工修改，
      也只追加不覆盖，保证手改内容不丢失。
    """
    existing = {
        m.model_id: m
        for m in db.query(AgentModelConfig).all()
        if (m.note or "").startswith("显示名")
    }
    for item in _default_models():
        row = existing.get(item["model_id"])
        if row is None:
            db.add(AgentModelConfig(**item))
            continue
        params = dict(row.params or {})
        wanted = int(item["params"].get("max_tokens") or 0)
        if int(params.get("max_tokens") or 0) < wanted:
            params["max_tokens"] = wanted
        if params.get("json_mode") is None:
            params["json_mode"] = True
        if params.get("enable_thinking") is None:
            params["enable_thinking"] = False
        if params.get("json_mode") and "response_format" not in params:
            params["response_format"] = {"type": "json_object"}
        row.params = params
        if (row.note or "").startswith("显示名"):
            row.note = item["note"]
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
    else:
        active = (
            db.query(AgentPromptTemplate)
            .filter(AgentPromptTemplate.is_active == True)  # noqa: E712
            .order_by(AgentPromptTemplate.version.desc())
            .first()
        )
        if active is not None and active.updated_by == "system":
            prompt_text = active.system_prompt or ""
            low_fixed_minutes = (
                int(app_settings.ABYSS_LAYER_MIN) - LOW_LAYER_START
            ) * LOW_LAYER_MINUTES
            missing_v4 = "不要展开推导过程" not in prompt_text
            missing_stats = f"统计与推断从 {int(STATS_START_LAYER)} 层起" not in prompt_text
            missing_time = f"低层固定 {low_fixed_minutes:g} 分钟" not in prompt_text
            missing_boss_rules = "【Boss 名单与高消耗折减】" not in prompt_text
            missing_two_challenge = TWO_CHALLENGE_MARKER not in prompt_text
            if (
                missing_v4
                or missing_stats
                or missing_time
                or missing_boss_rules
                or missing_two_challenge
            ):
                max_version = (
                    db.query(AgentPromptTemplate)
                    .order_by(AgentPromptTemplate.version.desc())
                    .first()
                )
                # 缺 v4 前置约束时最低发布 v4；缺本季起始层口径时在线上 v5 后发布 v6；
                # 仅时间口径回退时在线上 v6 后发布 v7；
                # 仅缺 Boss 名单/高消耗说明时，在线上 v8 基础上追加并发布 v9。
                if missing_v4:
                    floor = 3
                elif missing_stats:
                    floor = 5
                elif missing_time:
                    floor = 6
                else:
                    floor = 8
                next_version = max(max_version.version if max_version else 0, floor) + 1
                if missing_v4 or missing_stats or missing_time:
                    next_prompt = default_system_prompt()
                else:
                    # v9 只追加新段落，保留线上 v8 的原始内容。
                    next_prompt = append_boss_rules(prompt_text)
                    next_prompt = append_two_challenge_rules(next_prompt)
                db.query(AgentPromptTemplate).filter(
                    AgentPromptTemplate.is_active == True  # noqa: E712
                ).update({AgentPromptTemplate.is_active: False})
                db.add(
                    AgentPromptTemplate(
                        version=next_version,
                        system_prompt=next_prompt,
                        data_note=default_data_note(),
                        is_active=True,
                        updated_by="system",
                    )
                )
    # 「两次挑战折算口径」为全局口径：即使线上版本是管理员手工修改的，也只追加新版本，
    # 不修改 / 覆盖原文，避免丢失手改内容。
    active = (
        db.query(AgentPromptTemplate)
        .filter(AgentPromptTemplate.is_active == True)  # noqa: E712
        .order_by(AgentPromptTemplate.version.desc())
        .first()
    )
    if active is not None and TWO_CHALLENGE_MARKER not in (active.system_prompt or ""):
        max_version = (
            db.query(AgentPromptTemplate)
            .order_by(AgentPromptTemplate.version.desc())
            .first()
        )
        next_version = (max_version.version if max_version else 0) + 1
        db.query(AgentPromptTemplate).filter(
            AgentPromptTemplate.is_active == True  # noqa: E712
        ).update({AgentPromptTemplate.is_active: False})
        db.add(
            AgentPromptTemplate(
                version=next_version,
                system_prompt=append_two_challenge_rules(active.system_prompt),
                data_note=active.data_note or default_data_note(),
                is_active=True,
                # 保留原作者标记：管理员手改的版本追加后仍标记为非 system，
                # 避免后续系统升级逻辑把它当作内置提示词整段重建。
                updated_by=(active.updated_by or "system"),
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


def update_model_params(db: Session, model_id, *, enable_thinking: bool | None = None) -> dict:
    """更新模型参数（当前仅支持内部思考开关），其余参数保持不动。"""
    model = resolve_model(db, model_id)
    params = dict(model.params or {})
    if enable_thinking is not None:
        params["enable_thinking"] = bool(enable_thinking)
    model.params = params
    db.commit()
    db.refresh(model)
    return _model_dict(model)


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


def _weekly_samples(
    db: Session,
    round_id: int,
    canonical: str | None,
    level: str | None,
    samples: list[dict] | None = None,
) -> tuple[list[dict], str]:
    cfg = forecast_settings_service.get_settings(db)
    # 时间口径保持原模型：低层固定耗时覆盖 50..ABYSS_LAYER_MIN-1
    base_minutes = max(
        0.0,
        (int(app_settings.ABYSS_LAYER_MIN) - int(cfg.get("low_layer_start", LOW_LAYER_START)))
        * float(cfg.get("low_layer_minutes", LOW_LAYER_MINUTES)),
    )
    target = db.get(AbyssRound, round_id)
    target_date = _as_date(target.round_date) if target else None
    target_components = set(attributes.attribute_components(canonical)) if canonical else set()

    grouped: dict[int, list[dict]] = {}
    for sample in (samples if samples is not None else reverse_all_samples(db)["samples"]):
        # 起始层以下的逐层数据不再喂给模型
        if int(sample["layer"]) < int(STATS_START_LAYER):
            continue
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


def _attempts_plan(raw: float | None) -> str | None:
    if raw is None:
        return None
    if raw <= 1.0:
        return "1次"
    if raw <= 1.5:
        return "1.5次"
    return "2次"


def _adjusted_d1_full_team(value, high_cost: bool, discount: float):
    """高消耗层按折扣折算满员单次伤害；非高消耗保持原值。"""
    if value is None:
        return None
    number = float(value)
    if high_cost:
        number *= 1 - float(discount)
    return round(number, 2)


def _build_layer_metrics(
    db: Session,
    round_id: int,
    canonical: str | None,
    samples: list[dict],
    boss_roster: list[dict] | None = None,
) -> tuple[list[dict], dict]:
    """把目标轮每层的 Boss 血量、符伤害、满员 D1 预先算好，供模型直接使用。

    D1 优先取目标轮实测（reverse_round_samples 的 d1_mid，已按 100 人归一）；
    缺失时用同属性历史周同层 d1_mid 的中位数补，最后回退到全部历史周中位数。
    高消耗层按赛季 Boss 名单的标记，把 D1 折减后再算 attempts_estimate。
    """
    configs = layer_config_service.get_effective_configs(db, round_id)
    roster_by_layer = {
        int(item["layer"]): item
        for item in (boss_roster or [])
        if item.get("layer") is not None
    }
    high_cost_discount = float(app_settings.agent_high_cost_discount)
    target_samples = [s for s in samples if int(s["round_id"]) == round_id]
    target_by_layer = {int(s["layer"]): s for s in target_samples}
    same_attr = [
        s
        for s in samples
        if int(s["round_id"]) != round_id
        and (canonical is None or s.get("attribute_canonical") == canonical)
    ]
    all_history = [s for s in samples if int(s["round_id"]) != round_id]

    metrics: list[dict] = []
    missing_config = 0
    missing_d1 = 0
    for layer in STATS_LAYERS:
        if int(layer) > FORECAST_MAX_LAYER:
            continue
        cfg = configs.get(layer) or {}
        boss_hp = int(cfg.get("boss_hp") or 0) or None
        talisman_damage = int(cfg.get("talisman_damage") or 0) or None
        if not boss_hp or not talisman_damage:
            missing_config += 1

        measured = target_by_layer.get(layer)
        remaining_hp = float(measured["remaining_hp_wan"]) if measured else None

        d1_full_team = None
        d1_source = "missing"
        if measured and measured.get("d1_mid"):
            d1_full_team = float(measured["d1_mid"])
            d1_source = "measured"
        else:
            pool_source = same_attr
            pool = [
                float(s["d1_mid"])
                for s in pool_source
                if int(s["layer"]) == layer and s.get("d1_mid")
            ]
            suffix = ""
            if not pool:
                pool_source = all_history
                pool = [
                    float(s["d1_mid"])
                    for s in pool_source
                    if int(s["layer"]) == layer and s.get("d1_mid")
                ]
                suffix = "(all)"
            if pool:
                d1_full_team = float(median(pool))
                weeks = sorted(
                    {
                        s.get("week_key")
                        for s in pool_source
                        if int(s["layer"]) == layer and s.get("d1_mid")
                    }
                )
                if len(weeks) == 1:
                    d1_source = f"median_from_{weeks[0]}{suffix}"
                else:
                    d1_source = f"median_from_{len(weeks)}_weeks{suffix}"
            else:
                missing_d1 += 1

        roster_item = roster_by_layer.get(layer) or {}
        high_cost = bool(roster_item.get("high_cost"))
        d1_adjusted = _adjusted_d1_full_team(
            d1_full_team, high_cost, high_cost_discount
        )
        attempts_raw = None
        if boss_hp and d1_adjusted and d1_adjusted > 0:
            attempts_raw = round(boss_hp / d1_adjusted, 2)
        metrics.append(
            {
                "layer": layer,
                "boss_name": roster_item.get("boss_name"),
                "boss_canonical": roster_item.get("boss_canonical"),
                "high_cost": high_cost,
                "high_cost_status": roster_item.get("high_cost_status"),
                "boss_hp": boss_hp,
                "talisman_damage": talisman_damage,
                "d1_full_team": round(d1_full_team, 2) if d1_full_team else None,
                "d1_full_team_adjusted": d1_adjusted,
                "d1_source": d1_source,
                "attempts_estimate": attempts_raw,
                "attempts_plan": _attempts_plan(attempts_raw),
                "remaining_hp": remaining_hp,
            }
        )

    summary = {
        "layers_count": len(metrics),
        "missing_config_layers": missing_config,
        "missing_d1_layers": missing_d1,
        "measured_layers": sum(1 for item in metrics if item["d1_source"] == "measured"),
        "high_cost_layers": [item["layer"] for item in metrics if item["high_cost"]],
        "high_cost_discount": high_cost_discount,
    }
    return metrics, summary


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


def _attempts_label(value) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if abs(number - 1.0) < 1e-9:
        return "1次"
    if abs(number - 1.5) < 1e-9:
        return "1.5次"
    if abs(number - 2.0) < 1e-9:
        return "2次"
    return f"{number:g}次"


def _rule_snapshot(result: dict) -> dict:
    prediction = result.get("prediction") or {}
    top = prediction.get("top_layer") or {}
    budget = result.get("budget") or {}
    layers = []
    for row in result.get("plan") or []:
        rec = row.get("recommended")
        if not rec:
            continue
        layers.append(
            {
                "layer": int(row.get("layer")),
                "attempts": _attempts_label(rec.get("attempts")),
                "talismans": int(rec.get("talismans") or 0),
                "time_minutes": rec.get("time_minutes"),
                "failure_cost": rec.get("failure_cost"),
            }
        )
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
        "two_challenge_units": prediction.get(
            "two_challenge_units", prediction.get("deaths_used")
        ),
        "two_challenge_target": prediction.get("two_challenge_target"),
        "two_challenge_exact": prediction.get("two_challenge_exact"),
        "confidence": prediction.get("confidence"),
        "warnings": result.get("warnings") or [],
        "rule_version": result.get("rule_version"),
        "budget": budget,
        "layers": layers,
    }


# ===== 调用模型 =====
def _post_chat(
    model: AgentModelConfig,
    messages: list[dict],
    timeout: int,
    max_tokens_override: int | None = None,
) -> tuple[dict, int]:
    key = (os.getenv(model.api_key_env or "") or "").strip()
    if not key:
        raise AgentKeyMissing(f"未配置环境变量 {model.api_key_env}，无法调用模型")
    base = (model.base_url or DEFAULT_BASE_URL).rstrip("/")
    url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
    params = {
        name: value
        for name, value in (model.params or {}).items()
        if name not in ("timeout_seconds", "json_mode")
    }
    if not (model.params or {}).get("json_mode", True):
        params.pop("response_format", None)
    elif "response_format" not in params:
        params["response_format"] = {"type": "json_object"}
    if max_tokens_override:
        params["max_tokens"] = max_tokens_override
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


def _extract_json(text: str) -> tuple[dict, str | None]:
    """提取 JSON，兼容模型返回顶层数组或 {plan/data/result} 包裹。

    返回 (payload, fallback)：fallback 为 None 表示标准对象，
    bare_array / wrapped 表示走了容错分支。
    """
    content = (text or "").strip()
    if content.startswith("```"):
        lines = content.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        content = "\n".join(lines).strip()
    offsets = sorted({pos for pos in (content.find("{"), content.find("[")) if pos >= 0})
    if not offsets:
        raise AgentInvalidResponse(f"模型返回不合规：未找到 JSON（{text[:200]}）")
    decoder = json.JSONDecoder()
    first = None
    last_error = None
    for pos in offsets:
        try:
            first, _ = decoder.raw_decode(content[pos:])
            break
        except json.JSONDecodeError as exc:
            last_error = exc
    if first is None:
        raise AgentInvalidResponse(f"模型返回不合规：JSON 解析失败（{last_error}）")
    if isinstance(first, list):
        for candidate in first:
            if isinstance(candidate, dict) and isinstance(candidate.get("layers"), list):
                logger.warning(
                    "Agent 返回数组包裹的对象，按 wrapped 容错解析（%d 层）",
                    len(candidate["layers"]),
                )
                return candidate, "wrapped"
        # 模型偶发把整段对话（role/content 消息数组）当成 JSON 返回：
        # 从 assistant 的 content 里恢复真正的方案对象，避免整单失败。
        for candidate in reversed(first):
            if not isinstance(candidate, dict):
                continue
            inner_text = candidate.get("content")
            if not isinstance(inner_text, str) or not inner_text.strip():
                continue
            try:
                inner, _ = decoder.raw_decode(inner_text.strip())
            except json.JSONDecodeError:
                continue
            if isinstance(inner, dict) and isinstance(inner.get("layers"), list):
                logger.warning(
                    "Agent 返回消息记录，已从 content 恢复方案（%d 层）",
                    len(inner["layers"]),
                )
                return inner, "wrapped"
        logger.warning("Agent 返回顶层数组，按 bare_array 容错解析（%d 层）", len(first))
        return {"layers": first}, "bare_array"
    if not isinstance(first, dict):
        raise AgentInvalidResponse("模型返回不合规：顶层不是 JSON 对象或数组")
    if isinstance(first.get("layers"), list):
        return first, None
    for key in WRAPPER_KEYS:
        value = first.get(key)
        if isinstance(value, list):
            merged = {k: v for k, v in first.items() if k != key}
            merged["layers"] = value
            logger.warning("Agent 返回 %s 包裹的数组，按 wrapped 容错解析（%d 层）", key, len(value))
            return merged, "wrapped"
        if isinstance(value, dict) and isinstance(value.get("layers"), list):
            merged = {k: v for k, v in first.items() if k != key}
            merged.update(value)
            logger.warning(
                "Agent 返回 %s 包裹的对象，按 wrapped 容错解析（%d 层）",
                key,
                len(value["layers"]),
            )
            return merged, "wrapped"
    raise AgentInvalidResponse("模型返回不合规：缺少 layers 数组")


def _number(value, label: str) -> float:
    if isinstance(value, bool) or value is None:
        raise AgentInvalidResponse(f"模型返回不合规：{label} 不是数字")
    try:
        return float(value)
    except (TypeError, ValueError):
        raise AgentInvalidResponse(f"模型返回不合规：{label} 不是数字")


def _derive_total_time(layers: list[dict]) -> float:
    """按原时间模型累加：低层固定耗时 + 每层次数耗时。"""
    total = float(BASE_LOW_LAYER_MINUTES)
    for item in layers:
        attempts = ATTEMPTS_VALUE[item["attempts"]]
        total += float(layer_time_minutes_map(item["layer"])[attempts])
    return round(total, 2)


def _two_challenge_units(layers: list[dict]) -> float:
    """两次挑战折算次数：1.5 次记 0.5、2 次记 1（两次 1.5 次 = 一次 2 次）。"""
    total = sum(
        ATTEMPT_FAILURES[ATTEMPTS_VALUE[layer["attempts"]]] for layer in layers
    )
    return round(float(total), 2)


def _parse_agent_output(
    text: str,
    two_challenge_target: float | None = None,
    max_failures: float | None = None,
) -> dict:
    target_units = float(
        DEFAULT_TARGET_DEATHS if two_challenge_target is None else two_challenge_target
    )
    max_failures = float(
        DEFAULT_MAX_FAILURES if max_failures is None else max_failures
    )
    parsed, fallback = _extract_json(text)
    raw_layers = parsed.get("layers")
    if not isinstance(raw_layers, list):
        raise AgentInvalidResponse("模型返回不合规：缺少 layers 数组")

    derived_fields: list[str] = []
    layers = []
    seen = set()
    for item in raw_layers:
        if not isinstance(item, dict):
            raise AgentInvalidResponse("模型返回不合规：layers 元素必须是对象")
        layer = _number(item.get("layer"), "layers.layer")
        if layer != int(layer):
            raise AgentInvalidResponse("模型返回不合规：layers 层号必须是整数")
        layer = int(layer)
        if layer in seen:
            raise AgentInvalidResponse(f"模型返回不合规：layers 层号 {layer} 重复")
        seen.add(layer)
        attempts = str(item.get("attempts") or "").strip()
        if attempts not in ALLOWED_ATTEMPTS:
            raise AgentInvalidResponse(
                f"模型返回不合规：第 {layer} 层 attempts={attempts!r}，只允许 1次 / 1.5次 / 2次"
            )
        talismans = _number(item.get("talismans"), f"第 {layer} 层 talismans")
        if talismans != int(talismans) or not (0 <= talismans <= 100):
            raise AgentInvalidResponse(f"模型返回不合规：第 {layer} 层 talismans 必须是 0-100 的整数")
        raw_hp = item.get("hp_remaining")
        if raw_hp is None and fallback:
            hp_remaining = 0.0
        else:
            hp_remaining = _number(raw_hp, f"第 {layer} 层 hp_remaining")
            if hp_remaining < 0:
                raise AgentInvalidResponse(f"模型返回不合规：第 {layer} 层 hp_remaining 不能为负")
        layers.append(
            {
                "layer": layer,
                "attempts": attempts,
                "talismans": int(talismans),
                "hp_remaining": round(hp_remaining, 2),
                "note": str(item.get("note") or "").strip()[:200],
            }
        )
    layers.sort(key=lambda x: x["layer"])
    if not layers:
        raise AgentInvalidResponse("模型返回不合规：layers 为空")

    # top_layer：缺失时按数组最大层号推断
    if fallback and parsed.get("top_layer") is None:
        top_layer = float(max(seen))
        derived_fields.append("top_layer")
    elif parsed.get("top_layer") is None:
        raise AgentInvalidResponse("模型返回不合规：缺少字段 top_layer")
    else:
        top_layer = _number(parsed["top_layer"], "top_layer")
    if top_layer != int(top_layer) or not (STATS_START_LAYER <= top_layer <= FORECAST_MAX_LAYER):
        raise AgentInvalidResponse(
            f"模型返回不合规：top_layer 必须是 {STATS_START_LAYER}-{FORECAST_MAX_LAYER} 的整数"
        )
    top_layer = int(top_layer)

    expected_layers = list(range(int(STATS_START_LAYER), top_layer + 1))
    if len(layers) != len(expected_layers):
        raise AgentInvalidResponse(
            f"模型返回不合规：layers 应为 {len(expected_layers)} 层（{expected_layers[0]}-{top_layer}），实际 {len(layers)} 层"
        )
    if seen != set(expected_layers):
        outside = sorted(seen - set(expected_layers))
        if outside:
            raise AgentInvalidResponse(
                f"模型返回不合规：layers 层号 {outside[0]} 不在 {expected_layers[0]}-{top_layer}"
            )
        raise AgentInvalidResponse("模型返回不合规：layers 未覆盖到 top_layer 的每一层")

    layers_sum = sum(layer["talismans"] for layer in layers)

    # total_talismans：缺失时按逐层合计推断
    if fallback and parsed.get("total_talismans") is None:
        total_talismans = float(layers_sum)
        derived_fields.append("total_talismans")
    elif parsed.get("total_talismans") is None:
        raise AgentInvalidResponse("模型返回不合规：缺少字段 total_talismans")
    else:
        total_talismans = _number(parsed["total_talismans"], "total_talismans")
    if total_talismans != int(total_talismans) or not (0 <= total_talismans <= 100):
        raise AgentInvalidResponse("模型返回不合规：total_talismans 必须是 0-100 的整数")

    # total_time_minutes：缺失时按时间模型与打法推断
    if fallback and parsed.get("total_time_minutes") is None:
        total_time = _derive_total_time(layers)
        derived_fields.append("total_time_minutes")
    elif parsed.get("total_time_minutes") is None:
        raise AgentInvalidResponse("模型返回不合规：缺少字段 total_time_minutes")
    else:
        total_time = _number(parsed["total_time_minutes"], "total_time_minutes")
    if not (0 <= total_time <= MAX_TOTAL_MINUTES):
        raise AgentInvalidResponse(f"模型返回不合规：total_time_minutes 必须在 0-{MAX_TOTAL_MINUTES:g}")

    # failures_used / 两次挑战折算次数：以逐层打法为准（同源计数），
    # 模型声明的 failures_used 只作为参考，口径不一致时按逐层归一化，不整单失败。
    units = _two_challenge_units(layers)
    declared = parsed.get("failures_used")
    if declared is None:
        derived_fields.append("failures_used")
        failures_declared = None
    else:
        failures_declared = round(_number(declared, "failures_used"), 2)
        if abs(failures_declared - units) > 1e-9:
            derived_fields.append("failures_used_recomputed")
    failures = units

    reason = str(parsed.get("reason") or "").strip()
    if not reason:
        if not fallback:
            raise AgentInvalidResponse("模型返回不合规：reason 为空")
        derived_fields.append("reason")

    return {
        "top_layer": top_layer,
        "total_talismans": int(total_talismans),
        "total_time_minutes": round(total_time, 2),
        "failures_used": round(failures, 2),
        "reason": reason[:1000],
        "layers": layers,
        "talismans_sum": layers_sum,
        "talismans_diff": layers_sum - int(total_talismans),
        "parse_fallback": fallback,
        "derived_fields": derived_fields,
        "failures_declared": failures_declared,
        "two_challenge_units": units,
        "two_challenge_target": target_units,
        "two_challenge_max": max_failures,
        "two_challenge_exact": abs(units - target_units) <= 1e-9,
        "two_challenge_over_cap": units > max_failures + 1e-9,
        "two_challenge_repaired": False,
        "totals_corrected": False,
        "totals_original": None,
        "totals_corrected_from": None,
        "totals_warning": None,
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


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _field_list(value: str | None) -> list[str]:
    return [item for item in (value or "").split(",") if item]


def _prepare_context(
    db: Session,
    round_id: int,
    attribute_raw: str | None,
    model_id,
    prompt_version: int | None = None,
) -> dict:
    """同步/异步共用的前置校验与上下文准备（不调用模型）。"""
    rnd = db.get(AbyssRound, int(round_id))
    if rnd is None:
        raise AgentError(f"轮次 {round_id} 不存在", 404)
    attribute = (attribute_raw or rnd.element or rnd.attribute_canonical or "").strip()
    if not attribute:
        raise AgentError("本周属性为空，请先填写本周属性后再推断", 400)

    model = resolve_model(db, model_id)
    if not _has_key(model):
        raise AgentKeyMissing(f"未配置环境变量 {model.api_key_env}，无法调用模型")

    if prompt_version is not None:
        prompt = (
            db.query(AgentPromptTemplate)
            .filter(AgentPromptTemplate.version == int(prompt_version))
            .first()
        )
        if prompt is None:
            prompt = get_active_prompt(db)
    else:
        prompt = get_active_prompt(db)

    tier = attribute_config_service.get_config(db)
    attr_info = attributes.normalize_attribute(attribute, tier=tier)
    return {
        "round": rnd,
        "attribute": attribute,
        "canonical": attr_info.get("canonical"),
        "level": attr_info.get("level"),
        "attr_info": attr_info,
        "model": model,
        "prompt": prompt,
    }


def _create_row(db: Session, ctx: dict, created_by: str | None) -> AgentForecast:
    rnd = ctx["round"]
    model = ctx["model"]
    row = AgentForecast(
        round_id=rnd.id,
        week_key=rnd.week_key,
        attribute_raw=ctx["attribute"],
        model_id=model.model_id,
        model_config_id=model.id,
        prompt_version=ctx["prompt"].version,
        status="pending",
        created_by=created_by,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _mark_row_error(
    db: Session,
    row: AgentForecast,
    message: str,
    *,
    error_type: str | None = None,
    raw_response: str | None = None,
    latency_ms: int | None = None,
    tokens_in: int | None = None,
    tokens_out: int | None = None,
    finish_reason: str | None = None,
    reasoning_tokens: int | None = None,
    retry_count: int = 0,
    retry_thinking: int = 0,
    retry_consistency: int = 0,
    totals_corrected: bool = False,
    totals_original: int | None = None,
    totals_warning: str | None = None,
    parse_fallback: str | None = None,
    derived_fields: list[str] | None = None,
) -> None:
    try:
        db.rollback()
    except Exception:
        pass
    row = db.get(AgentForecast, row.id) or row
    row.status = "error"
    row.error_type = error_type
    row.error = message
    if raw_response is not None:
        row.raw_response = raw_response
    if latency_ms is not None:
        row.latency_ms = latency_ms
    if tokens_in is not None:
        row.tokens_in = tokens_in
    if tokens_out is not None:
        row.tokens_out = tokens_out
    row.finish_reason = finish_reason
    row.reasoning_tokens = reasoning_tokens
    row.retry_count = retry_count or 0
    row.retry_thinking = retry_thinking or 0
    row.retry_consistency = retry_consistency or 0
    row.totals_corrected = bool(totals_corrected)
    row.totals_original = totals_original
    row.totals_warning = totals_warning
    row.parse_fallback = parse_fallback
    row.derived_fields = ",".join(derived_fields or []) or None
    row.finished_at = datetime.now()
    db.commit()


def _two_challenge_check(row: AgentForecast) -> dict:
    """两次挑战折算次数核对：与 failures_used 同源，目标 4、上限 5。"""
    layers = row.parsed_layers or []
    units = _two_challenge_units(layers) if layers else 0.0
    rule = row.rule_result or {}
    target = rule.get("deaths_target")
    budget = rule.get("budget") or {}
    max_failures = budget.get("max_failures")
    try:
        target_value = float(DEFAULT_TARGET_DEATHS if target is None else target)
        max_value = float(DEFAULT_MAX_FAILURES if max_failures is None else max_failures)
    except (TypeError, ValueError):
        target_value = float(DEFAULT_TARGET_DEATHS)
        max_value = float(DEFAULT_MAX_FAILURES)
    return {
        "units": units,
        "target": target_value,
        "max": max_value,
        "exact": abs(units - target_value) <= 1e-9,
        "over_cap": units > max_value + 1e-9,
    }


def _layer_check(row: AgentForecast) -> dict | None:
    if row.status != "success":
        return None
    layers = row.parsed_layers or []
    total = sum(int(item.get("talismans") or 0) for item in layers)
    expected = (
        int(row.parsed_top_layer) - int(STATS_START_LAYER) + 1
        if row.parsed_top_layer is not None
        else 0
    )
    final_total = int(row.parsed_total_talismans or 0)
    raw_total = int(row.totals_original) if row.totals_corrected and row.totals_original is not None else final_total
    two_challenge = _two_challenge_check(row)
    return {
        "layers_count": len(layers),
        "expected_layers": expected,
        "talismans_sum": total,
        "total_talismans": row.parsed_total_talismans,
        "talismans_diff": total - final_total,
        "raw_total_talismans": raw_total,
        "talismans_diff_raw": total - raw_total,
        "totals_corrected": bool(row.totals_corrected),
        "two_challenge_units": two_challenge["units"],
        "two_challenge_target": two_challenge["target"],
        "two_challenge_exact": two_challenge["exact"],
        "two_challenge_over_cap": two_challenge["over_cap"],
        "ok": abs(total - final_total) <= 1 and len(layers) == expected,
    }


def _task_payload(db: Session, row: AgentForecast | None) -> dict | None:
    if row is None:
        return None
    model = db.get(AgentModelConfig, row.model_config_id) if row.model_config_id else None
    if model is None:
        model = db.query(AgentModelConfig).filter(AgentModelConfig.model_id == row.model_id).first()
    context = (row.request_payload or {}).get("context") or {}
    target = context.get("target") or {}
    rule = row.rule_result or {}
    result = None
    if row.status == "success":
        two_challenge = _two_challenge_check(row)
        result = {
            "top_layer": row.parsed_top_layer,
            "total_talismans": row.parsed_total_talismans,
            "total_time_minutes": row.parsed_total_time_minutes,
            "failures_used": row.parsed_failures_used,
            "two_challenge_units": two_challenge["units"],
            "two_challenge_target": two_challenge["target"],
            "two_challenge_exact": two_challenge["exact"],
            "reason": row.parsed_reason,
            "layers": row.parsed_layers or [],
            "totals_corrected": bool(row.totals_corrected),
            "totals_original": row.totals_original,
            "totals_corrected_from": row.totals_original,
            "totals_warning": row.totals_warning,
            "parse_fallback": row.parse_fallback,
            "derived_fields": _field_list(row.derived_fields),
        }
    diff = None
    if result:
        diff = {
            "top_layer": _diff(result["top_layer"], rule.get("top_layer")),
            "total_talismans": _diff(result["total_talismans"], rule.get("total_talismans")),
            "total_time_minutes": _diff(result["total_time_minutes"], rule.get("total_time_minutes")),
            "failures_used": _diff(result["failures_used"], rule.get("failures_used")),
        }
    return {
        "task_id": row.id,
        "status": row.status,
        "created_at": _iso(row.created_at),
        "started_at": _iso(row.started_at),
        "finished_at": _iso(row.finished_at),
        "round_id": row.round_id,
        "week_key": row.week_key,
        "attribute_raw": row.attribute_raw,
        "model": {
            "config_id": row.model_config_id,
            "display_name": model.display_name if model else row.model_id,
            "model_id": row.model_id,
            "provider": model.provider if model else None,
        },
        "prompt_version": row.prompt_version,
        "attribute": {
            "raw": row.attribute_raw,
            "canonical": target.get("attribute"),
            "level": target.get("attribute_level"),
        },
        "result": result,
        "rule": rule,
        "diff": diff,
        "layers_check": _layer_check(row),
        "latency_ms": row.latency_ms,
        "tokens_in": row.tokens_in,
        "tokens_out": row.tokens_out,
        "finish_reason": row.finish_reason,
        "reasoning_tokens": row.reasoning_tokens,
        "retry_count": row.retry_count or 0,
        "retry_thinking": row.retry_thinking or 0,
        "retry_consistency": row.retry_consistency or 0,
        "totals_corrected": bool(row.totals_corrected),
        "totals_original": row.totals_original,
        "totals_warning": row.totals_warning,
        "parse_fallback": row.parse_fallback,
        "derived_fields": _field_list(row.derived_fields),
        "max_tokens": (model.params or {}).get("max_tokens") if model else None,
        "error_type": row.error_type,
        "error": row.error,
        "raw_response": row.raw_response,
        "clipping_note": context.get("clipping_note"),
        "historical_samples": context.get("historical_samples") or [],
        "layer_metrics": context.get("layer_metrics") or [],
        "layer_metrics_summary": context.get("layer_metrics_summary") or {},
        "boss_roster": context.get("boss_roster") or [],
        "boss_roster_note": context.get("boss_roster_note"),
    }


def _message_parts(data: dict) -> dict:
    choices = data.get("choices") or []
    if not choices:
        return {
            "content": "",
            "reasoning": "",
            "finish_reason": None,
            "tokens_in": None,
            "tokens_out": None,
            "reasoning_tokens": None,
        }
    choice = choices[0] or {}
    message = choice.get("message") or {}
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") if isinstance(part, dict) else str(part) for part in content
        )
    content = str(content or "").strip()
    reasoning = str(message.get("reasoning_content") or "")
    usage = data.get("usage") or {}
    details = usage.get("completion_tokens_details") or {}
    reasoning_tokens = details.get("reasoning_tokens")
    if reasoning_tokens is None:
        reasoning_tokens = usage.get("reasoning_tokens")
    return {
        "content": content,
        "reasoning": reasoning,
        "finish_reason": choice.get("finish_reason"),
        "tokens_in": usage.get("prompt_tokens"),
        "tokens_out": usage.get("completion_tokens"),
        "reasoning_tokens": reasoning_tokens,
    }


def _diag_suffix(parts: dict, max_tokens: int | None) -> str:
    return (
        "（"
        f"finish_reason={parts.get('finish_reason')}, "
        f"completion_tokens={parts.get('tokens_out')}, "
        f"reasoning_tokens={parts.get('reasoning_tokens')}, "
        f"content_len={len(parts.get('content') or '')}, "
        f"reasoning_len={len(parts.get('reasoning') or '')}, "
        f"max_tokens={max_tokens}"
        "）"
    )


def _repair_two_challenge(
    parsed: dict,
    metrics: dict[int, dict],
    budget: dict,
) -> tuple[dict, str | None]:
    """把超出上限的两次挑战折算次数自动降档到目标（1.5 记 0.5、2 记 1）。

    仅在模型重试后仍超过上限时使用：只下调逐层 attempts，并按 layer_metrics
    重算补符与耗时，确保不增加总耗时、不突破符预算。返回 (parsed, 说明)。
    """
    layers = parsed["layers"]
    units = float(parsed["two_challenge_units"])
    target = float(parsed["two_challenge_target"])
    max_failures = float(parsed["two_challenge_max"])
    if units <= max_failures + 1e-9:
        return parsed, None

    total_budget = int(budget.get("total_talismans") or 100)
    base_minutes = float(budget.get("base_low_layer_minutes") or 0.0)
    high_start = int(budget.get("high_layer_start") or DEFAULT_HIGH_LAYER_START)
    high_minutes = float(budget.get("high_layer_minutes") or 2.5)
    multi_minutes = float(budget.get("multi_attempt_minutes") or 5.0)
    low_minutes = float(budget.get("low_layer_minutes") or LOW_LAYER_MINUTES)

    def _talismans(layer: int, attempts: float) -> int | None:
        metric = metrics.get(int(layer)) or {}
        hp = float(metric.get("boss_hp") or 0)
        damage_per_talisman = float(metric.get("talisman_damage") or 0)
        d1 = float(metric.get("d1_full_team_adjusted") or 0)
        if hp <= 0 or d1 <= 0:
            return None
        damage = attempts * d1
        if damage >= hp:
            return 0
        if damage_per_talisman <= 0:
            return None
        value = int(math.ceil((hp - damage) / damage_per_talisman - 1e-9))
        return value if 0 <= value <= total_budget else None

    def _minutes(layer: int, attempts: float) -> float:
        single = high_minutes if int(layer) > high_start else low_minutes
        return float(single if attempts == 1.0 else multi_minutes)

    changed = False
    while units > target + 1e-9:
        current_total = sum(int(row["talismans"]) for row in layers)
        candidates = []
        for index, row in enumerate(layers):
            current = ATTEMPTS_VALUE[row["attempts"]]
            if current <= 1.0:
                continue
            downgraded = 1.5 if current == 2.0 else 1.0
            new_talismans = _talismans(int(row["layer"]), downgraded)
            if new_talismans is None:
                continue
            extra = new_talismans - int(row["talismans"])
            if current_total + extra > total_budget:
                continue
            time_delta = _minutes(int(row["layer"]), downgraded) - _minutes(
                int(row["layer"]), current
            )
            candidates.append((extra, time_delta, index, downgraded, new_talismans))
        if not candidates:
            break
        # 优先选额外补符最少的层；同等补符时选更省时间的层
        extra, _delta, index, downgraded, new_talismans = min(
            candidates, key=lambda item: (item[0], item[1])
        )
        row = layers[index]
        row["attempts"] = _attempts_label(downgraded)
        row["talismans"] = int(new_talismans)
        row["hp_remaining"] = 0.0
        row["note"] = (row.get("note") or "")[:170] + "（自动降档以控制两次挑战折算次数）"
        units = round(units - 0.5, 2)
        changed = True

    if units > max_failures + 1e-9:
        raise AgentInvalidResponse(
            f"模型返回不合规：两次挑战折算次数 {units:g} 超过上限 {max_failures:g}，"
            "且逐层自动降档后仍无法满足（1.5 次记 0.5、2 次记 1）"
        )
    if not changed:
        return parsed, None

    total_talismans = sum(int(row["talismans"]) for row in layers)
    total_time = round(
        base_minutes
        + sum(
            _minutes(int(row["layer"]), ATTEMPTS_VALUE[row["attempts"]])
            for row in layers
        ),
        2,
    )
    previous_total = int(parsed["total_talismans"])
    parsed["total_talismans"] = total_talismans
    parsed["talismans_sum"] = total_talismans
    parsed["talismans_diff"] = 0
    parsed["total_time_minutes"] = total_time
    parsed["failures_used"] = units
    parsed["two_challenge_units"] = units
    parsed["two_challenge_exact"] = abs(units - target) <= 1e-9
    parsed["two_challenge_over_cap"] = units > max_failures + 1e-9
    parsed["two_challenge_repaired"] = True
    if previous_total != total_talismans:
        parsed["totals_corrected"] = True
        parsed["totals_original"] = previous_total
        parsed["totals_corrected_from"] = previous_total
        parsed["totals_warning"] = (
            f"总数已按自动降档后的逐层方案修正（原 {previous_total} → {total_talismans}）"
        )
    return parsed, (
        f"两次挑战折算次数超出上限，已按 1.5 次记 0.5 / 2 次记 1 自动降档为 {units:g} 次"
    )


def _execute_row(db: Session, row: AgentForecast, ctx: dict) -> dict:
    """执行一次推断并更新已有任务行；失败时落库后重新抛出。"""
    rnd = ctx["round"]
    model = ctx["model"]
    prompt = ctx["prompt"]
    raw_text = None
    latency_ms = None
    tokens_in = None
    tokens_out = None
    finish_reason = None
    reasoning_tokens = None
    retry_count = 0
    retry_thinking = 0
    retry_consistency = 0
    totals_corrected = False
    totals_original = None
    totals_warning = None
    parse_fallback = None
    derived_fields: list[str] = []
    try:
        row.status = "running"
        row.started_at = datetime.now()
        db.commit()

        rule_result = compute_forecast(db, rnd.id, attribute=ctx["attribute"], persist=False)
        rule = _rule_snapshot(rule_result)
        two_challenge_max = float(
            (rule.get("budget") or {}).get("max_failures") or DEFAULT_MAX_FAILURES
        )
        all_samples = reverse_all_samples(db)["samples"]
        weekly, clipping_note = _weekly_samples(
            db, rnd.id, ctx["canonical"], ctx["level"], samples=all_samples
        )
        roster_data = boss_roster_service.season_roster_by_layer(
            db, rnd.season_id, int(STATS_START_LAYER)
        )
        boss_roster = roster_data["roster"]
        layer_metrics, layer_metrics_summary = _build_layer_metrics(
            db, rnd.id, ctx["canonical"], all_samples, boss_roster=boss_roster
        )
        metrics_by_layer = {int(item["layer"]): item for item in layer_metrics}
        payload = {
            "target": _round_target(db, rnd, ctx["attribute"], ctx["canonical"], ctx["level"]),
            "rule_engine_reference": rule,
            "rule_layer_plan": rule.get("layers") or [],
            "layer_metrics": layer_metrics,
            "layer_metrics_summary": layer_metrics_summary,
            "boss_roster": boss_roster,
            "boss_roster_note": roster_data["source_note"],
            "historical_samples": weekly,
            "clipping_note": clipping_note,
            "two_challenge_rule": {
                "unit": "1.5次=0.5, 2次=1, 两次1.5次=一次2次",
                "target_units": rule.get("deaths_target") or DEFAULT_TARGET_DEATHS,
                "max_failures": two_challenge_max,
                "same_counter_as": "failures_used",
            },
        }
        messages = _build_messages(prompt, payload)
        row.rule_result = rule
        row.request_payload = {
            "model": model.model_id,
            "params": model.params or {},
            "messages": messages,
            "context": payload,
        }
        db.commit()

        timeout = int((model.params or {}).get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS)
        max_tokens = int((model.params or {}).get("max_tokens") or 0) or None
        data, latency_ms = _post_chat(model, messages, timeout)
        parts = _message_parts(data)
        tokens_in = parts["tokens_in"]
        tokens_out = parts["tokens_out"]
        finish_reason = parts["finish_reason"]
        reasoning_tokens = parts["reasoning_tokens"]
        raw_text = parts["content"] or parts["reasoning"]
        used_max_tokens = max_tokens

        if not parts["content"] and parts["reasoning"]:
            # 空正文 + 有推理：仅本次请求提额重试一次，不改全局配置。
            retry_thinking = 1
            retry_max_tokens = min(RETRY_MAX_TOKENS, (max_tokens or 4096) * 2)
            retry_messages = messages + [{"role": "user", "content": RETRY_INSTRUCTION}]
            data, retry_latency = _post_chat(
                model, retry_messages, timeout, max_tokens_override=retry_max_tokens
            )
            latency_ms += retry_latency
            parts = _message_parts(data)
            tokens_in = (tokens_in or 0) + (parts["tokens_in"] or 0)
            tokens_out = (tokens_out or 0) + (parts["tokens_out"] or 0)
            finish_reason = parts["finish_reason"]
            reasoning_tokens = parts["reasoning_tokens"]
            used_max_tokens = retry_max_tokens
            raw_text = (
                parts["content"]
                or parts["reasoning"]
                or json.dumps(data, ensure_ascii=False)[:4000]
            )
            if not parts["content"]:
                raise AgentInvalidResponse(
                    "模型返回不合规：content 为空（已自动提额重试一次）"
                    + _diag_suffix(parts, retry_max_tokens)
                )
        elif not parts["content"]:
            raise AgentInvalidResponse(
                "模型返回不合规：content 为空" + _diag_suffix(parts, max_tokens)
            )

        try:
            parsed = _parse_agent_output(
                str(raw_text), rule.get("deaths_target"), two_challenge_max
            )
        except AgentInvalidResponse as exc:
            raise AgentInvalidResponse(f"{exc}{_diag_suffix(parts, used_max_tokens)}") from exc

        totals_mismatch = abs(parsed["talismans_sum"] - parsed["total_talismans"]) > 1
        exact_ok = bool(parsed["two_challenge_exact"])
        # 口径/组合不一致时先反馈重试一次；已经因空正文提额重试过则不再连续请求，
        # 直接按逐层数据归一化，避免一次任务连续调用模型。
        if (totals_mismatch or not exact_ok) and retry_thinking == 0:
            retry_consistency = 1
            problems = []
            if totals_mismatch:
                problems.append(
                    f"你的逐层补符合计为 {parsed['talismans_sum']}，与声明的 "
                    f"total_talismans={parsed['total_talismans']} 不符"
                )
            if not exact_ok:
                problems.append(
                    f"你的两次挑战折算合计为 {parsed['two_challenge_units']:g} 次，"
                    f"与要求的 {parsed['two_challenge_target']:g} 次不一致"
                    f"（当前上限 {two_challenge_max:g} 次）"
                )
            feedback = (
                "；".join(problems)
                + "。注意：「两次挑战折算次数」与 failures_used 是同一个计数"
                f"（1.5 次记 0.5、2 次记 1，两次 1.5 次等于一次 2 次），必须正好等于 "
                f"{parsed['two_challenge_target']:g}，不要把它当成 {two_challenge_max:g} 次之外的另一笔额度。"
                "请只调整逐层 attempts（必要时重算 talismans），重新输出完整 JSON 对象"
                "（含 top_layer/total_talismans/total_time_minutes/failures_used/reason/layers），不要只输出数组。"
            )
            consistency_messages = messages + [{"role": "user", "content": feedback}]
            data, retry_latency = _post_chat(
                model, consistency_messages, timeout, max_tokens_override=used_max_tokens
            )
            latency_ms += retry_latency
            parts = _message_parts(data)
            tokens_in = (tokens_in or 0) + (parts["tokens_in"] or 0)
            tokens_out = (tokens_out or 0) + (parts["tokens_out"] or 0)
            finish_reason = parts["finish_reason"]
            reasoning_tokens = parts["reasoning_tokens"]
            raw_text = parts["content"] or parts["reasoning"]
            if not parts["content"]:
                raise AgentInvalidResponse(
                    "模型返回不合规：自洽重试后 content 为空" + _diag_suffix(parts, used_max_tokens)
                )
            try:
                parsed = _parse_agent_output(
                    str(raw_text), rule.get("deaths_target"), two_challenge_max
                )
            except AgentInvalidResponse as exc:
                raise AgentInvalidResponse(f"{exc}{_diag_suffix(parts, used_max_tokens)}") from exc

        if parsed["two_challenge_over_cap"]:
            # 仍是口径/组合问题：按逐层数据自动降档，避免整单失败
            parsed, repair_note = _repair_two_challenge(
                parsed, metrics_by_layer, rule.get("budget") or {}
            )
            if repair_note:
                derived_fields.append("two_challenge_repaired")

        if abs(parsed["talismans_sum"] - parsed["total_talismans"]) > 1:
            original_total = parsed["total_talismans"]
            corrected_total = parsed["talismans_sum"]
            parsed["total_talismans"] = corrected_total
            parsed["totals_corrected"] = True
            parsed["totals_original"] = original_total
            parsed["totals_corrected_from"] = original_total
            parsed["totals_warning"] = (
                f"总数已按逐层修正（原 {original_total} → {corrected_total}）"
            )
            totals_corrected = True
            totals_original = original_total
            totals_warning = parsed["totals_warning"]

        if parsed.get("two_challenge_repaired"):
            derived_fields.append("two_challenge_repaired")
            if parsed.get("totals_corrected"):
                totals_corrected = True
                totals_original = parsed.get("totals_original")
                totals_warning = parsed.get("totals_warning")

        parse_fallback = parsed.get("parse_fallback")
        derived_fields = list(dict.fromkeys(derived_fields + (parsed.get("derived_fields") or [])))
        retry_count = retry_thinking + retry_consistency

        row.status = "success"
        row.raw_response = str(raw_text)
        row.parsed_top_layer = parsed["top_layer"]
        row.parsed_total_talismans = parsed["total_talismans"]
        row.parsed_total_time_minutes = parsed["total_time_minutes"]
        row.parsed_failures_used = parsed["failures_used"]
        row.parsed_reason = parsed["reason"]
        row.parsed_layers = parsed["layers"]
        row.latency_ms = latency_ms
        row.tokens_in = tokens_in
        row.tokens_out = tokens_out
        row.finish_reason = finish_reason
        row.reasoning_tokens = reasoning_tokens
        row.retry_count = retry_count
        row.retry_thinking = retry_thinking
        row.retry_consistency = retry_consistency
        row.totals_corrected = totals_corrected
        row.totals_original = totals_original
        row.totals_warning = totals_warning
        row.parse_fallback = parse_fallback
        row.derived_fields = ",".join(derived_fields) or None
        row.finished_at = datetime.now()
        row.error_type = None
        row.error = None
        db.commit()
        return _task_payload(db, row)
    except Exception as exc:
        message = str(exc) if isinstance(exc, AgentError) else f"{type(exc).__name__}: {exc}"
        _mark_row_error(
            db,
            row,
            message,
            error_type=type(exc).__name__,
            raw_response=raw_text,
            latency_ms=latency_ms,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            finish_reason=finish_reason,
            reasoning_tokens=reasoning_tokens,
            retry_count=retry_thinking + retry_consistency,
            retry_thinking=retry_thinking,
            retry_consistency=retry_consistency,
            totals_corrected=totals_corrected,
            totals_original=totals_original,
            totals_warning=totals_warning,
            parse_fallback=parse_fallback,
            derived_fields=derived_fields,
        )
        raise


def _run_task_thread(row_id: int) -> None:
    """后台线程入口：独立 Session，受并发信号量限制。"""
    db = SessionLocal()
    try:
        row = db.get(AgentForecast, row_id)
        if row is None or row.status != "pending":
            return
        with _AGENT_SEMAPHORE:
            db.refresh(row)
            if row.status != "pending":
                return
            ctx = _prepare_context(
                db,
                row.round_id,
                row.attribute_raw,
                row.model_config_id or row.model_id,
                prompt_version=row.prompt_version,
            )
            _execute_row(db, row, ctx)
    except Exception as exc:
        try:
            row = db.get(AgentForecast, row_id)
            if row is not None and row.status in ("pending", "running"):
                message = str(exc) if isinstance(exc, AgentError) else f"{type(exc).__name__}: {exc}"
                _mark_row_error(db, row, message, error_type=type(exc).__name__)
        except Exception:
            pass
    finally:
        db.close()


# ===== 主流程 =====
def submit_agent_task(
    db: Session,
    round_id: int,
    attribute_raw: str | None,
    model_id,
    created_by: str | None = None,
) -> dict:
    """异步提交：快速校验后立即返回 task_id，模型调用在后台线程执行。"""
    ctx = _prepare_context(db, round_id, attribute_raw, model_id)
    row = _create_row(db, ctx, created_by)
    thread = threading.Thread(
        target=_run_task_thread,
        args=(row.id,),
        name=f"agent-forecast-{row.id}",
        daemon=True,
    )
    thread.start()
    return {
        "task_id": row.id,
        "status": "pending",
        "created_at": _iso(row.created_at),
        "round_id": row.round_id,
        "week_key": row.week_key,
        "attribute_raw": row.attribute_raw,
        "model_id": row.model_id,
    }


def get_agent_task(db: Session, task_id: int) -> dict:
    row = db.get(AgentForecast, int(task_id))
    if row is None:
        raise AgentError(f"任务 {task_id} 不存在", 404)
    return _task_payload(db, row)


def get_latest_active_task(db: Session) -> dict:
    row = (
        db.query(AgentForecast)
        .filter(AgentForecast.status.in_(("pending", "running")))
        .order_by(AgentForecast.id.desc())
        .first()
    )
    return {"task": _task_payload(db, row)}


def mark_interrupted_tasks() -> int:
    """服务启动时把上次进程遗留的 pending/running 标记为 interrupted。"""
    db = SessionLocal()
    try:
        rows = (
            db.query(AgentForecast)
            .filter(AgentForecast.status.in_(("pending", "running")))
            .all()
        )
        now = datetime.now()
        for row in rows:
            row.status = "interrupted"
            row.error_type = "Interrupted"
            row.error = "服务重启，任务已中断，请重新发起推断"
            row.finished_at = now
        db.commit()
        return len(rows)
    finally:
        db.close()


def run_agent_forecast(
    db: Session,
    round_id: int,
    attribute_raw: str | None,
    model_id,
    created_by: str | None = None,
) -> dict:
    """同步调试入口：阻塞执行并返回完整结果。"""
    ctx = _prepare_context(db, round_id, attribute_raw, model_id)
    row = _create_row(db, ctx, created_by)
    return _execute_row(db, row, ctx)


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
            "layers": r.parsed_layers or [],
            "layers_check": _layer_check(r),
            "latency_ms": r.latency_ms,
            "tokens_in": r.tokens_in,
            "tokens_out": r.tokens_out,
            "finish_reason": r.finish_reason,
            "reasoning_tokens": r.reasoning_tokens,
            "retry_count": r.retry_count or 0,
            "retry_thinking": r.retry_thinking or 0,
            "retry_consistency": r.retry_consistency or 0,
            "totals_corrected": bool(r.totals_corrected),
            "totals_original": r.totals_original,
            "totals_warning": r.totals_warning,
            "parse_fallback": r.parse_fallback,
            "derived_fields": _field_list(r.derived_fields),
            "status": r.status,
            "error_type": r.error_type,
            "error": r.error,
            "created_by": r.created_by,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "started_at": r.started_at.isoformat() if r.started_at else None,
            "finished_at": r.finished_at.isoformat() if r.finished_at else None,
            "request_payload": r.request_payload,
            "raw_response": r.raw_response,
            "rule_result": r.rule_result,
        }
        for r in rows
    ]
    return {"items": items, "total": total, "page": page, "page_size": page_size}
