"""Giao diện web của teletofb (chỉ nghe 127.0.0.1). Mọi lệnh POST phải kèm mã phiên X-TT (chặn trang web lạ gọi vào)."""
from __future__ import annotations

import re
import secrets
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from . import browsers, desktop, tg, updates, worker
from .store import LOGS, MEDIA, Store

STATIC = Path(__file__).resolve().parent / "static"
SESSION = secrets.token_hex(16)
try:                            # phiên bản hiện ở thanh trạng thái (pyproject.toml là nguồn duy nhất)
    import tomllib
    VERSION = tomllib.loads((STATIC.parent.parent / "pyproject.toml").read_text("utf-8"))["project"]["version"]
except (OSError, KeyError, ValueError):
    VERSION = ""


def create(st: Store, wk: worker.Worker) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # chỉ nhận truy cập tới đúng 127.0.0.1 / localhost — chặn trang web lạ trỏ tên miền về máy (DNS rebinding)
        host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]").lower()
        if host not in ("127.0.0.1", "localhost", "::1"):
            return JSONResponse({"error": "Host không hợp lệ"}, status_code=403)
        if request.method != "GET" and request.headers.get("x-tt") != SESSION:
            return JSONResponse({"error": "Phiên không hợp lệ — tải lại trang"}, status_code=403)
        return await call_next(request)

    @app.get("/", response_class=HTMLResponse)
    def index():
        return (STATIC / "index.html").read_text("utf-8").replace("__SESSION__", SESSION)

    async def body(request: Request) -> dict:
        try:
            b = await request.json()
            return b if isinstance(b, dict) else {}
        except ValueError:
            return {}

    # ---------------- trạng thái ----------------
    @app.get("/api/state")
    def get_state():
        cfg = st.settings()
        cfg.pop("bot_token", None)
        h = cfg.pop("tg_api_hash", "") or ""
        cfg["tg_api_hash_hint"] = ("…" + h[-4:]) if h else ""      # không gửi hash ra giao diện
        s = dict(worker.state)
        bots = []
        for b in st.bots():
            tok = b.pop("token")
            bots.append({**b, "token_hint": tok.split(":")[0] + ":…" + tok[-4:], "chats": st.bot_chats(b["id"]),
                         **(worker.bot_state.get(b["id"]) or {"status": "", "error": ""})})
        accs = []
        for a in st.accounts():
            ch = browsers.get_choice(worker.acc_dir(a["id"]))
            info = a.pop("info")
            accs.append({**a, "has_profile": bool(ch),
                         "running": bool(ch) and browsers.is_running(ch["profile_id"]),
                         "proxy": browsers.read_meta(ch["profile_id"]).get("proxy", "") if ch else "",
                         "login": worker.login_state.get(a["id"])})
        return {"settings": cfg, "accounts": accs, "pages": st.pages(), "bots": bots, "worker": s,
                "api_login": dict(worker.api_login_state),
                "engine": {**browsers.engine_state, "installed": browsers.engine_installed()},
                "counts": st.counts(), "now": int(time.time()), "autostart": desktop.autostart_enabled(),
                "alerts": list(wk._alerts.values()), "events": wk.events[-10:], "inbox": st.recent_inbox(8), "recent": st.recent_jobs(6), "version": VERSION,
                "update": updates.snapshot(),
                "done_today": st.done_since(time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1)))}

    # ---------------- cập nhật trong app ----------------
    @app.post("/api/update/check")
    def update_check():
        return updates.check(force=True)

    @app.post("/api/update/install")
    def update_install():
        def busy() -> str:
            if st.q("SELECT 1 FROM jobs WHERE status='running' AND dry=0"):
                return "Đang đăng một bài — chờ đăng xong rồi cập nhật"
            return ""
        try:
            updates.start_update(busy, wk)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        return updates.snapshot()

    @app.get("/api/posts")
    def get_posts(status: str = "", limit: int = 60):
        posts = st.posts(limit=min(limit, 300), status=status or None)
        cfg = st.settings()
        bots = {b["id"]: b for b in st.bots()}
        names = {p["id"]: p["name"] for p in st.pages()}
        for p in posts:
            p["rendered"] = worker.render(p["text"], p["chat_title"], cfg)
            b = bots.get(p.get("bot_id"))
            p["bot"] = ("@" + b["username"]) if b and b["username"] else ""
            p["targets"] = [names[i] for i in (b["page_ids"] if b else cfg.get("page_ids") or []) if i in names]
            for m in p["media"]:
                rel = ""
                if m.get("path"):
                    try:
                        rel = Path(m["path"]).resolve().relative_to(MEDIA.resolve()).as_posix()
                    except ValueError:
                        rel = ""
                m["url"] = f"/media/{rel}" if rel else ""
                m.pop("file_id", None)
        return {"posts": posts}

    @app.get("/api/logs")
    def get_logs():
        return {"logs": st.logs(100)}

    # ---------------- tài khoản ----------------
    @app.post("/api/accounts")
    async def add_account(request: Request):
        b = await body(request)
        kind = b.get("kind")
        if kind != "facebook":
            raise HTTPException(400, "Loại tài khoản sai")
        # tên thật của tài khoản lấy sau khi đăng nhập (worker.start_login)
        aid = st.add_account(kind, "Facebook — chưa đăng nhập")
        wk.start_login(aid)
        return {"ok": True, "id": aid}

    def _acc(aid: int) -> dict:
        a = st.account(aid)
        if not a:
            raise HTTPException(404, "Không có tài khoản này")
        return a

    @app.post("/api/accounts/{aid}/login")
    def login(aid: int):
        _acc(aid)
        wk.start_login(aid)
        return {"ok": True}

    @app.post("/api/accounts/{aid}/open")
    def open_browser(aid: int):
        _acc(aid)
        try:
            wk.open_browser(aid)
        except (ValueError, browsers.BrowserError) as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    @app.post("/api/accounts/{aid}/close")
    def close_browser(aid: int):
        _acc(aid)
        ch = browsers.get_choice(worker.acc_dir(aid))
        if ch:
            browsers.close_window(ch["profile_id"])
        return {"ok": True}

    @app.post("/api/accounts/{aid}/delete")
    def delete_account(aid: int):
        _acc(aid)
        wk.delete_account(aid)
        return {"ok": True}

    @app.post("/api/accounts/{aid}/rename")
    async def rename(aid: int, request: Request):
        _acc(aid)
        name = " ".join(str((await body(request)).get("name") or "").split())[:60]
        if not name:
            raise HTTPException(400, "Tên trống")
        st.update_account(aid, name=name)
        return {"ok": True}

    @app.post("/api/accounts/{aid}/proxy")
    async def set_proxy(aid: int, request: Request):
        _acc(aid)
        ch = browsers.get_choice(worker.acc_dir(aid))
        if not ch:
            raise HTTPException(400, "Tài khoản chưa có hồ sơ trình duyệt — bấm Đăng nhập trước")
        try:
            url = browsers.normalize_proxy(str((await body(request)).get("proxy") or ""))
            if url:
                browsers._proxy_reachable(url)
        except browsers.BrowserError as e:
            raise HTTPException(400, str(e))
        browsers.write_meta(ch["profile_id"], proxy=url or None)
        return {"ok": True, "msg": "Đã lưu proxy — áp dụng từ lần mở trình duyệt sau"}

    # ---------------- cài đặt ----------------
    @app.post("/api/settings")
    async def set_settings(request: Request):
        b = await body(request)
        upd = {}
        if "alert_chat" in b:
            v = str(b["alert_chat"] or "").strip()
            if v and not re.fullmatch(r"\d+:-?\d+", v):
                raise HTTPException(400, "Chat nhận cảnh báo không hợp lệ")
            upd["alert_chat"] = v
        if "tg_proxy" in b:
            try:
                upd["tg_proxy"] = tg.proxy_url(str(b["tg_proxy"] or ""))[:300]
            except ValueError as e:
                raise HTTPException(400, str(e)) from None
        for k in ("auto_post", "strip_links", "show_browser", "skip_old", "video_as_reel", "close_to_tray",
                  "keep_awake", "desktop_notify"):
            if k in b:
                upd[k] = bool(b[k])
        for k, lo, hi in (("interval_min", 0.0, 1440.0), ("merge_sec", 0.0, 3600.0)):
            if k in b:
                try:
                    v = float(b[k] or 0)
                except (TypeError, ValueError):
                    raise HTTPException(400, "Giá trị phải là số") from None
                upd[k] = max(lo, min(hi, v)) if v == v else lo        # v != v: NaN
        if "profile_privacy" in b:
            v = str(b["profile_privacy"] or "")
            if v and v not in ("public", "friends", "only_me"):
                raise HTTPException(400, "Quyền riêng tư không hợp lệ")
            upd["profile_privacy"] = v
        if "template" in b:
            upd["template"] = (str(b["template"] or "").strip() or "{text}")[:5000]
        if "tg_api_id" in b:
            v = str(b["tg_api_id"] or "").strip()
            if v and not v.isdecimal():
                raise HTTPException(400, "API ID phải là số")
            upd["tg_api_id"] = v
        if "tg_api_hash" in b:
            v = str(b["tg_api_hash"] or "").strip().lower()
            if v and not re.fullmatch(r"[0-9a-f]{32}", v):
                raise HTTPException(400, "API Hash phải là chuỗi 32 ký tự (0-9, a-f)")
            upd["tg_api_hash"] = v
        if "page_ids" in b:
            try:
                upd["page_ids"] = [int(x) for x in b["page_ids"] or []]
            except (TypeError, ValueError):
                raise HTTPException(400, "Danh sách nơi đăng không hợp lệ") from None
        st.set(**upd)
        return {"ok": True}

    # ---------------- bot Telegram (mỗi bot gắn Page riêng) ----------------
    def _bot(bid: int) -> dict:
        b = st.bot(bid)
        if not b:
            raise HTTPException(404, "Không có bot này")
        return b

    @app.post("/api/bots")
    async def add_bot(request: Request):
        b = await body(request)
        tok = str(b.get("token") or "").strip()
        if not tok:
            raise HTTPException(400, "Dán token bot trước")
        if any(x["token"] == tok for x in st.q("SELECT token FROM bots")):
            raise HTTPException(400, "Bot này đã được thêm rồi")
        try:
            me = tg.Bot(tok).me()
        except tg.TGError as e:
            raise HTTPException(400, str(e))
        bid = st.add_bot(tok, me.get("username") or "", me.get("first_name") or "",
                         page_ids=[int(x) for x in b.get("page_ids") or []])
        st.log(f"Đã thêm bot @{me.get('username')}")
        return {"ok": True, "id": bid, "msg": f"Đã thêm bot @{me.get('username')} — tick Page cho bot này"}

    @app.post("/api/bots/{bid}/update")
    async def update_bot(bid: int, request: Request):
        _bot(bid)
        b = await body(request)
        upd = {}
        if "page_ids" in b:
            have = {p["id"] for p in st.pages()}
            upd["page_ids"] = [int(x) for x in b["page_ids"] or [] if int(x) in have]
        if "chat_filter" in b:
            upd["chat_filter"] = [str(x) for x in b["chat_filter"] or []]
        for k in ("enabled", "notify"):
            if k in b:
                upd[k] = int(bool(b[k]))
        if upd:
            st.update_bot(bid, **upd)
        return {"ok": True}

    @app.post("/api/bots/{bid}/check_chats")
    def bot_check_chats(bid: int):
        _bot(bid)
        try:
            n = wk.check_chats(bid)
        except tg.TGError as e:
            raise HTTPException(400, str(e))
        return {"ok": True, "msg": f"Đã kiểm tra quyền ở {n} nhóm / kênh" if n else
                "Chưa biết nhóm / kênh nào — thêm bot vào nhóm (hoặc cấp lại quyền admin) để tool nhận ra"}

    @app.get("/api/bots/{bid}/history")
    def bot_history(bid: int):
        _bot(bid)
        out = []
        for p in st.bot_history(bid, 30):
            real = [j for j in p["jobs"] if not j["dry"] and j["status"] != "cancelled"]
            out.append({"id": p["id"], "date": p["date"], "chat_title": p["chat_title"], "status": p["status"],
                        "text": (p["text"] or "")[:120], "media": len(p["media"]), "error": p["error"],
                        "jobs": [{k: j[k] for k in ("page_name", "status", "error", "url")} for j in real]})
        return {"history": out}

    @app.post("/api/bots/{bid}/delete")
    def delete_bot(bid: int):
        b = _bot(bid)
        st.delete_bot(bid)
        worker.bot_state.pop(bid, None)
        st.log(f"Đã xoá bot @{b['username'] or bid}")
        return {"ok": True}

    @app.post("/api/bots/{bid}/webhook")
    def bot_webhook(bid: int):
        _bot(bid)
        try:
            bot = wk.client(bid)
            if bot.webhook_info().get("url"):
                bot.delete_webhook()
                st.log(f"Bot #{bid}: đã tắt webhook")
                return {"ok": True, "msg": "Đã tắt webhook — teletofb giờ lấy tin được"}
            return {"ok": True, "msg": "Bot không dùng webhook"}
        except tg.TGError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/bots/{bid}/check")
    def bot_check(bid: int):
        _bot(bid)
        try:
            me, info = wk.refresh_me(bid), wk.client(bid).webhook_info()
        except tg.TGError as e:
            raise HTTPException(400, str(e))
        return {"username": me.get("username"), "name": me.get("first_name"),
                "can_read_all_group_messages": me.get("can_read_all_group_messages"),
                "webhook": info.get("url") or ""}

    # ---------------- bài ----------------
    def _post_or_404(pid: int) -> dict:
        p = st.post(pid)
        if not p:
            raise HTTPException(404, "Không có bài này")
        return p

    @app.post("/api/posts/{pid}/approve")
    async def approve(pid: int, request: Request):
        b = await body(request)
        _post_or_404(pid)
        try:
            n = wk.approve(pid, b.get("page_ids"), dry=bool(b.get("dry")), again=bool(b.get("again")))
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"ok": True, "added": n}

    @app.post("/api/posts/{pid}/merge")
    async def merge(pid: int, request: Request):
        """Gộp bài pid vào bài 'into' (bài cũ hơn, cùng nhóm): ảnh/video + chữ nối vào bài đó, bài pid biến mất."""
        into = int((await body(request)).get("into") or 0)
        a, b = _post_or_404(into), _post_or_404(pid)
        if a["chat_id"] != b["chat_id"] or (a.get("bot_id") or 0) != (b.get("bot_id") or 0):
            raise HTTPException(400, "Chỉ gộp được 2 bài cùng nhóm, cùng bot")
        try:
            st.merge_posts(into, pid)
        except ValueError as e:
            raise HTTPException(400, str(e))
        st.log(f"Đã gộp bài #{pid} vào bài #{into}")
        return {"ok": True, "msg": f"Đã gộp vào bài #{into}"}

    # ---------------- lấy API ID / Hash (my.telegram.org) ----------------
    @app.post("/api/tgapi/login")
    def tgapi_login():
        wk.start_api_login()
        return {"ok": True}

    @app.post("/api/tgapi/send_code")
    async def tgapi_send_code(request: Request):
        try:
            ph = wk.api_send_code(str((await body(request)).get("phone") or ""))
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"ok": True, "msg": f"Telegram đã gửi mã tới app Telegram của {ph}"}

    @app.post("/api/tgapi/verify")
    async def tgapi_verify(request: Request):
        wk.api_verify(str((await body(request)).get("code") or ""))
        return {"ok": True}

    @app.post("/api/tgapi/browser")
    def tgapi_browser():
        wk.start_api_browser()
        return {"ok": True, "msg": "Đang mở cửa sổ my.telegram.org — đăng nhập ở đó"}

    @app.post("/api/tgapi/cancel")
    def tgapi_cancel():
        if worker.api_login_state.get("state") != "running":
            worker.api_login_state.clear()
        return {"ok": True}

    @app.post("/api/posts/{pid}/redownload")
    def redownload(pid: int):
        """Tải lại ảnh/video lỗi của bài (vd sau khi nhập API ID/Hash cho file > 20 MB). Chạy nền."""
        p = _post_or_404(pid)
        if not any(m.get("error") for m in p["media"]):
            return {"ok": True, "msg": "Bài không có file lỗi"}
        wk.redownload(pid)
        return {"ok": True, "msg": "Đang tải lại — file lớn có thể mất vài phút"}

    @app.post("/api/posts/{pid}/skip")
    def skip(pid: int):
        _post_or_404(pid)
        with st.lock:       # huỷ việc chờ trước, rồi mới xem có việc đang chạy (luồng đăng nhận việc cùng lúc)
            st.x("UPDATE jobs SET status='cancelled' WHERE post_id=? AND status='queued'", (pid,))
            if st.q("SELECT 1 FROM jobs WHERE post_id=? AND status='running' AND dry=0", (pid,)):
                raise HTTPException(400, "Bài đang được đăng — các nơi đăng còn lại đã huỷ; chờ xong rồi bỏ qua")
            st.update_post(pid, status="skipped")
        return {"ok": True}

    @app.post("/api/posts/{pid}/unskip")
    def unskip(pid: int):
        _post_or_404(pid)
        st.update_post(pid, status="pending")
        return {"ok": True}

    @app.post("/api/posts/{pid}/text")
    async def edit_text(pid: int, request: Request):
        _post_or_404(pid)
        st.update_post(pid, text=str((await body(request)).get("text") or "")[:60000])
        return {"ok": True}

    @app.post("/api/jobs/{jid}/retry")
    def retry(jid: int):
        j = st.job(jid)
        if not j or j["status"] not in ("failed", "cancelled", "unsure", "queued"):
            raise HTTPException(400, "Chỉ thử lại được việc lỗi / đã huỷ / chưa rõ")
        st.update_job(jid, status="queued", error=None, attempts=0, retry_at=0)
        worker._wake.set()
        return {"ok": True}

    @app.post("/api/jobs/{jid}/posted")
    async def mark_posted(jid: int, request: Request):
        """Bài 'chưa rõ': người dùng đã thấy bài trên Page -> ghi Đã đăng (kèm link nếu dán)."""
        j = st.job(jid)
        if not j or j["status"] not in ("unsure", "failed"):
            raise HTTPException(400, "Chỉ dùng cho bài chưa rõ / lỗi")
        url = str((await body(request)).get("url") or "").strip()
        if url and not re.match(r"https://(www\.|m\.|business\.)?facebook\.com/", url):
            raise HTTPException(400, "Link phải là link facebook.com")
        st.update_job(jid, status="done", error=None, url=url or j.get("url"))
        st.log(f"Bài #{j['post_id']} → {j['page_name']}: bạn xác nhận đã lên Page")
        return {"ok": True}

    @app.post("/api/alert/test")
    def alert_test():
        if not st.get("alert_chat"):
            raise HTTPException(400, "Chọn chat nhận cảnh báo trước")
        if not wk.send_alert("🔔 Thử cảnh báo: bạn sẽ nhận tin ở đây khi Facebook hết phiên, bot lỗi, bài không "
                             "chắc đã lên, hàng đăng bị kẹt hoặc ổ đĩa sắp đầy."):
            raise HTTPException(400, "Không gửi được — bạn đã nhắn /start cho bot từ Telegram chưa?")
        return {"ok": True}

    @app.post("/api/autostart")
    async def autostart(request: Request):
        try:
            desktop.set_autostart(bool((await body(request)).get("on")))
        except OSError as e:
            raise HTTPException(400, f"Không đặt được tự chạy: {e}") from e
        return {"ok": True, "on": desktop.autostart_enabled()}

    @app.get("/api/show")
    def show_window():
        """Mở app lần 2 khi app đang ẩn ở khay -> hiện cửa sổ đang có (không mở thêm bản thứ 2)."""
        if desktop.show_hook:
            desktop.show_hook()
            return {"shown": True}
        return {"shown": False}

    @app.post("/api/jobs/{jid}/cancel")
    def cancel(jid: int):
        if not st.x("UPDATE jobs SET status='cancelled', updated_at=? WHERE id=? AND status='queued'",
                    (int(time.time()), jid)).rowcount:
            raise HTTPException(400, "Chỉ huỷ được việc đang chờ")
        return {"ok": True}

    @app.get("/media/{rel:path}")
    def media(rel: str):
        f = (MEDIA / rel).resolve()
        if MEDIA.resolve() not in f.parents or not f.is_file():
            raise HTTPException(404)
        return FileResponse(f)

    @app.get("/favicon.ico")
    def favicon():
        return FileResponse(STATIC / "icon.ico", media_type="image/x-icon", headers={"Cache-Control": "max-age=86400"})

    @app.get("/static/icon.png")
    def icon_png():
        return FileResponse(STATIC / "icon.png", media_type="image/png", headers={"Cache-Control": "max-age=86400"})

    @app.get("/static/fonts/{name}")
    def font(name: str):
        f = (STATIC / "fonts" / name).resolve()
        if f.parent != (STATIC / "fonts").resolve() or f.suffix != ".woff2" or not f.is_file():
            raise HTTPException(404)
        return FileResponse(f, media_type="font/woff2", headers={"Cache-Control": "max-age=31536000"})

    @app.get("/shot/{name}")
    def shot(name: str):
        f = (LOGS / name).resolve()
        if f.parent != LOGS.resolve() or f.suffix != ".png" or not f.is_file():
            raise HTTPException(404)
        return FileResponse(f)

    return app
