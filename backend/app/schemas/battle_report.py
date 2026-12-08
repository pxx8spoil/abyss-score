from pydantic import BaseModel, ConfigDict


class BattleReportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    round_id: int
    uid: int
    nickname_snapshot: str
    raw_rank: int
    raw_damage: int
    challenge_count: int | None
    nickname_mismatch: bool


class BattleReportUploadResult(BaseModel):
    """战报上传后返回。"""
    round_id: int
    round_date: str
    week_key: str
    total_rows: int
    matched_members: int
    new_members_auto_created: int
    nickname_mismatches: int
    unassigned_uids: list[int] = []
    mismatches_detail: list[dict] = []
