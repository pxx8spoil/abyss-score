"""推断结果解释器扩展点。

现在只有规则实现（RuleInterpreter），不调用任何外部模型。
将来接入 Qwen 时，实现同一协议并在 `get_interpreter` 中按配置返回即可，
数值推断与解释保持解耦。

配置开关：forecast_settings.llm_enabled（默认 False）。
"""
from __future__ import annotations

from typing import Protocol


class ForecastInterpreter(Protocol):
    name: str

    def interpret(self, context: dict) -> dict:
        """根据规则推断上下文生成解释文本；返回 {status, provider, summary}。"""
        ...


class RuleInterpreter:
    """规则解释器：只做结构化摘要，不调用模型。"""

    name = "rules"

    def interpret(self, context: dict) -> dict:
        prediction = context.get("prediction") or {}
        top = prediction.get("top_layer") or {}
        summary = (
            f"规则推断：预计最高第 {top.get('point')} 层"
            f"（{top.get('low')}~{top.get('high')}），"
            f"总符 {prediction.get('total_talismans')}，"
            f"失败 {prediction.get('deaths_used')}（目标 {prediction.get('deaths_target')}），"
            f"置信度 {prediction.get('confidence')}。"
        )
        return {"status": "skipped", "provider": self.name, "summary": summary}


_INTERPRETERS = {"rules": RuleInterpreter}


def get_interpreter(settings: dict | None = None) -> ForecastInterpreter:
    """选择解释器；llm_enabled 打开但目前没有注册实现时，仍回落到规则解释器。"""
    settings = settings or {}
    # 预留：后续可在此按 settings 中的 provider 返回 QwenInterpreter(...)
    _INTERPRETERS.setdefault("qwen", None)  # 占位，未实现
    if settings.get("llm_enabled"):
        qwen = _INTERPRETERS.get("qwen")
        if qwen is not None:
            return qwen()
    return RuleInterpreter()
