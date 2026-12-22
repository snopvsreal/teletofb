"""Telegram Bot API (https://core.telegram.org/bots/api): lấy tin nhắn bot nhận được.

Nguồn bài:
- Chat riêng với bot: bạn gửi / chuyển tiếp bài cho bot.
- Nhóm có bot: bot phải là quản trị viên, hoặc tắt Privacy mode ở @BotFather (/setprivacy -> Disable) thì mới thấy
  mọi tin trong nhóm.
- Tin của BOT KHÁC trong nhóm: Telegram chỉ gửi khi bot nhận bật "Bot-to-Bot Communication Mode" ở @BotFather VÀ là
  quản trị viên / đã tắt Privacy (https://core.telegram.org/bots/features#bot-to-bot-communication). getMe không cho
  biết chế độ này đang bật hay tắt.
- Kênh (channel): thêm bot làm quản trị viên kênh -> nhận channel_post.
Giới hạn của Bot API: chỉ tải được file <= 20 MB; chỉ thấy tin gửi SAU khi bot vào nhóm / kênh.
"""
from __future__ import annotations

import time
import urllib.request
from pathlib import Path

import httpx

API = "https://api.telegram.org"
MAX_DOWNLOAD = 20 * 1024 * 1024


class TGError(RuntimeError):
    def __init__(self, msg: str, code: int = 0):
        super().__init__(msg)
        self.code = code


def system_proxy() -> str:
    """Proxy của Windows (Cài đặt › Mạng › Proxy / biến môi trường) — httpx tự nó không đọc proxy hệ thống Windows."""
    try:
        p = urllib.request.getproxies()
    except Exception:       # noqa: BLE001
        return ""
    v = p.get("https") or p.get("http") or ""
    return v if v.startswith(("http://", "https://")) else ""


def proxy_url(v: str) -> str:
    """'host:port' / 'http://user:pass@host:port' -> URL proxy hợp lệ, '' nếu trống. Sai dạng -> ValueError."""
    v = (v or "").strip()
    if not v:
        return ""
    if "://" not in v:
        v = "http://" + v
    from urllib.parse import urlsplit
    u = urlsplit(v)
    if u.scheme not in ("http", "https") or not u.hostname or not u.port:
        raise ValueError("Proxy phải có dạng host:cổng hoặc http://user:mật-khẩu@host:cổng")
    return v


class Bot:
    def __init__(self, token: str, proxy: str = ""):
        token = (token or "").strip()
        if not token or ":" not in token:
            raise TGError("Chưa nhập Bot token (dạng 123456:ABC… lấy từ @BotFather)")
        self.token = token
        self.proxy = proxy or ""
        self.http = httpx.Client(timeout=httpx.Timeout(70, connect=15), proxy=self.proxy or None)

    def close(self):
        self.http.close()

    def call(self, method: str, http_timeout: float | None = None, **params):
        """params = tham số gửi Telegram (có thể có 'timeout' của getUpdates); http_timeout = chờ kết nối bao lâu."""
        try:
            r = self.http.post(f"{API}/bot{self.token}/{method}", json=params,
                               timeout=http_timeout if http_timeout is not None else httpx.USE_CLIENT_DEFAULT)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ProxyError) as e:
            raise TGError(f"Không kết nối được api.telegram.org ({type(e).__name__}"
                          f"{' qua proxy' if self.proxy else ''}) — mất mạng, hoặc nhà mạng đang chặn Telegram: bật VPN, "
                          "đổi DNS sang 1.1.1.1, hoặc nhập proxy ở Cài đặt › Proxy cho Telegram") from e
        except httpx.HTTPError as e:
            raise TGError(f"Không kết nối được Telegram: {type(e).__name__}") from e
        try:
            js = r.json()
        except ValueError:
            raise TGError(f"Telegram trả về lỗi HTTP {r.status_code}", r.status_code)
        if not js.get("ok"):
            code = int(js.get("error_code") or r.status_code)
            desc = js.get("description") or "lỗi không rõ"
            if code == 401:
                desc = "Bot token sai hoặc đã bị thu hồi"
            elif code == 409:
                desc = ("Bot đang bị chương trình khác lấy tin (webhook hoặc 1 bản khác đang chạy getUpdates). "
                        "Nếu bot đang dùng webhook: bấm 'Tắt webhook' ở thẻ bot (tab Kết nối). " + desc)
            raise TGError(desc, code)
        return js["result"]

    def me(self) -> dict:
        return self.call("getMe", http_timeout=20)

    def webhook_info(self) -> dict:
        return self.call("getWebhookInfo", http_timeout=20)

    def send(self, chat_id: str, text: str, reply_to: int | None = None) -> None:
        """Gửi tin phản hồi (không xem trước link). reply_to: trả lời đúng tin gốc nếu còn."""
        p = {"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": True}
        if reply_to:
            p["reply_parameters"] = {"message_id": int(reply_to), "allow_sending_without_reply": True}
        self.call("sendMessage", http_timeout=20, **p)

    def my_status(self, chat_id: str) -> dict:
        """Quyền của chính bot trong 1 chat: {title, type, status}. Bot đã bị gỡ khỏi nhóm -> status 'left'."""
        uid = int(self.token.split(":")[0])
        try:
            chat = self.call("getChat", http_timeout=20, chat_id=chat_id)
            m = self.call("getChatMember", http_timeout=20, chat_id=chat_id, user_id=uid)
        except TGError as e:
            if e.code in (400, 403):            # chat không còn / bot bị đuổi
                return {"title": "", "type": "", "status": "left", "error": str(e)}
            raise
        return {"title": chat_title(chat), "type": chat.get("type", ""), "status": m.get("status", "")}

    def delete_webhook(self) -> None:
        self.call("deleteWebhook", http_timeout=20, drop_pending_updates=False)

    def updates(self, offset: int | None, wait: int = 25) -> list[dict]:
        p = {"timeout": wait, "allowed_updates": ["message", "channel_post", "my_chat_member"]}
        if offset:
            p["offset"] = offset
        return self.call("getUpdates", http_timeout=wait + 20, **p)

    def download(self, file_id: str, dest: Path) -> Path:
        f = self.call("getFile", http_timeout=30, file_id=file_id)
        if not f.get("file_path"):
            raise TGError("File quá lớn — Bot API chỉ tải được file tối đa 20 MB")
        dest.parent.mkdir(parents=True, exist_ok=True)
        ext = Path(f["file_path"]).suffix
        if ext and dest.suffix.lower() != ext.lower():
            dest = dest.with_suffix(ext)
        tmp = dest.with_name(dest.name + ".part")
        try:
            with self.http.stream("GET", f"{API}/file/bot{self.token}/{f['file_path']}",
                                  timeout=httpx.Timeout(300, connect=15)) as r:
                r.raise_for_status()
                with tmp.open("wb") as fh:
                    for chunk in r.iter_bytes(1 << 16):
                        fh.write(chunk)
            tmp.replace(dest)
        except httpx.HTTPError as e:
            raise TGError(f"Tải file từ Telegram lỗi: {type(e).__name__}") from e
        finally:
            tmp.unlink(missing_ok=True)
        return dest


def chat_title(chat: dict) -> str:
    if chat.get("title"):
        return chat["title"]
    name = " ".join(x for x in (chat.get("first_name"), chat.get("last_name")) if x)
    if chat.get("username"):
        name = f"{name} (@{chat['username']})" if name else f"@{chat['username']}"
    return name or str(chat.get("id"))


def _media(msg: dict) -> list[dict]:
    out = []
    if msg.get("photo"):
        p = max(msg["photo"], key=lambda x: (x.get("width", 0) * x.get("height", 0), x.get("file_size", 0)))
        out.append({"kind": "photo", "file_id": p["file_id"], "uid": p.get("file_unique_id", ""),
                    "size": p.get("file_size", 0), "name": "photo.jpg"})
    for key in ("video", "animation"):
        v = msg.get(key)
        if v:
            out.append({"kind": "video", "file_id": v["file_id"], "uid": v.get("file_unique_id", ""),
                        "size": v.get("file_size", 0), "name": v.get("file_name") or "video.mp4"})
            break
    d = msg.get("document")
    if d and not msg.get("animation"):
        mime = (d.get("mime_type") or "").lower()
        if mime.startswith(("image/", "video/")):
            out.append({"kind": "photo" if mime.startswith("image/") else "video", "file_id": d["file_id"],
                        "uid": d.get("file_unique_id", ""), "size": d.get("file_size", 0),
                        "name": d.get("file_name") or ("image.jpg" if mime.startswith("image/") else "video.mp4")})
    return out


def member_event(update: dict) -> dict | None:
    """Bot được thêm / cấp quyền / gỡ khỏi nhóm-kênh (update my_chat_member) -> {chat_id, title, type, status}.
    status: creator | administrator | member | restricted | left | kicked"""
    ev = update.get("my_chat_member")
    if not ev:
        return None
    chat = ev.get("chat") or {}
    return {"chat_id": str(chat.get("id")), "title": chat_title(chat), "type": chat.get("type", ""),
            "status": (ev.get("new_chat_member") or {}).get("status", "")}


def chat_of(update: dict) -> dict | None:
    """Chat của 1 tin bất kỳ (kể cả tin hệ thống, lệnh) — để biết bot đang ở nhóm nào."""
    msg = update.get("channel_post") or update.get("message")
    if not msg:
        return None
    chat = msg.get("chat") or {}
    return {"chat_id": str(chat.get("id")), "title": chat_title(chat), "type": chat.get("type", "")}


def from_bot(msg: dict) -> bool:
    """Tin do bot khác gửi. Admin ẩn danh / gửi dưới tên kênh cũng có from.is_bot (bot giả của Telegram) nhưng kèm
    sender_chat -> là người thật."""
    return bool((msg.get("from") or {}).get("is_bot")) and not msg.get("sender_chat")


def parse(update: dict) -> dict | None:
    """1 update -> tin đã chuẩn hoá, hoặc None nếu không phải bài (lệnh /start, sticker, tin hệ thống…)."""
    msg = update.get("channel_post") or update.get("message")
    if not msg:
        return None
    text = msg.get("text") or msg.get("caption") or ""
    media = _media(msg)
    if not text.strip() and not media:
        return None
    if not media and text.strip().startswith("/"):
        return None                         # lệnh gửi cho bot
    chat = msg.get("chat") or {}
    # người gửi: tài khoản (from) / kênh-nhóm ẩn danh (sender_chat); bài trong kênh không có -> coi là chính kênh
    sender = (msg.get("from") or {}).get("id") or (msg.get("sender_chat") or {}).get("id") or chat.get("id")
    return {
        "update_id": update.get("update_id"),
        "sender": str(sender),
        "from_bot": from_bot(msg),
        "chat_id": str(chat.get("id")),
        "chat_title": chat_title(chat),
        "chat_type": chat.get("type", ""),
        "msg_id": msg.get("message_id"),
        "date": int(msg.get("date") or time.time()),
        "text": text,
        "media": media,
        "media_group_id": msg.get("media_group_id") or "",
        "forwarded": bool(msg.get("forward_origin") or msg.get("forward_from_chat") or msg.get("forward_from")),
    }
