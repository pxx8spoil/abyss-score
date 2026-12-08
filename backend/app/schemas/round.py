from datetime import date
from pydantic import BaseModel, ConfigDict


class RoundCreate(BaseModel):
    season_id: int
    round_date: date
    week_key: str
    title: str | None = None


class RoundOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    season_id: int
    round_date: date
    week_key: str
    title: str | None
