"""轮次层级信息表：记录每个轮次每层的 Boss 名称与通关次数。

丢符统计页第二张表用到。UNIQUE(round_id, layer)。
"""
from sqlalchemy import Integer, String, Float, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class RoundLayerInfo(Base):
    __tablename__ = "round_layer_info"
    __table_args__ = (UniqueConstraint("round_id", "layer", name="uq_round_layer"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    round_id: Mapped[int] = mapped_column(Integer, ForeignKey("abyss_rounds.id", ondelete="CASCADE"), nullable=False, index=True)
    layer: Mapped[int] = mapped_column(Integer, nullable=False, comment="层数 56-75")
    boss_name: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="该层 Boss 名称")
    boss_attribute: Mapped[str | None] = mapped_column(
        String(32), nullable=True, comment="Boss 自身属性（默认正常），与轮次属性无关"
    )
    times: Mapped[float] = mapped_column(Float, default=0, nullable=False, comment="通关次数 0/1/1.5/2")
    remaining_hp: Mapped[float] = mapped_column(Float, default=0, nullable=False, comment="剩余血量（万），手动填写")
    boss_canonical: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="匹配后的规范 Boss 名")
    boss_match_type: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True, comment="high_cost/season/unknown")
    boss_match_score: Mapped[float | None] = mapped_column(Float, nullable=True, comment="0~1")
    boss_match_note: Mapped[str | None] = mapped_column(String(255), nullable=True)
