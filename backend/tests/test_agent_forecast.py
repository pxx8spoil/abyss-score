"""Agent 推断五种场景测试。

覆盖：成功解析（真实 key + 真实 DashScope，需 AGENT_LIVE_TEST=1）、上游报错、
返回格式不合规、超时、缺 key。

运行：
    cd backend
    python -m pytest tests/test_agent_forecast.py -q
    $env:AGENT_LIVE_TEST=1; python -m pytest tests/test_agent_forecast.py -q -s
"""
import json
import os

import pytest

from app.core.database import SessionLocal
from app.services import agent_forecast_service as svc

ROUND_ID = 19
ATTRIBUTE = "雷+水+风"
MODEL = "qwen3.8-max"


@pytest.fixture()
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def test_success_parse_live(db):
    """真实调用 DashScope，验证原始输出可被解析为严格 JSON。"""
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
    }, ensure_ascii=False))
    assert result["status"] == "success"
    assert 56 <= result["result"]["top_layer"] <= 74
    assert 0 <= result["result"]["total_talismans"] <= 100
    assert 0 <= result["result"]["total_time_minutes"] <= 60
    assert 0 <= result["result"]["failures_used"] <= 5
    assert result["result"]["reason"]


def test_upstream_error(db, monkeypatch):
    def fake_post(*_args, **_kwargs):
        raise svc.AgentUpstreamError("上游 HTTP 500：internal error")

    monkeypatch.setattr(svc, "_post_chat", fake_post)
    with pytest.raises(svc.AgentUpstreamError) as exc:
        svc.run_agent_forecast(db, ROUND_ID, ATTRIBUTE, MODEL)
    assert exc.value.status_code == 502
    assert "上游 HTTP 500" in str(exc.value)


def test_invalid_response(db, monkeypatch):
    def fake_post(*_args, **_kwargs):
        return (
            {
                "choices": [{"message": {"content": "抱歉，我无法给出 JSON。"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
            12,
        )

    monkeypatch.setattr(svc, "_post_chat", fake_post)
    with pytest.raises(svc.AgentInvalidResponse) as exc:
        svc.run_agent_forecast(db, ROUND_ID, ATTRIBUTE, MODEL)
    assert exc.value.status_code == 502
    assert "不合规" in str(exc.value)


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
