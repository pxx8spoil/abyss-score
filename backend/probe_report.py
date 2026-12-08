"""探测官方战报 xlsx 结构。"""
import re
import sys
from pathlib import Path

REPORT = r"C:\Users\庞仙仙\Desktop\2026-07-10_深渊战报(1).xlsx"

def try_openpyxl():
    try:
        from openpyxl import load_workbook
        wb = load_workbook(REPORT, read_only=True, data_only=True)
        print("Sheets:", wb.sheetnames)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        print(f"Total rows: {len(rows)}")
        for i, r in enumerate(rows[:6]):
            print(f"Row{i}: {r}")
        print("...")
        for i, r in enumerate(rows[-3:]):
            print(f"Tail: {r}")
        wb.close()
        return True
    except Exception as e:
        print(f"openpyxl failed: {type(e).__name__}: {e}")
        return False

if __name__ == "__main__":
    ok = try_openpyxl()
    print("openpyxl ok:", ok)
