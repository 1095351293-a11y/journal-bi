#!/usr/bin/env python
"""FSC 登录态复用：注入已保存的 cookie，省掉每次重启浏览器都要人工登录。

背景：中兴新云 FSC 的登录凭证 cookie（ZTESSCAUTH）是 session cookie
（is_persistent=0 / has_expires=0），浏览器关闭即销毁，profile 带不走。
所以进程之间传登录态只能靠「登录成功后把 cookie 值拷出来，下次 add_cookies 注回去」。

用法：
    from fsc_session import launch, ensure_login, save_cookies

    with sync_playwright() as p:
        ctx = launch(p, work_dir)                 # 启动 + 自动注入历史 cookie
        pg = ctx.pages[0] if ctx.pages else ctx.new_page()
        if ensure_login(pg, list_url, work_dir):  # 失效才等人登，登完自动存档
            ...

安全：cookie 文件落在 work_dir（data/fsc_profile/，已被 .gitignore 排除），
不入库、不外传；里面是等同于登录态的凭证，不要提交、不要贴给别人。
"""
import datetime
import json
import os
import sys
import time

FSC_HOST = "10.15.1.133"
AUTH_NAME = "_auth_cookies.json"


def auth_path(work_dir, auth_file=None):
    return auth_file or os.path.join(work_dir, AUTH_NAME)


def launch(p, work_dir, headless=False, auth_file=None, viewport=(1680, 1000)):
    """启动可接管的浏览器，并把上次保存的 FSC cookie 注回去。"""
    ctx = p.chromium.launch_persistent_context(
        user_data_dir=work_dir, channel="msedge", headless=headless,
        args=["--no-first-run", "--no-default-browser-check",
              "--disable-features=msEdgeFirstRunExperience"],
        viewport={"width": viewport[0], "height": viewport[1]},
    )
    n = restore_cookies(ctx, auth_path(work_dir, auth_file))
    print(f"[i] 注入历史 cookie {n} 条" if n else "[i] 无历史 cookie，需登录一次", flush=True)
    return ctx


def restore_cookies(ctx, path):
    if not os.path.exists(path):
        return 0
    try:
        data = json.load(open(path, encoding="utf-8"))
    except Exception as e:
        print(f"[!] cookie 文件读取失败，忽略: {e}", flush=True)
        return 0
    cookies = []
    for c in data.get("cookies") or []:
        if FSC_HOST not in (c.get("domain") or ""):
            continue
        c = dict(c)
        c.pop("sameParty", None)
        c.pop("sourceScheme", None)
        c.pop("sourcePort", None)
        c.pop("partitionKey", None)
        # expires 为 None/-1 表示 session cookie，注入时保持会话级
        exp = c.get("expires")
        if exp in (None, 0) or (isinstance(exp, (int, float)) and exp < 0):
            c["expires"] = -1
        cookies.append(c)
    if not cookies:
        return 0
    try:
        ctx.add_cookies(cookies)
    except Exception as e:
        print(f"[!] 注入失败（可能字段不兼容）: {e}", flush=True)
        return 0
    print(f"[i] cookie 存档时间 {data.get('saved_at')}", flush=True)
    return len(cookies)


def save_cookies(ctx, path):
    try:
        cookies = [c for c in ctx.cookies() if FSC_HOST in (c.get("domain") or "")]
    except Exception:
        return 0
    if not cookies:
        return 0
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    payload = {
        "saved_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "host": FSC_HOST,
        "cookies": cookies,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass
    names = ", ".join(sorted(c["name"] for c in cookies))
    print(f"[✓] 已保存 {len(cookies)} 条 cookie（{names}）-> {path}", flush=True)
    return len(cookies)


def on_login_page(pg):
    try:
        return "/login" in (pg.url or "").lower()
    except Exception:
        return False


def ensure_login(pg, url, work_dir, timeout=600, auth_file=None, wait_ms=5000):
    """访问 url；若是登录页就等人手动登，登完存档。返回是否可用。"""
    path = auth_path(work_dir, auth_file)
    pg.goto(url, wait_until="domcontentloaded", timeout=60000)
    pg.wait_for_timeout(wait_ms)
    if not on_login_page(pg):
        print(f"[✓] 直接进入（免登录）：{pg.url}", flush=True)
        save_cookies(pg.context, path)
        return True

    print("\n" + "=" * 60, flush=True)
    print("需要登录：请在刚弹出的浏览器窗口输入账号、密码、验证码。")
    print(f"检测到离开登录页后自动继续，最长等待 {timeout} 秒。", flush=True)
    print("=" * 60 + "\n", flush=True)

    t0 = time.time()
    while time.time() - t0 < timeout:
        pg.wait_for_timeout(2000)
        if not on_login_page(pg):
            print(f"[✓] 登录完成({int(time.time()-t0)}s)，存档 cookie 供下次复用", flush=True)
            pg.wait_for_timeout(3000)
            save_cookies(pg.context, path)
            pg.goto(url, wait_until="domcontentloaded", timeout=60000)
            pg.wait_for_timeout(wait_ms)
            return True
    print("[✗] 登录超时", flush=True)
    return False


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit("这是模块，用 check_login.py 或 run_fsc.py 调用")
