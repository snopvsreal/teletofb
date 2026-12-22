"""Dữ liệu của teletofb (SQLite: teletofb/data/teletofb.db).

settings : cài đặt (Page đã chọn, chế độ đăng, bot token nếu dùng bot…)
accounts : tài khoản Facebook, mỗi tài khoản 1 hồ sơ trình duyệt ShardX (data/accounts/<id>/browser.json)
fb_pages : nơi đăng của tài khoản Facebook: Fanpage (quét sau khi đăng nhập, kind='page') + trang cá nhân của chính
           tài khoản (kind='profile', asset_id = profile_id = mã người dùng c_user)
bots     : bot Telegram nhận bài + Page gắn với bot; bot_chats = nhóm / kênh bot đang ở
posts    : bài lấy từ Telegram (album nhiều ảnh = 1 bài). status: collecting -> pending -> queued | skipped
jobs     : việc đăng 1 bài lên 1 Page. status: queued -> running -> done | failed | dry_ok | unsure (hoặc cancelled)
           unsure = đã bấm Đăng nhưng chưa chắc bài lên — không bao giờ tự đăng lại
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
MEDIA = DATA / "media"
LOGS = DATA / "logs"

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,              -- facebook | telegram
    name TEXT, status TEXT DEFAULT 'new',   -- new | logged_in | expired | checkpoint (Facebook bắt xác minh)
    info TEXT DEFAULT '{}',          -- {fb_user, user_id, chats:[…]}
    created_at INTEGER
);
CREATE TABLE IF NOT EXISTS fb_pages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    name TEXT, profile_id TEXT, asset_id TEXT,
    UNIQUE(account_id, asset_id)
);
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    chat_id TEXT NOT NULL, title TEXT, type TEXT,
    last_id INTEGER DEFAULT 0, error TEXT, checked_at INTEGER,
    UNIQUE(account_id, chat_id)
);
CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY, title TEXT, type TEXT, last_seen INTEGER, count INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_key TEXT UNIQUE,           -- chat_id:msg_id hoặc chat_id:g<media_group_id>
    chat_id TEXT, chat_title TEXT,
    msg_ids TEXT DEFAULT '[]',
    text TEXT DEFAULT '',
    media TEXT DEFAULT '[]',         -- [{kind, file_id, uid, size, name, path, error}]
    status TEXT DEFAULT 'collecting',
    error TEXT,
    date INTEGER, created_at INTEGER, updated_at INTEGER
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    page_id INTEGER NOT NULL, page_name TEXT,
    dry INTEGER DEFAULT 0,
    status TEXT DEFAULT 'queued',
    error TEXT, url TEXT, shot TEXT,
    created_at INTEGER, updated_at INTEGER
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status);
CREATE TABLE IF NOT EXISTS bots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token TEXT NOT NULL UNIQUE, username TEXT, name TEXT,
    offset INTEGER DEFAULT 0,        -- update_id tiếp theo
    page_ids TEXT DEFAULT '[]',      -- bài của bot này đăng lên các Page này
    chat_filter TEXT DEFAULT '[]',   -- chỉ lấy tin từ các chat này ([] = mọi chat)
    enabled INTEGER DEFAULT 1,
    created_at INTEGER
);
CREATE TABLE IF NOT EXISTS bot_chats (
    bot_id INTEGER NOT NULL REFERENCES bots(id) ON DELETE CASCADE,
    chat_id TEXT NOT NULL, title TEXT, type TEXT, last_seen INTEGER, count INTEGER DEFAULT 0,
    PRIMARY KEY(bot_id, chat_id)
);
CREATE TABLE IF NOT EXISTS log (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, level TEXT, msg TEXT);
"""

DEFAULTS = {
    "bot_token": "",             # (tuỳ chọn) lấy thêm bài gửi cho bot Telegram
    "offset": 0,                 # update_id tiếp theo
    "chat_filter": [],           # chỉ lấy tin của các chat này ([] = mọi chat)
    "page_ids": [],              # Page dytool sẽ đăng lên
    "auto_post": True,           # True (mặc định): bài mới tự vào hàng đăng; False: chờ bạn bấm Đăng
    "interval_min": 5,           # nghỉ tối thiểu giữa 2 lượt đăng (phút)
    "template": "{text}",        # mẫu nội dung; {text} = chữ của bài Telegram, {chat} = tên nhóm/kênh
    "strip_links": False,        # bỏ link t.me và @username khỏi nội dung
    "show_browser": False,       # hiện cửa sổ trình duyệt khi đăng (để xem / gỡ lỗi)
    "skip_old": True,            # lần đầu chạy: bỏ qua tin cũ còn tồn trên Telegram
    "profile_privacy": "public",  # bài trang cá nhân: public (mặc định) | friends | only_me | "" = giữ như Facebook
    "video_as_reel": True,       # bài 1 video (+ 1 ảnh) -> đăng Reel, ảnh làm ảnh bìa
    "tg_api_id": "",            # API ID + Hash (my.telegram.org) để tải file > 20 MB qua MTProto
    "tg_api_hash": "",
    "tg_phone": "",             # số điện thoại đã dùng lấy API ID (điền sẵn lần sau)
    "alert_chat": "",           # "bot_id:chat_id" — chat Telegram riêng của admin nhận cảnh báo ("" = không gửi)
    "close_to_tray": True,
    "autostart_init": False,
    "keep_awake": True,
    "desktop_notify": True,     # thông báo Windows + nháy taskbar khi nhận bài mới / đăng xong / lỗi         # giữ máy không tự ngủ khi teletofb đang chạy (máy ngủ = không nhận / đăng bài)
    "tg_proxy": "",             # proxy riêng cho Telegram (trống = dùng proxy của Windows nếu có)    # đã tự bật Tự chạy khi bật máy lần đầu (bản cài) chưa      # đóng cửa sổ = thu xuống khay, tool vẫn chạy nền
    "merge_sec": 60,
    "last_alive": 0,            # lần cuối tool còn chạy (mỗi phút ghi 1 lần) — mở lại sau > 24 giờ thì cảnh báo mất tin            # gộp tin liên tiếp của cùng người gửi trong … giây thành 1 bài (0 = không gộp)
}


class Store:
    def __init__(self, path: Path | None = None):
        DATA.mkdir(parents=True, exist_ok=True)
        self.path = path or DATA / "teletofb.db"
        self.lock = threading.RLock()
        self.c = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        self.c.row_factory = sqlite3.Row
        self.c.execute("PRAGMA foreign_keys=ON")
        self.c.execute("PRAGMA journal_mode=WAL")
        fresh = not self.c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'").fetchone()
        self.c.executescript(SCHEMA)
        # "tự đăng" mặc định chỉ bật cho máy cài mới; máy đang dùng bản cũ (chưa từng chỉnh) giữ "chờ duyệt"
        # như trước, để cập nhật xong không tự đăng bài mà người dùng không hay biết
        if not self.c.execute("SELECT 1 FROM settings WHERE key='auto_post'").fetchone():
            self.c.execute("INSERT INTO settings(key,value) VALUES('auto_post', ?)", ("true" if fresh else "false",))
        # 0.4.2: bài trang cá nhân luôn đăng Công khai — đổi 1 lần cho máy đang để "giữ như Facebook" / chưa chỉnh
        if not self.c.execute("SELECT 1 FROM settings WHERE key='privacy_public_v1'").fetchone():
            self.c.execute("INSERT INTO settings(key,value) VALUES('profile_privacy', '\"public\"') "
                           "ON CONFLICT(key) DO UPDATE SET value='\"public\"'")
            self.c.execute("INSERT INTO settings(key,value) VALUES('privacy_public_v1', 'true')")
        cols = {r[1] for r in self.c.execute("PRAGMA table_info(posts)")}
        if "bot_id" not in cols:
            self.c.execute("ALTER TABLE posts ADD COLUMN bot_id INTEGER")
        if "sender" not in cols:
            self.c.execute("ALTER TABLE posts ADD COLUMN sender TEXT")      # người gửi (để gộp tin liên tiếp)
        if "from_bot" not in cols:
            self.c.execute("ALTER TABLE posts ADD COLUMN from_bot INTEGER DEFAULT 0")   # 1 = tin do bot khác gửi
        if "member" not in {r[1] for r in self.c.execute("PRAGMA table_info(bot_chats)")}:
            # quyền của bot trong chat: creator | administrator | member | restricted | left | kicked ('' = chưa rõ)
            self.c.execute("ALTER TABLE bot_chats ADD COLUMN member TEXT DEFAULT ''")
            self.c.execute("ALTER TABLE bot_chats ADD COLUMN checked_at INTEGER")
        if "read_all" not in {r[1] for r in self.c.execute("PRAGMA table_info(bots)")}:
            # 1 = đã tắt privacy ở @BotFather -> đọc mọi tin trong nhóm dù không phải admin
            self.c.execute("ALTER TABLE bots ADD COLUMN read_all INTEGER DEFAULT 0")
        if "notify" not in {r[1] for r in self.c.execute("PRAGMA table_info(bots)")}:
            # 1 = bot trả lời trong Telegram khi nhận bài / đăng xong / lỗi (chỉ ở chat riêng & nhóm, không ở kênh)
            self.c.execute("ALTER TABLE bots ADD COLUMN notify INTEGER DEFAULT 1")
        # đang chạy dở lúc tắt app: chạy thử -> đưa về hàng đợi; đăng thật -> KHÔNG tự chạy lại (có thể đã bấm Đăng,
        # chạy lại = đăng trùng) mà báo lỗi để người dùng kiểm tra Page rồi mới Thử lại
        jcols = {r[1] for r in self.c.execute("PRAGMA table_info(jobs)")}
        if "attempts" not in jcols:     # tự thử lại lỗi tạm thời: số lần đã thử + lúc được chạy lại
            self.c.execute("ALTER TABLE jobs ADD COLUMN attempts INTEGER DEFAULT 0")
            self.c.execute("ALTER TABLE jobs ADD COLUMN retry_at INTEGER DEFAULT 0")
        if "kind" not in {r[1] for r in self.c.execute("PRAGMA table_info(fb_pages)")}:
            # 'page' = Fanpage (Business Suite) | 'profile' = trang cá nhân của tài khoản (facebook.com)
            self.c.execute("ALTER TABLE fb_pages ADD COLUMN kind TEXT DEFAULT 'page'")
        # tài khoản đã đăng nhập từ bản cũ: thêm trang cá nhân làm nơi đăng (không cần quét lại)
        for a in self.c.execute("SELECT id, name, info FROM accounts WHERE kind='facebook'").fetchall():
            uid = str((json.loads(a["info"] or "{}") or {}).get("fb_user") or "")
            if uid.isdecimal() and not self.c.execute("SELECT 1 FROM fb_pages WHERE account_id=? AND kind='profile'",
                                                      (a["id"],)).fetchone():
                self.c.execute("INSERT OR IGNORE INTO fb_pages(account_id, name, profile_id, asset_id, kind) "
                               "VALUES(?,?,?,?,'profile')", (a["id"], a["name"] or f"Facebook {uid}", uid, uid))
        self.c.execute("UPDATE jobs SET status='queued' WHERE status='running' AND dry=1")
        self.c.execute("UPDATE jobs SET status='unsure', error=? WHERE status='running' AND dry=0",
                       ("Tool bị tắt giữa lúc đăng — có thể bài ĐÃ lên Page. Tool sẽ tự dò bài trên Page.",))
        self.c.commit()
        # bản cũ: 1 bot trong Cài đặt -> chuyển thành 1 dòng trong bảng bots (giữ Page + bộ lọc đã chọn)
        # bản cũ có công tắc tổng 'running' -> giờ bật/tắt từng bot; đang tắt tổng thì tắt hết bot (không tự chạy)
        old = self.c.execute("SELECT value FROM settings WHERE key='running'").fetchone()
        if old is not None:
            if old[0] != "true":
                self.c.execute("UPDATE bots SET enabled=0")
            self.c.execute("DELETE FROM settings WHERE key='running'")
            self.c.commit()
        cfg = self.settings()
        if cfg.get("bot_token"):
            if not self.q("SELECT 1 FROM bots WHERE token=?", (cfg["bot_token"],)):
                bid = self.add_bot(cfg["bot_token"], "", "", page_ids=cfg.get("page_ids") or [],
                                   chat_filter=cfg.get("chat_filter") or [])
                self.update_bot(bid, offset=int(cfg.get("offset") or 0))
            self.set(bot_token="")

    def x(self, sql: str, args=()):
        with self.lock:
            cur = self.c.execute(sql, args)
            self.c.commit()
            return cur

    def q(self, sql: str, args=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.c.execute(sql, args)]

    # ---------- settings ----------
    def settings(self) -> dict:
        out = dict(DEFAULTS)
        for r in self.q("SELECT key, value FROM settings"):
            try:
                out[r["key"]] = json.loads(r["value"])
            except ValueError:
                pass
        return out

    def get(self, key: str):
        return self.settings().get(key, DEFAULTS.get(key))

    def set(self, **kw) -> None:
        with self.lock:
            for k, v in kw.items():
                if k in DEFAULTS:
                    self.c.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET "
                                   "value=excluded.value", (k, json.dumps(v, ensure_ascii=False)))
            self.c.commit()

    # ---------- log ----------
    def log(self, msg: str, level: str = "info") -> None:
        print(f"[{level}] {msg}", flush=True)
        self.x("INSERT INTO log(ts, level, msg) VALUES(?,?,?)", (int(time.time()), level, msg[:1000]))
        self.x("DELETE FROM log WHERE id < (SELECT MAX(id) - 500 FROM log)")

    def logs(self, n: int = 60) -> list[dict]:
        return self.q("SELECT * FROM log ORDER BY id DESC LIMIT ?", (n,))

    # ---------- tài khoản ----------
    def add_account(self, kind: str, name: str) -> int:
        return self.x("INSERT INTO accounts(kind, name, status, created_at) VALUES(?,?, 'new', ?)",
                      (kind, name, int(time.time()))).lastrowid

    def accounts(self, kind: str | None = None) -> list[dict]:
        rows = self.q("SELECT * FROM accounts" + (" WHERE kind=?" if kind else "") + " ORDER BY id",
                      (kind,) if kind else ())
        for r in rows:
            r["info"] = json.loads(r.get("info") or "{}")
        return rows

    def account(self, aid: int) -> dict | None:
        r = self.q("SELECT * FROM accounts WHERE id=?", (aid,))
        if not r:
            return None
        r[0]["info"] = json.loads(r[0].get("info") or "{}")
        return r[0]

    def update_account(self, aid: int, **kw) -> None:
        if "info" in kw:
            kw["info"] = json.dumps(kw["info"], ensure_ascii=False)
        sets = ", ".join(f"{k}=?" for k in kw)
        self.x(f"UPDATE accounts SET {sets} WHERE id=?", (*kw.values(), aid))

    def delete_account(self, aid: int) -> None:
        self.x("DELETE FROM accounts WHERE id=?", (aid,))
        self._prune_page_ids()

    def _prune_page_ids(self) -> None:
        """Bỏ khỏi 'Page đăng lên' (chung + của từng bot) các Page không còn (tài khoản bị xoá / quét lại không thấy)."""
        have = {r["id"] for r in self.q("SELECT id FROM fb_pages")}
        sel = self.get("page_ids") or []
        if any(x not in have for x in sel):
            self.set(page_ids=[x for x in sel if x in have])
        for b in self.bots():
            if any(x not in have for x in b["page_ids"]):
                self.update_bot(b["id"], page_ids=[x for x in b["page_ids"] if x in have])

    # ---------- bot Telegram (mỗi bot đăng lên các Page riêng) ----------
    def add_bot(self, token: str, username: str, name: str, page_ids=(), chat_filter=()) -> int:
        return self.x("INSERT INTO bots(token, username, name, page_ids, chat_filter, created_at) VALUES(?,?,?,?,?,?)",
                      (token, username, name, json.dumps([int(x) for x in page_ids]),
                       json.dumps([str(x) for x in chat_filter]), int(time.time()))).lastrowid

    def bots(self) -> list[dict]:
        return [_bot(r) for r in self.q("SELECT * FROM bots ORDER BY id")]

    def bot(self, bid: int) -> dict | None:
        r = self.q("SELECT * FROM bots WHERE id=?", (bid,))
        return _bot(r[0]) if r else None

    def update_bot(self, bid: int, **kw) -> None:
        for k in ("page_ids", "chat_filter"):
            if k in kw:
                kw[k] = json.dumps(kw[k])
        sets = ", ".join(f"{k}=?" for k in kw)
        self.x(f"UPDATE bots SET {sets} WHERE id=?", (*kw.values(), bid))

    def delete_bot(self, bid: int) -> None:
        self.x("DELETE FROM bots WHERE id=?", (bid,))

    def see_bot_chat(self, bid: int, cid: str, title: str, typ: str) -> None:
        self.x("INSERT INTO bot_chats(bot_id,chat_id,title,type,last_seen,count) VALUES(?,?,?,?,?,1) "
               "ON CONFLICT(bot_id,chat_id) DO UPDATE SET title=excluded.title, type=excluded.type, "
               "last_seen=excluded.last_seen, count=count+1", (bid, cid, title, typ, int(time.time())))

    def set_bot_chat(self, bid: int, cid: str, title: str = "", typ: str = "", member: str | None = None) -> None:
        """Ghi / cập nhật 1 chat bot đang ở (không tăng số tin). member=None: giữ quyền đã biết."""
        self.x("INSERT INTO bot_chats(bot_id,chat_id,title,type,last_seen,count,member,checked_at) VALUES(?,?,?,?,?,0,?,?) "
               "ON CONFLICT(bot_id,chat_id) DO UPDATE SET title=COALESCE(NULLIF(excluded.title,''),title), "
               "type=COALESCE(NULLIF(excluded.type,''),type), "
               "member=COALESCE(?, member), checked_at=CASE WHEN ? IS NULL THEN checked_at ELSE excluded.checked_at END",
               (bid, cid, title, typ, int(time.time()), member or "", int(time.time()) if member is not None else None,
                member, member))

    def bot_history(self, bid: int, limit: int = 30) -> list[dict]:
        """Bài bot đã lấy (mới nhất trước) + kết quả đăng lên từng Page."""
        posts = [_post(r) for r in self.q("SELECT * FROM posts WHERE bot_id=? ORDER BY id DESC LIMIT ?", (bid, limit))]
        if posts:
            ids = [p["id"] for p in posts]
            jobs = self.q(f"SELECT post_id, page_name, dry, status, error, url FROM jobs WHERE post_id IN "
                          f"({','.join('?' * len(ids))}) ORDER BY id", ids)
            for p in posts:
                p["jobs"] = [j for j in jobs if j["post_id"] == p["id"]]
        return posts

    def chat_type(self, bid: int, cid: str) -> str:
        r = self.q("SELECT type FROM bot_chats WHERE bot_id=? AND chat_id=?", (bid, str(cid)))
        return r[0]["type"] if r else ""

    def bot_chats(self, bid: int) -> list[dict]:
        return self.q("SELECT * FROM bot_chats WHERE bot_id=? ORDER BY last_seen DESC", (bid,))

    # ---------- Fanpage ----------
    def set_pages(self, aid: int, pages: list[dict]) -> None:
        """Ghi danh sách nơi đăng vừa quét (giữ id cũ để lựa chọn không mất). Phần tử kind='profile' = trang cá nhân.
        Quét không ra Fanpage nào (lỗi tạm) -> giữ Fanpage cũ."""
        with self.lock:
            keep = []
            for p in pages:
                kind = p.get("kind") or "page"
                if kind == "profile":       # mỗi tài khoản 1 trang cá nhân (đổi người dùng -> thay dòng cũ)
                    self.c.execute("DELETE FROM fb_pages WHERE account_id=? AND kind='profile' AND asset_id<>?",
                                   (aid, str(p["asset_id"])))
                self.c.execute("INSERT INTO fb_pages(account_id, name, profile_id, asset_id, kind) VALUES(?,?,?,?,?) "
                               "ON CONFLICT(account_id, asset_id) DO UPDATE SET name=excluded.name, "
                               "profile_id=excluded.profile_id, kind=excluded.kind",
                               (aid, p["name"], p["profile_id"], str(p["asset_id"]), kind))
                if kind == "page":
                    keep.append(str(p["asset_id"]))
            if keep:
                self.c.execute(f"DELETE FROM fb_pages WHERE account_id=? AND kind='page' AND asset_id NOT IN "
                               f"({','.join('?' * len(keep))})", (aid, *keep))
            self.c.commit()
        self._prune_page_ids()

    def pages(self) -> list[dict]:
        return self.q("SELECT p.*, a.name AS account_name, a.status AS account_status FROM fb_pages p "
                      "JOIN accounts a ON a.id=p.account_id ORDER BY a.id, p.kind='profile' DESC, p.id")

    def page(self, pid: int) -> dict | None:
        return next((p for p in self.pages() if p["id"] == int(pid)), None)

    # ---------- posts ----------
    def add_message(self, m: dict, bot_id: int | None = None) -> int:
        """Thêm 1 tin Telegram (bot_id = bot đã nhận). Gộp vào 1 bài:
        - tin cùng album (media_group_id);
        - tin liên tiếp của CÙNG người gửi trong cùng chat, cách nhau ≤ merge_sec giây (ảnh 1 tin, chữ 1 tin -> 1 bài)."""
        key = f"{m['chat_id']}:g{m['media_group_id']}" if m["media_group_id"] else f"{m['chat_id']}:{m['msg_id']}"
        if bot_id:
            key = f"b{bot_id}:{key}"        # 2 bot cùng ở 1 nhóm -> 2 bài riêng (mỗi bot đăng lên Page của nó)
        now = time.time()
        merge_sec = float(self.get("merge_sec") or 0)
        sender = m.get("sender") or ""
        with self.lock:
            row = self.c.execute("SELECT * FROM posts WHERE group_key=?", (key,)).fetchone()
            if row is not None and row["status"] != "collecting":
                if m["msg_id"] in json.loads(row["msg_ids"]):
                    return row["id"]            # tin đã có (getUpdates gửi lại) -> bỏ qua
                # ảnh album tới muộn khi bài đã chốt: thành bài riêng, không nhét vào bài đã duyệt / đã đăng
                key, row = f"{key}:{m['msg_id']}", None
            if row is None:
                # tin đã nằm trong 1 bài (gộp tin liên tiếp / ảnh album tới muộn) mà Telegram gửi lại sau khi app bị
                # tắt giữa lúc lưu tin và lúc lưu offset -> không tạo bài thứ 2 (tránh đăng trùng)
                for r in self.c.execute("SELECT id, msg_ids FROM posts WHERE chat_id=? AND COALESCE(bot_id,0)=? AND "
                                        "created_at >= ? AND msg_ids LIKE ?",
                                        (m["chat_id"], bot_id or 0, int(now) - 7 * 86400, f"%{m['msg_id']}%")):
                    if m["msg_id"] in json.loads(r["msg_ids"]):
                        return r["id"]
            if row is None and merge_sec > 0 and sender:
                row = self.c.execute(
                    "SELECT * FROM posts WHERE status='collecting' AND chat_id=? AND sender=? AND "
                    "COALESCE(bot_id,0)=? AND updated_at >= ? ORDER BY id DESC LIMIT 1",
                    (m["chat_id"], sender, bot_id or 0, now - merge_sec)).fetchone()
            if row is None:
                if self.c.execute("SELECT 1 FROM posts WHERE group_key=?", (key,)).fetchone():
                    key = f"{key}:{int(now * 1000)}"        # khoá trùng (ảnh tới muộn lần 2) -> không lỗi UNIQUE
                cur = self.c.execute(
                    "INSERT INTO posts(group_key, chat_id, chat_title, msg_ids, text, media, status, date, created_at, "
                    "updated_at, bot_id, sender, from_bot) VALUES(?,?,?,?,?,?,'collecting',?,?,?,?,?,?)",
                    (key, m["chat_id"], m["chat_title"], json.dumps([m["msg_id"]]), m["text"],
                     json.dumps(m["media"], ensure_ascii=False), m["date"], int(now), now, bot_id, sender,
                     int(bool(m.get("from_bot")))))
                self.c.commit()
                return cur.lastrowid
            ids = json.loads(row["msg_ids"])
            if m["msg_id"] in ids:
                return row["id"]
            ids.append(m["msg_id"])
            media = json.loads(row["media"]) + m["media"]
            self.c.execute("UPDATE posts SET msg_ids=?, media=?, text=?, updated_at=? WHERE id=?",
                           (json.dumps(ids), json.dumps(media, ensure_ascii=False), _join(row["text"], m["text"]),
                            now, row["id"]))
            self.c.commit()
            return row["id"]

    def merge_posts(self, keep: int, drop: int) -> None:
        """Gộp bài drop vào bài keep (ảnh/video + chữ của keep trước), rồi xoá drop. Chỉ khi cả 2 chưa đăng."""
        a, b = self.post(keep), self.post(drop)
        if not a or not b:
            raise ValueError("Không có bài này")
        busy = self.q("SELECT 1 FROM jobs WHERE post_id IN (?,?) AND dry=0 AND status IN ('queued','running','done','unsure')",
                      (keep, drop))
        if busy or a["status"] != "pending" or b["status"] != "pending":     # collecting = có thể đang tải dở
            raise ValueError("Chỉ gộp được 2 bài đang chờ duyệt (chưa đăng / chưa vào hàng đăng)")
        errs = "; ".join(x for x in (a.get("error"), b.get("error")) if x) or None
        with self.lock:
            self.c.execute("UPDATE posts SET msg_ids=?, media=?, text=?, error=?, updated_at=? WHERE id=?",
                           (json.dumps(a["msg_ids"] + b["msg_ids"]),
                            json.dumps(a["media"] + b["media"], ensure_ascii=False),
                            _join(a["text"], b["text"]), errs, time.time(), keep))
            self.c.execute("DELETE FROM posts WHERE id=?", (drop,))
            self.c.commit()

    def post(self, pid: int) -> dict | None:
        r = self.q("SELECT * FROM posts WHERE id=?", (pid,))
        return _post(r[0]) if r else None

    def posts(self, limit: int = 100, status: str | None = None) -> list[dict]:
        if status:
            rows = self.q("SELECT * FROM posts WHERE status=? ORDER BY id DESC LIMIT ?", (status, limit))
        else:
            rows = self.q("SELECT * FROM posts ORDER BY id DESC LIMIT ?", (limit,))
        posts = [_post(r) for r in rows]
        if posts:
            ids = [p["id"] for p in posts]
            jobs = self.q(f"SELECT * FROM jobs WHERE post_id IN ({','.join('?' * len(ids))}) ORDER BY id", ids)
            by: dict[int, list] = {}
            for j in jobs:
                by.setdefault(j["post_id"], []).append(j)
            for p in posts:
                p["jobs"] = by.get(p["id"], [])
        return posts

    def finish_collecting(self, pid: int) -> bool:
        """collecting -> pending, chỉ khi bài vẫn đang collecting (người dùng chưa Bỏ qua / gộp trong lúc tải)."""
        with self.lock:
            n = self.c.execute("UPDATE posts SET status='pending' WHERE id=? AND status='collecting'", (pid,)).rowcount
            self.c.commit()
        return n > 0

    def set_media(self, pid: int, media: list[dict], error: str | None) -> None:
        """Ghi kết quả tải: chỉ cập nhật từng file theo file_id vào danh sách HIỆN TẠI (bài có thể vừa được gộp)."""
        got = {m.get("file_id"): m for m in media if m.get("file_id")}
        with self.lock:
            r = self.c.execute("SELECT media FROM posts WHERE id=?", (pid,)).fetchone()
            if not r:
                return
            cur = json.loads(r["media"])
            for i, m in enumerate(cur):
                if m.get("file_id") in got:
                    cur[i] = got[m["file_id"]]
            errs = [m["error"] for m in cur if m.get("error")]
            self.c.execute("UPDATE posts SET media=?, error=? WHERE id=?",
                           (json.dumps(cur, ensure_ascii=False), "; ".join(errs)[:500] or error, pid))
            self.c.commit()

    def update_post(self, pid: int, **kw) -> None:
        if "media" in kw:
            kw["media"] = json.dumps(kw["media"], ensure_ascii=False)
        sets = ", ".join(f"{k}=?" for k in kw)
        self.x(f"UPDATE posts SET {sets} WHERE id=?", (*kw.values(), pid))

    def collecting_ready(self, quiet_s: float = 6) -> list[dict]:
        """Bài đã thôi nhận thêm ảnh của album (quiet_s giây không có tin mới cùng album)."""
        return [_post(r) for r in self.q("SELECT * FROM posts WHERE status='collecting' AND updated_at < ?",
                                         (time.time() - quiet_s,))]

    # ---------- jobs ----------
    def add_jobs(self, pid: int, pages: list[dict], dry: bool = False, again: bool = False) -> int:
        """again=True: người dùng bấm 'Đăng lại' — cho đăng thêm lần nữa dù Page đã có bài này (vẫn không trùng
        việc đang chờ / đang chạy)."""
        now = int(time.time())
        n = 0
        states = "('queued','running','unsure')" if again else "('queued','running','done','unsure')"
        with self.lock:
            for pg in pages:
                busy = self.c.execute("SELECT 1 FROM jobs WHERE post_id=? AND page_id=? AND dry=? AND status IN "
                                      f"{states}", (pid, pg["id"], int(dry))).fetchone()
                if busy:
                    continue        # không bao giờ đăng 1 bài 2 lần lên cùng 1 Page
                old = self.c.execute("SELECT id FROM jobs WHERE post_id=? AND page_id=? AND dry=? AND status IN "
                                     "('failed','cancelled','dry_ok') ORDER BY id DESC LIMIT 1",
                                     (pid, pg["id"], int(dry))).fetchone()
                if old:             # lần trước lỗi / huỷ -> dùng lại dòng đó, không thêm dòng trùng
                    self.c.execute("UPDATE jobs SET status='queued', error=NULL, attempts=0, retry_at=0, updated_at=? "
                                   "WHERE id=?",
                                   (now, old["id"]))
                    n += 1
                    continue
                self.c.execute("INSERT INTO jobs(post_id, page_id, page_name, dry, status, created_at, updated_at) "
                               "VALUES(?,?,?,?, 'queued', ?, ?)", (pid, pg["id"], pg["name"], int(dry), now, now))
                n += 1
            if not dry and n:
                self.c.execute("UPDATE posts SET status='queued' WHERE id=?", (pid,))
            self.c.commit()
        return n

    def next_job(self) -> dict | None:
        """Việc tiếp theo được chạy: bỏ qua việc đang chờ thử lại và việc của tài khoản Facebook hết phiên / bị chặn
        (giữ nguyên trong hàng — đăng nhập lại là tự chạy tiếp)."""
        r = self.q(f"SELECT j.* FROM jobs j {_JOB_ACC} WHERE j.status='queued' AND COALESCE(j.retry_at,0) <= ? AND "
                   f"{_ACC_OK} ORDER BY j.dry DESC, j.id LIMIT 1", (time.time(),))
        return r[0] if r else None

    def held_jobs(self) -> dict:
        """Việc đang chờ nhưng chưa chạy được: {retry_at: sớm nhất, accounts: [tên tài khoản bị giữ]}."""
        r = self.q(f"SELECT MIN(j.retry_at) AS t FROM jobs j {_JOB_ACC} WHERE j.status='queued' AND j.retry_at > ? "
                   f"AND {_ACC_OK}", (time.time(),))
        accs = self.q(f"SELECT DISTINCT a.name FROM jobs j {_JOB_ACC} WHERE j.status='queued' AND NOT {_ACC_OK}")
        return {"retry_at": int(r[0]["t"] or 0) if r else 0, "accounts": [a["name"] for a in accs]}

    def claim_job(self, jid: int) -> bool:
        """Nhận việc: queued -> running chỉ khi việc vẫn đang chờ (chưa bị Huỷ / Bỏ qua)."""
        return self.x("UPDATE jobs SET status='running', error=NULL, updated_at=? WHERE id=? AND status='queued'",
                      (int(time.time()), jid)).rowcount == 1

    def update_job(self, jid: int, touch: bool = True, **kw) -> None:
        """touch=False: không đổi updated_at (vd chỉ bổ sung link — giữ mốc giờ đăng để tính giãn cách)."""
        if touch:
            kw["updated_at"] = int(time.time())
        sets = ", ".join(f"{k}=?" for k in kw)
        self.x(f"UPDATE jobs SET {sets} WHERE id=?", (*kw.values(), jid))

    def job(self, jid: int) -> dict | None:
        r = self.q("SELECT * FROM jobs WHERE id=?", (jid,))
        return r[0] if r else None

    def last_real_post_ts(self) -> int:
        r = self.q("SELECT MAX(updated_at) AS t FROM jobs WHERE dry=0 AND status IN ('done','failed','unsure')")
        return int(r[0]["t"] or 0) if r else 0

    def recent_jobs(self, limit: int = 6) -> list[dict]:
        """Việc đăng thật gần nhất (trang chủ): kèm đầu nội dung bài để nhận ra."""
        return self.q("SELECT j.id, j.post_id, j.page_name, j.status, j.url, j.updated_at, "
                      "substr(p.text, 1, 120) AS text FROM jobs j JOIN posts p ON p.id=j.post_id "
                      "WHERE j.dry=0 AND j.status IN ('done','failed','unsure','running') "
                      "ORDER BY j.updated_at DESC, j.id DESC LIMIT ?", (limit,))

    def recent_inbox(self, limit: int = 8) -> list[dict]:
        """Tin Telegram vừa nhận (trang Hôm nay): bot nào, nhóm nào, nội dung, mấy tin / ảnh, bài đang ở đâu."""
        rows = self.q("SELECT p.id, p.chat_title, substr(p.text, 1, 160) AS text, p.msg_ids, p.media, p.status, "
                      "p.created_at, p.updated_at, b.username AS bot, "
                      "(SELECT GROUP_CONCAT(j.status) FROM jobs j WHERE j.post_id=p.id AND j.dry=0) AS jobs "
                      "FROM posts p LEFT JOIN bots b ON b.id=p.bot_id ORDER BY p.id DESC LIMIT ?", (limit,))
        out = []
        for r in rows:
            media = json.loads(r.pop("media") or "[]")
            r["msgs"] = len(json.loads(r.pop("msg_ids") or "[]"))
            r["photos"] = sum(1 for m in media if m.get("kind") == "photo")
            r["videos"] = sum(1 for m in media if m.get("kind") == "video")
            js = (r.pop("jobs") or "").split(",") if r.get("jobs") else []
            r["stage"] = ("collecting" if r["status"] == "collecting" else "skipped" if r["status"] == "skipped" else
                          "failed" if "failed" in js else "posting" if {"queued", "running"} & set(js) else
                          "unsure" if "unsure" in js else "done" if "done" in js else
                          "pending" if r["status"] == "pending" else r["status"])
            out.append(r)
        return out

    def done_since(self, ts: float) -> int:
        return self.q("SELECT COUNT(*) AS n FROM jobs WHERE dry=0 AND status='done' AND updated_at >= ?",
                      (ts,))[0]["n"]

    def counts(self) -> dict:
        out = {}
        for r in self.q("SELECT status, COUNT(*) AS n FROM posts GROUP BY status"):
            out["post_" + r["status"]] = r["n"]
        for r in self.q("SELECT status, COUNT(*) AS n FROM jobs WHERE dry=0 GROUP BY status"):
            out["job_" + r["status"]] = r["n"]
        return out


_JOB_ACC = "LEFT JOIN fb_pages pg ON pg.id=j.page_id LEFT JOIN accounts a ON a.id=pg.account_id"
_ACC_OK = "COALESCE(a.status,'') NOT IN ('expired','checkpoint')"


def _join(a: str, b: str) -> str:
    """Nối chữ của 2 tin (bỏ trùng, cách 1 dòng trống)."""
    a, b = (a or "").strip(), (b or "").strip()
    if not a or not b or b == a:
        return a or b
    return f"{a}\n\n{b}"


def _bot(r: dict) -> dict:
    r = dict(r)
    r["page_ids"] = json.loads(r.get("page_ids") or "[]")
    r["chat_filter"] = json.loads(r.get("chat_filter") or "[]")
    return r


def _post(r: dict) -> dict:
    r = dict(r)
    r["msg_ids"] = json.loads(r.get("msg_ids") or "[]")
    r["media"] = json.loads(r.get("media") or "[]")
    return r
