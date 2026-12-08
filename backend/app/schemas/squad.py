from pydantic import BaseModel, Field, ConfigDict


class SquadUpsert(BaseModel):
    squad_no: int = Field(..., ge=0, le=9)
    name: str | None = None


class SquadOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    squad_no: int
    name: str | None
