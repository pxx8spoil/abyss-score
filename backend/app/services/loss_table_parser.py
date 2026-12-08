"""队长填写的『深渊统计』xlsx 解析。

格式（实测 2025/10/03 表）：
- openpyxl 因 Fill 样式损坏失败，必须用 zipfile 直接解析 XML
- 标题在 M2，如 "魔女࿐ོ 深渊 2025/10/03"（含日期）
- 表头行 R1：B=序号 C=昵称 D=排名 E=丢符层数 F=空符写0 G=队伍编号
              H=序号 I=昵称 J=排名 K=丢符层数 L=空符写0
- 左半 B-G：5 个队，B 整数 0-4 是顺序，G 列标实际队伍编号 5-9
- 右半 H-L：5 个队，H 整数 5-9 是顺序索引，对应队伍 0-4（即 squad_no = H_int - 5）
- 每队 10 人，序号小数 .1/.2 ... .9 是队员序号

输出：[{nickname, lost_layer, squad_no, member_seq}]
日期从标题提取，用于匹配目标轮次。
"""
from __future__ import annotations

import io, re, zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date
from pathlib import Path

NS_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
DATE_RE = re.compile(r"(20\d{2})[/\-\.](\d{1,2})[/\-\.](\d{1,2})")


@dataclass
class LossRow:
    nickname: str
    lost_layer: int
    squad_no: int | None
    member_seq: int | None


@dataclass
class ParsedLossTable:
    title: str
    round_date: date | None
    rows: list[LossRow]


def parse_loss_table(file_path: str | Path) -> ParsedLossTable:
    return _parse(Path(file_path).read_bytes())


def parse_loss_table_bytes(data: bytes) -> ParsedLossTable:
    return _parse(data)


def _parse(data: bytes) -> ParsedLossTable:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        shared = _read_shared(zf)
        sheet_xml = zf.read("xl/worksheets/sheet1.xml")
    rows_raw = _sheet_to_rows(sheet_xml, shared)
    return _build(rows_raw)


def _read_shared(zf) -> list[str]:
    shared: list[str] = []
    tree = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    for si in tree.findall("m:si", ns):
        texts = [t.text or "" for t in si.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")]
        shared.append("".join(texts))
    return shared


def _col_idx(ref: str) -> int:
    m = re.match(r"([A-Z]+)", ref)
    if not m: return 0
    n = 0
    for ch in m.group(1): n = n * 26 + ord(ch) - 64
    return n - 1


def _sheet_to_rows(sheet_xml: bytes, shared: list[str]) -> list[list]:
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    tree = ET.fromstring(sheet_xml)
    sd = tree.find("m:sheetData", ns)
    out = []
    if sd is None: return out
    parsed = []
    max_col = 0
    for row in sd.findall("m:row", ns):
        cells = []
        for c in row.findall("m:c", ns):
            ci = _col_idx(c.get("r", "A"))
            t = c.get("t", "n")
            v = c.find("m:v", ns); isn = c.find("m:is", ns)
            val = ""
            if t == "s" and v is not None: val = shared[int(v.text)]
            elif t == "inlineStr" and isn is not None:
                val = "".join(x.text or "" for x in isn.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t"))
            elif v is not None: val = v.text
            cells.append((ci, val))
            if ci > max_col: max_col = ci
        parsed.append((int(row.get("r")), cells))
    parsed.sort(key=lambda x: x[0])
    for _, cells in parsed:
        arr = [""] * (max_col + 1)
        for ci, val in cells: arr[ci] = val
        out.append(arr)
    return out


def _build(rows: list[list]) -> ParsedLossTable:
    # 找标题（含"深渊"和日期）
    title = ""; round_date = None
    for r in rows[:5]:
        line = " ".join(x for x in r if x)
        if "深渊" in line:
            title = line
            m = DATE_RE.search(line)
            if m:
                round_date = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            break

    # 找表头行（含"丢符层数"）
    header_idx = -1
    for i, r in enumerate(rows[:10]):
        line = " ".join(x for x in r if x)
        if "丢符层数" in line:
            header_idx = i; break
    if header_idx < 0:
        raise ValueError("未找到表头行（丢符层数）")

    out: list[LossRow] = []
    # 左半当前队伍编号（G列前向填充）
    left_squad_no: int | None = None
    for r in rows[header_idx + 1:]:
        # 左半 B(1)=序号 C(2)=昵称 E(4)=丢符 G(6)=队伍编号
        b = r[1] if len(r) > 1 else ""
        c = r[2] if len(r) > 2 else ""
        e = r[4] if len(r) > 4 else ""
        g = r[6] if len(r) > 6 else ""
        # 右半 H(7)=序号 I(8)=昵称 K(10)=丢符
        h = r[7] if len(r) > 7 else ""
        i_nick = r[8] if len(r) > 8 else ""
        k = r[10] if len(r) > 10 else ""

        # 左半
        if g != "" and g != "队伍编号":
            try: left_squad_no = int(float(g))
            except: pass
        if c and c.strip():
            sq = left_squad_no
            seq = _parse_seq(b)
            out.append(LossRow(nickname=c.strip(), lost_layer=_to_int(e), squad_no=sq, member_seq=seq))

        # 右半：H 整数 5-9 映射队伍 0-4
        if i_nick and i_nick.strip():
            sq = None
            try:
                hint = int(float(h))
                # 右半 H=5..9 对应队伍 0..4
                if 5 <= hint <= 9: sq = hint - 5
                elif 0 <= hint <= 9: sq = hint
            except: pass
            seq = _parse_seq(h, base=5)
            out.append(LossRow(nickname=i_nick.strip(), lost_layer=_to_int(k), squad_no=sq, member_seq=seq))

    return ParsedLossTable(title=title, round_date=round_date, rows=out)


def _to_int(v) -> int:
    if v == "" or v is None: return 0
    try: return int(float(str(v).strip()))
    except: return 0


def _parse_seq(v, base=0) -> int | None:
    """解析序号小数部分为队员序号。B='0.1'→1, '1'→0；H='5.2'→2"""
    if v == "" or v is None: return None
    try:
        f = float(str(v).strip())
    except: return None
    frac = f - int(f)
    return int(round(frac * 10)) if frac > 0 else 0
