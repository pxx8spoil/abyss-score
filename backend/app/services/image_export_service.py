"""PIL 高清图片导出：小队管理表 + 深渊表。

布局统一：5 列 × 2 行 = 10 个小队卡片，每个卡片含标题栏 + 成员表格。
数据居中显示，2x 缩放保证高清，自动选择系统中文字体（Win 微软雅黑 / Linux Noto CJK）。
"""
from __future__ import annotations

import io
import os
from datetime import date

from PIL import Image, ImageDraw, ImageFont
from sqlalchemy.orm import Session

from app.models.member import Member
from app.models.squad import Squad
from app.services import query_service

# 跨平台字体候选（按优先级）：Windows 微软雅黑/黑体，Linux Noto CJK / 文泉驿
_FONT_REGULAR_CANDIDATES = [
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
]
_FONT_BOLD_CANDIDATES = [
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Bold.otf",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
]
# 回退字体（主字体不含的字符用）：家族名藏文装饰符 U+0FD0/U+0F7C、
# 昵称中常见的巴厘/孟加拉/老挝/泰/格鲁吉亚等花式文字及 ❤ 等符号。
# 候选列表按系统实际安装的字体动态构建。
def _build_fallback_fonts(bold: bool) -> list[str]:
    """收集系统中可用的回退字体（按优先级去重）。"""
    out: list[str] = []

    def add(p: str | None) -> None:
        if p and os.path.exists(p) and p not in out:
            out.append(p)

    if os.name == "nt":
        fd = "C:/Windows/Fonts"
        add(f"{fd}/seguisym.ttf")   # Segoe UI Symbol：❤ 等大量符号
        add(f"{fd}/NirmalaB.ttf" if bold else f"{fd}/Nirmala.ttf")  # 孟加拉等印度文种
        add(f"{fd}/LeelaUIb.ttf" if bold else f"{fd}/LeelawUI.ttf")  # 泰文/老挝文
        add(f"{fd}/himalaya.ttf")   # 藏文
        add(f"{fd}/segoeui.ttf")
        add(f"{fd}/arial.ttf")
        return out

    import glob
    nd = "/usr/share/fonts/truetype/noto"
    style = "Bold" if bold else "Regular"
    add(f"{nd}/NotoSans-{style}.ttf")
    add(f"{nd}/NotoSansSymbols2-Regular.ttf")  # 符号字族通常只有 Regular
    # 全量 Noto Sans 字族：巴厘文、孟加拉文、老挝文、泰文、格鲁吉亚文等
    for p in sorted(glob.glob(f"{nd}/NotoSans*-{style}.ttf")):
        name = os.path.basename(p)
        if "ColorEmoji" in name or "Display" in name or "Mono" in name:
            continue
        add(p)
    add(f"{nd}/NotoSerifTibetan-{style}.ttf")
    add(f"{nd}/NotoSansTibetan-{style}.ttf")
    add("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    return out


def _find_font(candidates: list[str]) -> str | None:
    for p in candidates:
        if os.path.exists(p):
            return p
    return None


FONT_REGULAR = _find_font(_FONT_REGULAR_CANDIDATES)
FONT_BOLD = _find_font(_FONT_BOLD_CANDIDATES) or FONT_REGULAR
_FALLBACK_REGULAR = _build_fallback_fonts(False)
_FALLBACK_BOLD = _build_fallback_fonts(True)

# PIL 字体对象缓存 (路径, 像素大小) -> FreeTypeFont
_pil_font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}
# fontTools 字符覆盖缓存 路径 -> set(codepoint)
_cmap_cache: dict[str, set] = {}


def _cmap(path: str) -> set:
    """读取字体支持的字符码位集合（用 fontTools 解析 cmap）。"""
    if path not in _cmap_cache:
        try:
            from fontTools.ttLib import TTFont
            tf = TTFont(path, fontNumber=0, lazy=True)
            _cmap_cache[path] = set(tf.getBestCmap().keys())
        except Exception:
            _cmap_cache[path] = set()
    return _cmap_cache[path]


def _pil_font(path: str, px: int) -> ImageFont.FreeTypeFont:
    key = (path, px)
    if key not in _pil_font_cache:
        _pil_font_cache[key] = ImageFont.truetype(path, px)
    return _pil_font_cache[key]


# 主字体典型汉字墨迹上下沿缓存 (路径, 物理px) -> (上沿, 下沿)
_cjk_ink_cache: dict[tuple[str, int], tuple[int, int]] = {}


def _cjk_ink_bounds(path: str, px: int) -> tuple[int, int]:
    """主字体典型汉字「永」相对绘制原点的墨迹上下沿，用于回退字形垂直居中。"""
    key = (path, px)
    if key not in _cjk_ink_cache:
        try:
            bb = _pil_font(path, px).getbbox("永")
            _cjk_ink_cache[key] = (bb[1], bb[3])
        except Exception:
            _cjk_ink_cache[key] = (int(px * 0.28), int(px * 0.84))
    return _cjk_ink_cache[key]


def _fallback_scale(path: str) -> float:
    """回退字形相对主字号的缩放比例（各字体字面大小差异较大）。"""
    n = path.lower()
    if "tibetan" in n or "himalaya" in n:
        return 0.72   # 藏文装饰符 ࿐ 字面又大又低，需明显缩小
    if "symbol" in n:
        return 0.82   # ❤ 等符号略缩
    return 0.9        # 巴厘/孟加拉/老挝/泰等花式文字接近正常字号


def _font_path_for(ch: str, bold: bool) -> str | None:
    """为单个字符挑选可用字体路径：主字体优先，其次回退字体。"""
    primary = FONT_BOLD if bold else FONT_REGULAR
    if primary is None:
        return None
    cp = ord(ch)
    if ch.isspace() or cp in _cmap(primary):
        return primary
    for p in (_FALLBACK_BOLD if bold else _FALLBACK_REGULAR):
        if cp in _cmap(p):
            return p
    return primary


def _char_layout(ch: str, bold: bool, px: int, next_ch: str | None):
    """计算单字符的 (字体对象, y方向修正, 前进宽度)。
    回退字体字形按比例缩小，并与主字体汉字墨迹垂直居中对齐。"""
    primary = FONT_BOLD if bold else FONT_REGULAR
    path = _font_path_for(ch, bold)
    if path is None:
        return None
    is_fb = path is not primary
    fpx = max(8, int(round(px * _fallback_scale(path)))) if is_fb else px
    f = _pil_font(path, fpx)
    adv = int(f.getlength(ch))
    dy = 0
    if is_fb and primary:
        try:
            bb = f.getbbox(ch)
            if bb and bb[3] > bb[1]:
                top, bot = _cjk_ink_bounds(primary, px)
                dy = (top + bot - bb[1] - bb[3]) // 2
        except Exception:
            dy = 0
        # 回退字符簇结束（下一个字符不是回退字符）时补 1 设计像素间隙
        nxt = _font_path_for(next_ch, bold) if next_ch is not None else None
        next_is_fb = (nxt is not primary) if nxt else False
        if not next_is_fb:
            adv += SCALE
    return f, dy, adv


def _mixed_width(text: str, size: int, bold: bool = False) -> int:
    """混合字体下文本总宽度（物理像素）。"""
    px = size * SCALE
    total = 0
    chars = list(text)
    for i, ch in enumerate(chars):
        layout = _char_layout(ch, bold, px, chars[i + 1] if i + 1 < len(chars) else None)
        if layout:
            total += layout[2]
    return total


def _draw_mixed_text(draw: ImageDraw.ImageDraw, x: int, y: int, text: str,
                     size: int, bold: bool, fill) -> int:
    """逐字符按可用字体绘制（藏文等回退字形自动缩放居中），返回文本总宽度。"""
    px = size * SCALE
    start = x
    chars = list(text)
    for i, ch in enumerate(chars):
        layout = _char_layout(ch, bold, px, chars[i + 1] if i + 1 < len(chars) else None)
        if layout is None:
            continue
        f, dy, adv = layout
        draw.text((x, y + dy), ch, font=f, fill=fill)
        x += adv
    return x - start


def _draw_centered(draw: ImageDraw.ImageDraw, text: str, cx: int, y: int,
                   size: int, bold: bool, fill):
    w = _mixed_width(text, size, bold)
    _draw_mixed_text(draw, cx - w // 2, y, text, size, bold, fill)


def _truncate_text(text: str, size: int, bold: bool, max_w: int) -> str:
    """如果文本超过 max_w 宽度则截断并加省略号。"""
    if _mixed_width(text, size, bold) <= max_w:
        return text
    ellipsis = "…"
    for i in range(len(text), 0, -1):
        t = text[:i] + ellipsis
        if _mixed_width(t, size, bold) <= max_w:
            return t
    return ellipsis

# 布局常量（1x 基准，实际渲染 ×SCALE）
SCALE = 2
CARD_W = 470
CARD_PAD = 12
HEADER_H = 36
ROW_H = 28
ROW_GAP = 10   # 每行队员之间空一行的间距
TITLE_H = 64
GAP_X = 12
GAP_Y = 36
MARGIN = 16
COLS = 5
ROWS = 2

# 配色
BG = (255, 255, 255)
CARD_BORDER = (210, 210, 210)
HEADER_BG = (48, 65, 86)        # 深蓝灰
HEADER_FG = (255, 255, 255)
TEXT = (48, 49, 51)             # 主文字
TEXT_LIGHT = (144, 147, 153)   # 辅助文字
ROW_ALT = (245, 247, 250)       # 隔行底色
COL_HEADER_BG = (231, 236, 243)
HIGHLIGHT_BG = (255, 230, 120)   # 本周新入/调队黄色高亮
BOTTOM15_BG = (253, 226, 226)    # 后15名浅红底
BOTTOM15_RED = (230, 61, 61)     # 后15名红色文字
GREEN = (103, 194, 58)
RED = (245, 108, 108)


def _draw_squad_card(
    draw: ImageDraw.ImageDraw,
    x: int, y: int, w: int,
    squad_label: str, subtitle: str,
    columns: list[tuple[str, int]],  # [(列标题, 列宽px)]
    rows: list[list[str]],           # [[每列文本]]
    row_colors: list[tuple | None] = None,  # 每行文字颜色（None=默认）
    row_is_captain: list[bool] | None = None,  # 每行是否队长
    title_size: int = 15,
    sub_size: int = 11,
    col_size: int = 11,
    cell_size: int = 12,
    cell_bold: bool = False,
    row_h_1x: int | None = None,
    row_gap_1x: int | None = None,
    highlight_rows: list[bool] | None = None,  # 每行是否黄色高亮（新入/调队）
    bottom_rows: list[bool] | None = None,  # 每行是否后15名（浅红底+红字加粗）
):
    """绘制一个小队卡片（x/y/w/列宽均为 SCALE 后的物理像素）。
    数据居中显示，长文本自动截断。返回卡片总高度（物理像素）。"""
    s = SCALE
    pad = CARD_PAD * s
    header_h = HEADER_H * s
    row_h = (row_h_1x or ROW_H) * s
    row_gap = (row_gap_1x if row_gap_1x is not None else ROW_GAP) * s
    row_count = len(rows)
    card_h = header_h + (row_count + 1) * row_h + row_count * row_gap + pad  # +1 for column header
    # 卡片边框
    draw.rectangle([x, y, x + w, y + card_h], outline=CARD_BORDER, width=s)
    # 标题栏
    draw.rectangle([x, y, x + w, y + header_h], fill=HEADER_BG)
    _draw_mixed_text(draw, x + pad, y + (HEADER_H - title_size) // 2 * s - 2 * s,
                     squad_label, title_size, True, HEADER_FG)
    sub_w = _mixed_width(subtitle, sub_size)
    _draw_mixed_text(draw, x + w - pad - sub_w, y + (HEADER_H - sub_size) // 2 * s - s,
                     subtitle, sub_size, False, HEADER_FG)
    # 列标题（居中）
    col_y = y + header_h
    draw.rectangle([x, col_y, x + w, col_y + row_h], fill=COL_HEADER_BG)
    cx = x + pad
    col_text_y = col_y + (row_h // s - col_size) // 2 * s - s
    for col_name, col_w in columns:
        tw = _mixed_width(col_name, col_size, True)
        _draw_mixed_text(draw, cx + (col_w - tw) // 2, col_text_y, col_name, col_size, True, TEXT)
        cx += col_w
    # 数据行（居中，长文本截断，行间空一行）
    cell_text_y_1x = (row_h // s - cell_size) // 2 - 1
    for i, row in enumerate(rows):
        ry = col_y + (i + 1) * row_h + i * row_gap
        is_cap = row_is_captain is not None and i < len(row_is_captain) and row_is_captain[i]
        is_hl = highlight_rows is not None and i < len(highlight_rows) and highlight_rows[i]
        is_b15 = bottom_rows is not None and i < len(bottom_rows) and bottom_rows[i]
        if is_hl:
            draw.rectangle([x, ry, x + w, ry + row_h], fill=HIGHLIGHT_BG)  # 黄色高亮优先
        elif is_b15:
            draw.rectangle([x, ry, x + w, ry + row_h], fill=BOTTOM15_BG)   # 后15名浅红底
        elif is_cap:
            draw.rectangle([x, ry, x + w, ry + row_h], fill=(255, 243, 224))  # 浅橙色（队长高亮）
        elif i % 2 == 1:
            draw.rectangle([x, ry, x + w, ry + row_h], fill=ROW_ALT)
        cx = x + pad
        colors = row_colors[i] if row_colors and i < len(row_colors) else None
        for j, (cell_text, (_, col_w)) in enumerate(zip(row, columns)):
            color = TEXT
            if colors and j < len(colors) and colors[j] is not None:
                color = colors[j]
            cell_is_bold = cell_bold
            if is_b15:
                color = BOTTOM15_RED   # 后15名整行红字
                cell_is_bold = True    # 并加粗
            # 截断过长文本
            display_text = _truncate_text(cell_text, cell_size, cell_is_bold, col_w - 4 * s)
            # 队长行第一列加 ★
            if is_cap and j == 0 and display_text and not display_text.startswith("★"):
                display_text = "★" + display_text
            tw = _mixed_width(display_text, cell_size, cell_is_bold)
            _draw_mixed_text(draw, cx + (col_w - tw) // 2, ry + cell_text_y_1x * s,
                             display_text, cell_size, cell_is_bold, color)
            cx += col_w
    return card_h


def _layout_size(max_rows: int) -> tuple[int, int, int]:
    """计算图片尺寸 (img_w, img_h, card_h)。"""
    max_rows = max(max_rows, 1)
    card_h = HEADER_H + (max_rows + 1) * ROW_H + max_rows * ROW_GAP + CARD_PAD
    img_w = COLS * CARD_W + (COLS + 1) * GAP_X + 2 * MARGIN
    img_h = TITLE_H + ROWS * card_h + (ROWS - 1) * GAP_Y + 2 * MARGIN + GAP_Y
    return img_w, img_h, card_h


def _card_pos(idx: int, card_h: int) -> tuple[int, int]:
    """计算第 idx 个卡片的 (x, y) 位置。"""
    col = idx % COLS
    row = idx // COLS
    x = MARGIN + col * (CARD_W + GAP_X)
    y = TITLE_H + GAP_Y + row * (card_h + GAP_Y) + MARGIN
    return x, y


def render_squad_table_image(db: Session, round_id: int | None = None) -> bytes:
    """小队管理表高清图片：10 队 × 成员（序号/昵称），不显示 UID。

    本周新入小队 / 调整小队的成员整行黄色高亮（数据来自周快照比对）。
    最新一轮按当前名单实时渲染，历史轮按该轮已保存快照冻结渲染。
    """
    from app.services import squad_roster_service

    data = squad_roster_service.get_export_roster(db, round_id)
    squad_members: dict[int, list[dict]] = data.get("squads", {})
    highlight_uids: set[int] = data.get("highlight_uids", set())

    # 小队表专属排版：行更高、字号更大、文字全部加粗
    sq_row_h = 34
    sq_row_gap = 6
    sq_title_h = 96
    title_sz, sub_sz, legend_sz = 26, 14, 13
    card_title_sz, card_sub_sz = 17, 12
    col_sz, cell_sz = 14, 14

    cols = [("序号", 56 * SCALE), ("昵称", 390 * SCALE)]  # 56+390=446, usable=470-24=446

    max_rows = max((len(ms) for ms in squad_members.values()), default=0)
    max_rows = max(max_rows, 1)
    card_h = HEADER_H + (max_rows + 1) * sq_row_h + max_rows * sq_row_gap + CARD_PAD
    img_w = COLS * CARD_W + (COLS + 1) * GAP_X + 2 * MARGIN
    img_h = sq_title_h + ROWS * card_h + (ROWS - 1) * GAP_Y + 2 * MARGIN + GAP_Y
    cx0 = img_w * SCALE // 2

    img = Image.new("RGB", (img_w * SCALE, img_h * SCALE), BG)
    draw = ImageDraw.Draw(img)

    title = "魔娜丽鲨࿐ོ 小队管理表"
    _draw_centered(draw, title, cx0, (MARGIN + 4) * SCALE, title_sz, True, TEXT)
    parts = []
    if data.get("round_date"):
        parts.append(str(data["round_date"]))
    if data.get("week_key"):
        parts.append(str(data["week_key"]))
    parts.append(f"共 {data.get('total', 0)} 人")
    _draw_centered(draw, "  ".join(parts), cx0, (MARGIN + 38) * SCALE, sub_sz, False, TEXT)
    legend = "黄色底纹 = 本周新入小队 / 调整小队的成员（新一周保存后自动取消）"
    _draw_centered(draw, legend, cx0, (MARGIN + 64) * SCALE, legend_sz, True, (180, 130, 0))

    squad_nos = sorted(squad_members.keys())
    for idx, sn in enumerate(squad_nos[:10]):
        col = idx % COLS
        row = idx // COLS
        x = MARGIN + col * (CARD_W + GAP_X)
        y = sq_title_h + GAP_Y + row * (card_h + GAP_Y) + MARGIN
        ms = squad_members[sn]
        rows_data = [[str(i + 1), m.get("nickname", "") or ""] for i, m in enumerate(ms)]
        capts = [bool(m.get("is_captain")) for m in ms]
        highs = [int(m.get("uid")) in highlight_uids for m in ms]
        _draw_squad_card(
            draw, x * SCALE, y * SCALE, CARD_W * SCALE,
            f"第{sn}队", f"{len(ms)} 人", cols, rows_data,
            row_is_captain=capts,
            title_size=card_title_sz, sub_size=card_sub_sz,
            col_size=col_sz, cell_size=cell_sz, cell_bold=True,
            row_h_1x=sq_row_h, row_gap_1x=sq_row_gap,
            highlight_rows=highs,
        )

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def render_abyss_table_image(db: Session, round_id: int, public: bool = True) -> bytes:
    """深渊表高清图片：10 队分块（名次/原名次/昵称/去符伤害/波动）。

    public=True 隐藏丢符细节（给队员看）。
    """
    table = query_service.get_abyss_table(db, round_id, public=public)
    round_date = table.get("round_date") or ""
    week_key = table.get("week_key") or ""

    cols = [("名次", 50 * SCALE), ("原", 40 * SCALE), ("昵称", 186 * SCALE),
            ("去符伤害", 120 * SCALE), ("波动", 50 * SCALE)]  # sum=446 exact fit

    max_rows = max((len(sq["members"]) for sq in table["squads"]), default=0)
    img_w, img_h, card_h = _layout_size(max_rows)
    cx0 = img_w * SCALE // 2

    img = Image.new("RGB", (img_w * SCALE, img_h * SCALE), BG)
    draw = ImageDraw.Draw(img)

    title = "魔娜丽鲨࿐ོ 深渊表"
    _draw_centered(draw, title, cx0, (MARGIN + 10) * SCALE, 22, True, TEXT)
    # 副标题 + 图例（红色＝后15名）同行居中
    sub = f"{round_date}  {week_key}"
    legend = "红色＝后15名"
    sub_w = _mixed_width(sub, 12, False)
    leg_w = _mixed_width(legend, 12, True)
    gap = 24 * SCALE
    start_x = cx0 - (sub_w + gap + leg_w) // 2
    sub_y = (MARGIN + 40) * SCALE
    _draw_mixed_text(draw, start_x, sub_y, sub, 12, False, TEXT_LIGHT)
    _draw_mixed_text(draw, start_x + sub_w + gap, sub_y, legend, 12, True, BOTTOM15_RED)

    squads = [sq for sq in table["squads"] if sq["squad_no"] is not None][:10]
    for idx, sq in enumerate(squads):
        x, y = _card_pos(idx, card_h)
        sn = sq["squad_no"]
        members = sq["members"]
        subtitle = f"平均排名 {sq['avg_rank']} · {len(members)}人"
        rows_data = []
        row_colors = []
        bottom_flags = []
        cap_flags = []
        for m in members:
            # 队长在后15不标红（与普通队员一样显示）
            is_b15 = bool(m.get("red_bottom15"))
            is_cap = bool(m.get("is_captain"))
            bottom_flags.append(is_b15)
            cap_flags.append(is_cap)
            delta = m.get("rank_delta", 0) or 0
            if delta > 0:
                delta_str = f"+{delta}"
                delta_color = GREEN
            elif delta < 0:
                delta_str = str(delta)
                delta_color = RED
            else:
                delta_str = "—"
                delta_color = TEXT_LIGHT
            net_dmg = m.get("net_damage", 0) or 0
            rows_data.append([
                str(m.get("net_rank", "")),
                str(m.get("raw_rank", "")),
                m.get("nickname", "") or "",
                f"{net_dmg:,}",
                delta_str,
            ])
            # 后15名整行红色由 bottom_rows 统一处理；否则仅波动列按涨跌着色
            row_colors.append([None, None, None, None, None if is_b15 else delta_color])
        _draw_squad_card(draw, x * SCALE, y * SCALE, CARD_W * SCALE,
                         f"第{sn}队", subtitle, cols, rows_data, row_colors,
                         row_is_captain=cap_flags, bottom_rows=bottom_flags)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# ===== 丢符统计图片导出 =====
def render_loss_stats_image(db: Session, round_id: int) -> bytes:
    """丢符统计两张表高清 PNG。

    表1：小队 0-9 × 层数（统一起始层，默认 60 起）+ 空列，含合计行。
    表2：层数/血量/Boss/次数/丢符数，含合计行。
    两表之间显示深渊属性（加大加粗）。
    """
    from app.services import loss_stats_service

    matrix = loss_stats_service.get_loss_matrix(db, round_id)
    info = loss_stats_service.get_layer_info(db, round_id)

    s = SCALE
    margin = 28 * s
    col_w = 66 * s        # 层数列宽
    squad_col_w = 92 * s  # 小队名列宽
    zero_col_w = 66 * s
    row_h = 42 * s
    header_h = 46 * s

    # 字号（加大加粗）
    SZ_TITLE = 26
    SZ_SECTION = 20   # 两表之间“属性”标题
    SZ_HEAD = 16
    SZ_CELL = 16

    layers = matrix["layers"]
    n_layers = len(layers)
    table1_w = squad_col_w + n_layers * col_w + zero_col_w

    # 表2列宽
    t2_cols = [90, 100, 230, 90, 100, 110, 115, 115]
    t2_col_w = [w * s for w in t2_cols]
    table2_w = sum(t2_col_w)

    GRID = (202, 205, 212)
    HEAD_BG = (255, 235, 130)
    ROW_ALT_PINK = (252, 231, 243)
    TOTAL_BG = (255, 214, 214)
    RED = (230, 67, 67)

    img_w = max(table1_w, table2_w) + 2 * margin
    # 表1：2行表头 + 10小队 + 1合计
    table1_rows = 2 + len(matrix["squads"]) + 1
    table1_h = table1_rows * row_h
    # 中间属性区
    section_h = 70 * s
    # 表2：1表头 + 20层 + 1合计
    table2_rows = 1 + len(info["rows"]) + 1
    table2_h = table2_rows * row_h

    title_h = 78 * s
    gap = 20 * s
    img_h = margin + title_h + table1_h + gap + section_h + table2_h + margin

    img = Image.new("RGB", (img_w, img_h), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    def text_y(top: int, h: int, size: int) -> int:
        """单元格内文字垂直居中的 y 坐标。"""
        return top + int((h / s - size) / 2 - 1) * s

    # ===== 主标题 =====
    cx = img_w // 2
    _draw_centered(draw, f"魔娜丽鲨࿐ོ 丢符统计  {info['round_date']} ({info['week_key']})",
                   cx, margin + 14 * s, SZ_TITLE, True, TEXT)

    boss_map = {r["layer"]: (r["boss_name"] or "") for r in info["rows"]}

    # ===================================================================
    # 表1
    # ===================================================================
    x0 = margin
    y = margin + title_h
    col_xs = [x0]
    xx = x0 + squad_col_w
    col_xs.append(xx)
    for _ in layers:
        xx += col_w
        col_xs.append(xx)
    col_xs.append(xx + zero_col_w)  # 右边
    table1_right = x0 + table1_w

    # 背景：表头两行黄
    draw.rectangle([x0, y, table1_right, y + 2 * header_h], fill=HEAD_BG)
    # 数据行底色
    ry = y + 2 * header_h
    for idx in range(len(matrix["squads"])):
        if idx % 2 == 0:
            draw.rectangle([x0, ry, table1_right, ry + row_h], fill=ROW_ALT_PINK)
        ry += row_h
    # 合计行
    draw.rectangle([x0, ry, table1_right, ry + row_h], fill=TOTAL_BG)
    table1_bottom = ry + row_h

    # 表头文字：第1行 Boss / 小队 / 空；第2行层数
    # “小队”“空”纵向跨两行
    _draw_centered(draw, "小队", x0 + squad_col_w // 2,
                   y + int((2 * header_h / s - SZ_HEAD) / 2 - 1) * s, SZ_HEAD, True, TEXT)
    _draw_centered(draw, "空", table1_right - zero_col_w // 2,
                   y + int((2 * header_h / s - SZ_HEAD) / 2 - 1) * s, SZ_HEAD, True, TEXT)
    for i, l in enumerate(layers):
        ccx = x0 + squad_col_w + i * col_w + col_w // 2
        _draw_centered(draw, boss_map.get(l, ""), ccx, text_y(y, header_h, SZ_HEAD), SZ_HEAD, True, TEXT)
        _draw_centered(draw, str(l), ccx, y + header_h + text_y(0, header_h, SZ_HEAD), SZ_HEAD, True, TEXT)

    # 数据文字
    ry = y + 2 * header_h
    for sq in matrix["squads"]:
        c = sq["counts"]
        _draw_centered(draw, f"第{sq['squad_no']}队", x0 + squad_col_w // 2,
                       text_y(ry, row_h, SZ_CELL), SZ_CELL, True, TEXT)
        for i, l in enumerate(layers):
            val = c[str(l)]
            ccx = x0 + squad_col_w + i * col_w + col_w // 2
            color = RED if val > 0 else (192, 196, 204)
            _draw_centered(draw, str(val), ccx, text_y(ry, row_h, SZ_CELL), SZ_CELL, val > 0, color)
        _draw_centered(draw, str(c["zero"]), table1_right - zero_col_w // 2,
                       text_y(ry, row_h, SZ_CELL), SZ_CELL, True, TEXT)
        ry += row_h

    # 合计文字
    totals = matrix["totals"]
    _draw_centered(draw, "合计", x0 + squad_col_w // 2,
                   text_y(ry, row_h, SZ_CELL), SZ_CELL, True, TEXT)
    for i, l in enumerate(layers):
        val = totals[str(l)]
        ccx = x0 + squad_col_w + i * col_w + col_w // 2
        _draw_centered(draw, str(val), ccx, text_y(ry, row_h, SZ_CELL), SZ_CELL, True,
                       RED if val > 0 else TEXT)
    _draw_centered(draw, str(totals["zero"]), table1_right - zero_col_w // 2,
                   text_y(ry, row_h, SZ_CELL), SZ_CELL, True, TEXT)

    # 统一网格线（表1）
    # 水平线：表头与数据分隔（小队/空列为跨行合并，不在其中间画线）+ 每行
    draw.line([x0 + squad_col_w, y + header_h, table1_right - zero_col_w, y + header_h], fill=GRID, width=s)
    draw.line([x0, y + 2 * header_h, table1_right, y + 2 * header_h], fill=GRID, width=s)
    hy = y + 2 * header_h
    for _ in range(len(matrix["squads"]) + 1):
        hy += row_h
        draw.line([x0, hy, table1_right, hy], fill=GRID, width=s)
    # 垂直线
    for gx in col_xs:
        draw.line([gx, y, gx, table1_bottom], fill=GRID, width=s)
    # 外边框
    draw.rectangle([x0, y, table1_right, table1_bottom], outline=(120, 124, 132), width=2 * s)

    # ===================================================================
    # 中间：深渊属性（加大加粗）
    # ===================================================================
    sy = table1_bottom + gap
    element_txt = f"属性：{info['element']}" if info.get("element") else "属性：未填写"
    _draw_centered(draw, element_txt, cx, sy + int((section_h / s - SZ_SECTION) / 2 - 1) * s,
                   SZ_SECTION, True, TEXT)

    # ===================================================================
    # 表2
    # ===================================================================
    y2 = sy + section_h
    t2_xs = [x0]
    for w in t2_col_w:
        t2_xs.append(t2_xs[-1] + w)
    t2_right = t2_xs[-1]

    # 背景
    draw.rectangle([x0, y2, t2_right, y2 + header_h], fill=HEAD_BG)
    ry = y2 + header_h
    for idx in range(len(info["rows"])):
        if idx % 2 == 0:
            draw.rectangle([x0, ry, t2_right, ry + row_h], fill=ROW_ALT_PINK)
        ry += row_h
    draw.rectangle([x0, ry, t2_right, ry + row_h], fill=TOTAL_BG)
    t2_bottom = ry + row_h

    # 表头
    headers = ["层数", "血量", "Boss", "属性", "次数", "丢符数", "剩余血量", "人均血量"]
    for h, w, gx in zip(headers, t2_col_w, t2_xs):
        _draw_centered(draw, h, gx + w // 2, text_y(y2, header_h, SZ_HEAD), SZ_HEAD, True, TEXT)

    # 数据
    def _fmt_num(v):
        return str(int(v)) if float(v or 0).is_integer() else str(round(float(v or 0), 1))

    ry = y2 + header_h
    for r in info["rows"]:
        times = r["times"]
        times_str = str(int(times)) if float(times).is_integer() else str(times)
        cells = [str(r["layer"]), str(r["hp"]), r["boss_name"] or "", r.get("boss_attribute") or "",
                 times_str, str(r["lost_count"]),
                 _fmt_num(r.get("remaining_hp", 0)), _fmt_num(r.get("avg_hp", 0))]
        for j, (txt, w, gx) in enumerate(zip(cells, t2_col_w, t2_xs)):
            color = RED if j == 5 and r["lost_count"] > 0 else TEXT
            bold = j == 5 and r["lost_count"] > 0
            _draw_centered(draw, txt, gx + w // 2, text_y(ry, row_h, SZ_CELL), SZ_CELL, bold, color)
        ry += row_h

    # 合计
    total_cells = ["合计", "", "", "", "", str(info["total_lost"]), "", ""]
    for txt, w, gx in zip(total_cells, t2_col_w, t2_xs):
        _draw_centered(draw, txt, gx + w // 2, text_y(ry, row_h, SZ_CELL), SZ_CELL, True,
                       RED if txt == str(info["total_lost"]) else TEXT)

    # 统一网格线（表2）
    hy = y2 + header_h
    for _ in range(len(info["rows"]) + 1):
        hy += row_h
        draw.line([x0, hy, t2_right, hy], fill=GRID, width=s)
    for gx in t2_xs:
        draw.line([gx, y2, gx, t2_bottom], fill=GRID, width=s)
    draw.rectangle([x0, y2, t2_right, t2_bottom], outline=(120, 124, 132), width=2 * s)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
