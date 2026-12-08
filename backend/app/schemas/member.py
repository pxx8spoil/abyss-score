from pydantic import BaseModel, Field, ConfigDict


class MemberCreate(BaseModel):
    uid: int
    squad_id: int | None = None
    seq_no: int | None = Field(default=None, ge=0, le=9)
    current_nickname: str


class MemberUpdate(BaseModel):
    squad_id: int | None = None
    seq_no: int | None = Field(default=None, ge=0, le=9)
    current_nickname: str | None = None


class MemberImport(BaseModel):
    """管理批量导入成员（按小队）。"""
    squad_no: int = Field(..., ge=0, le=9)
    members: list[MemberCreate]


class MemberOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    uid: int
    squad_id: int | None
    squad_no: int | None = None
    seq_no: int | None
    current_nickname: str
