from datetime import date
from pydantic import BaseModel, ConfigDict


class SeasonCreate(BaseModel):
    season_code: str
    start_date: date | None = None
    end_date: date | None = None
    is_active: bool = True


class SeasonOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    season_code: str
    start_date: date | None
    end_date: date | None
    is_active: bool
