"""清理测试数据 + 用队长填写表按小队填充 members。

流程：
1) 清空 abyss_results / talisman_loss / battle_reports / abyss_rounds / member_nicknames_log / members
2) 保留 squads(0-9) 和 talisman_damage_chart
3) 解析『深渊统计-副本.xlsx』，按 squad_no 分组创建 members
   - 队长表只有昵称无 UID，用临时 uid（1_900_000_001+），战报上传时通过昵称匹配回填真实 uid

运行：python fill_members.py
"""
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.database import engine, SessionLocal
from app.models.abyss_result import AbyssResult
from app.models.abyss_round import AbyssRound
from app.models.battle_report import BattleReport
from app.models.member import Member
from app.models.member_nickname_log import MemberNicknameLog
from app.models.squad import Squad
from app.models.talisman_loss import TalismanLoss
from app.services.loss_table_parser import parse_loss_table

LOSS_TABLE = r"C:\Users\庞仙仙\Desktop\深渊统计-副本.xlsx"
TEMP_UID_BASE = 1_900_000_000  # 临时 uid 起点，战报上传时回填真实 uid


def clean_all(db: Session) -> None:
    """清空测试数据，保留 squads 和 talisman_damage_chart。"""
    db.query(AbyssResult).delete(synchronize_session=False)
    db.query(TalismanLoss).delete(synchronize_session=False)
    db.query(BattleReport).delete(synchronize_session=False)
    db.query(MemberNicknameLog).delete(synchronize_session=False)
    db.query(AbyssRound).delete(synchronize_session=False)
    db.query(Member).delete(synchronize_session=False)
    db.commit()
    print("[OK] 已清空：abyss_results / talisman_loss / battle_reports / abyss_rounds / member_nicknames_log / members")


def fill_members_from_loss_table(db: Session) -> None:
    parsed = parse_loss_table(LOSS_TABLE)
    print(f"[INFO] 队长表标题：{parsed.title}")
    print(f"[INFO] 队长表日期：{parsed.round_date}")
    print(f"[INFO] 解析到 {len(parsed.rows)} 行")

    # 建 squad_no -> squad_id 映射
    squads = db.query(Squad).all()
    squad_by_no = {s.squad_no: s for s in squads}
    for no in range(10):
        if no not in squad_by_no:
            s = Squad(squad_no=no)
            db.add(s)
            db.flush()
            squad_by_no[no] = s

    # 按 (squad_no, member_seq) 去重，避免重复
    seen = set()
    created = 0
    skipped = 0
    counter = Counter()
    for i, row in enumerate(parsed.rows):
        nick = row.nickname.strip()
        if not nick:
            skipped += 1
            continue
        key = (row.squad_no, nick)
        if key in seen:
            skipped += 1
            continue
        seen.add(key)
        sq = squad_by_no.get(row.squad_no) if row.squad_no is not None else None
        m = Member(
            uid=TEMP_UID_BASE + i + 1,  # 临时 uid，战报上传时回填
            squad_id=sq.id if sq else None,
            seq_no=row.member_seq,
            current_nickname=nick,
        )
        db.add(m)
        created += 1
        counter[row.squad_no] += 1
    db.commit()

    print(f"[OK] 已创建 {created} 个成员，跳过 {skipped} 个")
    print("[INFO] 按小队分布：")
    for no in sorted(counter.keys(), key=lambda x: (x is None, x if x is not None else 0)):
        label = "未分配" if no is None else f"第{no}队"
        print(f"  {label}: {counter[no]}人")


if __name__ == "__main__":
    db = SessionLocal()
    try:
        clean_all(db)
        fill_members_from_loss_table(db)
        # 校验
        total = db.query(Member).count()
        print(f"\n[完成] members 表当前 {total} 人")
        # 抽样
        sample = db.query(Member, Squad.squad_no).outerjoin(Squad, Squad.id == Member.squad_id).order_by(Squad.squad_no, Member.seq_no).limit(5).all()
        print("[抽样] 前5条：")
        for m, sn in sample:
            print(f"  uid={m.uid} nick={m.current_nickname} squad={sn} seq={m.seq_no}")
    finally:
        db.close()
