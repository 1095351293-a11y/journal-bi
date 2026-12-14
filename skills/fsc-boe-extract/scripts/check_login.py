#!/usr/bin/env python
"""检查 FSC 登录态是否可复用，并顺手刷新 cookie 存档。

用法:
    python check_login.py                       # 用默认 profile
    python check_login.py --work-dir <dir>
"""
import argparse
import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from playwright.sync_api import sync_playwright  # noqa: E402

import fsc_session as S  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work-dir", default=r"C:\Users\Lenovo\Desktop\日记账\银行日记账BI系统\data\fsc_profile")
    ap.add_argument("--url", default="http://10.15.1.133/fsc/auditList")
    ap.add_argument("--timeout", type=int, default=300)
    a = ap.parse_args()

    with sync_playwright() as p:
        ctx = S.launch(p, a.work_dir)
        pg = ctx.pages[0] if ctx.pages else ctx.new_page()
        ok = S.ensure_login(pg, a.url, a.work_dir, timeout=a.timeout)
        print("RESULT:", "OK" if ok else "FAIL", "URL:", pg.url, flush=True)
        try:
            pg.wait_for_selector("table tbody tr", timeout=15000)
            rows = pg.evaluate(
                """() => Array.from(document.querySelectorAll('table tbody tr'))
                         .map(tr => Array.from(tr.querySelectorAll('td')).map(td => td.innerText.trim()))"""
            )
            print("ROWS:", len([r for r in rows if any(r)]), flush=True)
        except Exception:
            print("[!] 取不到表格行", flush=True)
        ctx.close()


if __name__ == "__main__":
    main()
