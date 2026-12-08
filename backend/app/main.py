"""FastAPI 主入口。

两个网址方案（无登录）：
- 管理端 /admin/*  (前端路由 /admin/...)
- 队员端 /member/* (前端路由 /member/...)

API 前缀：
- /api/common/*  两端共用
- /api/admin/*   管理+队长
- /api/member/*  队员公开
"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routers import admin, common, member

app = FastAPI(
    title="深渊成绩管理",
    description="《忍者必须死3》深渊家族成绩管理 - 无登录双网址方案",
    version="0.1.0",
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
app.include_router(member.router, prefix="/api")
