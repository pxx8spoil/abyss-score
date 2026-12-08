"""家族花名册 xlsx 解析。

格式（实测 魔娜丽鲨࿐ོ家族成员.xlsx）：
- Sheet 名：家族成员
- 表头：UID | 昵称 | 成员加入时间
- 100 行数据，openpyxl 可直接读

输出：[{uid, nickname, join_time}]
"""
from __future__ import annotations

import io
from dataclasses import dataclass

import openpyxl


@dataclass
class RosterEntry:
    uid: int
    nickname: str
    join_time: str | None


def parse_roster_bytes(data: bytes) -> list[RosterEntry]:
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    ws = wb.active
    out: list[RosterEntry] = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        if not row or row[0] in (None, ""):
            continue
        try:
            uid = int(row[0])
        except (TypeError, ValueError):
            continue
        nickname = str(row[1] or "").strip()
        join_time = None
        if len(row) > 2 and row[2] not in (None, ""):
            join_time = str(row[2])[:16]
        out.append(RosterEntry(uid=uid, nickname=nickname, join_time=join_time))
    return out
