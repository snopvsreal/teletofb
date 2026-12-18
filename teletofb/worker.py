"""Chạy nền:
- bots       : mỗi bot Telegram 1 luồng lấy bài qua Bot API; bài của bot nào đăng lên Page gắn với bot đó
- fb-post    : đăng lần lượt từng bài lên Fanpage
- login      : cửa sổ đăng nhập Facebook (mỗi tài khoản 1 luồng)"""
from __future__ import annotations

import contextlib
import re
import shutil
import threading
import time
from pathlib import Path

from . import bigfile, browsers, fb, tg, tgapi
from .store import DATA, LOGS, MEDIA, Store

state = {"poll": "Đã dừng", "poll_error": "", "bot": None, "post": "", "post_error": "", "next_at": 0}
login_state: dict[int, dict] = {}       # account_id -> {state: running|done|error, step, msg}
_wake = threading.Event()
bot_state: dict[int, dict] = {}      # bot_id -> {status, error}
api_login_state: dict = {}           # lấy API ID/Hash: {state: running|done|error, step, msg}


def acc_dir(aid: int) -> Path:
    return DATA / "accounts" / str(int(aid))


def render(text: str, chat: str, cfg: dict) -> str:
    """Nội dung đăng Facebook = mẫu trong Cài đặt áp vào chữ của bài Telegram."""
    if cfg.get("strip_links"):
        text = re.sub(r"https?://(t\.me|telegram\.me)/\S+", "", text)
        text = re.sub(r"(?<![\w@])@[A-Za-z][A-Za-z0-9_]{3,}", "", text)
        text = re.sub(r"[ \t]+\n", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
    tpl = cfg.get("template") or "{text}"
    return tpl.replace("{text}", text).replace("{chat}", chat or "").strip()


class Worker:
    def __init__(self, st: Store):
        self.st = st
        self.stop = threading.Event()
        self._clients: dict[int, tg.Bot] = {}
        self._me_ok: set[int] = set()       # bot đã hỏi getMe trong lần chạy này
        self._acc_locks: dict[int, threading.Lock] = {}
        self._dl_locks: dict[int, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._alerts: dict[str, str] = {}   # cảnh báo đang mở: key -> nội dung (không gửi lặp, báo khi hết)
        self._bot_err_since: dict[int, float] = {}

    def start(self):
        browsers.install_engine_background()
        for target, name in ((self._bots_loop, "bots"), (self._post_loop, "fb-post"),
                             (self._resume_late_links, "late-links"), (self._watch, "watch")):
            threading.Thread(target=target, daemon=True, name=name).start()

    # ---------------- cảnh báo cho admin ----------------
    def send_alert(self, text: str) -> bool:
        """Gửi 1 tin cảnh báo vào chat Telegram admin đã chọn (Cài đặt › Cảnh báo). Chưa chọn -> chỉ ghi nhật ký."""
        target = str(self.st.get("alert_chat") or "")
        bid, _, cid = target.partition(":")
        if not (bid.isdecimal() and cid and self.st.bot(int(bid))):
            return False
        try:
            self.client(int(bid)).send(cid, "teletofb — " + text)
            return True
        except Exception as e:      # noqa: BLE001
            self.st.log(f"Không gửi được cảnh báo Telegram: {e}", "error")
            return False

    def alert(self, key: str, text: str) -> None:
        """Cảnh báo theo tình trạng: chỉ gửi lần đầu (không lặp mỗi phút); resolve(key) khi đã ổn."""
        if key in self._alerts:
            return
        self._alerts[key] = text
        self.st.log(f"Cảnh báo: {text}", "error")
        threading.Thread(target=self.send_alert, args=(text,), daemon=True, name="alert").start()

    def resolve(self, key: str, text: str) -> None:
        if self._alerts.pop(key, None) is not None:
            self.st.log(f"Đã ổn: {text}")
            threading.Thread(target=self.send_alert, args=("✅ " + text,), daemon=True, name="alert").start()

    def _watch(self):
        """Mỗi phút kiểm tra những chuyện admin cần biết khi không ngồi trước máy."""
        while not self.stop.wait(60):
            try:
                self._check_health()
            except Exception as e:      # noqa: BLE001
                print("Kiểm tra tình trạng lỗi:", e, flush=True)

    def _check_health(self, now: float | None = None) -> None:
        now = now or time.time()
        for a in self.st.accounts("facebook"):
            key = f"fb{a['id']}"
            if a["status"] in ("expired", "checkpoint"):
                self.alert(key, f"🔒 Facebook {a['name']}: " + ("hết phiên — mở teletofb › Kết nối › Đăng nhập lại"
                           if a["status"] == "expired" else "Facebook bắt xác minh — mở trình duyệt của tài khoản để "
                           "xử lý") + ". Bài lên các Page của tài khoản này đang tạm dừng.")
            elif a["status"] == "logged_in":
                self.resolve(key, f"Facebook {a['name']} đã đăng nhập lại — đăng bài tiếp")
        for b in self.st.bots():
            bs = bot_state.get(b["id"]) or {}
            key = f"bot{b['id']}"
            if b["enabled"] and bs.get("error"):
                first = self._bot_err_since.setdefault(b["id"], now)
                if now - first >= 300:          # lỗi kéo dài 5 phút (mạng chập chờn thì thôi)
                    self.alert(key, f"🤖 Bot @{b['username']} không nhận được bài: {bs['error'][:200]}")
            else:
                self._bot_err_since.pop(b["id"], None)
                self.resolve(key, f"Bot @{b['username']} nhận bài lại bình thường")
        run = self.st.q("SELECT id, updated_at FROM jobs WHERE status='running'")
        if run and now - run[0]["updated_at"] > 3600:
            self.alert("stuck", "⏱ Một bài đăng đã chạy hơn 1 giờ chưa xong — có thể trình duyệt bị treo, "
                                "hãy khởi động lại teletofb.")
        elif not run:
            self.resolve("stuck", "Hết bài đăng bị treo")
        nxt = self.st.next_job()
        wait = float(self.st.get("interval_min") or 0) * 60
        if nxt and not run and now - max(nxt["updated_at"], self.st.last_real_post_ts()) > wait + 1800:
            self.alert("queue", "⏱ Có bài chờ đăng hơn 30 phút mà hàng đăng không chạy — kiểm tra teletofb.")
        elif not nxt or run:
            self.resolve("queue", "Hàng đăng chạy lại bình thường")
        free = shutil.disk_usage(DATA).free
        if free < 1 << 30:
            self.alert("disk", f"💾 Ổ đĩa sắp đầy (còn {free / (1 << 20):.0f} MB) — video mới có thể không tải được.")
        elif free > 2 << 30:
            self.resolve("disk", "Ổ đĩa đã đủ chỗ trống")

    # ---------------- đăng nhập ----------------
    def start_login(self, aid: int) -> None:
        acc = self.st.account(aid)
        if not acc:
            raise ValueError("Không có tài khoản này")
        if acc["kind"] != "facebook":
            raise ValueError("Chỉ còn hỗ trợ tài khoản Facebook — Telegram dùng bot")
        if (login_state.get(aid) or {}).get("state") == "running":
            return
        login_state[aid] = {"state": "running", "step": "Chuẩn bị hồ sơ trình duyệt", "msg": ""}

        def step(s):
            login_state[aid]["step"] = s

        def run():
            d = acc_dir(aid)
            try:
                if not browsers.engine_installed():
                    step("Đang tải nhân trình duyệt ShardX (lần đầu ~200 MB)…")
                browsers.ensure_profile(d, f"teletofb · {acc['kind']} · #{aid}")
                res = fb.login(d, step)
                fb_name = res.get("fb_name") or (f"Facebook {res['fb_user']}" if res.get("fb_user") else "")
                uid = str(res.get("fb_user") or "")
                me = [{"name": fb_name or acc["name"], "profile_id": uid, "asset_id": uid, "kind": "profile"}] \
                    if uid.isdecimal() else []      # trang cá nhân của tài khoản cũng là 1 nơi đăng
                self.st.set_pages(aid, me + res["pages"])
                self.st.update_account(aid, status="logged_in", name=fb_name or acc["name"],
                                       info={**acc["info"], "fb_user": res.get("fb_user", "")})
                msg = f"Đã đăng nhập, tìm thấy {len(res['pages'])} Page"
                login_state[aid] = {"state": "done", "step": "", "msg": msg}
                new = self.st.account(aid)
                ch = browsers.get_choice(d)
                if ch and new:          # tên hồ sơ trình duyệt theo tên thật của tài khoản
                    browsers.write_meta(ch["profile_id"], name=f"teletofb · {acc['kind']} · {new['name']}")
                self.st.log(f"Tài khoản {acc['name']}: {msg}")
            except Exception as e:      # noqa: BLE001
                login_state[aid] = {"state": "error", "step": "", "msg": str(e)[:400]}
                self.st.log(f"Đăng nhập {acc['name']} lỗi: {e}", "error")
        threading.Thread(target=run, daemon=True, name=f"login-{aid}").start()

    # ---------------- API ID / Hash (file > 20 MB) ----------------
    def _save_api(self, res: dict, how: str) -> None:
        self.st.set(tg_api_id=res["api_id"], tg_api_hash=res["api_hash"])
        if self.st.get("tg_api_id") != res["api_id"]:
            raise RuntimeError("Lấy được mã nhưng không lưu được vào cài đặt")
        api_login_state.clear()
        api_login_state.update(state="done", step="", msg=f"Đã lấy API ID {res['api_id']} — video lớn sẽ tự tải")
        self.st.log(f"Đã lấy API ID {res['api_id']} ({how})")
        threading.Thread(target=self._after_api_saved, daemon=True, name="tgapi-after").start()

    def _api_run(self, fn, how: str) -> None:
        """Chạy 1 bước lấy mã ở luồng nền, cập nhật api_login_state cho giao diện."""
        def run():
            try:
                res = fn()
                if res:
                    self._save_api(res, how)
            except Exception as e:      # noqa: BLE001
                msg = str(e)[:400] or type(e).__name__
                keep = {k: api_login_state.get(k) for k in ("phone",) if api_login_state.get(k)}
                api_login_state.clear()
                api_login_state.update(state="error", step="", msg=msg, **keep)
                self.st.log(f"Lấy API ID lỗi: {msg}", "error")
        threading.Thread(target=run, daemon=True, name="tgapi-login").start()

    def _api_step(self, s: str) -> None:
        api_login_state["step"] = s

    def start_api_login(self) -> None:
        """Nút 'Lấy tự động': phiên my.telegram.org cũ còn sống -> lấy luôn; không thì hỏi số điện thoại."""
        if api_login_state.get("state") == "running":
            return
        api_login_state.clear()
        api_login_state.update(state="running", step="Đang kiểm tra phiên my.telegram.org đã lưu", msg="")

        def go():
            got = tgapi.saved_creds(DATA / "tgapi")
            if not got:
                api_login_state.clear()
                api_login_state.update(state="need_phone", step="", msg="")
            return got
        self._api_run(go, "phiên đã lưu")

    def api_send_code(self, phone: str) -> str:
        """Gửi mã đăng nhập my.telegram.org về app Telegram. Nhanh (1 lệnh HTTP) nên chạy luôn, báo lỗi ngay."""
        try:
            ph = tgapi.send_code(DATA / "tgapi", phone)
        except tgapi.ApiLoginError as e:
            raise ValueError(str(e)) from e
        self.st.set(tg_phone=ph)
        api_login_state.clear()
        api_login_state.update(state="need_code", step="", msg="", phone=ph)
        return ph

    def api_verify(self, code: str) -> None:
        if api_login_state.get("state") == "running":
            return
        phone = api_login_state.get("phone")
        api_login_state.clear()
        api_login_state.update(state="running", step="Đang đăng nhập my.telegram.org", msg="", phone=phone)
        self._api_run(lambda: tgapi.verify(DATA / "tgapi", code, self._api_step), "đăng nhập bằng mã")

    def start_api_browser(self) -> None:
        """Dự phòng: mở cửa sổ my.telegram.org, người dùng tự đăng nhập / tạo app, tool đọc mã."""
        if api_login_state.get("state") == "running":
            return
        api_login_state.clear()
        api_login_state.update(state="running", step="Chuẩn bị trình duyệt", msg="", browser=True)

        def go():
            d = DATA / "tgapi"
            if not browsers.engine_installed():
                self._api_step("Đang tải nhân trình duyệt ShardX (lần đầu ~200 MB)…")
            browsers.ensure_profile(d, "teletofb · my.telegram.org", vietnamese=False)
            return tgapi.fetch(d, self._api_step)
        self._api_run(go, "trình duyệt")

    def _after_api_saved(self) -> None:
        """Vừa có API ID/Hash: tự tải lại các bài đang kẹt vì file > 20 MB (khỏi phải bấm Tải lại từng bài)."""
        for p in self.st.posts(limit=300):
            if any(m.get("error") and "20 MB" in m["error"] for m in p["media"]):
                self.redownload(p["id"], wait=True)

    def redownload(self, pid: int, wait: bool = False) -> None:
        """Tải lại ảnh/video lỗi của bài; tải xong mà đang bật Tự động đăng thì đưa luôn vào hàng đăng."""
        def run():
            p = self.st.post(pid)
            if not p:
                return
            errs = self._download(p)
            self.st.log(f"Bài #{pid}: tải lại " + ("xong" if not errs else "vẫn lỗi — " + "; ".join(errs)[:300]),
                        "error" if errs else "info")
            p = self.st.post(pid) or p
            if not errs:
                self.st.update_post(pid, error=None)
                if self.st.get("auto_post") and p["status"] == "pending":
                    with contextlib.suppress(ValueError):
                        if self.approve(pid):
                            self.notify(p, f"📥 Bài #{pid}: đã tải xong ảnh/video, đang chờ đăng.")
        if wait:
            run()
        else:
            threading.Thread(target=run, daemon=True, name=f"redl-{pid}").start()

    def open_browser(self, aid: int) -> None:
        acc = self.st.account(aid)
        ch = browsers.get_choice(acc_dir(aid))
        if not acc or not ch:
            raise ValueError("Tài khoản chưa có hồ sơ trình duyệt — bấm Đăng nhập")
        browsers.open_window(ch["profile_id"], "https://www.facebook.com/")

    def delete_account(self, aid: int) -> None:
        browsers.delete_profile(acc_dir(aid))
        self.st.delete_account(aid)

    # ---------------- Bot Telegram (nhiều bot, mỗi bot đăng lên Page riêng) ----------------
    def client(self, bid: int) -> tg.Bot:
        b = self.st.bot(bid)
        if not b:
            raise ValueError("Không có bot này")
        old = self._clients.get(bid)
        if old is None or old.token != b["token"]:
            if old:
                old.close()
            old = self._clients[bid] = tg.Bot(b["token"])
        return old

    def _bots_loop(self):
        """Giữ mỗi bot đang bật 1 luồng đọc tin; gom album xong thì chuyển bài sang chờ duyệt."""
        threads: dict[int, threading.Thread] = {}
        while not self.stop.is_set():
            cfg = self.st.settings()
            try:
                self._finalize(cfg)
            except Exception as e:      # noqa: BLE001
                self.st.log(f"Lỗi xử lý bài: {e}", "error")
            for b in self.st.bots():
                t = threads.get(b["id"])
                if b["enabled"] and (t is None or not t.is_alive()):
                    threads[b["id"]] = threading.Thread(target=self._bot_loop, args=(b["id"],), daemon=True,
                                                        name=f"bot-{b['id']}")
                    threads[b["id"]].start()
            n = sum(1 for b in self.st.bots() if b["enabled"])
            state["poll"] = f"{n} bot đang bật" if n else "Không bot nào bật"
            time.sleep(2)

    def _bot_loop(self, bid: int):
        self._me_ok.discard(bid)
        while not self.stop.is_set():
            b = self.st.bot(bid)
            if not b or not b["enabled"]:
                bot_state.pop(bid, None)
                return
            if bid not in self._me_ok:          # mỗi lần luồng chạy: hỏi lại tên + bot có tắt privacy không
                try:
                    self.refresh_me(bid)
                except Exception as e:      # noqa: BLE001
                    bot_state[bid] = {"status": "Lỗi", "error": str(e)[:300]}
                    self.stop.wait(15)
                    continue
            try:
                bot = self.client(bid)
                if not b["offset"]:
                    if self.st.get("skip_old"):
                        self._skip_backlog(bid, bot)
                        continue
                bot_state[bid] = {"status": "Đang nghe", "error": ""}
                for u in bot.updates(b["offset"] or None, wait=20):
                    self._ingest(bid, u)
                    self.st.update_bot(bid, offset=int(u["update_id"]) + 1)
            except Exception as e:      # noqa: BLE001
                msg = str(e) if isinstance(e, tg.TGError) else f"{type(e).__name__}: {e}"
                bot_state[bid] = {"status": "Lỗi", "error": msg[:300]}
                self.st.log(f"Bot @{b['username'] or bid}: {msg}", "error")
                self.stop.wait(15)

    def _skip_backlog(self, bid: int, bot: tg.Bot):
        ups = bot.updates(-1, wait=0)
        self.st.update_bot(bid, offset=(int(ups[-1]["update_id"]) + 1) if ups else 1)
        for u in ups:
            self._note_chat(bid, u)
            m = tg.parse(u)
            if m:
                self.st.see_bot_chat(bid, m["chat_id"], m["chat_title"], m["chat_type"])
        self.st.log(f"Bot #{bid}: đã bỏ qua tin cũ — chỉ lấy bài gửi từ bây giờ")

    def refresh_me(self, bid: int) -> dict:
        me = self.client(bid).me()
        self.st.update_bot(bid, username=me.get("username") or "", name=me.get("first_name") or "",
                           read_all=int(bool(me.get("can_read_all_group_messages"))))
        self._me_ok.add(bid)
        return me

    def _note_chat(self, bid: int, u: dict) -> bool:
        """Ghi lại nhóm / kênh bot đang ở. Trả True nếu update chỉ là sự kiện thêm / đổi quyền bot (không phải bài)."""
        ev = tg.member_event(u)
        if ev:
            self.st.set_bot_chat(bid, ev["chat_id"], ev["title"], ev["type"], member=ev["status"])
            b = self.st.bot(bid) or {}
            what = {"administrator": "được cấp quyền quản trị viên ở", "creator": "là chủ của",
                    "member": "được thêm vào", "restricted": "bị hạn chế quyền ở",
                    "left": "đã rời", "kicked": "bị xoá khỏi"}.get(ev["status"], f"đổi quyền ({ev['status']}) ở")
            self.st.log(f"Bot @{b.get('username') or bid} {what} {ev['title']}")
            return True
        c = tg.chat_of(u)
        if c:
            self.st.set_bot_chat(bid, c["chat_id"], c["title"], c["type"])
        return False

    def check_chats(self, bid: int) -> int:
        """Hỏi Telegram quyền hiện tại của bot ở mọi nhóm / kênh đã biết (nút 'Kiểm tra quyền')."""
        bot = self.client(bid)
        self.refresh_me(bid)
        n = 0
        for c in self.st.bot_chats(bid):
            if c["type"] == "private":
                continue
            r = bot.my_status(c["chat_id"])
            self.st.set_bot_chat(bid, c["chat_id"], r.get("title") or "", r.get("type") or "", member=r["status"])
            n += 1
        return n

    def _ingest(self, bid: int, u: dict):
        if self._note_chat(bid, u):
            return
        m = tg.parse(u)
        if not m:
            return
        self.st.see_bot_chat(bid, m["chat_id"], m["chat_title"], m["chat_type"])
        b = self.st.bot(bid)
        allow = [str(x) for x in (b or {}).get("chat_filter") or []]
        if allow and m["chat_id"] not in allow:
            return
        pid = self.st.add_message(m, bot_id=bid)
        n = len((self.st.post(pid) or {}).get("msg_ids") or [])
        who = f"Bot @{(b or {}).get('username') or bid}"
        self.st.log(f"{who}: nhận bài #{pid} từ {m['chat_title']}" if n <= 1 else
                    f"{who}: gộp thêm tin vào bài #{pid} ({n} tin)")

    def notify(self, post: dict, text: str) -> None:
        """Bot trả lời trong Telegram (đúng chat đã gửi bài, trả lời tin gốc). Không gửi vào kênh; bot tắt phản hồi thì thôi.
        Chạy nền, lỗi gửi chỉ ghi nhật ký — không làm hỏng việc lấy / đăng bài."""
        bid = post.get("bot_id")
        b = self.st.bot(bid) if bid else None
        if not b or not b.get("notify") or self.st.chat_type(bid, post["chat_id"]) not in ("private", "group", "supergroup"):
            return

        def run():
            try:
                self.client(bid).send(post["chat_id"], text, reply_to=(post.get("msg_ids") or [None])[0])
            except Exception as e:      # noqa: BLE001
                self.st.log(f"Bot @{b['username']}: không gửi được phản hồi — {e}", "error")
        threading.Thread(target=run, daemon=True, name=f"notify-{bid}").start()

    def _finalize(self, cfg: dict):
        """Album của bot đã đủ ảnh -> tải về, chuyển sang chờ duyệt (hoặc tự vào hàng đăng)."""
        # chờ đủ lâu để gom album (6 s) / tin liên tiếp của cùng người gửi (merge_sec) rồi mới chốt bài
        for p in self.st.collecting_ready(max(6.0, float(cfg.get("merge_sec") or 0))):
            try:
                errs = self._download(p)
            except Exception as e:      # noqa: BLE001 — 1 bài lỗi không được chặn các bài sau
                errs = [f"Tải ảnh/video lỗi: {type(e).__name__}: {str(e)[:200]}"]
                self.st.update_post(p["id"], error=errs[0])
                self.st.log(f"Bài #{p['id']}: {errs[0]}", "error")
            if not self.st.finish_collecting(p["id"]):
                continue                    # người dùng đã Bỏ qua / gộp bài này trong lúc tải -> giữ nguyên
            p = self.st.post(p["id"]) or p
            names = [x["name"] for x in self.st.pages() if x["id"] in set(self.default_pages(p["id"]))]
            queued = False
            if cfg.get("auto_post") and not errs:
                try:
                    queued = bool(self.approve(p["id"]))
                except ValueError as e:
                    self.st.log(f"Bài #{p['id']}: chưa tự đăng được — {e}", "error")
            n = len(p["media"])
            msg = f"📥 teletofb đã nhận bài #{p['id']}" + (f" ({n} ảnh/video)" if n else "") + ".\n"
            if errs:
                msg += "⚠️ Không tải được: " + "; ".join(errs)[:300] + "\n"
            if not names:
                msg += "Bot chưa gắn Fanpage nào — chọn Page trong teletofb."
            elif queued:
                msg += "Đang chờ đăng lên: " + ", ".join(names)
            else:
                msg += "Chờ duyệt trong teletofb, sẽ đăng lên: " + ", ".join(names)
            self.notify(p, msg)

    def _download(self, p: dict) -> list[str]:
        """Tải ảnh/video còn thiếu của bài. Khoá theo bài: nút Tải lại / lượt đăng / chốt bài không tải trùng 1 file."""
        with self._locks_guard:
            lock = self._dl_locks.setdefault(int(p["id"]), threading.Lock())
        with lock:
            p = self.st.post(p["id"]) or p      # đọc lại sau khi chờ khoá: có thể lượt khác đã tải xong
            return self._download_locked(p)

    def _download_locked(self, p: dict) -> list[str]:
        media = p["media"]
        folder = MEDIA / str(p["id"])
        try:
            bot = self.client(p["bot_id"]) if p.get("bot_id") else None
        except ValueError:
            bot = None
        for i, m in enumerate(media):
            if (m.get("path") and Path(m["path"]).is_file()) or not m.get("file_id"):
                continue
            m.pop("path", None)
            if bot is None:
                m["error"] = "Bot nhận bài này đã bị xoá — không tải được ảnh/video"
                continue
            ext = Path(m.get("name") or "").suffix or (".jpg" if m["kind"] == "photo" else ".mp4")
            dest = folder / f"{i + 1:02d}{ext}"
            big = bool(m.get("size") and m["size"] > tg.MAX_DOWNLOAD)
            try:
                if not big:
                    try:
                        m["path"] = str(bot.download(m["file_id"], dest))
                    except tg.TGError as e:
                        if "too big" not in str(e).lower():
                            raise
                        big = True                  # size không có sẵn mà Telegram báo quá lớn -> đường MTProto
                if big:
                    cfg = self.st.settings()
                    self.st.log(f"Bài #{p['id']}: tải file lớn ({(m.get('size') or 0) / 1e6:.0f} MB) qua MTProto…")
                    m["path"] = str(bigfile.download(bot.token, cfg.get("tg_api_id"), cfg.get("tg_api_hash"),
                                                     m["file_id"], dest))
                m.pop("error", None)
            except (tg.TGError, bigfile.BigFileError) as e:
                m["error"] = str(e)
            except OSError as e:                    # đầy ổ / file bị khoá…: ghi lỗi vào file, không làm chết luồng
                m["error"] = f"Lỗi ghi file: {e}"[:300]
        errs = [m["error"] for m in media if m.get("error")]
        self.st.set_media(p["id"], media, None)
        return errs

    # ---------------- Facebook ----------------
    def default_pages(self, pid: int) -> list[int]:
        """Page mặc định của bài = Page gắn với bot đã nhận bài."""
        post = self.st.post(pid)
        if post and post.get("bot_id"):
            b = self.st.bot(post["bot_id"])
            return b["page_ids"] if b else []       # bot đã bị xoá -> không đoán Page (tránh đăng nhầm)
        return list(self.st.get("page_ids") or [])

    def approve(self, pid: int, page_ids: list[int] | None = None, dry: bool = False, again: bool = False) -> int:
        ids = {int(x) for x in (self.default_pages(pid) if page_ids is None else page_ids)}
        pages = [p for p in self.st.pages() if p["id"] in ids]
        if not pages:
            raise ValueError("Bot của bài này chưa gắn Fanpage nào (tab Kết nối › thẻ bot › tick Page)")
        n = self.st.add_jobs(pid, pages, dry=dry, again=again)
        if n:
            self.st.log(f"Bài #{pid}: {'thử (không đăng)' if dry else 'chờ đăng lại' if again else 'chờ đăng'} lên " +
                        ", ".join(p["name"] for p in pages))
        _wake.set()
        return n

    def _post_loop(self):
        while not self.stop.is_set():
            _wake.wait(3)
            _wake.clear()
            job = self.st.next_job()
            if not job:
                held = self.st.held_jobs()
                state["post"] = ("Bài của " + ", ".join(held["accounts"]) + " đang tạm dừng — Facebook cần đăng nhập "
                                 "lại / xác minh") if held["accounts"] else ""
                state["next_at"] = held["retry_at"]
                continue
            cfg = self.st.settings()
            if not job["dry"]:
                wait_until = self.st.last_real_post_ts() + max(0, float(cfg.get("interval_min") or 0)) * 60
                if time.time() < wait_until:
                    state["post"] = f"Chờ tới lượt đăng tiếp (nghỉ {cfg.get('interval_min')} phút giữa 2 bài)"
                    state["next_at"] = int(wait_until)
                    continue
            state["next_at"] = 0
            try:
                self._run_job(job, cfg)
            except Exception as e:      # noqa: BLE001 — luồng đăng không bao giờ được chết
                self.st.update_job(job["id"], status="failed", error=f"Lỗi trong tool: {type(e).__name__}: {e}"[:800])
                self.st.log(f"Việc đăng #{job['id']} lỗi trong tool: {e}", "error")
                state["post"] = ""

    def _run_job(self, job: dict, cfg: dict):
        post = self.st.post(job["post_id"])
        page = self.st.page(job["page_id"])
        jid = job["id"]
        if not post or not page:
            self.st.update_job(jid, status="failed", error="Bài hoặc Page không còn (tài khoản Facebook đã bị xoá?)")
            return
        self.st.update_job(jid, status="running", error=None)
        label = f"Bài #{post['id']} → {page['name']}" + (" (thử)" if job["dry"] else "")
        if any(m.get("file_id") and not (m.get("path") and Path(m["path"]).is_file()) for m in post["media"]):
            self._download(post)                # bài từ bot tải hỏng lúc nhận -> tải lại
            post = self.st.post(post["id"])
        bad = [m.get("error") or "chưa tải được" for m in post["media"]
               if not (m.get("path") and Path(m["path"]).is_file())]
        if bad:
            self.st.update_job(jid, status="failed", error="Thiếu ảnh/video: " + "; ".join(bad)[:500])
            self.st.log(f"{label}: LỖI — thiếu ảnh/video", "error")
            if not job["dry"]:
                self.notify(post, f"❌ Bài #{post['id']} chưa đăng lên {page['name']}: thiếu ảnh/video — " +
                            "; ".join(bad)[:300])
            return
        files = [Path(m["path"]) for m in post["media"]]
        text = render(post["text"], post["chat_title"], cfg)

        def step(s: str):
            state["post"] = f"{label}: {s}"
        try:
            reel = fb.reel_parts(files) if cfg.get("video_as_reel", True) else None
            with self._acc_lock(page["account_id"]):
                if page.get("kind") == "profile":       # trang cá nhân: đăng qua facebook.com (ảnh + video 1 bài)
                    label += " (trang cá nhân)"
                    res = fb.publish_profile(acc_dir(page["account_id"]), page["asset_id"], page["name"], text, files,
                                             LOGS, show_browser=bool(cfg.get("show_browser")),
                                             dry_run=bool(job["dry"]), on_step=step,
                                             privacy=cfg.get("profile_privacy") or "")
                elif reel:          # 1 video (+ 1 ảnh) -> đăng Reel, ảnh làm ảnh bìa
                    label += " (Reel)"
                    res = fb.publish_reel(acc_dir(page["account_id"]), page["asset_id"], page["name"], text,
                                          reel[0], reel[1], LOGS, show_browser=bool(cfg.get("show_browser")),
                                          dry_run=bool(job["dry"]), on_step=step)
                else:
                    res = fb.publish(acc_dir(page["account_id"]), page["asset_id"], page["name"], text, files, LOGS,
                                     show_browser=bool(cfg.get("show_browser")), dry_run=bool(job["dry"]),
                                     on_step=step)
            self.st.update_job(jid, status="dry_ok" if job["dry"] else "done", url=res.get("url") or None,
                               shot=res.get("shot") or None)
            self.st.log(f"{label}: " + ("đi hết các bước, chưa bấm Đăng" if job["dry"] else
                                        "đã đăng" + (f" — {res['url']}" if res.get("url") else "")))
            state["post_error"] = ""
            if not job["dry"]:
                if res.get("url"):
                    self.notify(post, f"✅ Bài #{post['id']} đã đăng lên {page['name']}\n{res['url']}")
                else:
                    self.notify(post, f"✅ Bài #{post['id']} đã đăng lên {page['name']}\n"
                                      "Facebook đang xử lý bài (video cần vài phút) — link sẽ gửi sau.")
                    threading.Thread(target=self._late_link, daemon=True, name=f"link-{jid}",
                                     args=(jid, post, page, text, res.get("posted_at") or int(time.time()))).start()
        except Exception as e:      # noqa: BLE001
            self._job_failed(job, post, page, label, text, e)
        finally:
            state["post"] = ""
            try:
                self._cleanup()
            except Exception as e:      # noqa: BLE001 — dọn file lỗi (file đang mở…) không ảnh hưởng việc đăng
                print("Dọn ảnh/video cũ lỗi:", e, flush=True)

    RETRY_DELAYS = (60, 300, 900)       # lỗi tạm thời (trước khi bấm Đăng): thử lại sau 1, 5, 15 phút

    def _job_failed(self, job: dict, post: dict, page: dict, label: str, text: str, e: Exception) -> None:
        """Xử lý lỗi đăng theo loại (fb.PostError.kind) — không bao giờ tự đăng lại khi bài có thể đã lên."""
        jid, msg = job["id"], str(e) or type(e).__name__
        kind = getattr(e, "kind", "temp")
        shot = getattr(e, "shot", "") or None
        if job["dry"]:
            kind = "dry"
        if kind == "unsure":
            self.st.update_job(jid, status="unsure", error=f"{msg} — tool đang tự dò bài trên Page", shot=shot)
            self.st.log(f"{label}: CHƯA RÕ đã lên chưa — {msg}. Đang dò bài trên Page…", "error")
            self.notify(post, f"⏳ Bài #{post['id']}: đã bấm Đăng lên {page['name']} nhưng Facebook chưa xác nhận — "
                              "tool đang dò bài trên Page, sẽ báo lại.")
            threading.Thread(target=self._late_link, daemon=True, name=f"verify-{jid}",
                             args=(jid, post, page, text, int(time.time()) - 600, True)).start()
            return
        if kind in ("session", "checkpoint"):
            # giữ việc trong hàng (không tính là lỗi): đăng nhập / xác minh xong là tự đăng tiếp
            self.st.update_account(page["account_id"], status="expired" if kind == "session" else "checkpoint")
            self.st.update_job(jid, status="queued", error=f"Tạm dừng — {msg}", shot=shot)
            self.st.log(f"{label}: tạm dừng — {msg}", "error")
            self.alert(f"fb{page['account_id']}", f"🔒 Facebook ({page['name']}): {msg}")
            return
        attempts = int(job.get("attempts") or 0) + 1
        if kind == "temp" and attempts <= len(self.RETRY_DELAYS):
            at = int(time.time()) + self.RETRY_DELAYS[attempts - 1]
            self.st.update_job(jid, status="queued", attempts=attempts, retry_at=at, shot=shot,
                               error=f"{msg} — tự thử lại lúc {time.strftime('%H:%M', time.localtime(at))} "
                                     f"(lần {attempts}/{len(self.RETRY_DELAYS)})")
            self.st.log(f"{label}: lỗi tạm thời, sẽ thử lại lúc {time.strftime('%H:%M', time.localtime(at))} — {msg}",
                        "error")
            return
        self.st.update_job(jid, status="failed", error=msg[:800], shot=shot, attempts=attempts)
        self.st.log(f"{label}: LỖI — {msg}", "error")
        state["post_error"] = f"{label}: {msg}"
        if not job["dry"]:
            self.notify(post, f"❌ Bài #{post['id']} đăng lên {page['name']} bị lỗi: {msg[:300]}")
            self.send_alert(f"❌ Bài #{post['id']} → {page['name']}: chưa đăng được — {msg[:300]}")

    def _acc_lock(self, aid: int) -> threading.Lock:
        """1 việc trình duyệt / tài khoản Facebook tại 1 thời điểm (đăng bài vs tìm lại link)."""
        with self._locks_guard:
            return self._acc_locks.setdefault(int(aid), threading.Lock())

    def _resume_late_links(self):
        """Tool tắt khi đang chờ link bài video / đang dò bài chưa rõ -> mở lại thì tìm tiếp (trong 6 giờ qua)."""
        if self.stop.wait(30):
            return
        for j in self.st.q("SELECT * FROM jobs WHERE dry=0 AND updated_at > ? AND (status='unsure' OR "
                           "(status='done' AND (url IS NULL OR url='')))", (time.time() - 6 * 3600,)):
            post, page = self.st.post(j["post_id"]), self.st.page(j["page_id"])
            if post and page:
                text = render(post["text"], post["chat_title"], self.st.settings())
                threading.Thread(target=self._late_link, daemon=True, name=f"link-{j['id']}",
                                 args=(j["id"], post, page, text, int(j["updated_at"]) - 900,
                                       j["status"] == "unsure")).start()

    def _late_link(self, jid: int, post: dict, page: dict, text: str, since: int, unsure: bool = False):
        """Bài chưa có link ngay (video đang xử lý): tìm lại sau 1, 2, 4, 8 phút; thấy thì lưu + báo Telegram.
        unsure=True: chưa chắc bài đã lên — thấy bài thì chuyển 'Đã đăng'; không thấy thì để người dùng quyết định."""
        label = f"Bài #{post['id']} → {page['name']}"
        where = "trang cá nhân" if page.get("kind") == "profile" else "Page"
        for delay in (60, 120, 240, 480):
            if self.stop.wait(delay):
                return
            try:
                with self._acc_lock(page["account_id"]):
                    find = fb.find_profile_link if page.get("kind") == "profile" else fb.find_link
                    url = find(acc_dir(page["account_id"]), page["asset_id"], text, since, strict=unsure)
            except Exception as e:      # noqa: BLE001
                print(f"{label}: tìm link lỗi: {e}", flush=True)
                url = ""
            j = self.st.job(jid)
            if unsure and (not j or j["status"] != "unsure"):
                return                          # người dùng đã tự xử lý (Đã lên rồi / Đăng lại)
            if url:
                if unsure:
                    self.st.update_job(jid, status="done", url=url, error=None)
                    self.st.log(f"{label}: đã thấy bài trên {where} — {url}")
                    self.notify(post, f"✅ Bài #{post['id']} đã lên {page['name']}\n{url}")
                    return
                self.st.update_job(jid, touch=False, url=url)
                self.st.log(f"{label}: đã có link — {url}")
                self.notify(post, f"🔗 Link bài #{post['id']} trên {page['name']}:\n{url}")
                return
        if unsure:
            self.st.update_job(jid, touch=False, error=f"Sau 15 phút chưa thấy bài trên {where} — mở {where} kiểm tra rồi bấm "
                                                        "'Đã lên rồi' hoặc 'Chưa lên — đăng lại'")
            self.st.log(f"{label}: 15 phút chưa thấy bài trên {where} — cần bạn kiểm tra", "error")
            self.send_alert(f"⚠️ Bài #{post['id']} → {page['name']}: không chắc đã lên {where}. Mở teletofb › Bài viết "
                            "để xác nhận (tool sẽ không tự đăng lại).")
            return
        self.st.log(f"{label}: 15 phút vẫn chưa thấy bài — kiểm tra {where}", "error")
        self.notify(post, f"⚠️ Bài #{post['id']}: sau 15 phút vẫn chưa thấy bài trên {page['name']} — "
                          f"Facebook có thể còn xử lý video hoặc bài bị lỗi, kiểm tra {where}.")

    def _cleanup(self):
        """Xoá ảnh/video của bài đã đăng xong hết > 3 ngày."""
        old = time.time() - 3 * 86400
        for p in self.st.q("SELECT p.id, p.media FROM posts p WHERE p.created_at < ? AND p.status IN "
                           "('queued','skipped') AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.post_id=p.id AND "
                           "j.status IN ('queued','running','failed'))", (old,)):
            shutil.rmtree(MEDIA / str(p["id"]), ignore_errors=True)
            import json
            for m in json.loads(p["media"] or "[]"):
                # bài gộp: ảnh có thể nằm ở thư mục của bài đã gộp vào -> xoá theo từng file (chỉ trong MEDIA)
                f = Path(m["path"]) if m.get("path") else None
                if f and f.is_file() and MEDIA.resolve() in f.resolve().parents:
                    f.unlink(missing_ok=True)
                    with contextlib.suppress(OSError):
                        f.parent.rmdir()            # thư mục trống thì xoá luôn
