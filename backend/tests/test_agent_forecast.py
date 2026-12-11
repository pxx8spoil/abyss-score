"""Agent 推断测试。

覆盖：真实调用成功解析（需 AGENT_LIVE_TEST=1）、异步任务成功、异步任务失败、
上游报错、返回格式不合规（含逐层校验）、超时、缺 key。

运行：
    cd backend
    python -m pytest tests/test_agent_forecast.py -q
    $env:AGENT_LIVE_TEST=1; python -m pytest tests/test_agent_forecast.py -q -s
"""
import json
import os
import time

import pytest

from app.core.database import SessionLocal
from app.models.agent_forecast import AgentForecast
from app.services import agent_forecast_service as svc
from app.services.talisman_forecast import constants as forecast_constants

ROUND_ID = 19
ATTRIBUTE = "雷+水+风"
MODEL = "qwen3.8-max"


def test_forecast_layers_start_at_stats_start():
    """规则引擎的逐层规划范围与统计/Agent 共用统一起始层。"""
    assert forecast_constants.LAYERS[0] == forecast_constants.STATS_START_LAYER
    layers = forecast_constants.forecast_layers(forecast_constants.FORECAST_MAX_LAYER)
    assert layers[0] == forecast_constants.STATS_START_LAYER
    assert layers[-1] == forecast_constants.FORECAST_MAX_LAYER


def test_high_cost_d1_adjustment():
    """高消耗层 D1 按配置折扣折算，非高消耗保持原值。"""
    assert svc._adjusted_d1_full_team(1000, False, 0.3) == 1000.0
    assert svc._adjusted_d1_full_team(1000, True, 0.3) == 700.0
    assert svc._adjusted_d1_full_team(None, True, 0.3) is None


def test_boss_rules_prompt_section_and_v9_append():
    """v9 段落说明已有高消耗字段，且追加时不改动原提示词。"""
    section = svc.boss_rules_prompt_section()
    assert "【Boss 名单与高消耗折减】" in section
    assert "high_cost" in section
    assert "d1_full_team_adjusted" in section
    assert "is_high_cost" in section
    assert "high_cost_status" in section

    original = "v8 原始提示词内容"
    merged = svc.append_boss_rules(original)
    assert merged.startswith(original)
    assert section in merged
    assert svc.append_boss_rules(merged) == merged


def test_default_prompt_contains_boss_rules():
    prompt = svc.default_system_prompt()
    assert "【Boss 名单与高消耗折减】" in prompt
    assert "boss_roster" in prompt


@pytest.fixture()
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _layers(top_layer: int, talismans: int = 1) -> list[dict]:
    return [
        {
            "layer": layer,
            "attempts": "1次",
            "talismans": talismans,
            "hp_remaining": 0,
            "note": "test",
        }
        for layer in range(60, top_layer + 1)
    ]


def _valid_content(top_layer: int = 62) -> str:
    layers = _layers(top_layer)
    return json.dumps(
        {
            "top_layer": top_layer,
            "total_talismans": sum(item["talismans"] for item in layers),
            "total_time_minutes": 3.0,
            "failures_used": 0.0,
            "reason": "测试用理由",
            "layers": layers,
        },
        ensure_ascii=False,
    )


def _fake_post(content: str):
    def fake(*_args, **_kwargs):
        return (
            {
                "choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 34},
            },
            8,
        )

    return fake


def _wait_task(db, task_id: int, timeout: float = 30.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        # MySQL 默认 REPEATABLE READ：结束当前事务才能看到后台线程的提交。
        db.rollback()
        task = svc.get_agent_task(db, task_id)
        if task["status"] in ("success", "error", "interrupted"):
            return task
        time.sleep(0.5)
    raise AssertionError(f"任务 {task_id} 在 {timeout}s 内未完成")


def test_success_parse_live(db):
    """真实调用 DashScope，验证原始输出可被解析为严格 JSON 且逐层自洽。"""
    if not os.getenv("AGENT_LIVE_TEST"):
        pytest.skip("需要真实 key，设置 AGENT_LIVE_TEST=1 后运行")
    result = svc.run_agent_forecast(db, ROUND_ID, ATTRIBUTE, MODEL, created_by="pytest-live")
    print("\nRAW RESPONSE:", result["raw_response"])
    print("PARSED:", json.dumps(result["result"], ensure_ascii=False))
    print("RULE:", json.dumps({
        "top_layer": result["rule"]["top_layer"],
        "total_talismans": result["rule"]["total_talismans"],
        "total_time_minutes": result["rule"]["total_time_minutes"],
        "failures_used": result["rule"]["failures_used"],
        "layers": len(result["rule"].get("layers") or []),
    }, ensure_ascii=False))
    assert result["status"] == "success"
    parsed = result["result"]
    layers = parsed["layers"]
    assert 60 <= parsed["top_layer"] <= 74
    assert len(layers) == parsed["top_layer"] - 59
    assert [item["layer"] for item in layers] == list(range(60, parsed["top_layer"] + 1))
    assert abs(sum(item["talismans"] for item in layers) - parsed["total_talismans"]) <= 1
    assert all(item["attempts"] in ("1次", "1.5次", "2次") for item in layers)


def test_async_task_success(db, monkeypatch):
    monkeypatch.setattr(svc, "_post_chat", _fake_post(_valid_content(62)))
    submitted = svc.submit_agent_task(db, ROUND_ID, ATTRIBUTE, MODEL, created_by="pytest-async")
    assert submitted["status"] == "pending"
    assert submitted["task_id"]

    task = _wait_task(db, submitted["task_id"])
    assert task["status"] == "success"
    assert task["result"]["top_layer"] == 62
    assert len(task["result"]["layers"]) == 3
    assert task["layers_check"]["ok"] is True


def test_async_task_error(db, monkeypatch):
    def fake_post(*_args, **_kwargs):
        raise svc.AgentUpstreamError("上游 HTTP 400：model not found")

    monkeypatch.setattr(svc, "_post_chat", fake_post)
    submitted = svc.submit_agent_task(db, ROUND_ID, ATTRIBUTE, MODEL, created_by="pytest-async")
    task = _wait_task(db, submitted["task_id"])
    assert task["status"] == "error"
    assert "model not found" in (task["error"] or "")


def test_upstream_error(db, monkeypatch):
    def fake_post(*_args, **_kwargs):
        raise svc.AgentUpstreamError("上游 HTTP 500：internal error")

    monkeypatch.setattr(svc, "_post_chat", fake_post)
    with pytest.raises(svc.AgentUpstreamError) as exc:
        svc.run_agent_forecast(db, ROUND_ID, ATTRIBUTE, MODEL)
    assert exc.value.status_code == 502
    assert "上游 HTTP 500" in str(exc.value)


def test_invalid_response(db, monkeypatch):
    monkeypatch.setattr(svc, "_post_chat", _fake_post("抱歉，我无法给出 JSON。"))
    with pytest.raises(svc.AgentInvalidResponse) as exc:
        svc.run_agent_forecast(db, ROUND_ID, ATTRIBUTE, MODEL)
    assert exc.value.status_code == 502
    assert "不合规" in str(exc.value)


def test_invalid_layers(db, monkeypatch):
    # 缺少一层
    broken = json.loads(_valid_content(62))
    broken["layers"] = broken["layers"][:-1]
    monkeypatch.setattr(svc, "_post_chat", _fake_post(json.dumps(broken, ensure_ascii=False)))
    with pytest.raises(svc.AgentInvalidResponse) as exc:
        svc.run_agent_forecast(db, ROUND_ID, ATTRIBUTE, MODEL)
    assert "layers" in str(exc.value)

def test_totals_consistency_retry_fixed(db, monkeypatch):
    """总数与逐层不符时先反馈重试；第二次自洽则直接成功，不做修正。"""
    broken = json.loads(_valid_content(62))
    broken["total_talismans"] = 99
    calls = {"n": 0}

    def fake_post(*_args, **_kwargs):
        calls["n"] += 1
        content = broken if calls["n"] == 1 else json.loads(_valid_content(62))
        return (
            {
                "choices": [
                    {"message": {"content": json.dumps(content, ensure_ascii=False)}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 20},
            },
            8,
        )

    monkeypatch.setattr(svc, "_post_chat", fake_post)
    result = svc.run_agent_forecast(db, ROUND_ID, ATTRIBUTE, MODEL)
    assert result["status"] == "success"
    assert result["retry_count"] == 1
    assert result["retry_thinking"] == 0
    assert result["retry_consistency"] == 1
    assert result["totals_corrected"] is False
    assert result["result"]["total_talismans"] == 3
    assert calls["n"] == 2


def test_totals_consistency_correction(db, monkeypatch):
    """两轮都不自洽时以逐层为准覆盖总数，并记录修正字段。"""
    first = json.loads(_valid_content(62))
    first["total_talismans"] = 99
    second = json.loads(_valid_content(62))
    second["total_talismans"] = 50
    calls = {"n": 0}

    def fake_post(*_args, **_kwargs):
        calls["n"] += 1
        content = first if calls["n"] == 1 else second
        return (
            {
                "choices": [
                    {"message": {"content": json.dumps(content, ensure_ascii=False)}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 20},
            },
            8,
        )

    monkeypatch.setattr(svc, "_post_chat", fake_post)
    result = svc.run_agent_forecast(db, ROUND_ID, ATTRIBUTE, MODEL)
    assert result["status"] == "success"
    assert calls["n"] == 2
    assert result["retry_consistency"] == 1
    assert result["totals_corrected"] is True
    assert result["totals_original"] == 50
    assert "总数已按逐层修正" in result["totals_warning"]
    parsed = result["result"]
    assert parsed["total_talismans"] == 3
    assert parsed["totals_corrected"] is True
    assert parsed["totals_original"] == 50
    assert parsed["totals_corrected_from"] == 50
    assert result["layers_check"]["talismans_sum"] == 3
    assert result["layers_check"]["raw_total_talismans"] == 50
    assert result["layers_check"]["totals_corrected"] is True
    assert result["layers_check"]["ok"] is True


def test_bare_array_fallback(db, monkeypatch):
    """模型只返回顶层 layers 数组时，按数组推断顶层字段。"""
    monkeypatch.setattr(svc, "_post_chat", _fake_post(json.dumps(_layers(62), ensure_ascii=False)))
    result = svc.run_agent_forecast(db, ROUND_ID, ATTRIBUTE, MODEL)
    assert result["status"] == "success"
    assert result["parse_fallback"] == "bare_array"
    parsed = result["result"]
    assert parsed["top_layer"] == 62
    assert parsed["total_talismans"] == 3
    assert parsed["total_time_minutes"] == 12.0
    assert parsed["failures_used"] == 0.0
    assert parsed["reason"] == ""
    assert set(result["derived_fields"]) == {
        "top_layer",
        "total_talismans",
        "total_time_minutes",
        "failures_used",
        "reason",
    }
    assert result["layers_check"]["ok"] is True
    assert result["layers_check"]["talismans_sum"] == 3


def test_wrapped_array_fallback(db, monkeypatch):
    """plan/data/result 包裹数组时，取内部 layers 并按打法推算耗时与失败。"""
    layers = [
        {"layer": 60, "attempts": "1次", "talismans": 1, "hp_remaining": 0, "note": "a"},
        {"layer": 61, "attempts": "1.5次", "talismans": 1, "hp_remaining": 0, "note": "b"},
        {"layer": 62, "attempts": "2次", "talismans": 1, "hp_remaining": 0, "note": "c"},
    ]
    monkeypatch.setattr(
        svc, "_post_chat", _fake_post(json.dumps({"plan": layers}, ensure_ascii=False))
    )
    result = svc.run_agent_forecast(db, ROUND_ID, ATTRIBUTE, MODEL)
    assert result["status"] == "success"
    assert result["parse_fallback"] == "wrapped"
    parsed = result["result"]
    assert parsed["top_layer"] == 62
    assert parsed["total_talismans"] == 3
    assert parsed["total_time_minutes"] == 17.0
    assert parsed["failures_used"] == 1.5
    assert result["layers_check"]["ok"] is True


def test_single_object_array_fallback(db, monkeypatch):
    """顶层是单元素数组且元素含 layers 时，按 wrapped 解析。"""
    payload = json.loads(_valid_content(62))
    monkeypatch.setattr(
        svc, "_post_chat", _fake_post(json.dumps([payload], ensure_ascii=False))
    )
    result = svc.run_agent_forecast(db, ROUND_ID, ATTRIBUTE, MODEL)
    assert result["status"] == "success"
    assert result["parse_fallback"] == "wrapped"
    assert result["result"]["top_layer"] == 62
    assert result["result"]["total_talismans"] == 3


def test_bare_array_missing_optional_fields(db, monkeypatch):
    """数组层缺少 hp_remaining/note 时按容错默认值补齐。"""
    layers = [
        {"layer": 60, "attempts": "1次", "talismans": 2},
        {"layer": 61, "attempts": "1次", "talismans": 0},
        {"layer": 62, "attempts": "1次", "talismans": 0},
    ]
    monkeypatch.setattr(svc, "_post_chat", _fake_post(json.dumps(layers, ensure_ascii=False)))
    result = svc.run_agent_forecast(db, ROUND_ID, ATTRIBUTE, MODEL)
    assert result["status"] == "success"
    assert result["parse_fallback"] == "bare_array"
    parsed = result["result"]
    assert parsed["top_layer"] == 62
    assert parsed["total_talismans"] == 2
    assert all(item["hp_remaining"] == 0 for item in parsed["layers"])
    assert result["layers_check"]["ok"] is True


def test_empty_content_retry_success(db, monkeypatch):
    calls = {"n": 0}

    def fake_post(*_args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return (
                {
                    "choices": [
                        {
                            "message": {"content": "", "reasoning_content": "大量推理"},
                            "finish_reason": "length",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 100,
                        "completion_tokens": 4096,
                        "completion_tokens_details": {"reasoning_tokens": 4096},
                    },
                },
                1000,
            )
        assert kwargs.get("max_tokens_override") == 8192
        return (
            {
                "choices": [
                    {"message": {"content": _valid_content(62)}, "finish_reason": "stop"}
                ],
                "usage": {
                    "prompt_tokens": 120,
                    "completion_tokens": 500,
                    "completion_tokens_details": {"reasoning_tokens": 600},
                },
            },
            2000,
        )

    monkeypatch.setattr(svc, "_post_chat", fake_post)
    result = svc.run_agent_forecast(db, ROUND_ID, ATTRIBUTE, MODEL)
    assert result["status"] == "success"
    assert result["retry_count"] == 1
    assert result["tokens_in"] == 220
    assert result["tokens_out"] == 4596
    assert result["finish_reason"] == "stop"
    assert calls["n"] == 2


def test_empty_content_retry_failure(db, monkeypatch):
    def fake_post(*_args, **_kwargs):
        return (
            {
                "choices": [
                    {
                        "message": {"content": "", "reasoning_content": "推理过程"},
                        "finish_reason": "length",
                    }
                ],
                "usage": {
                    "prompt_tokens": 50,
                    "completion_tokens": 1024,
                    "completion_tokens_details": {"reasoning_tokens": 1024},
                },
            },
            500,
        )

    monkeypatch.setattr(svc, "_post_chat", fake_post)
    with pytest.raises(svc.AgentInvalidResponse) as exc:
        svc.run_agent_forecast(db, ROUND_ID, ATTRIBUTE, MODEL)
    text = str(exc.value)
    assert "content 为空" in text
    assert "finish_reason=length" in text
    assert "reasoning_tokens=1024" in text
    assert "max_tokens=" in text

    db.rollback()
    row = db.query(AgentForecast).order_by(AgentForecast.id.desc()).first()
    assert row.status == "error"
    assert row.retry_count == 1
    assert row.finish_reason == "length"
    assert row.reasoning_tokens == 1024


def test_timeout(db, monkeypatch):
    def fake_post(*_args, **_kwargs):
        raise svc.AgentTimeout("上游超时（180 秒）：read timed out")

    monkeypatch.setattr(svc, "_post_chat", fake_post)
    with pytest.raises(svc.AgentTimeout) as exc:
        svc.run_agent_forecast(db, ROUND_ID, ATTRIBUTE, MODEL)
    assert exc.value.status_code == 502
    assert "超时" in str(exc.value)


def test_missing_key(db, monkeypatch):
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    with pytest.raises(svc.AgentKeyMissing) as exc:
        svc.run_agent_forecast(db, ROUND_ID, ATTRIBUTE, MODEL)
    assert exc.value.status_code == 400
    assert "DASHSCOPE_API_KEY" in str(exc.value)
