"""每层符伤害对照表（layer 为主键）。

数据来自 talisman_chart.csv，0 层 = 0 伤害。
damage_ratio 默认 0.014（即 1.4%），可由管理员修改；
talisman_damage = boss_hp * damage_ratio（自动重算）。
"""
from sqlalchemy import Integer, BigInteger, Float
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class TalismanDamageChart(Base):
    __tablename__ = "talisman_damage_chart"

    layer: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False, comment="层数，0 表示未丢符")
    hp: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="该层怪物原始血量")
    talisman_damage: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="该层符伤害（=hp*damage_ratio，自动重算）")
    damage_ratio: Mapped[float] = mapped_column(Float, default=0.014, nullable=False, comment="伤害比例小数，0.014=1.4%")
