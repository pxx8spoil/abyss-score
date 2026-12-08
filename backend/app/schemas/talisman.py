from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict


class TalismanLossIn(BaseModel):
    """队长填写的丢符层数（批量）。"""
    round_id: int
    items: list[dict] = Field(..., description="[{uid, lost_layer}]")

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "round_id": 1,
            "items": [
                {"uid": 200135529, "lost_layer": 60},
                {"uid": 200135530, "lost_layer": 0},
            ],
        }
    })


class TalismanLossOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    round_id: int
    uid: int
    lost_layer: int
    submitted_by: str | None
    submitted_at: datetime | None


class TalismanChartRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    layer: int
    hp: int
    talisman_damage: int
