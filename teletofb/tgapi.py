"""Lấy API ID / API Hash từ my.telegram.org: mở 1 cửa sổ trình duyệt, người dùng tự đăng nhập (số điện thoại + mã
Telegram gửi), tool đọc App api_id / api_hash. Chưa có app -> tool tạo 1 app "teletofb" rồi đọc.
"""
from __future__ import annotations

import contextlib
import random
import re
import string
import time
from pathlib import Path

from . import browsers

APPS = "https://my.telegram.org/apps"
_ID = re.compile(r"App\s+api_id:?\s*(\d{3,})", re.I)
_HASH = re.compile(r"App\s+api_hash:?\s*([0-9a-f]{32})", re.I)


class ApiLoginError(RuntimeError):
    pass


_ID_HTML = re.compile(r"api_id\s*:?\s*</[^>]+>(?:\s*<[^>]+>)*\s*(\d{3,})", re.I)
_HASH_HTML = re.compile(r"api_hash[\s\S]{0,600}?([0-9a-f]{32})", re.I)


def _read(page) -> dict | None:
    """Đọc App api_id + api_hash. Giao diện mới che hash bằng '••••' — hash thật nằm trong thuộc tính
    data-value / data-copy của ô hash, nên đọc từ HTML; giao diện cũ hiện thẳng trong chữ."""
    with contextlib.suppress(Exception):
        html = page.content()
        txt = page.inner_text("body")
        i = _ID.search(txt) or _ID_HTML.search(html)
        h = _HASH.search(txt) or _HASH_HTML.search(html)
        if i and h:
            return {"api_id": i.group(1), "api_hash": h.group(1).lower()}
    return None


def _logged_in(page) -> bool:
    """Đã đăng nhập = đang ở trang apps (có form tạo / sửa app) hoặc trang có link Đăng xuất.
    Còn ở /auth (ô số điện thoại / ô mã) thì CHƯA — tuyệt đối không tải lại trang lúc đó (mất ô nhập mã)."""
    with contextlib.suppress(Exception):
        if "/auth" in page.url:
            return False
        if page.locator("#my_login_phone:visible, #my_password:visible, #my_send_form:visible").count():
            return False
        return bool(page.locator("a[href='/logout'], a[href$='/logout'], #app_create_form, #app_edit_form").count())
    return False


def _create_app(page) -> None:
    """Điền form 'Create new application' (tên app + tên ngắn ngẫu nhiên, nền tảng Desktop) rồi bấm tạo."""
    tail = "".join(random.choices(string.ascii_lowercase + string.digits, k=6))
    page.fill("#app_title", f"teletofb {tail}")
    page.fill("#app_shortname", f"teletofb{tail}")
    with contextlib.suppress(Exception):
        page.check("input[name='app_platform'][value='desktop']", timeout=3000)
    with contextlib.suppress(Exception):
        page.fill("#app_url", "")
    page.click("#app_save_btn")


def fetch(acc: Path, on_step=lambda s: None, timeout_min: int = 10) -> dict:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        ctx = browsers.attach(pw, acc, headless=False)
        try:
            page = browsers.work_page(ctx)
            on_step("Mở my.telegram.org")
            page.goto(APPS, wait_until="domcontentloaded", timeout=60_000)
            end = time.time() + timeout_min * 60
            asked, tries = False, 0
            while time.time() < end:
                page.wait_for_timeout(2000)
                if page.is_closed():
                    raise ApiLoginError("Cửa sổ đăng nhập đã bị đóng")
                got = _read(page)
                if got:
                    return got
                if not _logged_in(page):
                    if not asked:
                        on_step("Đăng nhập trong cửa sổ vừa mở: nhập số điện thoại, rồi nhập mã Telegram gửi về app")
                        asked = True
                    continue
                if "/apps" not in page.url:
                    on_step("Đã đăng nhập — mở trang API")
                    page.goto(APPS, wait_until="domcontentloaded", timeout=60_000)
                    page.wait_for_timeout(1500)
                    if "/auth" in page.url:         # trang apps đẩy về đăng nhập -> thật ra chưa đăng nhập
                        asked = False
                    continue
                # chưa có app -> tự tạo (my.telegram.org hay báo "ERROR" ngẫu nhiên: thử tối đa 4 lần, đổi tên mỗi lần)
                if page.locator("#app_create_form").count() and tries < 4:
                    tries += 1
                    on_step(f"Đã đăng nhập — đang tạo app 'teletofb' để lấy mã (lần {tries})")
                    with contextlib.suppress(Exception):
                        _create_app(page)
                        page.wait_for_timeout(4000)
                    if _read(page):
                        continue
                    page.wait_for_timeout(3000 * tries)
                    with contextlib.suppress(Exception):
                        page.goto(APPS, wait_until="domcontentloaded", timeout=60_000)
                    if tries == 4 and not _read(page):
                        on_step("Telegram chưa cho tạo app tự động — điền tên app bất kỳ trong cửa sổ rồi bấm "
                                "Create application, tool sẽ tự đọc mã")
            raise ApiLoginError(f"Hết {timeout_min} phút mà chưa lấy được API ID — thử lại")
        finally:
            ctx.close()
