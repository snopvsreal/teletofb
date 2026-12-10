"""Lấy API ID / API Hash từ my.telegram.org.

Cách chính (nhanh, không mở trình duyệt): gọi thẳng các trang của my.telegram.org bằng HTTP
  1. send_code(phone)  -> Telegram gửi mã đăng nhập vào app Telegram của số đó
  2. verify(code)      -> đăng nhập, đọc App api_id / api_hash; chưa có app thì tự tạo app "teletofb" rồi đọc
Phiên đăng nhập (cookie stel_token) lưu ở data/tgapi/session.json: lần sau lấy lại mã không cần nhập mã nữa.

Cách dự phòng: fetch() — mở cửa sổ ShardX vào my.telegram.org, người dùng tự đăng nhập, tool đọc mã.
"""
from __future__ import annotations

import contextlib
import html as _html
import json
import random
import re
import string
import threading
import time
from pathlib import Path

import httpx

from . import browsers

BASE = "https://my.telegram.org"
APPS = BASE + "/apps"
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


def app_values() -> dict:
    """Giá trị form tạo app mà my.telegram.org chịu nhận. Form báo 'ERROR' (hoặc im lặng) nếu tên có
    dấu cách / gạch / số, hoặc mô tả quá ngắn -> chỉ chữ Latin, tên = tên ngắn, mô tả dài, URL thật."""
    name = "Teletofb" + "".join(random.choices(string.ascii_lowercase, k=6)).capitalize()
    return {"app_title": name, "app_shortname": name, "app_url": "https://telegram.org",
            "app_platform": "desktop",
            "app_desc": "Desktop tool that republishes posts from my own Telegram groups to my Facebook Page"}


_JS_CREATE = """(v) => {
  const f = document.querySelector('#app_create_form') || document;
  const set = (sel, val) => { const e = f.querySelector(sel); if (!e) return;
    e.focus(); e.value = val; e.dispatchEvent(new Event('input', {bubbles: true}));
    e.dispatchEvent(new Event('change', {bubbles: true})); };
  set('#app_title, [name=app_title]', v.app_title);
  set('#app_shortname, [name=app_shortname]', v.app_shortname);
  set('#app_url, [name=app_url]', v.app_url);
  set('#app_desc, [name=app_desc]', v.app_desc);
  const r = f.querySelector('input[name=app_platform][value=desktop]')
         || f.querySelector('input[name=app_platform]');
  if (r) { r.checked = true; r.dispatchEvent(new Event('change', {bubbles: true}));
           const l = r.closest('label'); if (l) l.click(); }
  const b = f.querySelector('#app_save_btn, button[type=submit], .btn-primary');
  if (b) { b.scrollIntoView({block: 'center'}); b.click(); return 'click'; }
  if (f.requestSubmit) { f.requestSubmit(); return 'submit'; }
  return 'none';
}"""


def _create_app(page) -> str:
    """Điền form 'Create new application' rồi bấm tạo. Trả về nội dung phản hồi của /apps/create (nếu có)."""
    try:
        with page.expect_response(lambda r: "/apps/create" in r.url, timeout=15_000) as resp:
            page.evaluate(_JS_CREATE, app_values())
        return (resp.value.text() or "").strip()[:200]
    except Exception as e:
        return f"chưa gửi được form ({type(e).__name__})"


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
                    res = _create_app(page)
                    page.wait_for_timeout(2500)
                    with contextlib.suppress(Exception):
                        page.goto(APPS, wait_until="domcontentloaded", timeout=60_000)
                    if _read(page):
                        continue
                    if res:
                        on_step(f"Telegram trả lời: {_explain(res)} — thử lại")
                    page.wait_for_timeout(3000 * tries)
                    with contextlib.suppress(Exception):
                        page.goto(APPS, wait_until="domcontentloaded", timeout=60_000)
                    if tries == 4 and not _read(page):
                        on_step("Telegram chưa cho tạo app tự động — điền tên app bất kỳ trong cửa sổ rồi bấm "
                                "Create application, tool sẽ tự đọc mã")
            raise ApiLoginError(f"Hết {timeout_min} phút mà chưa lấy được API ID — thử lại")
        finally:
            ctx.close()



# ======================= cách chính: HTTP, không mở trình duyệt =======================
_HDR = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/131.0 Safari/537.36", "X-Requested-With": "fetch", "Origin": BASE,
        "Referer": BASE + "/auth"}
_pending: dict = {}             # {phone, random_hash, at} giữa bước gửi mã và bước nhập mã
_plock = threading.Lock()


def normalize_phone(raw: str) -> str:
    """'0912 345 678' / '84912345678' / '+84 912…' -> '+84912345678'. Số nước khác phải có dấu +."""
    s = re.sub(r"[\s().\-]", "", str(raw or ""))
    if s.startswith("00"):
        s = "+" + s[2:]
    if s.startswith("+"):
        digits = s[1:]
    elif s.startswith("0"):
        digits = "84" + s[1:]           # số Việt Nam viết kiểu trong nước
    elif s.startswith("84"):
        digits = s
    else:
        digits = s
    if not digits.isdecimal() or not 8 <= len(digits) <= 15:
        raise ApiLoginError("Số điện thoại không hợp lệ — nhập dạng 0912345678 hoặc +84912345678")
    return "+" + digits


def parse_creds(page_html: str) -> dict | None:
    """Đọc App api_id + api_hash từ HTML trang /apps (giao diện mới: hash nằm ở data-value của ô bị che)."""
    t = page_html or ""
    i = (re.search(r"App\s+api_id\s*:?\s*</[^>]+>(?:\s*<[^>]+>)*\s*(\d{3,})", t, re.I)
         or re.search(r"App\s+api_id[\s\S]{0,300}?data-copy=\"(\d{3,})\"", t, re.I)
         or re.search(r"App\s+api_id:?\s*(\d{3,})", re.sub(r"<[^>]+>", " ", t), re.I))
    h = (re.search(r"App\s+api_hash[\s\S]{0,600}?\b([0-9a-f]{32})\b", t, re.I))
    if i and h:
        return {"api_id": i.group(1), "api_hash": h.group(1).lower()}
    return None


def _form_fields(page_html: str, form_id: str) -> dict | None:
    """Các ô của <form id=...> (ô ẩn 'hash' bắt buộc khi tạo app)."""
    m = re.search(rf"<form[^>]*id=\"{form_id}\"[\s\S]*?</form>", page_html or "", re.I)
    if not m:
        return None
    out = {}
    for tag in re.finditer(r"<(input|textarea|select)\b[^>]*>", m.group(0), re.I):
        t = tag.group(0)
        name = re.search(r"\bname=\"([^\"]+)\"", t)
        if not name:
            continue
        typ = (re.search(r"\btype=\"([^\"]+)\"", t) or [None, "text"])[1].lower()
        if typ in ("radio", "checkbox") and "checked" not in t:
            continue
        val = re.search(r"\bvalue=\"([^\"]*)\"", t)
        out[name.group(1)] = _html.unescape(val.group(1)) if val else ""
    return out


class Client:
    """Phiên my.telegram.org (cookie lưu ra file)."""

    def __init__(self, folder: Path):
        self.file = Path(folder) / "session.json"
        cookies = {}
        with contextlib.suppress(OSError, ValueError):
            cookies = json.loads(self.file.read_text("utf-8"))
        self.h = httpx.Client(base_url=BASE, headers=_HDR, cookies=cookies, follow_redirects=True,
                              timeout=httpx.Timeout(30, connect=15))

    def close(self):
        self.h.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def _save(self):
        tok = {k: v for k, v in self.h.cookies.items() if k == "stel_token"}
        if tok:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            self.file.write_text(json.dumps(tok), "utf-8")

    def forget(self):
        self.h.cookies.clear()
        self.file.unlink(missing_ok=True)

    def _post(self, path: str, data: dict) -> httpx.Response:
        try:
            r = self.h.post(path, data=data)
        except httpx.HTTPError as e:
            raise ApiLoginError(f"Không kết nối được my.telegram.org ({type(e).__name__}) — kiểm tra mạng") from e
        if r.status_code >= 400:
            try:
                msg = r.json().get("text") or r.text
            except ValueError:
                msg = r.text
            raise ApiLoginError(_explain(msg or f"HTTP {r.status_code}"))
        if r.text.strip().lower().startswith(("sorry", "error", "invalid", "too many")):
            raise ApiLoginError(_explain(r.text.strip()))
        return r

    def send_code(self, phone: str) -> str:
        r = self._post("/auth/send_password", {"phone": phone})
        try:
            rh = r.json().get("random_hash")
        except ValueError:
            rh = None
        if not rh:
            raise ApiLoginError(_explain(r.text.strip()[:200] or "my.telegram.org không gửi được mã"))
        return rh

    def login(self, phone: str, random_hash: str, code: str) -> None:
        self._post("/auth/login", {"phone": phone, "random_hash": random_hash, "password": code})
        if "stel_token" not in self.h.cookies:
            raise ApiLoginError("Mã không đúng hoặc đã hết hạn — bấm Gửi lại mã")
        self._save()

    def creds(self, create: bool = True, on_step=lambda s: None) -> dict | None:
        """api_id/api_hash của tài khoản đang đăng nhập. None = phiên chưa đăng nhập / đã hết."""
        for attempt in range(4):
            try:
                r = self.h.get("/apps")
            except httpx.HTTPError as e:
                raise ApiLoginError(f"Không kết nối được my.telegram.org ({type(e).__name__})") from e
            if "/auth" in r.url.path:
                return None
            got = parse_creds(r.text)
            if got:
                return got
            form = _form_fields(r.text, "app_create_form")
            if form is None:
                with contextlib.suppress(httpx.HTTPError):
                    r2 = self.h.get("/apps/new")
                    form = _form_fields(r2.text, "app_create_form")
            if not create or form is None or attempt == 3:
                break
            on_step(f"Tài khoản chưa có app — đang tạo app 'teletofb' (lần {attempt + 1})")
            form.update(app_values())
            try:
                self._post("/apps/create", form)
            except ApiLoginError as e:          # my.telegram.org hay báo "ERROR" ngẫu nhiên -> chờ rồi thử lại
                on_step(f"Tạo app chưa được ({e}) — thử lại")
                time.sleep(2 + 2 * attempt)
        raise ApiLoginError("Đã đăng nhập nhưng không đọc được API ID — bấm 'Mở trình duyệt' để tự tạo app")


def _explain(msg: str) -> str:
    m = _html.unescape(re.sub(r"<[^>]+>", " ", str(msg))).strip()
    low = m.lower()
    if "too many" in low or "flood" in low:
        return "Telegram tạm chặn vì thử quá nhiều lần — đợi vài giờ rồi thử lại"
    if "invalid" in low and "phone" in low:
        return "Số điện thoại không đúng hoặc chưa đăng ký Telegram"
    if "invalid confirmation" in low or "code" in low and "invalid" in low:
        return "Mã không đúng — kiểm tra lại tin nhắn từ Telegram"
    if "expired" in low:
        return "Mã đã hết hạn — bấm Gửi lại mã"
    return m[:200] or "my.telegram.org báo lỗi"


def saved_creds(folder: Path) -> dict | None:
    """Phiên cũ còn sống -> lấy mã luôn, không cần số điện thoại."""
    with Client(folder) as c:
        if not c.file.is_file():
            return None
        got = c.creds()
        if got is None:
            c.forget()
        return got


def send_code(folder: Path, phone: str) -> str:
    phone = normalize_phone(phone)
    with Client(folder) as c:
        rh = c.send_code(phone)
    with _plock:
        _pending.clear()
        _pending.update(phone=phone, random_hash=rh, at=time.time())
    return phone


def verify(folder: Path, code: str, on_step=lambda s: None) -> dict:
    code = re.sub(r"\s", "", str(code or ""))
    if not code:
        raise ApiLoginError("Nhập mã Telegram vừa gửi")
    with _plock:
        p = dict(_pending)
    if not p or time.time() - p["at"] > 15 * 60:
        raise ApiLoginError("Chưa gửi mã hoặc mã đã quá 15 phút — bấm Gửi mã lại")
    with Client(folder) as c:
        c.login(p["phone"], p["random_hash"], code)
        with _plock:
            _pending.clear()
        on_step("Đã đăng nhập — đang đọc API ID")
        got = c.creds(on_step=on_step)
    if not got:
        raise ApiLoginError("Đăng nhập xong nhưng my.telegram.org vẫn đòi đăng nhập — thử lại")
    return got
