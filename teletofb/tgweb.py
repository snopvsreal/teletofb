"""Telegram bằng tài khoản của bạn, chạy trong hồ sơ trình duyệt vân tay ShardX (Telegram Web A: web.telegram.org/a/).

- login(): mở cửa sổ Telegram Web để BẠN tự đăng nhập (quét QR bằng app Telegram trên điện thoại, hoặc số điện thoại +
  mã). Tool không đọc mật khẩu / mã. Đăng nhập xong: đọc danh sách nhóm / kênh để chọn nguồn bài.
- read_new(): mở từng nhóm / kênh nguồn, đọc các tin mới hơn tin đã lấy lần trước (chữ + ảnh + video), tải ảnh/video về.

Cấu trúc trang (mã nguồn telegram-tt, 2026-12):
  tin: div.Message[data-message-id] (tin hệ thống: .ActionMessage) · chữ: .text-content (bỏ .MessageMeta = giờ/lượt xem)
  ảnh/video: .media-inner[data-testid=message-photo|message-video] > img.full-media / video.full-media (chỉ có khi đã tải)
  album: 1 .Message.is-album, .bottom-marker[data-album-main-id][data-last-message-id]
  danh sách chat: .chat-item-clickable (a href="#<chatId>"), tên: .fullName · mở chat: web.telegram.org/a/#<chatId>
"""
from __future__ import annotations

import base64
import contextlib
import re
import time
from pathlib import Path

from . import browsers

URL = "https://web.telegram.org/a/"
NAV_MS = 120_000
MAX_INLINE = 60 * 1024 * 1024        # file tải qua JS tối đa 60 MB


class TGWebError(RuntimeError):
    pass


_STATE_JS = """() => {
  if (document.querySelector('.chat-item-clickable, #LeftColumn .chat-list')) return 'chats';
  if (document.querySelector('#auth-qr-form, #auth-phone-number-form, #auth-code-form, #auth-password-form, .auth-form'))
    return 'auth';
  return '';
}"""

_CHATS_JS = """() => [...document.querySelectorAll('.chat-item-clickable')].map(el => {
  const a = el.querySelector('a[href^="#"]') || el.closest('a[href^="#"]');
  const href = a ? a.getAttribute('href') : '';
  const t = el.querySelector('.fullName');
  return { id: (href || '').replace(/^#/, '').split('_')[0], title: t ? t.innerText.trim() : '',
           type: el.classList.contains('private') ? 'private' : 'group' };
}).filter(c => /^-?\\d+$/.test(c.id) && c.title)"""

_USER_JS = """() => { for (const k of ['account1', 'user_auth']) { try { const v = JSON.parse(localStorage.getItem(k) || 'null');
  if (v && (v.id || v.userId)) return String(v.id || v.userId); } catch (e) {} } return ''; }"""

# tên tài khoản đang đăng nhập: bộ nhớ đệm trạng thái của Telegram Web A (localStorage 'tt-global-state')
_ME_JS = """() => {
  const pick = u => {
    if (!u) return null;
    const name = [u.firstName, u.lastName].filter(Boolean).join(' ').trim();
    const un = (u.usernames && u.usernames[0] && u.usernames[0].username) || u.username || '';
    return { name, username: un, phone: u.phoneNumber || '' };
  };
  for (const k of Object.keys(localStorage)) {
    if (!/global-state/i.test(k)) continue;
    try {
      const g = JSON.parse(localStorage.getItem(k) || 'null');
      const id = g && (g.currentUserId || (g.global && g.global.currentUserId));
      const users = g && ((g.users && g.users.byId) || (g.global && g.global.users && g.global.users.byId));
      if (id && users && users[id]) return pick(users[id]);
    } catch (e) {}
  }
  return null;
}"""

L_MENU = re.compile(r"^(Open menu|Mở menu|Menu)$", re.I)
L_SETTINGS = re.compile(r"^(Settings|Cài đặt)$", re.I)


def my_name(page) -> str:
    """Tên hiển thị của tài khoản Telegram. Đọc bộ nhớ đệm của trang; không có thì mở Cài đặt xem tên rồi quay lại."""
    with contextlib.suppress(Exception):
        me = page.evaluate(_ME_JS)
        if me and (me.get("name") or me.get("username")):
            return me["name"] or "@" + me["username"]
    try:
        page.get_by_role("button", name=L_MENU).first.click(timeout=5000)
        page.get_by_role("menuitem", name=L_SETTINGS).first.click(timeout=5000)
        el = page.locator("#Settings .ProfileInfo .fullName, .settings-content .fullName, .ProfileInfo .fullName").first
        el.wait_for(timeout=8000)
        name = el.inner_text(timeout=3000).strip()
        page.keyboard.press("Escape")
        page.wait_for_timeout(800)
        return name
    except Exception:       # noqa: BLE001
        with contextlib.suppress(Exception):
            page.keyboard.press("Escape")
        return ""


_MSGS_JS ="""(limit) => {
  const out = [];
  const els = [...document.querySelectorAll('.Message[data-message-id]')].filter(e => !e.closest('.ActionMessage'));
  for (const el of els.slice(-limit)) {
    const id = parseInt(el.dataset.messageId, 10);
    if (!id) continue;
    let text = '';
    const tc = el.querySelector('.text-content');
    if (tc && !tc.closest('.EmbeddedMessage, .WebPage')) {
      const c = tc.cloneNode(true);
      c.querySelectorAll('.MessageMeta, .Reactions, .message-reactions').forEach(x => x.remove());
      text = c.innerText.replace(/\\u00a0/g, ' ').trim();
    }
    const media = [];
    el.querySelectorAll('.media-inner').forEach((m, i) => {
      if (m.closest('.EmbeddedMessage, .WebPage, .message-subheader')) return;
      const video = m.dataset.testid === 'message-video' || !!m.querySelector('video, .message-media-duration');
      const full = m.querySelector('video.full-media, img.full-media');
      if (!m.id) m.id = 'tt-media-' + id + '-' + i;
      media.push({ kind: video ? 'video' : 'photo', src: full ? (full.currentSrc || full.src || '') : '', el: m.id });
    });
    const bm = el.querySelector('.bottom-marker[data-last-message-id]');
    const last = bm ? parseInt(bm.dataset.lastMessageId, 10) || id : id;
    out.push({ id, last: Math.max(id, last), text, media });
  }
  return out;
}"""

_FETCH_JS = """async ([src, max]) => {
  const r = await fetch(src);
  const b = await r.blob();
  if (b.size > max) return { error: 'too_big', size: b.size };
  const buf = new Uint8Array(await b.arrayBuffer());
  let s = ''; const step = 0x8000;
  for (let i = 0; i < buf.length; i += step) s += String.fromCharCode.apply(null, buf.subarray(i, i + step));
  return { data: btoa(s), type: b.type || '' };
}"""


def _state(page) -> str:
    try:
        return page.evaluate(_STATE_JS)
    except Exception:       # noqa: BLE001
        return ""


def _open(page, chat_id: str = "") -> str:
    """Mở Telegram Web (hoặc 1 chat). Trả về 'chats' (đã đăng nhập) / 'auth' (cần đăng nhập)."""
    if chat_id:                         # hash chỉ được đọc lúc tải trang -> tải lại hẳn
        with contextlib.suppress(Exception):
            page.goto("about:blank")
    page.goto(URL + (f"#{chat_id}" if chat_id else ""), wait_until="domcontentloaded", timeout=NAV_MS)
    for _ in range(60):
        st = _state(page)
        if st:
            return st
        page.wait_for_timeout(1000)
    raise TGWebError("Telegram Web không tải xong sau 60 giây")


def list_chats(page, max_scroll: int = 8) -> list[dict]:
    """Nhóm / kênh / chat ở cột trái (cuộn xuống để nạp thêm)."""
    seen: dict[str, dict] = {}
    for _ in range(max_scroll):
        for c in page.evaluate(_CHATS_JS):
            seen.setdefault(c["id"], c)
        moved = page.evaluate("""() => { const l = document.querySelector('#LeftColumn .chat-list');
            if (!l) return false; const before = l.scrollTop; l.scrollTop += l.clientHeight * 0.9;
            return l.scrollTop !== before; }""")
        page.wait_for_timeout(1200)
        if not moved:
            break
    for c in seen.values():
        cid = c["id"]
        c["type"] = "private" if c["type"] == "private" and not cid.startswith("-") else (
            "channel/group" if cid.startswith("-100") else "group" if cid.startswith("-") else c["type"])
    return list(seen.values())


def login(acc: Path, on_step=lambda s: None, timeout_min: int = 10) -> dict:
    """Mở cửa sổ Telegram Web để bạn đăng nhập. Xong -> {"user_id", "chats": [...]}.
    Đã đăng nhập sẵn thì chỉ đọc lại danh sách chat."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        on_step("Mở trình duyệt")
        ctx = browsers.attach(pw, acc, headless=False)
        try:
            page = browsers.work_page(ctx)
            st = _open(page)
            if st != "chats":
                on_step("Chờ bạn đăng nhập Telegram (quét QR bằng app Telegram, hoặc dùng số điện thoại)")
                deadline = time.time() + timeout_min * 60
                while time.time() < deadline:
                    if page.is_closed():
                        raise TGWebError("Cửa sổ đăng nhập đã bị đóng trước khi đăng nhập xong")
                    if _state(page) == "chats":
                        break
                    time.sleep(2)
                else:
                    raise TGWebError(f"Hết {timeout_min} phút mà chưa đăng nhập Telegram")
            on_step("Đọc danh sách nhóm / kênh")
            page.wait_for_timeout(4000)
            chats = list_chats(page)
            uid = page.evaluate(_USER_JS)
            return {"user_id": uid, "name": my_name(page) or (f"Telegram {uid}" if uid else ""), "chats": chats}
        finally:
            ctx.close()


def check(acc: Path) -> dict:
    """Chạy ẩn: còn đăng nhập không + danh sách chat mới nhất."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        ctx = browsers.attach(pw, acc, headless=True)
        try:
            page = browsers.work_page(ctx)
            if _open(page) != "chats":
                return {"logged_in": False, "chats": []}
            page.wait_for_timeout(3000)
            return {"logged_in": True, "user_id": page.evaluate(_USER_JS), "chats": list_chats(page)}
        finally:
            ctx.close()


def _save_media(page, m: dict, dest: Path) -> tuple[str, str]:
    """Tải 1 ảnh/video của tin về dest (không đuôi). Trả về (đường dẫn, lỗi)."""
    el = page.locator(f"#{m['el']}")
    src = m.get("src") or ""
    if not src:                         # ảnh/video chỉ tải khi hiện trên màn hình -> cuộn tới, chờ tối đa 10 s
        with contextlib.suppress(Exception):
            el.scroll_into_view_if_needed(timeout=5000)
        for _ in range(20):
            page.wait_for_timeout(500)
            with contextlib.suppress(Exception):
                src = el.evaluate("m => { const f = m.querySelector('video.full-media, img.full-media'); "
                                  "return f ? (f.currentSrc || f.src || '') : ''; }")
            if src:
                break
    if src:
        try:
            r = page.evaluate(_FETCH_JS, [src, MAX_INLINE])
            if r.get("data"):
                typ = r.get("type") or ""
                ext = (".mp4" if "mp4" in typ or m["kind"] == "video" else ".png" if "png" in typ
                       else ".webp" if "webp" in typ else ".jpg")
                p = dest.with_suffix(ext)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(base64.b64decode(r["data"]))
                if p.stat().st_size > 1000:
                    return str(p), ""
            elif r.get("error") == "too_big":
                return "", f"File {r.get('size', 0) // 1048576} MB — quá lớn"
        except Exception as e:      # noqa: BLE001
            print("Tải media qua trang lỗi:", e, flush=True)
    # video chưa phát: dùng menu chuột phải › Tải xuống của Telegram Web
    try:
        el.click(button="right", timeout=5000)
        item = page.get_by_role("menuitem", name=re.compile(r"^(Tải xuống|Download)", re.I)).first
        item.wait_for(timeout=5000)
        with page.expect_download(timeout=180_000) as dl:
            item.click()
        d = dl.value
        ext = Path(d.suggested_filename or "").suffix or (".mp4" if m["kind"] == "video" else ".jpg")
        p = dest.with_suffix(ext)
        p.parent.mkdir(parents=True, exist_ok=True)
        d.save_as(str(p))
        return str(p), ""
    except Exception as e:      # noqa: BLE001
        with contextlib.suppress(Exception):
            page.keyboard.press("Escape")
        return "", f"Không tải được {'video' if m['kind'] == 'video' else 'ảnh'} từ Telegram Web ({type(e).__name__})"


def read_new(acc: Path, sources: list[dict], media_dir: Path, first_take: int = 0, headless: bool = True,
             on_step=lambda s: None) -> dict:
    """sources: [{id, chat_id, title, last_id}]. Đọc tin mới hơn last_id của từng nguồn.
    last_id rỗng (nguồn mới) -> chỉ ghi mốc (lấy first_take tin cuối nếu > 0).
    Trả về {source_id: {"last_id": int, "posts": [{msg_id, text, media:[{kind, path, error}]}], "error": ""}}."""
    from playwright.sync_api import sync_playwright
    out: dict = {}
    with sync_playwright() as pw:
        ctx = browsers.attach(pw, acc, headless=headless)
        try:
            page = browsers.work_page(ctx)
            for s in sources:
                res = {"last_id": s.get("last_id") or 0, "posts": [], "error": ""}
                out[s["id"]] = res
                try:
                    on_step(f"Đọc {s['title']}")
                    if _open(page, s["chat_id"]) != "chats":
                        raise TGWebError("Tài khoản Telegram đã đăng xuất — bấm Đăng nhập lại")
                    msgs = []
                    for _ in range(15):             # chờ tin hiện ra
                        page.wait_for_timeout(1000)
                        msgs = page.evaluate(_MSGS_JS, 40)
                        if msgs:
                            break
                    if not msgs:
                        continue                    # chat trống / chưa tải
                    page.wait_for_timeout(1500)
                    msgs = page.evaluate(_MSGS_JS, 40)
                    top = max(m["last"] for m in msgs)
                    last = int(s.get("last_id") or 0)
                    if not last:
                        new = msgs[-first_take:] if first_take else []
                    else:
                        new = [m for m in msgs if m["last"] > last]
                    for m in new:
                        if not m["text"] and not m["media"]:
                            continue            # sticker / tin không đọc được
                        media = []
                        for i, md in enumerate(m["media"]):
                            dest = media_dir / f"{s['chat_id']}_{m['id']}_{i + 1:02d}"
                            path, err = _save_media(page, md, dest)
                            media.append({"kind": md["kind"], "path": path, "error": err})
                        res["posts"].append({"msg_id": m["id"], "text": m["text"], "media": media})
                    res["last_id"] = max(top, last)
                except Exception as e:      # noqa: BLE001
                    res["error"] = str(e)[:300]
        finally:
            ctx.close()
    return out
