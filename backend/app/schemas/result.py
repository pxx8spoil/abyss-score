"""成绩结果 schemas。

分两套：
- ResultFullOut: admin/队长端，含丢符层数、符伤害
- ResultPublicOut: 队员端，隐藏丢符层数与符伤害
"""
from pydantic import BaseModel, ConfigDict


class ResultFullOut(BaseModel):
    """完整版（管理/队长）。"""
    model_config = ConfigDict(from_attributes=True)
    uid: int
    nickname: str
    squad_no: int | None
    raw_rank: int
    raw_damage: int
    lost_layer: int
    talisman_damage: int
    net_damage: int
    net_rank: int
    rank_delta: int  # 正=进步，负=退步
    is_bottom15: bool


class ResultPublicOut(BaseModel):
    """队员端公开版（隐藏丢符细节）。"""
    model_config = ConfigDict(from_attributes=True)
    uid: int
    nickname: str
    squad_no: int | None
    raw_rank: int
    raw_damage: int
    net_damage: int
    net_rank: int
    rank_delta: int  # 正=进步，负=退步


class SquadStat(BaseModel):
    """小队平均排名统计。"""
    squad_no: int | None
    avg_rank: float
    member_count: int
    bottom15_count: int = 0


class AbyssTableOut(BaseModel):
    """深渊表（按小队分块展示）。"""
    round_id: int
    round_date: str
    week_key: str
    squads: list[dict]
    """每个 dict: {squad_no, members: [ResultPublicOut], avg_rank}"""


class Bottom15Stat(BaseModel):
    """后15名劝退预警统计（管理可见）。"""
    uid: int
    nickname: str
    squad_no: int | None
    bottom15_count: int
    bottom15_rounds: list[str]
    total_rounds: int
