"""FastAPI 主入口。

两个网址方案（无登录）：
- 管理端 /admin/*  (前端路由 /admin/...)
- 队员端 /member/* (前端路由 /member/...)

API 前缀：
- /api/common/*  两端共用
- /api/admin/*   管理+队长
- /api/member/*  队员公开

数据库结构初始化：
- 生产/多 worker：上线前执行 `python -m app.bootstrap_schema`，启动不再做 DDL；
- 本地开发：可临时设置 ABYSS_AUTO_MIGRATE=true，启动时在 MySQL 咨询锁保护下补列。
"""
from contextlib import asynccontextmanager
import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routers import admin, common, member
from app.core.config import settings


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if settings.AUTO_MIGRATE:
        from app.bootstrap_schema import run_bootstrap

        result = run_bootstrap()
        print(f"[startup][pid={os.getpid()}] auto migrate result={result}", flush=True)
    else:
        print("[startup] schema DDL disabled (ABYSS_AUTO_MIGRATE=false)", flush=True)
    try:
        from app.services import agent_forecast_service

        count = agent_forecast_service.mark_interrupted_tasks()
        print(f"[startup] agent tasks interrupted by restart={count}", flush=True)
    except Exception as exc:
        print(f"[startup] mark interrupted agent tasks failed: {exc}", flush=True)
    yield


app = FastAPI(
    title="深渊成绩管理",
    description="《忍者必须死3》深渊家族成绩管理 - 无登录双网址方案",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def root():
    return {
        "name": "深渊成绩管理",
        "endpoints": {
            "admin": "/admin (管理 + 队长，选择身份进入)",
            "member": "/member (队员公开查看)",
            "docs": "/docs",
        },
    }


@app.get("/health")
def health():
    return {"status": "ok"}


app.include_router(common.router, prefix="/api")
app.include_router(admin.router, prefix="/api")
app.include_router(admin.admin_router, prefix="/api")
app.include_router(member.router, prefix="/api")
