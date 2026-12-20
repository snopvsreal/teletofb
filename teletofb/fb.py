"""Facebook trong hồ sơ trình duyệt vân tay ShardX của teletofb:
- login(): mở cửa sổ facebook.com để BẠN tự đăng nhập (kể cả 2FA) — tool không đọc mật khẩu; đăng nhập xong tự quét
  các Fanpage bạn quản lý (tên + mã Page trong Business Suite).
- publish(): đăng 1 bài (chữ + ảnh / video) lên Fanpage qua Meta Business Suite › Tạo bài viết.
- publish_profile(): đăng 1 bài lên TRANG CÁ NHÂN của tài khoản qua ô "Bạn đang nghĩ gì?" trên facebook.com.
(Phần đăng nhập / quét Page / đọc bảng bài đã đăng chép từ dytool/fb_browser.py.)

Trình soạn (đo trên Facebook thật 2026-12-10, giao diện tiếng Việt):
  https://business.facebook.com/latest/composer/?asset_id=<Page>
  - "Đăng lên": tên Page            - nút "Thêm ảnh/video" -> hộp chọn file (nhiều file, ảnh + video/*)
  - ô "Văn bản": div contenteditable role=combobox     - chân trang: Hủy · Hoàn tất sau · Đăng
An toàn: dừng nếu Business Suite chuyển sang Page khác / không thấy tên Page; không bấm "Đăng" khi dry_run.
"""
from __future__ import annotations

import contextlib
import json
import re
import time
import uuid
from pathlib import Path

from . import browsers

COMPOSER = "https://business.facebook.com/latest/composer/?asset_id={asset_id}&locale=vi_VN"
PUBLISHED = "https://business.facebook.com/latest/posts/published_posts?asset_id={asset_id}"

L_ADD_MEDIA = ("Thêm ảnh/video", "Add photo/video", "Add photos/videos", "Thêm ảnh/video từ máy tính")
L_POST = ("Đăng", "Publish", "Post", "Đăng ngay", "Publish now")
L_NOT_NOW = ("Không phải bây giờ", "Để sau", "Not now", "Bỏ qua", "Skip")
TEXT_BOX = ('[contenteditable="true"][role="combobox"], [contenteditable="true"][role="textbox"], '
            '[contenteditable="true"][aria-multiline="true"]')
DONE_PHRASES = ("đã đăng bài", "bài viết của bạn đã", "đã được đăng", "đã chia sẻ", "your post",
                "has been published", "was published", "post published", "posted successfully",
                # Reel: hộp "Đang xử lý thước phim — Khi xử lý xong, hệ thống sẽ đăng thước phim…" = đã nhận, đăng nền
                "đang xử lý thước phim", "hệ thống sẽ đăng thước phim", "processing your reel",
                "your reel will be published", "we'll publish your reel")
BUSY_PHRASES = ("đang đăng bài", "bạn chờ chút nhé", "publishing your post", "posting…", "posting...")
ERR_PHRASES = ("không thể đăng", "không đăng được", "đã xảy ra lỗi", "something went wrong", "couldn't post",
               "could not publish", "unable to post")

WAIT_MS = 180_000
NAV_MS = 180_000
ACTION_MS = 120_000
UPLOAD_S = 1200
CONFIRM_S = 300


class PostError(RuntimeError):
    """kind — worker dựa vào đây để xử lý:
    temp     : lỗi trước khi bấm Đăng (mạng, trang tải chậm, nút chưa hiện…) -> tự thử lại được, không sợ trùng
    unsure   : lỗi SAU khi đã bấm Đăng -> bài có thể đã lên; KHÔNG tự đăng lại, phải dò Page / hỏi người dùng
    session  : hết phiên Facebook            checkpoint : Facebook bắt xác minh / kiểm tra bảo mật
    page     : sai Page / mất quyền Page      rejected   : Facebook báo lỗi rõ ràng, bài không lên
    content  : bài không hợp lệ (trống…)"""

    def __init__(self, msg: str, shot: str = "", kind: str = "temp"):
        super().__init__(msg)
        self.shot = shot
        self.kind = kind


# Facebook chặn / bắt xác minh: địa chỉ trang hoặc chữ trên trang
BLOCK_URLS = ("/checkpoint", "/login", "two_step_verification", "/captcha")
BLOCK_PHRASES = ("xác nhận danh tính", "xác minh danh tính", "confirm your identity", "tài khoản của bạn đã bị khóa",
                 "tài khoản của bạn đã bị khoá", "your account has been locked", "we suspended your account",
                 "chúng tôi đã đình chỉ tài khoản", "nhập mã trong hình", "enter the characters you see")
# (không dùng "kiểm tra bảo mật" / "security check": trùng tên tính năng "Kiểm tra bảo mật" trong menu Facebook)


def blocked(page) -> str:
    """Facebook đang bắt đăng nhập lại / xác minh / kiểm tra bảo mật? -> mô tả ngắn, không thì ""."""
    url = (page.url or "").lower()
    if any(w in url for w in BLOCK_URLS):
        return "Facebook bắt đăng nhập lại / xác minh tài khoản"
    try:
        body = page.inner_text("body", timeout=5000).lower()
    except Exception:       # noqa: BLE001
        return ""
    hit = next((p for p in BLOCK_PHRASES if p in body), "")
    return f"Facebook yêu cầu xác minh ('{hit}')" if hit else ""


def _block_error(page, log_dir, stamp, why: str) -> PostError:
    return PostError(f"{why} — mở trình duyệt của tài khoản (tab Kết nối › Mở trình duyệt) để xử lý, "
                     "các bài của tài khoản này tạm dừng tới khi xong", _shot(page, log_dir, stamp, "blocked"),
                     kind="checkpoint")


def _esc(s: str) -> str:
    """Escape kiểu chung cho Python + JS (Playwright chuyển regex sang JS: re.escape sinh '\\ ' — JS báo lỗi; '/' phải
    escape vì Playwright viết regex dạng /…/)."""
    return re.sub(r"([.*+?^${}()|\[\]\\/])", r"\\\1", s)


def _names(labels):
    return re.compile("^(" + "|".join(_esc(x) for x in labels) + ")$", re.I)


def _btn(page, labels):
    return page.get_by_role("button", name=_names(labels))


def _norm(t: str) -> str:
    return "".join(ch for ch in (t or "").lower() if ch.isalnum())


def _shot(page, log_dir: Path, stamp: str, tag: str) -> str:
    p = log_dir / f"{stamp}_{tag}.png"
    with contextlib.suppress(Exception):
        page.screenshot(path=str(p))
        return str(p)
    return ""


def _stuck(page, log_dir, stamp, step, hint=""):
    why = blocked(page)
    if why:                 # kẹt vì Facebook chặn -> báo đúng lý do (tạm dừng tài khoản, không thử lại vô ích)
        return _block_error(page, log_dir, stamp, why)
    shot = _shot(page, log_dir, stamp, "stuck")
    return PostError(f"Kẹt ở bước '{step}' (trang: {page.url[:90]}) — {hint or 'Facebook không hiện nút cần bấm'}",
                     shot)


# ---------- đưa nhiều file vào hộp chọn file ----------
# Trình duyệt nối qua CDP: Playwright gửi cả nội dung file, giới hạn 50 MB -> file lớn đưa ĐƯỜNG DẪN qua
# DOM.setFileInputFiles (nhận nhiều file một lần).
_DIRECT_MAX = 40 * 1024 * 1024
_FIND_JS = """(m) => { const find = (d) => {
  const e = d.querySelector('[data-tt-file="' + m + '"]'); if (e) return e;
  for (const f of d.querySelectorAll('iframe')) { try { const r = f.contentDocument && find(f.contentDocument);
    if (r) return r; } catch (_) {} }
  return null; }; return find(document); }"""


def _set_files(page, element, paths: list[Path]) -> None:
    files = [str(Path(p).resolve()) for p in paths]
    if sum(Path(f).stat().st_size for f in files) <= _DIRECT_MAX:
        element.set_input_files(files, timeout=600_000)
        return
    mark = uuid.uuid4().hex
    element.evaluate("(e, m) => e.setAttribute('data-tt-file', m)", mark)
    cdp = page.context.new_cdp_session(page)
    try:
        r = cdp.send("Runtime.evaluate", {"expression": f"({_FIND_JS})({json.dumps(mark)})"})
        oid = (r.get("result") or {}).get("objectId")
        if not oid:
            raise PostError("Không tìm thấy ô chọn file để đưa video lớn vào")
        cdp.send("DOM.setFileInputFiles", {"files": files, "objectId": oid})
    finally:
        with contextlib.suppress(Exception):
            cdp.detach()


def _text_box(root):
    boxes = root.locator(TEXT_BOX)
    best = None
    for i in range(min(boxes.count(), 10)):
        b = boxes.nth(i)
        try:
            if not b.is_visible():
                continue
            label = (b.get_attribute("aria-label") or "").lower()
        except Exception:       # noqa: BLE001
            continue
        if any(h in label for h in ("văn bản", "text", "viết", "write", "nghĩ gì", "mind")):
            return b
        best = best or b
    return best


def _fill_text(page, text: str, log_dir: Path, stamp: str, root=None) -> None:
    want = _norm(text)[:20]
    for attempt in range(3):
        box = None
        for _ in range(20):
            box = _text_box(root or page)
            if box:
                break
            page.wait_for_timeout(1000)
        if not box:
            raise _stuck(page, log_dir, stamp, "Điền nội dung", "không thấy ô Văn bản")
        try:
            box.scroll_into_view_if_needed(timeout=10_000)
            box.click(timeout=15_000)
        except Exception:       # noqa: BLE001 — bị lớp khác che: đặt con trỏ bằng JS
            box.evaluate("el => { el.focus(); const r = document.createRange(); r.selectNodeContents(el); "
                         "r.collapse(false); const s = getSelection(); s.removeAllRanges(); s.addRange(r); }")
        try:        # ô còn chữ (nháp Facebook giữ lại / lần thử trước) -> xoá trước, không đăng dính chữ cũ
            had = bool(_norm(box.inner_text(timeout=3_000)))
        except Exception:       # noqa: BLE001
            had = False
        if attempt or had:
            page.keyboard.press("ControlOrMeta+A")
            page.keyboard.press("Delete")
            page.wait_for_timeout(500)
        page.keyboard.insert_text(text)
        page.wait_for_timeout(1200)
        try:
            got = _norm(box.inner_text(timeout=5_000))
        except Exception:       # noqa: BLE001
            got = ""
        if not want or want in got:
            return
    raise _stuck(page, log_dir, stamp, "Điền nội dung", "đã gõ nhưng ô Văn bản không có chữ")


def _click_away(page) -> None:
    """Đóng gợi ý #hashtag / @nhắc tên: bấm vào tiêu đề "Chi tiết bài viết" (không bấm Escape — có thể hỏi huỷ bài)."""
    try:
        h = page.get_by_role("heading", name=re.compile(r"^(Chi tiết bài viết|Post details|Tạo bài viết|Create post)$",
                                                        re.I)).first
        if h.count():
            h.click(timeout=3000)
            return
    except Exception:       # noqa: BLE001
        pass
    with contextlib.suppress(Exception):
        page.evaluate("() => { const a = document.activeElement; if (a && a.blur) a.blur(); }")


L_PUSH = re.compile(r"thông báo đẩy|push notification", re.I)


L_CLOSE_OVERLAY = re.compile(r"^\s*(Đóng|Close|Không phải bây giờ|Not now|Để sau|Bỏ qua|Skip|Lúc khác|Maybe later)\s*$",
                             re.I)


def _dismiss_overlays(page) -> int:
    """Đóng các hộp Facebook hay bật ra ở máy / trình duyệt mới (mã PIN Messenger, bật thông báo, lưu đăng nhập…):
    chúng che trang -> mọi cú bấm chờ 2 phút rồi lỗi. Chỉ đóng hộp KHÔNG phải hộp soạn bài: không có ô nhập chữ,
    không có nút Đăng / Tiếp / Xong."""
    n = 0
    with contextlib.suppress(Exception):
        dlgs = page.locator('[role="dialog"]:visible')
        for i in range(min(dlgs.count(), 6) - 1, -1, -1):
            d = dlgs.nth(i)
            if d.locator(TEXT_BOX).count() or d.get_by_role("button", name=_names(L_POST + L_NEXT + L_DONE)).count():
                continue
            b = d.locator('[role="button"], button').filter(has_text=L_CLOSE_OVERLAY)
            if not b.count():
                b = d.locator('[aria-label="Đóng"], [aria-label="Close"]')
            if b.count():
                b.first.click(timeout=5000)
                page.wait_for_timeout(600)
                n += 1
    return n


def _lang_hint(page) -> str:
    """Tool chỉ nhận ra giao diện Facebook tiếng Việt / tiếng Anh."""
    with contextlib.suppress(Exception):
        lang = (page.evaluate("() => document.documentElement.lang") or "").lower()
        if lang and not lang.startswith(("vi", "en")):
            return (f" — Facebook của tài khoản này đang dùng ngôn ngữ '{lang}': đổi sang Tiếng Việt hoặc English "
                    "(Cài đặt Facebook › Ngôn ngữ) rồi đăng lại")
    return ""


def _wake_page(page) -> None:
    """Cửa sổ hồ sơ đang thu nhỏ / bị che (người dùng tự mở): Chrome cho trang 'ngủ' -> Facebook đứng hình.
    Đưa tab lên trước + giả lập đang được focus."""
    with contextlib.suppress(Exception):
        page.bring_to_front()
    with contextlib.suppress(Exception):
        page.context.new_cdp_session(page).send("Emulation.setFocusEmulationEnabled", {"enabled": True})


def _close_push_prompt(page) -> bool:
    """Hộp 'Yêu cầu thông báo đẩy' (aria-modal, đo 2026-12-18): che cả trang -> mọi nút thành ẩn. Bấm Đóng."""
    closed = False
    with contextlib.suppress(Exception):
        # hộp này nằm ngoài cây trợ năng (get_by_role không thấy) -> tìm theo thuộc tính aria-label
        dlgs = page.locator('[role="dialog"][aria-label]')
        for i in range(dlgs.count()):
            d = dlgs.nth(i)
            if not L_PUSH.search(d.get_attribute("aria-label") or ""):
                continue
            b = d.locator('[role="button"], button').filter(has_text=re.compile(r"^\s*(Đóng|Close)\s*$", re.I))
            if b.count():
                b.first.click(timeout=5000)
                closed = True
    return closed


def _wait_ready(page, loc, timeout_ms: int) -> None:
    """Chờ nút `loc` hiện; giữa chừng đóng các hộp nhắc che trang (thông báo đẩy). Hết giờ -> ném lỗi như wait_for."""
    end = time.monotonic() + timeout_ms / 1000
    while True:
        _close_push_prompt(page)
        try:
            loc.wait_for(timeout=3000)
            return
        except Exception:       # noqa: BLE001
            if time.monotonic() >= end:
                raise


def _uploading(page) -> bool:
    try:
        return page.evaluate("""() => [...document.querySelectorAll('[role=progressbar]')]
            .some(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; })""")
    except Exception:       # noqa: BLE001
        return False


def _reel_uploading(page) -> bool:
    """Trình Reel: còn thanh tiến trình chưa tới 100% — bỏ qua thanh 'kiểm tra bản quyền' (không bắt buộc, rất chậm)
    và thanh đã 100% (thanh tải video vẫn hiện sau khi xong)."""
    try:
        return page.evaluate("""() => [...document.querySelectorAll('[role=progressbar]')].some(e => {
            const r = e.getBoundingClientRect(); if (!(r.width > 0 && r.height > 0)) return false;
            const v = parseFloat(e.getAttribute('aria-valuenow')); if (v >= 100) return false;
            let c = e; for (let i = 0; i < 6 && c; i++) c = c.parentElement;
            const t = ((c && c.innerText) || '').toLowerCase();
            return !(t.includes('bản quyền') || t.includes('copyright')); })""")
    except Exception:       # noqa: BLE001
        return False


LINK_WINDOW = 1800     # bài phải đăng trong [since - 5 phút, since + 30 phút]
SKEW_BACK = 300

_SKEW = 0.0             # giờ Facebook - giờ máy này (giây). Máy khác hay chạy nhanh / chậm vài phút -> dò link theo
                        # giờ máy sẽ trượt khung thời gian của bài; đo từ header Date mỗi lần mở trang Facebook


def _sync_clock(resp) -> None:
    global _SKEW
    with contextlib.suppress(Exception):
        from email.utils import parsedate_to_datetime
        s = parsedate_to_datetime(resp.headers["date"]).timestamp() - time.time()
        _SKEW = s if abs(s) > 5 else 0.0


def now() -> int:
    """Giờ hiện tại theo đồng hồ Facebook (để so với giờ đăng bài Facebook trả về)."""
    return int(time.time() + _SKEW)


def match_post(posts: list[dict], text: str, since: int, strict: bool = False, skip=()) -> str:
    """Chọn link bài vừa đăng trong danh sách {url, title, created_at}.
    - Bài phải đăng trong [since - 5 phút, since + 30 phút] (bài sau đó là bài khác của tool / của người khác).
      Không có giờ đăng: chỉ nhận khi trùng chữ và không ở chế độ chặt.
    - Có chữ: đầu nội dung phải trùng. Không chữ (chỉ ảnh/video): chỉ khi KHÔNG ở chế độ chặt.
    - skip: link đã thuộc việc đăng khác -> không nhận lại.
    Nhiều bài hợp lệ: lấy bài đăng sớm nhất sau `since` (bài vừa đăng), không lấy bài mới nhất.
    strict=True: đang xác nhận bài 'chưa rõ đã lên' -> thà không thấy còn hơn báo nhầm bài khác là đã đăng."""
    want = _norm(text)[:40]
    hit, hit_t = "", 0
    for p in posts:
        if not p.get("url") or p["url"] in skip:
            continue
        t = p.get("created_at") or 0
        if t and not (since - SKEW_BACK <= t <= since + LINK_WINDOW):
            continue
        if not t and (strict or not want):
            continue
        if not want:
            if strict:
                return ""
        else:
            got = _norm(p.get("title") or "")
            if not (got and (got.startswith(want[:30]) or want.startswith(got[:30]))):
                continue
        if not t:
            if not hit:
                hit = p["url"]
            continue
        # ưu tiên bài đăng từ `since` trở đi (bài sớm nhất); bài trong 5 phút lệch giờ trước `since` chỉ là dự phòng
        rank = (0, t) if t >= since else (1, -t)
        if not hit_t or rank < hit_t:
            hit, hit_t = p["url"], rank
    return hit


def _find_post_link(page, asset_id: str, text: str, since: int, strict: bool = False, skip=()) -> str:
    """Mở bảng Đã đăng, tìm bài vừa đăng (cùng đầu nội dung, đăng sau `since`) -> link bài. Không thấy -> ""."""
    bodies: list[str] = []

    def on_resp(r):
        if "graphql" in r.url:
            with contextlib.suppress(Exception):
                bodies.append(r.text())
    page.on("response", on_resp)
    try:
        page.goto(PUBLISHED.format(asset_id=asset_id), wait_until="domcontentloaded", timeout=NAV_MS)
        for _ in range(12):
            page.wait_for_timeout(2500)
            scripts = page.evaluate("() => [...document.querySelectorAll('script[type=\"application/json\"]')]"
                                    ".map(s => s.textContent).filter(t => t.includes('FB_PAGE_POST'))")
            url = match_post(parse_posts(list(bodies) + scripts), text, since, strict, skip)
            if url:
                return url
        return ""
    finally:     # gỡ bộ nghe: không thì lúc đóng trình duyệt nó còn đọc phản hồi dở -> in lỗi rác
        with contextlib.suppress(Exception):
            page.remove_listener("response", on_resp)


def _wait_confirm(page, before: str, composer_part: str, log_dir: Path, stamp: str) -> str:
    """Sau khi bấm Đăng / Chia sẻ: chờ Facebook xác nhận (rời trình soạn, câu báo đã đăng, hoặc vòng xoay 'đang đăng'
    tắt mà không báo lỗi). Trả ảnh chụp; không xác nhận được -> PostError."""
    ok, why, busy_seen = False, "", False
    end = time.time() + CONFIRM_S
    while time.time() < end:
        page.wait_for_timeout(2000)
        if any(w in page.url for w in ("/login", "checkpoint")):
            raise PostError("Facebook chuyển sang trang đăng nhập / kiểm tra bảo mật sau khi bấm Đăng — "
                            "chưa chắc đã đăng, kiểm tra Page", _shot(page, log_dir, stamp, "after"), kind="unsure")
        if composer_part not in page.url:
            ok = True
            break
        try:
            body = page.inner_text("body").lower()
        except Exception:       # noqa: BLE001
            continue
        # "Đang đăng bài viết…" = Facebook còn đang gửi: chưa được rời trang, chờ tới khi nó biến mất
        if any(p in body and p not in before for p in BUSY_PHRASES):
            busy_seen = True
            continue
        if any(p in body and p not in before for p in DONE_PHRASES):
            ok = True
            break
        if busy_seen and not any(p in body and p not in before for p in ERR_PHRASES):
            ok = True                       # vòng xoay đã tắt, không báo lỗi -> đã đăng xong
            break
        bad = next((p for p in ERR_PHRASES if p in body and p not in before), "")
        if bad:
            why = bad
            break
        nn = _btn(page, L_NOT_NOW)          # hộp gợi ý quảng cáo / boost bài
        if nn.count() and nn.first.is_visible():
            with contextlib.suppress(Exception):
                nn.first.click(timeout=5000)
    shot = _shot(page, log_dir, stamp, "done" if ok else "after")
    if ok:                                  # đóng hộp xác nhận (nút "Xong") trước khi sang trang khác
        with contextlib.suppress(Exception):
            done = _btn(page, ("Xong", "Done"))
            if done.count() and done.last.is_visible():
                done.last.click(timeout=5000)
                page.wait_for_timeout(1000)
    if not ok:
        if why:     # đã bấm Đăng: câu báo lỗi có thể đến từ chỗ khác trên trang -> để tool dò bài, không báo "chưa lên"
            raise PostError(f"Facebook báo '{why}' sau khi bấm Đăng — chưa chắc bài đã lên", shot, kind="unsure")
        raise PostError("Bấm Đăng nhưng chưa thấy Facebook xác nhận — bài có thể đã lên (video xử lý chậm)", shot,
                        kind="unsure")
    return shot


VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".avi", ".mkv", ".3gp"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".heic", ".heif"}


def reel_parts(files: list[Path]) -> tuple[Path, Path | None] | None:
    """Bài có đúng 1 video (+ tối đa 1 ảnh làm ảnh bìa) -> đăng Reel: trả (video, ảnh bìa). Khác -> None (bài thường)."""
    vids = [f for f in files if Path(f).suffix.lower() in VIDEO_EXT]
    pics = [f for f in files if Path(f).suffix.lower() not in VIDEO_EXT]
    if len(vids) == 1 and len(pics) <= 1 and all(Path(f).suffix.lower() in IMAGE_EXT for f in pics):
        return Path(vids[0]), (Path(pics[0]) if pics else None)
    return None


REELS = "https://business.facebook.com/latest/reels_composer/?asset_id={asset_id}&locale=vi_VN"


def publish_reel(acc: Path, asset_id: str, page_name: str, text: str, video: Path, cover: Path | None,
                 log_dir: Path, show_browser: bool = False, dry_run: bool = False, on_step=lambda s: None) -> dict:
    """Đăng Reel qua Business Suite › Tạo thước phim (đo 2026-12-10, tiếng Việt):
    bước Tạo: 'Thêm video' -> file; ô Mô tả (textbox); Hình thu nhỏ › nút 'Tải hình ảnh lên' -> link 'Tải hình ảnh lên'
    -> file ảnh bìa; 'Tiếp' -> bước Chỉnh sửa; 'Tiếp' -> bước Chia sẻ ('Chia sẻ ngay' mặc định) -> nút 'Chia sẻ' cuối."""
    from playwright.sync_api import sync_playwright
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    with sync_playwright() as pw:
        on_step("Mở hồ sơ trình duyệt")
        try:
            ctx = browsers.attach(pw, acc, headless=not show_browser)
        except browsers.BrowserError as e:
            raise PostError(str(e)) from e
        try:
            if not logged_in(ctx):
                raise PostError("Phiên Facebook của tài khoản này đã hết — tab Kết nối, bấm Đăng nhập lại",
                                kind="session")
            page = browsers.work_page(ctx)
            page.set_default_timeout(ACTION_MS)
            page.set_default_navigation_timeout(NAV_MS)
            clicked = False         # đã bấm Đăng/Chia sẻ chưa — sau đó mọi lỗi đều là "chưa chắc đã đăng"
            try:
                on_step("Mở Business Suite › Tạo thước phim (Reel)")
                _sync_clock(page.goto(REELS.format(asset_id=asset_id), wait_until="domcontentloaded", timeout=NAV_MS))
                add = _btn(page, ("Thêm video", "Add video")).first
                try:
                    _wait_ready(page, add, WAIT_MS)
                except Exception as e:
                    why = blocked(page)
                    if why:
                        raise _block_error(page, log_dir, stamp, why) from e
                    raise _stuck(page, log_dir, stamp, "Mở trình tạo Reel", "không thấy nút Thêm video") from e
                page.wait_for_timeout(2000)
                if _url_asset(page.url) != str(asset_id):
                    raise PostError(f"Business Suite đã chuyển sang Page khác — tài khoản còn quản lý '{page_name}'? "
                                    "Dừng để tránh đăng nhầm.", kind="page")
                if page.get_by_text(page_name, exact=True).count() == 0:
                    raise PostError(f"Ô 'Đăng lên' không phải Page '{page_name}' — dừng để tránh đăng nhầm",
                                    kind="page")

                on_step("Tải video lên")
                with page.expect_file_chooser(timeout=60_000) as fc:
                    add.click()
                _set_files(page, fc.value.element, [video])

                if text.strip():
                    on_step("Điền mô tả")
                    _fill_text(page, text, log_dir, stamp)
                    with contextlib.suppress(Exception):
                        page.evaluate("() => { const a = document.activeElement; if (a && a.blur) a.blur(); }")

                on_step("Chờ Facebook xử lý video")
                thumb_tab = _btn(page, ("Tải hình ảnh lên", "Upload image")).first
                try:
                    thumb_tab.wait_for(timeout=UPLOAD_S * 1000)
                except Exception as e:
                    raise _stuck(page, log_dir, stamp, "Tải video lên", "không thấy mục Hình thu nhỏ") from e

                if cover:
                    on_step("Đặt ảnh bìa (hình thu nhỏ)")
                    thumb_tab.scroll_into_view_if_needed()
                    thumb_tab.click()
                    page.wait_for_timeout(1500)
                    link = page.locator("a", has_text=re.compile(r"^(Tải hình ảnh lên|Upload image)$", re.I)).first
                    try:
                        with page.expect_file_chooser(timeout=30_000) as fc:
                            link.click()
                        fc.value.set_files(str(cover))
                    except Exception as e:
                        raise _stuck(page, log_dir, stamp, "Đặt ảnh bìa", "không mở được hộp chọn ảnh thu nhỏ") from e
                    ok = False
                    for _ in range(30):
                        page.wait_for_timeout(1000)
                        if page.get_by_text(re.compile(r"^(Thay đổi hình ảnh|Change image)$", re.I)).count():
                            ok = True
                            break
                    if not ok:
                        raise _stuck(page, log_dir, stamp, "Đặt ảnh bìa", "ảnh bìa chưa được nhận")

                nxt = _btn(page, ("Tiếp", "Next"))
                for stage in ("Chỉnh sửa", "Chia sẻ"):
                    deadline = time.time() + UPLOAD_S
                    while time.time() < deadline:
                        b = nxt.last
                        if b.count() and b.is_enabled() and not _reel_uploading(page):
                            break
                        page.wait_for_timeout(2000)
                    else:
                        raise _stuck(page, log_dir, stamp, f"Sang bước {stage}", "nút Tiếp chưa bấm được")
                    on_step(f"Sang bước {stage}")
                    nxt.last.click()
                    page.wait_for_timeout(3000)

                share = _btn(page, ("Chia sẻ", "Share")).last
                if not page.get_by_text(re.compile(r"^(Chia sẻ ngay|Share now)$", re.I)).count() or not share.count():
                    raise _stuck(page, log_dir, stamp, "Bước Chia sẻ", "không thấy nút Chia sẻ")
                with contextlib.suppress(Exception):          # chắc chắn chọn "Chia sẻ ngay" (không lên lịch)
                    page.get_by_text(re.compile(r"^(Chia sẻ ngay|Share now)$", re.I)).first.click(timeout=5000)
                    page.wait_for_timeout(800)
                shot = _shot(page, log_dir, stamp, "ready")
                if dry_run:
                    return {"status": "dry_run", "url": "", "shot": shot}

                on_step("Bấm Chia sẻ")
                before = page.inner_text("body").lower()
                start = now()
                clicked = True
                share.click()
                shot = _wait_confirm(page, before, "/reels_composer", log_dir, stamp)
                url = ""
                on_step("Lấy link Reel")
                try:
                    url = _find_post_link(page, asset_id, text, start)
                except Exception as e:      # noqa: BLE001
                    print("Không lấy được link Reel:", e, flush=True)
                return {"status": "published", "url": url, "shot": shot, "posted_at": start}
            except PostError as e:
                if clicked and e.kind in ("temp", "checkpoint"):
                    e.kind = "unsure"
                raise
            except Exception as e:
                raise PostError(f"{type(e).__name__}: {str(e)[:300]}", _shot(page, log_dir, stamp, "error"),
                                kind="unsure" if clicked else "temp") from e
        finally:
            ctx.close()


def find_link(acc: Path, asset_id: str, text: str, since: int, strict: bool = False, skip=()) -> str:
    """Tìm lại link bài đã đăng (video: Facebook xử lý vài phút mới hiện trong mục Đã đăng). Chạy ẩn."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        ctx = browsers.attach(pw, acc, headless=True)
        try:
            return _find_post_link(browsers.work_page(ctx), asset_id, text, since, strict, skip)
        finally:
            ctx.close()


def publish(acc: Path, asset_id: str, page_name: str, text: str, files: list[Path], log_dir: Path,
            show_browser: bool = False, dry_run: bool = False, on_step=lambda s: None) -> dict:
    """Đăng 1 bài lên Page bằng hồ sơ của tài khoản (thư mục acc). dry_run=True: làm hết các bước nhưng KHÔNG bấm Đăng.
    Trả về {"status": "published"|"dry_run", "url": link bài (nếu lấy được), "shot": ảnh chụp}."""
    from playwright.sync_api import sync_playwright
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    files = [Path(f) for f in files]
    if not text.strip() and not files:
        raise PostError("Bài trống (không có chữ lẫn ảnh/video)", kind="content")
    with sync_playwright() as pw:
        on_step("Mở hồ sơ trình duyệt")
        try:
            ctx = browsers.attach(pw, acc, headless=not show_browser)
        except browsers.BrowserError as e:
            raise PostError(str(e)) from e
        try:
            if not logged_in(ctx):
                raise PostError("Phiên Facebook của tài khoản này đã hết — tab Kết nối, bấm Đăng nhập lại",
                                kind="session")
            page = browsers.work_page(ctx)
            page.set_default_timeout(ACTION_MS)
            page.set_default_navigation_timeout(NAV_MS)
            clicked = False         # đã bấm Đăng/Chia sẻ chưa — sau đó mọi lỗi đều là "chưa chắc đã đăng"
            try:
                on_step("Mở Business Suite › Tạo bài viết")
                _sync_clock(page.goto(COMPOSER.format(asset_id=asset_id), wait_until="domcontentloaded",
                                      timeout=NAV_MS))
                add = _btn(page, L_ADD_MEDIA).first
                try:
                    _wait_ready(page, add, WAIT_MS)
                except Exception as e:
                    why = blocked(page)
                    if why:
                        raise _block_error(page, log_dir, stamp, why) from e
                    raise _stuck(page, log_dir, stamp, "Mở trình tạo bài viết", "không thấy nút Thêm ảnh/video") from e
                page.wait_for_timeout(2000)
                if _url_asset(page.url) != str(asset_id):
                    raise PostError(f"Business Suite đã chuyển sang Page khác — tài khoản còn quản lý '{page_name}'? "
                                    "Dừng để tránh đăng nhầm.", kind="page")
                if page.get_by_text(page_name, exact=True).count() == 0:
                    raise PostError(f"Ô 'Đăng lên' không phải Page '{page_name}' — dừng để tránh đăng nhầm",
                                    kind="page")

                if text.strip():
                    on_step("Điền nội dung")
                    _fill_text(page, text, log_dir, stamp)
                    _click_away(page)
                    page.wait_for_timeout(500)

                if files:
                    on_step(f"Tải {len(files)} ảnh/video lên")
                    with page.expect_file_chooser(timeout=60_000) as fc:
                        add.click()
                    _set_files(page, fc.value.element, files)
                    page.wait_for_timeout(3000)

                on_step("Chờ Facebook xử lý")
                post_btn = _btn(page, L_POST).last
                deadline, calm = time.time() + (UPLOAD_S if files else 60), 0
                while time.time() < deadline:
                    ok = post_btn.count() > 0 and post_btn.is_enabled() and not _uploading(page)
                    calm = calm + 1 if ok else 0
                    if calm >= 3:
                        break
                    page.wait_for_timeout(2000)
                else:
                    raise _stuck(page, log_dir, stamp, "Chờ tải ảnh/video", "nút Đăng chưa bấm được")
                shot = _shot(page, log_dir, stamp, "ready")
                if dry_run:
                    return {"status": "dry_run", "url": "", "shot": shot}

                on_step("Bấm Đăng")
                before = page.inner_text("body").lower()
                start = now()
                clicked = True
                post_btn.click()
                shot = _wait_confirm(page, before, "/composer", log_dir, stamp)
                url = ""
                on_step("Lấy link bài")
                try:
                    url = _find_post_link(page, asset_id, text, start)
                except Exception as e:      # noqa: BLE001 — bài đã lên, lỗi lấy link không tính là lỗi đăng
                    print("Không lấy được link bài:", e, flush=True)
                return {"status": "published", "url": url, "shot": shot, "posted_at": start}
            except PostError as e:
                if clicked and e.kind in ("temp", "checkpoint"):
                    e.kind = "unsure"
                raise
            except Exception as e:
                raise PostError(f"{type(e).__name__}: {str(e)[:300]}", _shot(page, log_dir, stamp, "error"),
                                kind="unsure" if clicked else "temp") from e
        finally:
            ctx.close()


# ---------------- trang cá nhân (facebook.com) ----------------
HOME = "https://www.facebook.com/"
L_WHATS_ON = re.compile(r"bạn đang nghĩ gì|what's on your mind|what’s on your mind", re.I)
L_PHOTO = ("Ảnh/video", "Photo/video", "Ảnh/Video", "Photo/Video")
L_NEXT = ("Tiếp", "Next")


def profile_url(uid: str) -> str:
    return f"https://www.facebook.com/profile.php?id={uid}"


def _as_self(ctx, uid: str) -> str:
    """Đang dùng Facebook bằng chính tài khoản (không phải 'chuyển sang Trang')? -> "" nếu đúng, không thì lý do."""
    ck = {c["name"]: c["value"] for c in ctx.cookies("https://www.facebook.com")}
    if uid and ck.get("c_user") != str(uid):
        return "Hồ sơ trình duyệt đang đăng nhập tài khoản Facebook khác — bấm Đăng nhập lại / Quét lại"
    if ck.get("i_user"):
        return ("Tài khoản đang dùng Facebook với tư cách 1 Trang (đã 'chuyển sang Trang') — mở trình duyệt của "
                "tài khoản, chuyển về trang cá nhân rồi thử lại")
    return ""


# quyền riêng tư bài trang cá nhân: nút dưới tên trong hộp Tạo bài viết (aria-label kiểu 'Chỉnh sửa quyền riêng tư.
# Đang chia sẻ với Công khai.') -> khung 'Chọn đối tượng' (mỗi dòng role=radio: tên + mô tả) -> 'Xong'
PRIVACY = {"public": ("Công khai", "Public"), "friends": ("Bạn bè", "Friends"), "only_me": ("Chỉ mình tôi", "Only me")}
L_AUDIENCE = re.compile(r"quyền riêng tư|đối tượng|chia sẻ với|privacy|audience|sharing with", re.I)
L_DONE = ("Xong", "Done", "Lưu", "Save", "Áp dụng", "Apply")
L_DEFAULT_AUD = re.compile(r"đối tượng mặc định|default audience", re.I)


def audience_is(label: str, want: str) -> bool:
    """Chữ trên nút đối tượng ('… Đang chia sẻ với Bạn bè.') có đúng là `want` không. 'Bạn bè của bạn bè',
    'Bạn bè ngoại trừ…' không tính là 'Bạn bè'."""
    s = re.sub(r"[\s.:;,]+$", "", (label or "").strip()).lower()
    for x in PRIVACY[want]:
        x = x.lower()
        if s == x or (s.endswith(x) and not re.search(r"(của|of)\s+" + re.escape(x) + "$", s)
                      and not s[-len(x) - 1].isalnum()):
            return True
    return False


def _audience_btn(page):
    """Nút đối tượng trong hộp đăng bài đang hiện — có thể nằm ở bước 'Tiếp' (hộp không còn ô nhập chữ)."""
    return page.locator('[role="dialog"]:visible').get_by_role("button", name=L_AUDIENCE).last


def _audience_now(b) -> list[str]:
    out = []
    for f in (lambda: b.get_attribute("aria-label", timeout=3000), lambda: b.inner_text(timeout=3000)):
        with contextlib.suppress(Exception):
            v = f()
            if v:
                out.append(v.strip())
    return out


def _set_audience(page, want: str, log_dir, stamp, on_step) -> bool:
    """Đặt đối tượng của bài. False = không thấy nút chọn đối tượng ở khung này (có bản Facebook để ở bước 'Tiếp');
    đã thấy nút mà không đặt được -> PostError (chưa bấm Đăng nên thử lại được)."""
    names = PRIVACY[want]
    b = _audience_btn(page)
    if not b.count():
        return False
    if any(audience_is(x, want) for x in _audience_now(b)):
        return True
    step = f"Đặt quyền riêng tư: {names[0]}"
    on_step(step)
    b.click()
    # khung 'Chọn đối tượng' là 1 hộp thoại MỚI; hộp Tạo bài viết vẫn nằm trong trang (ẩn) -> không lấy '.last' bừa
    pane = page.locator('[role="dialog"]').filter(has=page.locator('input[type="radio"], [role="radio"]')).last
    for _ in range(20):
        page.wait_for_timeout(500)
        if pane.count():
            break
    # mỗi dòng: ô radio ẩn (không nhãn) + chữ '<tên>\n<mô tả>' ở phần tử bọc ngoài (đo 2026-12-18) -> tìm dòng có
    # dòng đầu đúng tên, đánh dấu để bấm; cùng lúc bỏ tick 'Đặt làm đối tượng mặc định' (chỉ đổi cho bài này)
    found = pane.evaluate("""(d, names) => {
        const want = names.map(x => x.toLowerCase());
        const rowOf = el => { let r = el;
            while (r && r !== d && !(r.innerText || '').trim()) r = r.parentElement;
            return r && r !== d ? r : null; };
        d.querySelectorAll('[data-tt-pick],[data-tt-def],[data-tt-def-row]').forEach(e => {
            delete e.dataset.ttPick; delete e.dataset.ttDef; delete e.dataset.ttDefRow; });
        let hit = false;
        for (const r of d.querySelectorAll('input[type=radio], [role=radio]')) {
            const row = rowOf(r);
            const first = (row?.innerText || '').trim().split('\\n')[0].trim().toLowerCase();
            if (want.includes(first)) { row.dataset.ttPick = '1'; hit = true; break; }
        }
        for (const c of d.querySelectorAll('input[type=checkbox], [role=checkbox]')) {
            const row = rowOf(c);
            const on = c.getAttribute('aria-checked') === 'true' || c.checked === true;
            if (on && /đối tượng mặc định|default audience/i.test(row?.innerText || '')) {
                c.dataset.ttDef = '1'; row.dataset.ttDefRow = '1'; }
        }
        return hit;
    }""", list(names))
    if not found:
        raise _stuck(page, log_dir, stamp, step, f"không thấy lựa chọn '{names[0]}' trong khung Chọn đối tượng")
    pane.locator("[data-tt-pick]").first.click()
    page.wait_for_timeout(800)
    still_js = """d => [...d.querySelectorAll('[data-tt-def]')].some(c =>
            c.getAttribute('aria-checked') === 'true' || c.checked === true)"""
    if pane.locator("[data-tt-def]").count():
        # ô tick là input ẩn (bấm thẳng không ăn) -> bấm dòng chữ 'Đặt làm đối tượng mặc định' như người dùng
        for target in (pane.locator("[data-tt-def-row]").first, pane.get_by_text(L_DEFAULT_AUD).first,
                       pane.locator("[data-tt-def]").first):
            with contextlib.suppress(Exception):
                target.click(timeout=5000)
            page.wait_for_timeout(500)
            if not pane.evaluate(still_js):
                break
        still = pane.evaluate(still_js)
        if still:
            raise _stuck(page, log_dir, stamp, step, "không bỏ tick được 'Đặt làm đối tượng mặc định' — dừng để "
                                                     "không đổi quyền riêng tư mặc định của tài khoản")
    done = pane.get_by_role("button", name=_names(L_DONE)).last
    for _ in range(30):         # máy chậm: nút Xong có khi > 4 s mới bấm được
        if _btn_ready(done):
            done.click()
            break
        page.wait_for_timeout(500)
    b = _audience_btn(page)
    try:
        b.wait_for(state="visible", timeout=15_000)
    except Exception as e:
        raise _stuck(page, log_dir, stamp, step, "hộp Tạo bài viết không quay lại sau khi chọn đối tượng") from e
    page.wait_for_timeout(800)
    now = _audience_now(b)
    if not any(audience_is(x, want) for x in now):
        raise _stuck(page, log_dir, stamp, step,
                     f"đã chọn '{names[0]}' nhưng nút vẫn ghi '{(now or ['?'])[0][:80]}' — dừng để không đăng sai "
                     "quyền riêng tư")
    return True


def _composer(page):
    """Hộp 'Tạo bài viết' đang mở (hộp thoại có ô nhập chữ)."""
    return page.locator('[role="dialog"]').filter(has=page.locator(TEXT_BOX)).last


def _btn_ready(b) -> bool:
    try:
        return b.count() > 0 and b.is_visible() and b.is_enabled() and b.get_attribute("aria-disabled") != "true"
    except Exception:       # noqa: BLE001
        return False


def _upload_s(files) -> float:
    """Thời gian chờ tải lên theo dung lượng (mạng yếu: ~1.5 Mbps) — tối thiểu UPLOAD_S."""
    mb = 0.0
    for f in files:
        with contextlib.suppress(OSError):
            mb += Path(f).stat().st_size / 1e6
    return max(UPLOAD_S, mb * 6)


def _dlg_uploading(dlg, media: bool = True) -> bool:
    """Đang tải ảnh/video? media=False (bài chỉ có chữ): vòng xoay không số % (xem trước link, gợi ý gắn thẻ…)
    không tính là đang tải — trước đây làm bài có link kẹt trước nút Đăng khi mạng chậm."""
    try:
        return dlg.evaluate("""(d, media) => [...d.querySelectorAll('[role=progressbar]')].some(e => {
            const r = e.getBoundingClientRect(); if (!(r.width > 0 && r.height > 0)) return false;
            const raw = e.getAttribute('aria-valuenow'); if (raw === null) return media;
            const v = parseFloat(raw); return !(v >= 100); })""", media)
    except Exception:       # noqa: BLE001
        return False


POST_URL = re.compile(r"/(posts|permalink|videos|reel|photo)|story_fbid|fbid=")


def _walk_stories(o, out: dict) -> None:
    """Bài trên tường trong JSON của Facebook: nút Story. 1 bài có thể nằm ở NHIỀU nút cùng post_id (đo 2026-12-18:
    nút có 'url' không kèm chữ / giờ; nút có chữ + creation_time lại ghi link ở 'permalink_url') -> gộp theo post_id."""
    if isinstance(o, dict):
        if o.get("__typename") == "Story":
            url = next((u for u in (o.get("permalink_url"), o.get("url"))
                        if isinstance(u, str) and POST_URL.search(u)), "")
            found = {"text": "", "time": 0}
            _story_bits(o, found, 0)
            key = str(o.get("post_id") or o.get("id") or url)
            if key and (url or found["text"] or found["time"]):
                cur = out.setdefault(key, {"post_id": key, "url": "", "title": "", "created_at": 0})
                cur["url"] = cur["url"] or url
                cur["title"] = cur["title"] or found["text"]
                cur["created_at"] = max(cur["created_at"], found["time"])
        for v in o.values():
            _walk_stories(v, out)
    elif isinstance(o, list):
        for v in o:
            _walk_stories(v, out)


def _story_bits(o, found: dict, depth: int) -> None:
    if depth > 40:
        return
    if isinstance(o, dict):
        m = o.get("message")
        if not found["text"] and isinstance(m, dict) and isinstance(m.get("text"), str):
            found["text"] = m["text"]
        t = o.get("creation_time")
        if isinstance(t, int) and t > found["time"]:
            found["time"] = t
        for v in o.values():
            _story_bits(v, found, depth + 1)
    elif isinstance(o, list):
        for v in o:
            _story_bits(v, found, depth + 1)


def parse_stories(texts: list[str]) -> list[dict]:
    out: dict[str, dict] = {}
    for t in texts:
        if '"Story"' not in t:
            continue
        for line in t.splitlines():
            line = line.strip()
            if line.startswith("for (;;);"):
                line = line[9:]
            try:
                _walk_stories(json.loads(line), out)
            except ValueError:
                continue
    return sorted((p for p in out.values() if p["url"]), key=lambda p: -p["created_at"])


def _find_profile_link(page, uid: str, text: str, since: int, strict: bool = False, skip=()) -> str:
    """Mở tường của tài khoản, tìm bài vừa đăng (cùng đầu nội dung, đăng sau `since`) -> link. Không thấy -> ""."""
    bodies: list[str] = []

    def on_resp(r):
        if "graphql" in r.url:
            with contextlib.suppress(Exception):
                bodies.append(r.text())
    page.on("response", on_resp)
    try:
        page.goto(profile_url(uid), wait_until="domcontentloaded", timeout=NAV_MS)
        for i in range(10):
            page.wait_for_timeout(2500)
            if i in (3, 6):
                with contextlib.suppress(Exception):
                    page.mouse.wheel(0, 1600)       # tải thêm vài bài
            scripts = page.evaluate("() => [...document.querySelectorAll('script[type=\"application/json\"]')]"
                                    ".map(s => s.textContent).filter(t => t.includes('\"Story\"'))")
            url = match_post(parse_stories(list(bodies) + scripts), text, since, strict, skip)
            if url:
                return url
        return ""
    finally:     # gỡ bộ nghe: không thì lúc đóng trình duyệt nó còn đọc phản hồi dở -> in lỗi rác
        with contextlib.suppress(Exception):
            page.remove_listener("response", on_resp)


def find_profile_link(acc: Path, uid: str, text: str, since: int, strict: bool = False, skip=()) -> str:
    """Tìm lại link bài đã đăng trên trang cá nhân (video xử lý chậm / chưa rõ đã lên). Chạy ẩn."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        ctx = browsers.attach(pw, acc, headless=True)
        try:
            return _find_profile_link(browsers.work_page(ctx), uid, text, since, strict, skip)
        finally:
            ctx.close()


def publish_profile(acc: Path, uid: str, name: str, text: str, files: list[Path], log_dir: Path,
                    show_browser: bool = False, dry_run: bool = False, on_step=lambda s: None,
                    privacy: str = "") -> dict:
    """Đăng 1 bài lên trang cá nhân của tài khoản (uid = mã người dùng).
    privacy: '' = giữ đối tượng Facebook đang chọn sẵn; 'public' | 'friends' | 'only_me' = đặt cho riêng bài này
    (không đổi mặc định của tài khoản; không đặt được thì KHÔNG đăng).
    facebook.com (đo 2026-12, tiếng Việt): ô '<tên> ơi, bạn đang nghĩ gì thế?' -> hộp 'Tạo bài viết' (ô chữ
    contenteditable role=textbox, nút 'Ảnh/video' -> ô chọn file nhiều ảnh + video) -> 'Đăng' (có bản hiện 'Tiếp' trước).
    dry_run=True: làm hết các bước nhưng KHÔNG bấm Đăng."""
    from playwright.sync_api import sync_playwright
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    files = [Path(f) for f in files]
    if not text.strip() and not files:
        raise PostError("Bài trống (không có chữ lẫn ảnh/video)", kind="content")
    if privacy and privacy not in PRIVACY:
        raise PostError(f"Quyền riêng tư không hợp lệ: {privacy}", kind="content")
    with sync_playwright() as pw:
        on_step("Mở hồ sơ trình duyệt")
        try:
            ctx = browsers.attach(pw, acc, headless=not show_browser)
        except browsers.BrowserError as e:
            raise PostError(str(e)) from e
        try:
            if not logged_in(ctx):
                raise PostError("Phiên Facebook của tài khoản này đã hết — tab Kết nối, bấm Đăng nhập lại",
                                kind="session")
            why = _as_self(ctx, uid)
            if why:
                raise PostError(why + " — dừng để tránh đăng nhầm.", kind="page")
            page = browsers.work_page(ctx)
            page.set_default_timeout(ACTION_MS)
            page.set_default_navigation_timeout(NAV_MS)
            clicked = False
            try:
                on_step("Mở Facebook › Tạo bài viết (trang cá nhân)")
                _sync_clock(page.goto(HOME, wait_until="domcontentloaded", timeout=NAV_MS))
                _wake_page(page)
                opener = page.get_by_role("button", name=L_WHATS_ON).first
                try:
                    _wait_ready(page, opener, WAIT_MS)
                except Exception as e:
                    why = blocked(page)
                    if why:
                        raise _block_error(page, log_dir, stamp, why) from e
                    opener = page.get_by_text(L_WHATS_ON).first
                    if not opener.count():
                        raise _stuck(page, log_dir, stamp, "Mở ô Tạo bài viết",
                                     "không thấy ô 'Bạn đang nghĩ gì?' trên trang chủ" + _lang_hint(page)) from e
                page.wait_for_timeout(1500)
                if _as_self(ctx, uid):
                    raise PostError(_as_self(ctx, uid) + " — dừng để tránh đăng nhầm.", kind="page")
                _dismiss_overlays(page)
                _close_push_prompt(page)
                try:
                    opener.click(timeout=20_000)
                except Exception:       # noqa: BLE001 — có hộp che: đóng rồi bấm lại 1 lần
                    _dismiss_overlays(page)
                    _close_push_prompt(page)
                    opener.click(timeout=30_000)
                dlg = _composer(page)
                try:
                    dlg.wait_for(state="visible", timeout=60_000)
                except Exception as e:
                    raise _stuck(page, log_dir, stamp, "Mở ô Tạo bài viết", "hộp Tạo bài viết không mở") from e
                page.wait_for_timeout(1500)
                _dismiss_overlays(page)
                aud_ok = not privacy or _set_audience(page, privacy, log_dir, stamp, on_step)

                if text.strip():
                    on_step("Điền nội dung")
                    _fill_text(page, text, log_dir, stamp, root=dlg)
                    _click_away(page)
                    page.wait_for_timeout(500)

                if files:
                    on_step(f"Tải {len(files)} ảnh/video lên")
                    inp = dlg.locator('input[type="file"]')
                    if not inp.count():
                        b = dlg.get_by_role("button", name=_names(L_PHOTO)).first
                        if not b.count():
                            raise _stuck(page, log_dir, stamp, "Thêm ảnh/video", "không thấy nút Ảnh/video")
                        b.click()
                        for _ in range(20):
                            page.wait_for_timeout(500)
                            if inp.count():
                                break
                    if not inp.count():
                        raise _stuck(page, log_dir, stamp, "Thêm ảnh/video", "không thấy ô chọn file")
                    _set_files(page, inp.first, files)
                    page.wait_for_timeout(3000)

                on_step("Chờ Facebook xử lý")
                post_btn = dlg.get_by_role("button", name=_names(L_POST)).last
                nxt = dlg.get_by_role("button", name=_names(L_NEXT)).last
                deadline, calm, went_next = time.time() + (_upload_s(files) if files else 180), 0, False
                while time.time() < deadline:
                    busy = _dlg_uploading(dlg, media=bool(files))
                    if not busy and not went_next and not _btn_ready(post_btn) and _btn_ready(nxt):
                        on_step("Sang bước tiếp")        # bản Facebook có bước 'Tiếp' (cài đặt bài) trước 'Đăng'
                        nxt.click()
                        went_next = True
                        page.wait_for_timeout(2500)
                        step2 = page.locator('[role="dialog"]:visible').filter(
                            has=page.get_by_role("button", name=_names(L_POST))).last
                        post_btn = step2.get_by_role("button", name=_names(L_POST)).last
                        if not aud_ok:              # bản có bước 'Tiếp': nút đối tượng nằm ở khung Cài đặt bài viết
                            aud_ok = _set_audience(page, privacy, log_dir, stamp, on_step)
                        continue
                    calm = calm + 1 if (_btn_ready(post_btn) and not busy) else 0
                    if calm >= 3:
                        break
                    page.wait_for_timeout(2000)
                else:
                    raise _stuck(page, log_dir, stamp, "Chờ tải ảnh/video", "nút Đăng chưa bấm được")
                if not aud_ok:
                    aud_ok = _set_audience(page, privacy, log_dir, stamp, on_step)
                if not aud_ok:
                    raise _stuck(page, log_dir, stamp, f"Đặt quyền riêng tư: {PRIVACY[privacy][0]}",
                                 "không thấy nút chọn đối tượng trong hộp Tạo bài viết — dừng để không đăng sai "
                                 "quyền riêng tư")
                shot = _shot(page, log_dir, stamp, "ready")
                if dry_run:
                    return {"status": "dry_run", "url": "", "shot": shot}

                on_step("Bấm Đăng")
                if went_next:       # sau 'Tiếp' hộp đang hiện là khung Cài đặt bài (không có ô soạn chữ)
                    dlg = page.locator('[role="dialog"]:visible').filter(
                        has=page.get_by_role("button", name=_names(L_POST))).last
                _dismiss_overlays(page)
                try:                # giữ đúng phần tử hộp đang đăng: hộp khác bật lên không làm tưởng hộp này chưa đóng
                    dlg_el = dlg.element_handle(timeout=5000)
                except Exception:       # noqa: BLE001
                    dlg_el = None
                try:
                    before = dlg.inner_text(timeout=5000).lower()   # chữ bài viết: không được coi là câu báo của Facebook
                except Exception:       # noqa: BLE001
                    before = text.lower()
                start = now()
                clicked = True
                post_btn.click()
                ok, why = False, ""
                end = time.time() + CONFIRM_S
                while time.time() < end:
                    page.wait_for_timeout(2000)
                    if any(w in page.url for w in ("/login", "checkpoint")):
                        raise PostError("Facebook chuyển sang trang đăng nhập / kiểm tra bảo mật sau khi bấm Đăng — "
                                        "chưa chắc đã đăng, kiểm tra trang cá nhân",
                                        _shot(page, log_dir, stamp, "after"), kind="unsure")
                    try:
                        if dlg_el is not None:
                            gone = not dlg_el.evaluate("e => e.isConnected && e.getClientRects().length > 0")
                        else:
                            gone = not dlg.count() or not dlg.is_visible()
                    except Exception:       # noqa: BLE001
                        gone = True
                    if gone:
                        ok = True
                        break
                    try:
                        body = dlg.inner_text(timeout=3000).lower()
                    except Exception:       # noqa: BLE001
                        continue
                    if any(p in body and p not in before for p in BUSY_PHRASES + ("đang đăng…", "đang đăng...")):
                        continue
                    bad = next((p for p in ERR_PHRASES if p in body and p not in before), "")
                    if bad:
                        why = bad
                        break
                shot = _shot(page, log_dir, stamp, "done" if ok else "after")
                if not ok:
                    if why:     # đã bấm Đăng -> không khẳng định bài chưa lên; để tool dò bài
                        raise PostError(f"Facebook báo '{why}' sau khi bấm Đăng — chưa chắc bài đã lên", shot,
                                        kind="unsure")
                    raise PostError("Bấm Đăng nhưng hộp Tạo bài viết chưa đóng — bài có thể đã lên", shot,
                                    kind="unsure")
                page.wait_for_timeout(3000)
                url = ""
                on_step("Lấy link bài")
                try:
                    url = _find_profile_link(page, uid, text, start)
                except Exception as e:      # noqa: BLE001 — bài đã lên, lỗi lấy link không tính là lỗi đăng
                    print("Không lấy được link bài trang cá nhân:", e, flush=True)
                return {"status": "published", "url": url, "shot": shot, "posted_at": start}
            except PostError as e:
                if clicked and e.kind in ("temp", "checkpoint"):
                    e.kind = "unsure"
                raise
            except Exception as e:
                raise PostError(f"{type(e).__name__}: {str(e)[:300]}", _shot(page, log_dir, stamp, "error"),
                                kind="unsure" if clicked else "temp") from e
        finally:
            ctx.close()


# ---------------- đăng nhập + quét Page (chép từ dytool/fb_browser.py) ----------------
def logged_in(ctx) -> bool:
    return any(c["name"] == "c_user" for c in ctx.cookies("https://www.facebook.com"))


def _url_asset(url: str) -> str:
    """asset_id trên địa chỉ Business Suite (so đúng cả số)."""
    from urllib.parse import parse_qs, urlsplit
    try:
        return (parse_qs(urlsplit(url).query).get("asset_id") or [""])[0]
    except ValueError:
        return ""


def account_name(html: str) -> str:
    """Tên tài khoản Facebook đang đăng nhập (khối CurrentUserInitialData trong trang)."""
    for pat in (r'"CurrentUserInitialData",\[\],\{[^{}]*?"NAME":"((?:[^"\\]|\\.)*)"',
                r'"USER_ID":"\d+"[^{}]{0,200}?"NAME":"((?:[^"\\]|\\.)*)"'):
        m = re.search(pat, html or "")
        if m:
            try:
                name = json.loads(f'"{m.group(1)}"')
            except ValueError:
                continue
            name = " ".join(str(name).split())[:80]
            if name:
                return name
    return ""


def _page_links(page) -> dict[str, str]:
    found: dict[str, str] = {}
    for a in page.query_selector_all('a[href*="facebook.com/"]'):
        name = (a.inner_text() or "").strip()
        href = a.get_attribute("href") or ""
        m = re.search(r"profile\.php\?id=(\d+)|facebook\.com/([A-Za-z0-9.]{5,})/?$", href)
        if not name or "\n" in name or len(name) > 80 or not m or name == "Meta Business Suite":
            continue
        found.setdefault(name, m.group(1) or m.group(2))
    return found


def discover_pages(ctx, on_step=lambda s: None) -> dict:
    """Các Page tài khoản quản lý: {"fb_user", "fb_name", "pages": [{name, profile_id, asset_id}]}.
    asset_id (mã Page trong Business Suite) đọc từ trường delegate_page_id trên trang Page."""
    page = browsers.work_page(ctx)          # dùng tab đang có (không mở cửa sổ thứ 2); ctx.close() dọn tab
    try:
        found: dict[str, str] = {}
        fb_name = ""
        for _attempt in range(2):
            page.goto("https://www.facebook.com/pages/?category=your_pages", wait_until="domcontentloaded",
                      timeout=NAV_MS)
            fb_name = fb_name or account_name(page.content())
            prev, stable = -1, 0
            for _ in range(15):
                page.wait_for_timeout(2000)
                found = _page_links(page)
                on_step(f"Đang đọc danh sách Page… thấy {len(found)}")
                stable = stable + 1 if len(found) == prev and found else 0
                prev = len(found)
                if stable >= 2:
                    break
            if found:
                break
        pages = []
        for i, (name, pid) in enumerate(found.items()):
            on_step(f"Lấy mã Page {i + 1}/{len(found)}: {name}")
            url = (f"https://www.facebook.com/profile.php?id={pid}" if pid.isdecimal()
                   else f"https://www.facebook.com/{pid}")
            page.goto(url, wait_until="domcontentloaded", timeout=NAV_MS)
            m = None
            for _ in range(5):
                page.wait_for_timeout(2000)
                m = re.search(r'"delegate_page_id":"(\d+)"', page.content())
                if m:
                    break
            if m:
                pages.append({"name": name, "profile_id": pid, "asset_id": m.group(1)})
        user = next((c["value"] for c in ctx.cookies("https://www.facebook.com") if c["name"] == "c_user"), "")
        return {"fb_user": user, "fb_name": fb_name, "pages": pages}
    finally:
        with contextlib.suppress(Exception):     # về trang chủ, không để lại trang Page cuối cùng
            page.goto("https://www.facebook.com/", wait_until="commit", timeout=15_000)


def login(acc: Path, on_step=lambda s: None, timeout_min: int = 10) -> dict:
    """Mở cửa sổ hồ sơ tại facebook.com để bạn tự đăng nhập. Đăng nhập xong (có cookie c_user) -> quét Page.
    Đã đăng nhập sẵn thì quét Page luôn (dùng cho nút 'Quét lại Page')."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        # đã đăng nhập sẵn (nút 'Quét lại Page') -> chạy ẩn luôn
        on_step("Kiểm tra phiên đăng nhập")
        ctx = browsers.attach(pw, acc, headless=True)
        try:
            if logged_in(ctx):
                on_step("Tìm các Page bạn quản lý")
                return discover_pages(ctx, on_step)
        finally:
            ctx.close()
        time.sleep(1)
        on_step("Mở trình duyệt")
        ctx = browsers.attach(pw, acc, headless=False)
        try:
            if not logged_in(ctx):
                page = browsers.work_page(ctx)
                with contextlib.suppress(Exception):
                    page.goto("https://www.facebook.com/", wait_until="domcontentloaded", timeout=90_000)
                on_step("Chờ bạn đăng nhập Facebook trong cửa sổ vừa mở")
                deadline = time.time() + timeout_min * 60
                while time.time() < deadline:
                    try:
                        if not ctx.pages:
                            raise RuntimeError("closed")
                        if logged_in(ctx):
                            break
                    except Exception as e:      # noqa: BLE001 — cửa sổ bị đóng
                        raise PostError("Cửa sổ đăng nhập đã bị đóng trước khi đăng nhập xong") from e
                    time.sleep(2)
                else:
                    raise PostError(f"Hết {timeout_min} phút mà chưa đăng nhập Facebook")
                time.sleep(3)
            shared = getattr(ctx, "_tt_shared", False)      # cửa sổ do bạn tự mở (nút Mở trình duyệt) -> để nguyên
            if shared:
                on_step("Tìm các Page bạn quản lý")
                return discover_pages(ctx, on_step)
        finally:
            ctx.close()                 # như dytool: đăng nhập xong là đóng cửa sổ (nhân lưu cookie khi đóng)
        on_step("Đã đăng nhập — đóng cửa sổ, tìm các Page bạn quản lý (chạy ẩn)")
        time.sleep(1.5)
        ctx = browsers.attach(pw, acc, headless=True)
        try:
            if not logged_in(ctx):
                raise PostError("Không giữ được phiên Facebook sau khi đóng cửa sổ — bấm Đăng nhập lại")
            return discover_pages(ctx, on_step)
        finally:
            ctx.close()


# ---------------- đọc bảng bài đã đăng của Business Suite (lấy link bài) ----------------
def _walk_posts(o, out: dict) -> None:
    if isinstance(o, dict):
        if o.get("entity_type") == "FB_PAGE_POST" and o.get("entity_id") and "title" in o:
            vid = (o.get("video") or {}).get("id") or ""
            owner = str((o.get("owner") or {}).get("entity_id") or "")
            pid = str(o["entity_id"])
            out[pid] = {
                "post_id": pid, "title": o.get("title") or "", "created_at": int(o.get("created_at") or 0),
                "url": (f"https://www.facebook.com/reel/{vid}" if vid else
                        f"https://www.facebook.com/{owner}/posts/{pid}" if owner else ""),
            }
        for v in o.values():
            _walk_posts(v, out)
    elif isinstance(o, list):
        for v in o:
            _walk_posts(v, out)


def parse_posts(texts: list[str]) -> list[dict]:
    out: dict[str, dict] = {}
    for t in texts:
        if "FB_PAGE_POST" not in t:
            continue
        for line in t.splitlines():
            line = line.strip()
            if line.startswith("for (;;);"):
                line = line[9:]
            try:
                _walk_posts(json.loads(line), out)
            except ValueError:
                continue
    return sorted(out.values(), key=lambda p: -p["created_at"])
