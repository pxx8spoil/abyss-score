"""管理端最小鉴权：HMAC 签名 token（无状态，重启后仍可校验）。

密码与签名密钥只从环境变量读取：
- ABYSS_ADMIN_PASSWORD  管理端密码（已有）
- ABYSS_AUTH_SECRET     token 签名密钥（必须配置，缺失时拒绝签发）
- ABYSS_TOKEN_TTL_SECONDS  token 有效期（默认 12 小时）
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

from fastapi import Header, HTTPException, Request

from app.core.config import settings as app_settings


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _secret() -> str:
    return (app_settings.AUTH_SECRET or "").strip()


def _ttl_seconds() -> int:
    return max(60, int(app_settings.TOKEN_TTL_SECONDS or 43200))


def _sign(body: str, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), body.encode("utf-8"), hashlib.sha256).digest()
    return _b64encode(digest)


def issue_admin_token() -> dict:
    """签发管理端 token；未配置密钥时抛 RuntimeError。"""
    secret = _secret()
    if not secret:
        raise RuntimeError("未配置 ABYSS_AUTH_SECRET，无法签发 token")
    now = int(time.time())
    expires_at = now + _ttl_seconds()
    payload = {"role": "admin", "iat": now, "exp": expires_at}
    body = _b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    return {"token": f"{body}.{_sign(body, secret)}", "expires_at": expires_at}


def verify_admin_token(token: str) -> dict:
    """校验 token 的签名、角色与过期时间；失败统一抛 401。"""
    secret = _secret()
    if not secret:
        raise HTTPException(401, "服务端未配置签名密钥")
    try:
        body, signature = token.rsplit(".", 1)
    except ValueError:
        raise HTTPException(401, "token 格式无效")
    if not hmac.compare_digest(signature, _sign(body, secret)):
        raise HTTPException(401, "token 签名无效")
    try:
        payload = json.loads(_b64decode(body))
    except Exception:
        raise HTTPException(401, "token 内容无效")
    if payload.get("role") != "admin":
        raise HTTPException(401, "token 角色无效")
    if int(payload.get("exp", 0)) < int(time.time()):
        raise HTTPException(401, "token 已过期，请重新登录")
    return payload


def require_admin(request: Request, authorization: str | None = Header(default=None)) -> dict:
    """管理端依赖：Authorization: Bearer <token>；下载类链接允许 ?token= 兜底。"""
    token = ""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if not token:
        token = (request.query_params.get("token") or "").strip()
    if not token:
        raise HTTPException(
            401,
            "未授权，请先登录管理端",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return verify_admin_token(token)
