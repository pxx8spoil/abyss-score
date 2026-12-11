"""应用配置。

安全策略：敏感项（数据库密码、管理端密码）一律从环境变量读取，禁止写入仓库。
本地开发可复制 `.env.example` 为 `.env` 填写真实值（`.env` 已被 .gitignore 忽略）。
"""
import os
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    """极简 .env 读取：KEY=VALUE，不覆盖已存在的环境变量。"""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


# backend/app/core/config.py -> 项目根目录
_load_dotenv(Path(__file__).resolve().parents[3] / ".env")


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


class Settings:
    DB_HOST: str = os.getenv("ABYSS_DB_HOST", "127.0.0.1")
    DB_PORT: int = int(os.getenv("ABYSS_DB_PORT", "3306"))
    DB_USER: str = os.getenv("ABYSS_DB_USER", "abyss")
    DB_PASSWORD: str = os.getenv("ABYSS_DB_PASSWORD", "")
    DB_NAME: str = os.getenv("ABYSS_DB_NAME", "abyss_score")

    # 决定每周后多少名标记为后15名（劝退预警用）
    BOTTOM_N: int = int(os.getenv("ABYSS_BOTTOM_N", "15"))

    # 高消耗层决策顺序：
    # prefer_talisman：默认，优先补符保持 1 次，符不够或时间不允许才改次数
    # prefer_attempts：可选回退，允许改打 1.5/2 次省符
    HIGH_COST_MODE: str = os.getenv("ABYSS_HIGH_COST_MODE", "prefer_talisman")

    # 深渊层数范围：0 表示未丢符，56..75 为深渊层（新增层时只改这里的上限）
    ABYSS_LAYER_MIN: int = int(os.getenv("ABYSS_LAYER_MIN", "56"))
    ABYSS_LAYER_MAX: int = int(os.getenv("ABYSS_LAYER_MAX", "75"))

    # 统计与推断的统一起始层：此层以下不再展示、不再参与合计，也不喂给 Agent。
    ABYSS_STATS_START_LAYER: int = int(os.getenv("ABYSS_STATS_START_LAYER", "60"))

    # 高消耗 Boss 满员单次伤害折减比例（0.3 = 降低 30%）
    ABYSS_AGENT_HIGH_COST_DISCOUNT: float = float(
        os.getenv("ABYSS_AGENT_HIGH_COST_DISCOUNT", "0.3")
    )

    # 启动时是否执行建表/补列；生产默认 false，上线前跑 python -m app.bootstrap_schema
    AUTO_MIGRATE: bool = _env_bool("ABYSS_AUTO_MIGRATE", False)

    # 管理端鉴权：HMAC token 签名密钥与有效期（只从环境变量读）
    AUTH_SECRET: str = os.getenv("ABYSS_AUTH_SECRET", "")
    TOKEN_TTL_SECONDS: int = int(os.getenv("ABYSS_TOKEN_TTL_SECONDS", "43200"))

    @property
    def agent_high_cost_discount(self) -> float:
        """折减比例限制在 0–0.95，避免配置错误导致伤害为 0 或负数。"""
        return min(max(float(self.ABYSS_AGENT_HIGH_COST_DISCOUNT), 0.0), 0.95)

    @property
    def database_url(self) -> str:
        return (
            f"mysql+pymysql://{self.DB_USER}:{self.DB_PASSWORD}"
            f"@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}?charset=utf8mb4"
        )

    @property
    def database_url_no_db(self) -> str:
        """不带库名的连接，用于首次建库。"""
        return (
            f"mysql+pymysql://{self.DB_USER}:{self.DB_PASSWORD}"
            f"@{self.DB_HOST}:{self.DB_PORT}/?charset=utf8mb4"
        )


settings = Settings()
