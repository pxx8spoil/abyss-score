"""首次初始化脚本：
1) 创建数据库 abyss_score（若不存在）
2) 用 SQLAlchemy Base.metadata.create_all 建全部表
3) 灌入符伤害对照表初始数据（来自 data/talisman_chart.csv）

运行：python init_db.py
"""
import csv
import os
import sys
from pathlib import Path

import pymysql
from sqlalchemy import create_engine, text

# 让 backend/app 可被 import
sys.path.insert(0, str(Path(__file__).parent))

from app.core.config import settings  # noqa: E402
from app.core.database import Base, engine  # noqa: E402
from app.models import *  # noqa: E402, F401, F403  注册所有 model
from app.models.talisman_damage_chart import TalismanDamageChart  # noqa: E402

CHART_CSV = Path(__file__).parent.parent / "data" / "talisman_chart.csv"


def ensure_database() -> None:
    conn = pymysql.connect(
        host=settings.DB_HOST,
        port=settings.DB_PORT,
        user=settings.DB_USER,
        password=settings.DB_PASSWORD,
        charset="utf8mb4",
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                "CREATE DATABASE IF NOT EXISTS "
                f"`{settings.DB_NAME}` DEFAULT CHARSET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
        conn.commit()
        print(f"[OK] 数据库 {settings.DB_NAME} 已确保存在")
    finally:
        conn.close()


def create_tables() -> None:
    Base.metadata.create_all(bind=engine)
    print("[OK] 全部表已创建")


def seed_talisman_chart() -> None:
    if not CHART_CSV.exists():
        print(f"[WARN] 符伤害对照表 CSV 不存在：{CHART_CSV}")
        return

    from sqlalchemy.orm import Session
    with Session(engine) as db:
        existing = db.query(TalismanDamageChart).count()
        if existing > 0:
            print(f"[SKIP] 符伤害对照表已有 {existing} 行，跳过初始化")
            return

        rows = []
        with CHART_CSV.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for r in reader:
                rows.append(
                    TalismanDamageChart(
                        layer=int(r["layer"]),
                        hp=int(r["hp"]),
                        talisman_damage=int(r["talisman_damage"]),
                    )
                )
        db.add_all(rows)
        db.commit()
        print(f"[OK] 符伤害对照表已灌入 {len(rows)} 行")


def seed_squads() -> None:
    """预置 0-9 共 10 个小队。"""
    from app.models.squad import Squad
    from sqlalchemy.orm import Session
    with Session(engine) as db:
        if db.query(Squad).count() > 0:
            print("[SKIP] 小队表已有数据，跳过")
            return
        db.add_all([Squad(squad_no=i) for i in range(10)])
        db.commit()
        print("[OK] 已预置 0-9 共 10 个小队")


if __name__ == "__main__":
    ensure_database()
    create_tables()
    seed_talisman_chart()
    seed_squads()
    print("\n[完成] 数据库初始化结束。")
