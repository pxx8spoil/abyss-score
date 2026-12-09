"""FastAPI 主入口。

两个网址方案（无登录）：
- 管理端 /admin/*  (前端路由 /admin/...)
- 队员端 /member/* (前端路由 /member/...)

API 前缀：
- /api/common/*  两端共用
- /api/admin/*   管理+队长
- /api/member/*  队员公开
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import inspect, text

from app.api.routers import admin, common, member
from app.core.database import Base, SessionLocal, engine

# 老库自动补列（MySQL）；新库由 create_all 直接建全
_NEW_COLUMNS = {
    "forecast_settings": [
        ("lock_enabled", "TINYINT(1) NOT NULL DEFAULT 1"),
        ("lock_weekday", "INT NOT NULL DEFAULT 4"),
        ("lock_hour", "INT NOT NULL DEFAULT 21"),
        ("lock_minute", "INT NOT NULL DEFAULT 0"),
        ("lock_end_weekday", "INT NOT NULL DEFAULT 6"),
        ("lock_end_hour", "INT NOT NULL DEFAULT 5"),
        ("lock_end_minute", "INT NOT NULL DEFAULT 0"),
        ("llm_enabled", "TINYINT(1) NOT NULL DEFAULT 0"),
    ],
    "talisman_forecast": [
        ("week_key", "VARCHAR(32) NULL"),
        ("attribute_raw", "VARCHAR(255) NULL"),
        ("attribute_norm", "VARCHAR(32) NULL"),
        ("settings_snapshot", "JSON NULL"),
        ("`trigger`", "VARCHAR(16) NOT NULL DEFAULT 'auto'"),
        ("created_by", "VARCHAR(64) NULL"),
    ],
}


def _ensure_schema() -> None:
    """给已存在的旧表补齐新列，并回填推断记录的周次/属性快照。"""
    if engine.dialect.name != "mysql":
        return
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    with engine.begin() as conn:
        for table, columns in _NEW_COLUMNS.items():
            if table not in existing_tables:
                continue
            existing = {c["name"] for c in inspector.get_columns(table)}
            for name, ddl in columns:
                plain_name = name.strip("`")
                if plain_name not in existing:
                    conn.execute(text(f"ALTER TABLE `{table}` ADD COLUMN {name} {ddl}"))

        indexes = {i["name"] for i in inspector.get_indexes("talisman_forecast")}
        if "ix_talisman_forecast_week_key" not in indexes:
            conn.execute(text("ALTER TABLE `talisman_forecast` ADD INDEX `ix_talisman_forecast_week_key` (`week_key`)"))

        conn.execute(text(
            "UPDATE `talisman_forecast` tf "
            "JOIN `abyss_rounds` r ON r.id = tf.round_id "
            "SET tf.week_key = COALESCE(tf.week_key, r.week_key), "
            "    tf.attribute_raw = COALESCE(tf.attribute_raw, r.element), "
            "    tf.attribute_norm = COALESCE(tf.attribute_norm, tf.attribute_canonical, r.attribute_canonical), "
            "    tf.attribute_level = COALESCE(tf.attribute_level, r.attribute_level) "
            "WHERE tf.week_key IS NULL OR tf.attribute_raw IS NULL OR tf.attribute_norm IS NULL"
        ))


def _init_forecast_settings() -> None:
    """启动时确保新表存在，并在配置为空时用默认值初始化。"""
    import app.models  # noqa: F401  注册所有 ORM 模型
    from app.services import attribute_config_service, forecast_settings_service

    Base.metadata.create_all(bind=engine)
    _ensure_schema()
    db = SessionLocal()
    try:
        forecast_settings_service.ensure_defaults(db)
        attribute_config_service.ensure_defaults(db)
    finally:
        db.close()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _init_forecast_settings()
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
