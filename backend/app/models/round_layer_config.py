"""按轮次保存的层配置（Boss 血量 + 丢符伤害比例）。

同一层的血量/比例会按周变化：每轮可保存一份快照，只影响该轮成绩。
没有显式配置的轮次沿用同赛季上一轮的有效配置；赛季首轮回退到
talisman_damage_chart 的全局默认值。
"""
from sqlalchemy import Integer, BigInteger, Float, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class RoundLayerConfig(Base):
    __tablename__ = "round_layer_configs"
    __table_args__ = (UniqueConstraint("round_id", "layer", name="uq_round_layer_config"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    round_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("abyss_rounds.id", ondelete="CASCADE"), nullable=False, index=True
    )
    layer: Mapped[int] = mapped_column(Integer, nullable=False, comment="层数，0 表示未丢符")
    boss_hp: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="该轮该层 Boss 原始血量")
    damage_ratio: Mapped[float] = mapped_column(Float, nullable=False, comment="该轮丢符伤害比例，0.01=1%")
    talisman_damage: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="=boss_hp*damage_ratio")

    round: Mapped["AbyssRound"] = relationship("AbyssRound")
