"""端到端测试：上传战报→计算→查询→队长填丢符→重算→公开查询。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)

REPORT = r"C:\Users\庞仙仙\Desktop\2026-07-10_深渊战报(1).xlsx"


def main():
    print("=== 1. 上传战报 ===")
    with open(REPORT, "rb") as f:
        r = client.post(
            "/api/admin/battle-reports/upload",
            files={"file": ("2026-07-10_深渊战报.xlsx", f, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
    print("status:", r.status_code)
    if r.status_code != 200:
        print("FAIL:", r.text[:2000])
        return
    res = r.json()
    print("round_id:", res["round_id"])
    print("round_date:", res["round_date"])
    print("week_key:", res["week_key"])
    print("total_rows:", res["total_rows"])
    print("matched_members:", res["matched_members"])
    print("new_members_auto_created:", res["new_members_auto_created"])
    print("nickname_mismatches:", res["nickname_mismatches"])
    print("computed_results:", res["computed_results"])
    print("unassigned_uids (前5):", res["unassigned_uids"][:5])
    round_id = res["round_id"]

    print("\n=== 2. 完整成绩（前5名）===")
    r = client.get(f"/api/admin/results/full?round_id={round_id}")
    full = r.json()
    print("total:", len(full))
    for m in full[:5]:
        print(f"  net_rank={m['net_rank']} raw_rank={m['raw_rank']} uid={m['uid']} nick={m['nickname']} squad={m['squad_no']} raw_dmg={m['raw_damage']} lost={m['lost_layer']} td={m['talisman_damage']} net={m['net_damage']} delta={m['rank_delta']} b15={m['is_bottom15']}")

    print("\n=== 3. 后15名标记检查 ===")
    bottom = [m for m in full if m["is_bottom15"]]
    print("bottom15 count:", len(bottom))
    print("后15名 net_rank 范围:", bottom[-1]["net_rank"], "~", bottom[0]["net_rank"])

    print("\n=== 4. 深渊表（管理版）===")
    r = client.get(f"/api/admin/results/abyss-table?round_id={round_id}")
    table = r.json()
    print("round:", table["round_date"], table["week_key"])
    print("squads count:", len(table["squads"]))
    for sq in table["squads"][:3]:
        label = "未分配" if sq["squad_no"] is None else f"第{sq['squad_no']}队"
        print(f"  {label}: {sq['member_count']}人 avg_rank={sq['avg_rank']} b15={sq['bottom15_count']}")

    print("\n=== 5. 队长填丢符（给前2名设 lost_layer=60）===")
    top2 = full[:2]
    items = [{"uid": m["uid"], "lost_layer": 60} for m in top2]
    r = client.post("/api/admin/talisman-loss", json={
        "round_id": round_id, "squad_no": top2[0]["squad_no"], "items": items,
        "submitted_by": "test_captain"
    })
    print("status:", r.status_code)
    if r.status_code == 200:
        print("upserted:", r.json()["upserted"])
        print("skipped:", r.json()["skipped"])
    else:
        print("FAIL:", r.text[:500])

    print("\n=== 6. 重算后完整成绩（前3名）===")
    r = client.get(f"/api/admin/results/full?round_id={round_id}")
    full2 = r.json()
    for m in full2[:3]:
        print(f"  net_rank={m['net_rank']} raw_rank={m['raw_rank']} uid={m['uid']} nick={m['nickname']} raw={m['raw_damage']} lost={m['lost_layer']} td={m['talisman_damage']} net={m['net_damage']} delta={m['rank_delta']}")

    print("\n=== 7. 公开成绩（验证无 lost_layer/talisman_damage 字段）===")
    r = client.get(f"/api/member/results/public?round_id={round_id}")
    pub = r.json()
    print("total:", len(pub))
    print("第1条 keys:", list(pub[0].keys()))
    assert "lost_layer" not in pub[0], "公开版不应含 lost_layer"
    assert "talisman_damage" not in pub[0], "公开版不应含 talisman_damage"
    print("[OK] 公开版隐藏丢符细节")

    print("\n=== 8. 个人历史成绩 ===")
    uid0 = full[0]["uid"]
    r = client.get(f"/api/member/personal?uid={uid0}")
    print("status:", r.status_code)
    if r.status_code == 200:
        ph = r.json()
        print(f"uid={uid0} 历史记录数: {len(ph)}")
        if ph:
            print("  最近:", ph[0])

    print("\n=== 9. 后15名劝退预警 ===")
    r = client.get(f"/api/admin/results/bottom15")
    b15 = r.json()
    print("预警人数:", len(b15))
    for s in b15[:5]:
        print(f"  uid={s['uid']} nick={s['nickname']} squad={s['squad_no']} b15_count={s['bottom15_count']} total={s['total_rounds']}")

    print("\n=== 10. 导出 CSV ===")
    r = client.get(f"/api/admin/export/abyss-table?round_id={round_id}")
    print("status:", r.status_code, "content-type:", r.headers.get("content-type"))
    print("csv size:", len(r.content))

    print("\n[完成] 端到端测试通过。")


if __name__ == "__main__":
    main()
