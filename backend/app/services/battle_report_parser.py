"""官方深渊战报 xlsx 解析。

格式（实测）：
- 单 Sheet 名 "深渊战报"
- Row0: 标题，如 "魔娜丽鲨࿐ོ 深渊 2026/07/10"（日期在标题里）
- Row1: 空
- Row2: 表头 "名次 | 昵称（UID：） | 伤害 | 挑战次数"
- Row3..: 数据，单元格均为字符串

策略：优先 openpyxl（实测可用，仅样式警告）；失败则用 zipfile 直接解析 XML。
"""
from __future__ import annotations

import io
import re
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date
from pathlib import Path

NS = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}

# 中文全角/半角括号 + UID 数字
UID_RE = re.compile(r"[（(]\s*(\d{6,12})\s*[)）]")
# 标题里的日期 yyyy/mm/dd 或 yyyy-mm-dd
DATE_RE = re.compile(r"(20\d{2})[/\-\.](\d{1,2})[/\-\.](\d{1,2})")


@dataclass
class BattleRow:
    raw_rank: int
    uid: int
    nickname: str
    raw_damage: int
    challenge_count: int | None


@dataclass
class ParsedReport:
    title: str
    round_date: date
    rows: list[BattleRow]
    sheet_name: str


def parse_report(file_path: str | Path) -> ParsedReport:
    """主入口：解析官方战报 xlsx。"""
    file_path = Path(file_path)
    data = file_path.read_bytes()
    return parse_report_bytes(data)


def parse_report_bytes(data: bytes) -> ParsedReport:
    try:
        return _parse_with_openpyxl(data)
    except Exception as e:
        # 备用方案：zipfile 直接解析
        return _parse_with_zipfile(data, fallback_error=str(e))


def _parse_with_openpyxl(data: bytes) -> ParsedReport:
    import warnings
    warnings.filterwarnings("ignore", category=UserWarning)
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    ws = wb.active
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    sheet_name = ws.title
    wb.close()
    return _build_from_rows(rows, sheet_name)


def _parse_with_zipfile(data: bytes, fallback_error: str = "") -> ParsedReport:
    """直接解析 xlsx 的 XML，容错样式损坏。"""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        # 读 sharedStrings
        shared: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            tree = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in tree.findall("main:si", NS):
                # 拼接所有 t 节点文本
                texts = [t.text or "" for t in si.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")]
                shared.append("".join(texts))
        # 读 sheet1
        sheet_xml = zf.read("xl/worksheets/sheet1.xml")
    rows = _sheet_xml_to_rows(sheet_xml, shared)
    return _build_from_rows(rows, sheet_name="深渊战报")


def _col_to_idx(col_str: str) -> int:
    n = 0
    for ch in col_str:
        n = n * 26 + (ord(ch) - ord("A") + 1)
    return n - 1


def _sheet_xml_to_rows(sheet_xml: bytes, shared: list[str]) -> list[list]:
    """把 sheet XML 解析成二维数组（字符串为主）。"""
    tree = ET.fromstring(sheet_xml)
    sheet_data = tree.find("main:sheetData", NS)
    rows: list[list] = []
    if sheet_data is None:
        return rows
    max_col = 0
    parsed_rows: list[tuple[int, list[tuple[int, str]]]] = []
    for row in sheet_data.findall("main:row", NS):
        row_num = int(row.get("r"))
        cells: list[tuple[int, str]] = []
        for c in row.findall("main:c", NS):
            ref = c.get("r", "")
            col_letters = re.match(r"([A-Z]+)", ref).group(1) if re.match(r"[A-Z]+", ref) else "A"
            col_idx = _col_to_idx(col_letters)
            t = c.get("t", "n")
            v_node = c.find("main:v", NS)
            is_node = c.find("main:is", NS)
            val = ""
            if t == "s" and v_node is not None:
                val = shared[int(v_node.text)]
            elif t == "inlineStr" and is_node is not None:
                texts = [tt.text or "" for tt in is_node.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")]
                val = "".join(texts)
            elif v_node is not None:
                val = v_node.text or ""
            cells.append((col_idx, val))
            if col_idx > max_col:
                max_col = col_idx
        parsed_rows.append((row_num, cells))

    # 按行号排序，补齐空列
    parsed_rows.sort(key=lambda x: x[0])
    for row_num, cells in parsed_rows:
        row_arr = [None] * (max_col + 1)
        for col_idx, val in cells:
            row_arr[col_idx] = val
        rows.append(row_arr)
    return rows


def _build_from_rows(rows: list[list], sheet_name: str) -> ParsedReport:
    # 找标题行：含"深渊"和日期
    title = ""
    round_date: date | None = None
    header_idx = -1
    for i, r in enumerate(rows[:10]):
        line = " ".join(str(x) for x in r if x is not None)
        if not title and "深渊" in line:
            title = line
            m = DATE_RE.search(line)
            if m:
                y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
                round_date = date(y, mo, d)
        if "名次" in line and ("UID" in line or "uid" in line.lower()):
            header_idx = i
            break

    if header_idx < 0:
        raise ValueError("未找到表头行（名次 | 昵称（UID：）| 伤害 | 挑战次数）")
    if round_date is None:
        raise ValueError("未在标题中解析到日期，请检查标题格式")

    parsed: list[BattleRow] = []
    for r in rows[header_idx + 1:]:
        # 跳过空行
        if not r or all(x is None or str(x).strip() == "" for x in r):
            continue
        # 第1列名次必须可转 int
        rank_cell = r[0] if len(r) > 0 else None
        name_cell = r[1] if len(r) > 1 else None
        dmg_cell = r[2] if len(r) > 2 else None
        chl_cell = r[3] if len(r) > 3 else None
        if rank_cell is None:
            continue
        try:
            raw_rank = int(str(rank_cell).strip())
        except (ValueError, TypeError):
            continue
        if name_cell is None:
            continue
        name_str = str(name_cell).strip()
        m = UID_RE.search(name_str)
        if not m:
            # 无 UID，跳过（或可记录）
            continue
        uid = int(m.group(1))
        nickname = UID_RE.sub("", name_str).strip()
        try:
            raw_damage = int(str(dmg_cell).strip().replace(",", "")) if dmg_cell is not None else 0
        except ValueError:
            raw_damage = 0
        try:
            challenge_count = int(str(chl_cell).strip()) if chl_cell is not None else None
        except ValueError:
            challenge_count = None
        parsed.append(BattleRow(
            raw_rank=raw_rank,
            uid=uid,
            nickname=nickname,
            raw_damage=raw_damage,
            challenge_count=challenge_count,
        ))

    if not parsed:
        raise ValueError("未解析到任何战报数据行")
    return ParsedReport(title=title, round_date=round_date, rows=parsed, sheet_name=sheet_name)
