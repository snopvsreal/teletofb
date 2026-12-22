"""Kiểm tra phần không cần mạng: chuẩn hoá tin Telegram, gộp album, hàng đăng, mẫu nội dung.
Chạy: .venv\\Scripts\\python.exe tests\\test_core.py"""
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
for _s in (sys.stdout, sys.stderr):         # log tiếng Việt trên console cp1252
    if _s and hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

from teletofb import tg, worker  # noqa: E402
from teletofb.store import Store  # noqa: E402


def upd(uid, msg_id, chat, **kw):
    m = {"message_id": msg_id, "date": 1765350000, "chat": chat, **kw}
    return {"update_id": uid, "message": m}


GROUP = {"id": -100123, "title": "Nhóm test", "type": "supergroup"}


def test_parse_text_photo_cmd():
    m = tg.parse(upd(1, 10, GROUP, text="Xin chào"))
    assert m["chat_id"] == "-100123" and m["text"] == "Xin chào" and m["media"] == []
    p = tg.parse(upd(2, 11, GROUP, caption="Ảnh", photo=[
        {"file_id": "s", "width": 90, "height": 90}, {"file_id": "L", "width": 1280, "height": 720}]))
    assert p["media"][0]["file_id"] == "L" and p["text"] == "Ảnh"
    assert tg.parse(upd(3, 12, GROUP, text="/start")) is None
    assert tg.parse(upd(4, 13, GROUP, sticker={"file_id": "x"})) is None
    ch = tg.parse({"update_id": 5, "channel_post": {"message_id": 1, "date": 1, "text": "kênh",
                                                     "chat": {"id": -1009, "title": "Kênh", "type": "channel"}}})
    assert ch["chat_type"] == "channel"
    v = tg.parse(upd(6, 14, GROUP, video={"file_id": "v", "file_size": 5}))
    assert v["media"][0]["kind"] == "video"
    d = tg.parse(upd(7, 15, GROUP, document={"file_id": "d", "mime_type": "application/pdf"}))
    assert d is None


def test_album_and_jobs():
    with tempfile.TemporaryDirectory() as td:
        st = Store(Path(td) / "t.db")
        a = tg.parse(upd(1, 20, GROUP, caption="Album", media_group_id="G1", photo=[{"file_id": "a"}]))
        b = tg.parse(upd(2, 21, GROUP, media_group_id="G1", photo=[{"file_id": "b"}]))
        pid = st.add_message(a)
        assert st.add_message(b) == pid
        assert st.add_message(b) == pid             # trùng tin -> không thêm
        p = st.post(pid)
        assert [m["file_id"] for m in p["media"]] == ["a", "b"] and p["text"] == "Album"
        pages = [{"id": 1, "name": "P1"}, {"id": 2, "name": "P2"}]
        assert st.add_jobs(pid, pages) == 2
        assert st.add_jobs(pid, pages) == 0         # không đăng 2 lần
        j = st.next_job()
        st.update_job(j["id"], status="failed", error="x")
        assert st.add_jobs(pid, pages) == 1         # lỗi -> dùng lại đúng dòng cũ
        assert len(st.q("SELECT * FROM jobs")) == 2
        assert st.add_jobs(pid, pages, dry=True) == 2   # chạy thử tách riêng
        assert st.next_job()["dry"] == 1            # chạy thử đi trước
        st.c.close()


def test_accounts_pages():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        st = Store(Path(td) / "t.db")
        fb_id = st.add_account("facebook", "FB")
        st.set_pages(fb_id, [{"name": "A", "profile_id": "1", "asset_id": "111"},
                             {"name": "B", "profile_id": "2", "asset_id": "222"}])
        pa = {p["asset_id"]: p["id"] for p in st.pages()}
        st.set(page_ids=list(pa.values()))
        st.set_pages(fb_id, [{"name": "A2", "profile_id": "1", "asset_id": "111"}])   # quét lại: B mất, A giữ id
        assert [(p["id"], p["name"]) for p in st.pages()] == [(pa["111"], "A2")]
        st.delete_account(fb_id)
        assert st.pages() == [] and st.get("page_ids") == []
        st.c.close()


def test_profile_target():
    """Trang cá nhân là 1 nơi đăng: đứng đầu danh sách của tài khoản, quét lại không mất, quét lỗi không xoá Fanpage."""
    import json
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        st = Store(Path(td) / "t.db")
        aid = st.add_account("facebook", "Nguyễn A")
        me = {"name": "Nguyễn A", "profile_id": "1000", "asset_id": "1000", "kind": "profile"}
        st.set_pages(aid, [me, {"name": "P", "profile_id": "p", "asset_id": "111"}])
        assert [(p["name"], p["kind"]) for p in st.pages()] == [("Nguyễn A", "profile"), ("P", "page")]
        ids = {p["kind"]: p["id"] for p in st.pages()}
        st.set_pages(aid, [me])                         # quét không ra Fanpage -> giữ Fanpage cũ
        assert {p["id"] for p in st.pages()} == set(ids.values())
        st.set_pages(aid, [{**me, "name": "A mới"}])     # đổi tên -> giữ id
        assert next(p for p in st.pages() if p["kind"] == "profile")["id"] == ids["profile"]
        st.c.close()
        # bản cũ: tài khoản đã có fb_user nhưng chưa có dòng trang cá nhân -> mở lại là có
        st = Store(Path(td) / "t.db")
        bid = st.add_account("facebook", "B")
        st.x("UPDATE accounts SET info=? WHERE id=?", (json.dumps({"fb_user": "2000"}), bid))
        st.c.close()
        st = Store(Path(td) / "t.db")
        assert any(p["account_id"] == bid and p["kind"] == "profile" and p["asset_id"] == "2000" for p in st.pages())
        st.c.close()


def test_parse_stories():
    from teletofb import fb
    story = {"__typename": "Story", "id": "S1", "post_id": "77", "url": "https://www.facebook.com/u/posts/pfbid0x",
             "comet_sections": {"content": {"story": {"message": {"text": "Xin chào cả nhà"}}},
                                "context_layout": {"story": {"creation_time": 1765350000}}}}
    import json
    got = fb.parse_stories([json.dumps({"data": {"node": {"timeline": [story]}}})])
    assert got == [{"post_id": "77", "url": story["url"], "title": "Xin chào cả nhà", "created_at": 1765350000}]


def test_bots_route_to_own_pages():
    from teletofb import worker
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        st = Store(Path(td) / "t.db")
        fb_id = st.add_account("facebook", "FB")
        st.set_pages(fb_id, [{"name": "A", "profile_id": "1", "asset_id": "111"},
                             {"name": "B", "profile_id": "2", "asset_id": "222"}])
        pa = {p["name"]: p["id"] for p in st.pages()}
        b1 = st.add_bot("1:aaa", "bot1", "Bot 1", page_ids=[pa["A"]])
        b2 = st.add_bot("2:bbb", "bot2", "Bot 2", page_ids=[pa["B"]])
        msg = {"chat_id": "-100", "chat_title": "Nhóm", "msg_id": 7, "media_group_id": None, "text": "hi",
               "media": [], "date": 1}
        p1, p2 = st.add_message(msg, bot_id=b1), st.add_message(msg, bot_id=b2)
        assert p1 != p2                         # cùng 1 tin, 2 bot -> 2 bài riêng
        wk = worker.Worker(st)
        wk.approve(p1)
        wk.approve(p2)
        jobs = {(j["post_id"], j["page_name"]) for j in st.q("SELECT post_id, page_name FROM jobs")}
        assert jobs == {(p1, "A"), (p2, "B")}
        assert [p["id"] for p in st.bot_history(b1)] == [p1] and st.bot_history(b1)[0]["jobs"][0]["page_name"] == "A"
        sent = []
        wk.client = lambda bid: type("B", (), {"send": lambda self, c, t, reply_to=None: sent.append((bid, c, t))})()
        st.see_bot_chat(b1, "-100", "Nhóm", "channel")
        wk.notify(st.post(p1), "x")                       # kênh -> không gửi
        st.see_bot_chat(b2, "-100", "Nhóm", "supergroup")
        wk.notify(st.post(p2), "y")                       # nhóm -> gửi
        st.update_bot(b2, notify=0)
        wk.notify(st.post(p2), "z")                       # tắt phản hồi -> không gửi
        import time as _t
        _t.sleep(0.5)
        assert sent == [(b2, "-100", "y")], sent
        st.set_pages(fb_id, [{"name": "B", "profile_id": "2", "asset_id": "222"}])   # Page A mất -> bot1 hết Page
        assert st.bot(b1)["page_ids"] == [] and st.bot(b2)["page_ids"] == [pa["B"]]
        st.c.close()


def test_bot_member_events():
    from teletofb import tg, worker
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        st = Store(Path(td) / "t.db")
        bid = st.add_bot("1:aaa", "bot1", "Bot 1")
        wk = worker.Worker(st)
        chat = {"id": -1001, "title": "Kênh A", "type": "channel"}
        added = {"update_id": 5, "my_chat_member": {"chat": chat, "new_chat_member": {"status": "administrator"}}}
        assert tg.member_event(added)["status"] == "administrator"
        wk._ingest(bid, added)                               # được thêm làm admin -> nhóm hiện ngay, không thành bài
        c = st.bot_chats(bid)
        assert [(x["chat_id"], x["member"], x["count"]) for x in c] == [("-1001", "administrator", 0)]
        assert not st.q("SELECT 1 FROM posts")
        sysmsg = {"update_id": 6, "message": {"message_id": 1, "chat": {"id": -2, "title": "Nhóm B", "type": "supergroup"},
                                              "date": 1, "new_chat_members": [{"id": 1}]}}
        wk._ingest(bid, sysmsg)                              # tin hệ thống trong nhóm -> biết nhóm, quyền chưa rõ
        assert {x["chat_id"]: x["member"] for x in st.bot_chats(bid)} == {"-1001": "administrator", "-2": ""}
        st.set_bot_chat(bid, "-1001", "", "")                # tin thường sau đó: giữ nguyên quyền đã biết
        assert {x["chat_id"]: x["member"] for x in st.bot_chats(bid)}["-1001"] == "administrator"
        st.c.close()


def test_merge_consecutive_messages():
    from teletofb import tg
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        st = Store(Path(td) / "t.db")
        bid = st.add_bot("1:aaa", "bot1", "Bot 1")
        chat = {"id": -5, "title": "Nhóm", "type": "supergroup"}

        def up(mid, sender, **kw):
            return tg.parse({"update_id": mid, "message": {"message_id": mid, "chat": chat, "from": {"id": sender},
                                                            "date": 1, **kw}})
        photo = {"photo": [{"file_id": "F1", "file_unique_id": "u1", "width": 9, "height": 9}]}
        a = st.add_message(up(1, 111, **photo), bot_id=bid)              # ảnh 1 tin
        b = st.add_message(up(2, 111, text="Nội dung bài"), bot_id=bid)  # chữ 1 tin -> gộp
        c = st.add_message(up(3, 222, text="Người khác"), bot_id=bid)    # người khác -> bài riêng
        assert a == b != c
        p = st.post(a)
        assert p["msg_ids"] == [1, 2] and len(p["media"]) == 1 and p["text"] == "Nội dung bài"
        st.set(merge_sec=0)                                               # tắt gộp -> mỗi tin 1 bài
        d = st.add_message(up(4, 111, text="Tin sau"), bot_id=bid)
        assert d not in (a, c)
        # gộp tay: bài d vào bài a
        st.update_post(a, status="pending")
        st.update_post(d, status="pending")
        st.merge_posts(a, d)
        p = st.post(a)
        assert st.post(d) is None and p["msg_ids"] == [1, 2, 4] and p["text"] == "Nội dung bài\n\nTin sau"
        # app tắt giữa lúc lưu tin và lưu offset -> Telegram gửi lại tin đã gộp: không tạo bài thứ 2
        st.update_post(a, status="queued")
        assert st.add_message(up(2, 111, text="Nội dung bài"), bot_id=bid) == a
        assert st.add_message(up(4, 111, text="Tin sau"), bot_id=bid) == a
        # có bài khác của cùng người đang gom: tin gửi lại vẫn không bị nhét vào bài đó
        st.set(merge_sec=60)
        e = st.add_message(up(5, 111, text="Bài mới đang gom"), bot_id=bid)
        assert st.add_message(up(2, 111, text="Nội dung bài"), bot_id=bid) == a and st.post(e)["msg_ids"] == [5]
        st.c.close()


def test_api_settings_saved():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        st = Store(Path(td) / "t.db")
        st.set(tg_api_id="123456", tg_api_hash="0" * 32)
        assert st.get("tg_api_id") == "123456" and st.get("tg_api_hash") == "0" * 32
        st.c.close()


def test_reel_parts():
    from teletofb import fb
    P = Path
    assert fb.reel_parts([P("01.jpg"), P("02.mp4")]) == (P("02.mp4"), P("01.jpg"))
    assert fb.reel_parts([P("02.MP4")]) == (P("02.MP4"), None)
    assert fb.reel_parts([P("a.jpg"), P("b.jpg"), P("c.mp4")]) is None      # nhiều ảnh -> bài thường
    assert fb.reel_parts([P("a.mp4"), P("b.mp4")]) is None                  # 2 video -> bài thường
    assert fb.reel_parts([P("a.jpg")]) is None
    assert fb.reel_parts([P("a.pdf"), P("b.mp4")]) is None                  # file không phải ảnh -> không làm ảnh bìa


def test_safety_fixes():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        db = Path(td) / "t.db"
        st = Store(db)
        bid = st.add_bot("1:aaa", "bot1", "Bot 1")
        chat = {"id": -5, "title": "Nhóm", "type": "supergroup"}
        alb = lambda mid: tg.parse({"update_id": mid, "message": {  # noqa: E731
            "message_id": mid, "chat": chat, "from": {"id": 1}, "date": 1, "media_group_id": "G",
            "photo": [{"file_id": f"F{mid}", "file_unique_id": f"u{mid}", "width": 9, "height": 9}]}})
        a = st.add_message(alb(1), bot_id=bid)
        assert st.finish_collecting(a) and not st.finish_collecting(a)     # chỉ chốt 1 lần
        st.update_post(a, status="skipped")
        assert not st.finish_collecting(a)                                  # đã Bỏ qua -> không bị đưa lại Chờ duyệt
        late = st.add_message(alb(2), bot_id=bid)                           # ảnh album tới muộn
        assert late != a and len(st.post(a)["media"]) == 1
        assert st.add_message(alb(2), bot_id=bid) == late                   # gửi lại cùng tin -> không tạo bài mới
        # tắt app giữa lúc đăng thật -> không tự chạy lại (tránh đăng trùng); chạy thử -> chạy lại
        pid = st.add_message(up_text(chat, 9), bot_id=bid)
        st.x("INSERT INTO jobs(post_id,page_id,page_name,dry,status,created_at,updated_at) VALUES(?,?,?,?,?,0,0)",
             (pid, 1, "A", 0, "running"))
        st.x("INSERT INTO jobs(post_id,page_id,page_name,dry,status,created_at,updated_at) VALUES(?,?,?,?,?,0,0)",
             (pid, 1, "A", 1, "running"))
        st.c.close()
        st = Store(db)
        got = {j["dry"]: j for j in st.q("SELECT * FROM jobs WHERE post_id=?", (pid,))}
        assert got[0]["status"] == "unsure" and "dò bài" in got[0]["error"] and got[1]["status"] == "queued"
        st.c.close()


def up_text(chat, mid):
    return tg.parse({"update_id": mid, "message": {"message_id": mid, "chat": chat, "from": {"id": 2},
                                                   "date": 1, "text": "x"}})


def test_host_guard():
    from fastapi.testclient import TestClient
    from teletofb import web
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        st = Store(Path(td) / "t.db")
        c = TestClient(web.create(st, worker.Worker(st)), base_url="http://127.0.0.1:8766")
        assert c.get("/api/logs").status_code == 200
        assert c.get("/api/logs", headers={"host": "evil.example:8766"}).status_code == 403
        assert c.post("/api/settings", json={}).status_code == 403                 # thiếu X-TT
        st.c.close()


def test_render():
    cfg = {"template": "{text}\n\nNguồn: {chat}", "strip_links": True}
    out = worker.render("Tin hay https://t.me/abc/12 từ @kenhxyz nhé", "Nhóm A", cfg)
    assert "t.me" not in out and "@kenhxyz" not in out and out.endswith("Nguồn: Nhóm A")
    assert worker.render("a@b.com", "", {"template": "{text}", "strip_links": True}) == "a@b.com"


def test_tgapi_phone_and_parse():
    from teletofb import tgapi
    assert tgapi.normalize_phone("0912 345 678") == "+84912345678"
    assert tgapi.normalize_phone("84912345678") == "+84912345678"
    assert tgapi.normalize_phone("+1 (650) 555-1234") == "+16505551234"
    for bad in ("", "12ab", "0912"):
        try:
            tgapi.normalize_phone(bad)
            raise AssertionError(bad)
        except tgapi.ApiLoginError:
            pass
    # giao diện my.telegram.org mới: id ở <span>, hash ở data-value của ô bị che
    new = ('<div class="k">App api_id</div>\n<div class="v"><span class="vv">1234567</span>'
           '<button data-copy="1234567"></button></div><div class="k">App api_hash</div>'
           '<div class="v masked" id="api_hash_value" data-value="' + "ab" * 16 + '"><span>••••</span></div>')
    assert tgapi.parse_creds(new) == {"api_id": "1234567", "api_hash": "ab" * 16}
    old = "<label>App api_id:</label><span><strong>7654321</strong></span> App api_hash: <span>" + "cd" * 16 + "</span>"
    assert tgapi.parse_creds(old) == {"api_id": "7654321", "api_hash": "cd" * 16}
    assert tgapi.parse_creds("<form id=\"my_send_form\"></form>") is None
    form = ('<form class="card" id="app_create_form"><input type="hidden" name="hash" value="h&amp;1"/>'
            '<input name="app_title" value=""><input type="radio" name="app_platform" value="android">'
            '<input type="radio" name="app_platform" value="desktop" checked><textarea name="app_desc"></textarea></form>')
    assert tgapi._form_fields(form, "app_create_form") == {"hash": "h&1", "app_title": "", "app_platform": "desktop",
                                                           "app_desc": ""}


def test_redownload_auto_queue():
    """Video kẹt vì > 20 MB: tải lại được -> đang bật Tự động đăng thì tự vào hàng đăng."""
    with tempfile.TemporaryDirectory() as td:
        st = Store(Path(td) / "t.db")
        st.set(auto_post=True)
        aid = st.add_account("facebook", "FB")
        st.set_pages(aid, [{"asset_id": "1", "name": "P1", "profile_id": ""}])
        bid = st.add_bot("1:x", "b", "b", page_ids=[st.pages()[0]["id"]])
        pid = st.add_message(tg.parse(upd(1, 30, GROUP, video={"file_id": "v", "file_size": 5})), bot_id=bid)
        st.finish_collecting(pid)
        wk = worker.Worker(st)
        wk._download = lambda p: []         # giả lập tải xong
        wk.notify = lambda p, t: None
        wk.redownload(pid, wait=True)
        assert st.post(pid)["status"] == "queued" and st.next_job()["post_id"] == pid
        st.c.close()


def _setup_job(td):
    st = Store(Path(td) / "t.db")
    aid = st.add_account("facebook", "FB")
    st.update_account(aid, status="logged_in")
    st.set_pages(aid, [{"asset_id": "1", "name": "P1", "profile_id": "p1"}])
    bid = st.add_bot("1:x", "b", "b", page_ids=[st.pages()[0]["id"]])
    pid = st.add_message(tg.parse(upd(1, 40, GROUP, text="bài")), bot_id=bid)
    st.finish_collecting(pid)
    st.add_jobs(pid, st.pages())
    wk = worker.Worker(st)
    wk.notify = lambda p, t: None
    sent = []
    wk.send_alert = lambda t: sent.append(t) or True
    return st, wk, aid, pid, sent


def _fail(st, wk, err):
    j = st.next_job()
    st.update_job(j["id"], status="running")
    post, page = st.post(j["post_id"]), st.page(j["page_id"])
    wk._job_failed(st.job(j["id"]), post, page, "Bài", "bài", err)
    return st.job(j["id"])


def test_failure_kinds():
    """Lỗi trước khi bấm Đăng -> tự thử lại có giới hạn; sau khi bấm -> 'chưa rõ', không bao giờ tự đăng lại."""
    from teletofb import fb
    with tempfile.TemporaryDirectory() as td:
        st, wk, aid, pid, sent = _setup_job(td)
        wk.stop.set()                       # luồng dò bài thoát ngay trong test
        j = _fail(st, wk, fb.PostError("mạng chậm"))
        assert j["status"] == "queued" and j["attempts"] == 1 and j["retry_at"] > 0
        assert st.next_job() is None        # chưa tới giờ thử lại
        assert st.held_jobs()["retry_at"] == j["retry_at"]
        for n in (2, 3, 4):
            st.update_job(j["id"], retry_at=0)
            j = _fail(st, wk, fb.PostError("mạng chậm"))
        assert j["status"] == "failed" and sent        # hết 3 lần -> lỗi + cảnh báo
        st.add_jobs(pid, st.pages())                   # đăng lại tay -> đếm lại từ đầu
        assert st.next_job()["attempts"] == 0
        j = _fail(st, wk, fb.PostError("không thấy xác nhận", kind="unsure"))
        assert j["status"] == "unsure"
        assert st.add_jobs(pid, st.pages()) == 0       # chưa rõ -> không cho thêm việc đăng trùng
        assert st.add_jobs(pid, st.pages(), again=True) == 0
        st.c.close()


def test_session_pauses_account():
    from teletofb import fb
    with tempfile.TemporaryDirectory() as td:
        st, wk, aid, pid, sent = _setup_job(td)
        j = _fail(st, wk, fb.PostError("bắt xác minh", kind="checkpoint"))
        assert j["status"] == "queued" and st.account(aid)["status"] == "checkpoint"
        assert st.next_job() is None and st.held_jobs()["accounts"] == ["FB"]
        import time
        wk._check_health()
        wk._check_health()
        time.sleep(0.3)                                           # cảnh báo gửi ở luồng nền
        assert len([t for t in sent if t.startswith("🔒")]) == 1   # không gửi lặp
        st.update_account(aid, status="logged_in")                # đăng nhập lại -> chạy tiếp
        assert st.next_job()["id"] == j["id"]
        wk._check_health()
        time.sleep(0.3)
        assert sent[-1].startswith("✅")
        st.c.close()


def test_running_job_becomes_unsure_on_restart():
    with tempfile.TemporaryDirectory() as td:
        st, wk, aid, pid, sent = _setup_job(td)
        jid = st.next_job()["id"]
        st.update_job(jid, status="running")
        st.c.close()
        st2 = Store(Path(td) / "t.db")
        assert st2.job(jid)["status"] == "unsure"
        st2.c.close()


def test_autostart_file(monkeypatch=None):
    from teletofb import desktop
    with tempfile.TemporaryDirectory() as td:
        old = desktop.STARTUP, desktop.LAUNCHER
        desktop.STARTUP, desktop.LAUNCHER = Path(td), Path(td) / "teletofb.vbs"
        try:
            desktop.set_autostart(True)
            txt = desktop.LAUNCHER.read_text("utf-16")
            assert desktop.autostart_enabled() and "-m teletofb --tray" in txt
            desktop.set_autostart(False)
            assert not desktop.autostart_enabled()
        finally:
            desktop.STARTUP, desktop.LAUNCHER = old




def test_auto_post_default_on():
    """Cài mới: bật Tự động đăng; bản cũ cập nhật lên hoặc ai đã tự tắt: giữ chờ duyệt."""
    with tempfile.TemporaryDirectory() as td:
        st = Store(Path(td) / "t.db")
        assert st.get("auto_post") is True
        st.set(auto_post=False)
        st.c.close()
        st2 = Store(Path(td) / "t.db")
        assert st2.get("auto_post") is False
        st2.c.close()
        # cài mới, mở lại lần 2 vẫn bật
        st3 = Store(Path(td) / "n.db")
        st3.c.close()
        st3 = Store(Path(td) / "n.db")
        assert st3.get("auto_post") is True
        st3.c.close()
        # DB của bản cũ (chưa từng chỉnh tự đăng) -> giữ chờ duyệt sau khi cập nhật
        import sqlite3
        old = sqlite3.connect(Path(td) / "o.db")
        old.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
        old.execute("INSERT INTO settings VALUES('interval_min','5')")
        old.commit()
        old.close()
        st4 = Store(Path(td) / "o.db")
        assert st4.get("auto_post") is False
        st4.c.close()


def test_audience_is():
    """Nhận ra đối tượng đang chọn từ chữ trên nút của Facebook; không nhầm 'Bạn bè của bạn bè' là 'Bạn bè'."""
    from teletofb import fb
    assert fb.audience_is("Chỉnh sửa quyền riêng tư. Đang chia sẻ với Công khai.", "public")
    assert fb.audience_is("Bạn bè", "friends")
    assert fb.audience_is("Edit privacy. Sharing with Only me.", "only_me")
    assert not fb.audience_is("Chỉnh sửa quyền riêng tư. Đang chia sẻ với Bạn bè của bạn bè.", "friends")
    assert not fb.audience_is("Đang chia sẻ với Bạn bè ngoại trừ: An", "friends")
    assert not fb.audience_is("Đang chia sẻ với Công khai.", "only_me")
    with tempfile.TemporaryDirectory() as td:
        st = Store(Path(td) / "t.db")
        assert st.get("profile_privacy") == "public"
        st.c.close()


def test_parse_stories_split_nodes():
    """Facebook 2026-12: 1 bài nằm ở 2 nút Story cùng post_id — nút 'url' không có chữ, nút có chữ + giờ ghi link ở
    'permalink_url' -> phải gộp lại thì mới khớp được bài vừa đăng."""
    import json
    from teletofb import fb
    a = {"__typename": "Story", "post_id": "122", "url": "https://web.facebook.com/x/posts/pfbidA"}
    b = {"__typename": "Story", "post_id": "122", "creation_time": 1797575493,
         "permalink_url": "https://web.facebook.com/x/posts/pfbidA",
         "comet_sections": {"__typename": "CometStorySections", "content": {"story": {
             "message": {"text": "Bài thử teletofb — Công khai"}}}}}
    lone = {"__typename": "Story", "post_id": "999", "creation_time": 5, "message": {"text": "không có link"}}
    got = fb.parse_stories([json.dumps({"data": [a, {"x": b}, lone]})])
    assert got == [{"post_id": "122", "url": "https://web.facebook.com/x/posts/pfbidA",
                    "title": "Bài thử teletofb — Công khai", "created_at": 1797575493}]


def test_match_post():
    from teletofb.fb import match_post
    since = 1_000_000
    old = {"url": "u/old", "title": "Xin chào cả nhà", "created_at": since - 3600}
    notime = {"url": "u/notime", "title": "Xin chào cả nhà", "created_at": 0}
    new = {"url": "u/new", "title": "Xin chào cả nhà", "created_at": since + 30}
    other = {"url": "u/other", "title": "", "created_at": since + 40}
    # bài cũ cùng chữ không bao giờ được nhận
    assert match_post([old], "Xin chào cả nhà", since) == ""
    assert match_post([old, new], "Xin chào cả nhà", since, strict=True) == "u/new"
    # không có giờ đăng: chỉ nhận khi trùng chữ và không chặt
    assert match_post([notime], "Xin chào cả nhà", since) == "u/notime"
    assert match_post([notime], "Xin chào cả nhà", since, strict=True) == ""
    assert match_post([notime], "", since) == ""
    # bài chỉ có ảnh/video: lấy bài mới nhất khi đã biết chắc vừa đăng, không dùng để xác nhận bài chưa rõ
    assert match_post([other], "", since) == "u/other"
    assert match_post([other], "", since, strict=True) == ""
    # chữ khác -> không nhận
    assert match_post([new], "Bài khác hẳn", since) == ""
    # bài đăng quá xa sau mốc (bài sau của tool) -> không nhận; nhiều bài hợp lệ -> lấy bài gần mốc nhất
    later = {"url": "u/later", "title": "", "created_at": since + 4000}
    second = {"url": "u/second", "title": "", "created_at": since + 200}
    assert match_post([later], "", since) == ""
    assert match_post([second, other], "", since) == "u/other"
    # bài cũ cùng chữ trong 2 phút lệch giờ + bài mới -> lấy bài mới
    skew = {"url": "u/skew", "title": "Xin chào cả nhà", "created_at": since - 60}
    assert match_post([new, skew], "Xin chào cả nhà", since, strict=True) == "u/new"
    assert match_post([skew], "Xin chào cả nhà", since, strict=True) == "u/skew"
    # máy lệch giờ: bài trong 5 phút trước `since` vẫn nhận (dự phòng), xa hơn thì không
    assert match_post([{"url": "u/k", "title": "Xin chào cả nhà", "created_at": since - 250}], "Xin chào cả nhà",
                      since) == "u/k"
    assert match_post([{"url": "u/k", "title": "Xin chào cả nhà", "created_at": since - 400}], "Xin chào cả nhà",
                      since) == ""
    # link đã thuộc việc đăng khác -> bỏ qua
    assert match_post([second, other], "", since, skip={"u/other"}) == "u/second"



def test_updates():
    """Cập nhật trong app: so phiên bản, đọc bản phát hành GitHub, chỉ bản cài mới tự cập nhật, từ chối khi bận."""
    from teletofb import updates
    assert updates.newer("0.4.1", "0.4.0") and updates.newer("v0.10.0", "0.9.9")
    assert not updates.newer("0.4.0", "0.4.0") and not updates.newer("", "0.4.0") and not updates.newer("0.3.9", "0.4.0")
    rel = {"tag_name": "v0.4.1", "html_url": "https://x/r", "body": "Sửa lỗi",
           "assets": [{"name": "teletofb-setup.exe", "browser_download_url": "https://x/s.exe", "size": 4,
                       "digest": "sha256:ABCD"}]}
    info = updates.parse_release(rel)
    assert info["version"] == "0.4.1" and info["sha256"] == "abcd" and info["url"] == "https://x/s.exe"
    assert updates.parse_release({"tag_name": "v1", "assets": [{"name": "khac.zip"}]}) is None
    old = dict(updates.state)
    try:
        updates.state.update(latest=info, job="", error="")
        snap = updates.snapshot()
        assert snap["available"] == updates.newer("0.4.1", updates.installed())
        # chạy từ mã nguồn (không phải %LOCALAPPDATA%\teletofb) -> không tự cập nhật
        if not updates.can_self_update():
            try:
                updates.start_update(lambda: "", None)
                raise AssertionError("phải từ chối")
            except ValueError as e:
                assert "mã nguồn" in str(e)
        orig = updates.can_self_update
        updates.can_self_update = lambda: True
        try:
            updates.state["latest"] = {**info, "version": "99.0.0"}
            try:
                updates.start_update(lambda: "Đang đăng một bài", None)
                raise AssertionError("phải từ chối khi đang đăng")
            except ValueError as e:
                assert "Đang đăng" in str(e)
            assert updates.state["job"] == ""
            updates.state["latest"] = {**info, "version": "99.0.0", "sha256": ""}
            try:
                updates.start_update(lambda: "", None)
                raise AssertionError("không có SHA256 thì không cài")
            except ValueError as e:
                assert "SHA256" in str(e)
        finally:
            updates.can_self_update = orig
    finally:
        updates.state.clear()
        updates.state.update(old)



def test_claim_job_and_cancel_race():
    """Người dùng Huỷ / Bỏ qua đúng lúc luồng đăng lấy việc: việc đã huỷ không được chạy."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        st = Store(Path(td) / "t.db")
        aid = st.x("INSERT INTO accounts(kind,name,status,info) VALUES('facebook','A','logged_in','{}')").lastrowid
        st.x("INSERT INTO fb_pages(account_id,name,profile_id,asset_id) VALUES(?,?,?,?)", (aid, "P", "1", "1"))
        pid = st.x("INSERT INTO posts(group_key,chat_id,chat_title,text,media,status) "
                   "VALUES('k',1,'c','t','[]','pending')").lastrowid
        st.add_jobs(pid, st.pages())
        job = st.next_job()
        st.x("UPDATE jobs SET status='cancelled' WHERE id=?", (job["id"],))     # huỷ sau khi đã đọc việc
        assert st.claim_job(job["id"]) is False and st.job(job["id"])["status"] == "cancelled"
        st.x("UPDATE jobs SET status='queued' WHERE id=?", (job["id"],))
        assert st.claim_job(job["id"]) is True and st.job(job["id"])["status"] == "running"
        assert st.claim_job(job["id"]) is False                                 # không nhận 2 lần
        st.c.close()


def test_update_pauses_posting():
    """Cập nhật: dừng nhận việc mới, chờ bài đang đăng xong rồi mới cài; lỗi thì cho đăng tiếp."""
    import threading
    from teletofb import updates

    class W:
        def __init__(self):
            self.hold, self.stop, self.running, self.resumed = threading.Event(), threading.Event(), [True], 0

        def pause_posting(self):
            self.hold.set()

        def resume_posting(self):
            self.hold.clear()
            self.resumed += 1

        def posting_now(self):
            return self.running[0]
    wk = W()
    orig = (updates.can_self_update, updates._download, updates.extract, updates.launch, updates.WAIT_POST_S)
    launched = []
    old = dict(updates.state)
    try:
        updates.can_self_update = lambda: True
        updates._download = lambda info, dest: None
        updates.extract = lambda exe, stage: stage
        updates.launch = lambda stage: launched.append(stage)
        updates.state.update(latest={"version": "99.0.0", "sha256": "ab", "url": "x"}, job="", error="")
        updates.start_update(lambda: "", wk)
        import time
        for _ in range(20):
            if wk.hold.is_set():
                break
            time.sleep(0.1)
        assert wk.hold.is_set() and not launched            # đang đăng -> chưa cài
        wk.running[0] = False
        for _ in range(60):
            if launched:
                break
            time.sleep(0.1)
        assert launched and wk.stop.is_set() and updates.state["job"] == "installing"
        # chạy bộ cài lỗi -> cho đăng tiếp
        wk2 = W()
        wk2.running[0] = False
        updates.launch = lambda stage: (_ for _ in ()).throw(OSError("không chạy được"))
        updates.state.update(job="")
        updates.start_update(lambda: "", wk2)
        for _ in range(60):
            if updates.state["job"] == "error":
                break
            time.sleep(0.1)
        assert updates.state["job"] == "error" and wk2.resumed == 1 and not wk2.hold.is_set()
        assert not wk2.stop.is_set()
    finally:
        (updates.can_self_update, updates._download, updates.extract, updates.launch, updates.WAIT_POST_S) = orig
        updates.state.clear()
        updates.state.update(old)



def test_telegram_drops_are_visible():
    """Nhóm đổi ID (nâng siêu nhóm) -> tự cập nhật danh sách nguồn; tin bị bỏ qua -> có dòng nhật ký;
    mở lại sau khi tắt > 23 giờ -> cảnh báo có thể mất tin."""
    from teletofb import worker as W
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        st = Store(Path(td) / "t.db")
        wk = W.Worker(st)
        bid = st.add_bot("1:aaa", "bot1", "Bot 1", chat_filter=["-5"])
        grp = {"id": -5, "title": "Nhóm", "type": "group"}
        wk._ingest(bid, {"update_id": 1, "message": {"message_id": 1, "chat": grp, "date": 1,
                                                     "migrate_to_chat_id": -1009}})
        assert st.bot(bid)["chat_filter"] == ["-1009"]
        sup = {"id": -1009, "title": "Nhóm", "type": "supergroup"}
        wk._ingest(bid, {"update_id": 2, "message": {"message_id": 2, "chat": sup, "date": 1, "from": {"id": 7},
                                                     "text": "bài"}})
        assert st.q("SELECT COUNT(*) n FROM posts")[0]["n"] == 1
        other = {"id": -77, "title": "Nhóm khác", "type": "supergroup"}
        wk._ingest(bid, {"update_id": 3, "message": {"message_id": 3, "chat": other, "date": 1, "text": "x"}})
        wk._ingest(bid, {"update_id": 4, "message": {"message_id": 4, "chat": sup, "date": 1, "sticker": {}}})
        got = []
        wk.on_event = lambda t, b, k: got.append((t, b, k))
        wk._ingest(bid, {"update_id": 9, "message": {"message_id": 9, "chat": sup, "date": 1, "from": {"id": 8},
                                                     "text": "Bài thứ hai"}})
        assert got and got[-1][2] == "new" and "Nhóm" in got[-1][0] and "Bài thứ hai" in got[-1][1]
        assert wk.events[-1]["kind"] == "new"
        inbox = st.recent_inbox()
        assert inbox[0]["bot"] == "bot1" and inbox[0]["chat_title"] == "Nhóm" and inbox[0]["stage"] == "collecting"
        st.set(desktop_notify=False)
        n_ev = len(got)
        wk._ingest(bid, {"update_id": 10, "message": {"message_id": 10, "chat": sup, "date": 1, "from": {"id": 9},
                                                      "text": "Bài ba"}})
        assert len(got) == n_ev and wk.events[-1]["title"].startswith("📥")   # tắt thông báo Windows, app vẫn có
        logs = " | ".join(r["msg"] for r in st.q("SELECT msg FROM log"))
        assert "Nhóm khác — nhóm / chat này chưa được tick" in logs and "bỏ qua tin không có chữ" in logs
        n = st.q("SELECT COUNT(*) n FROM log")[0]["n"]
        wk._ingest(bid, {"update_id": 5, "message": {"message_id": 5, "chat": other, "date": 1, "text": "y"}})
        assert st.q("SELECT COUNT(*) n FROM log")[0]["n"] == n          # chỉ ghi 1 lần
        st.set(last_alive=1000)
        wk._check_offline(now=1000 + 30 * 3600)
        assert "đã tắt 30 giờ" in st.q("SELECT msg FROM log ORDER BY id DESC LIMIT 1")[0]["msg"]
        assert st.get("last_alive") == 1000 + 30 * 3600
        st.c.close()



def test_messages_from_other_bots():
    """Tin của bot khác -> nhận thành bài nhưng không trả lời; tin của bot teletofb -> bỏ qua."""
    from teletofb import worker as W
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        st = Store(Path(td) / "t.db")
        wk = W.Worker(st)
        bid = st.add_bot("11:aaa", "bot1", "Bot 1")
        st.add_bot("22:bbb", "bot2", "Bot 2")

        def send(mid, frm, **kw):
            wk._ingest(bid, upd(mid, mid, GROUP, text=f"tin {mid}", **{"from": frm}, **kw))
        send(1, {"id": 11, "is_bot": True})
        send(2, {"id": 22, "is_bot": True})
        assert not st.q("SELECT id FROM posts")
        send(3, {"id": 33, "is_bot": True})
        send(4, {"id": 7, "is_bot": False})
        send(5, {"id": 1087968824, "is_bot": True}, sender_chat=GROUP)      # admin ẩn danh = người thật
        rows = st.q("SELECT * FROM posts ORDER BY id")
        assert [(r["text"], r["from_bot"]) for r in rows] == [("tin 3", 1), ("tin 4", 0), ("tin 5", 0)]
        sent = []

        class Fake:
            def send(self, chat_id, text, reply_to=None):
                sent.append(reply_to)
        wk.client = lambda _bid: Fake()
        for r in rows:
            wk.notify(st.post(r["id"]), "đã nhận")
        for _ in range(100):
            if len(sent) >= 2:
                break
            time.sleep(0.02)
        time.sleep(0.1)
        assert sorted(sent) == [4, 5]
        st.c.close()


def test_bot_conflict_and_proxy():
    """Bot chạy ở 2 nơi (409 xen kẽ) -> cảnh báo; proxy Telegram nhận đúng dạng."""
    from teletofb import tg, worker as W
    assert tg.proxy_url("") == "" and tg.proxy_url("1.2.3.4:8080") == "http://1.2.3.4:8080"
    assert tg.proxy_url("http://u:p@h.vn:3128") == "http://u:p@h.vn:3128"
    for bad in ("socks5://h:1", "h", "http://h"):
        try:
            tg.proxy_url(bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        st = Store(Path(td) / "t.db")
        wk = W.Worker(st)
        bid = st.add_bot("1:aaa", "bot1", "Bot 1")
        sent = []
        wk.send_alert = lambda t: sent.append(t) or True
        now = time.time()
        wk._conflicts[bid] = [now - 100]
        wk._check_health(now)
        assert "dup%d" % bid not in wk._alerts            # 1 lần lẻ: có thể chỉ là khởi động lại
        wk._conflicts[bid].append(now - 10)
        wk._check_health(now)
        assert "2 nơi" in wk._alerts["dup%d" % bid]
        wk._check_health(now + 3600)                      # lâu không còn 409 -> báo đã ổn
        assert "dup%d" % bid not in wk._alerts
        st.set(tg_proxy="http://1.2.3.4:8080")
        assert wk.client(bid).proxy == "http://1.2.3.4:8080"
        st.set(tg_proxy="")
        assert wk.client(bid).proxy == tg.system_proxy()
        st.c.close()



def test_facebook_clock_skew():
    """Máy chạy chậm 10 phút: giờ dùng để dò bài lấy theo header Date của Facebook."""
    from teletofb import fb

    class R:
        headers = {"date": time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(time.time() + 600))}
    fb._sync_clock(R())
    try:
        assert abs(fb.now() - (time.time() + 600)) <= 2
    finally:
        fb._SKEW = 0.0
    fb._sync_clock(object())            # không có header: giữ nguyên, không lỗi
    assert fb._SKEW == 0.0



def test_profile_privacy_defaults_public():
    """Bài trang cá nhân mặc định Công khai, kể cả máy cũ đang để 'giữ như Facebook'; chỉnh lại thì giữ nguyên."""
    import sqlite3
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        p = Path(td) / "t.db"
        st = Store(p)
        assert st.get("profile_privacy") == "public"
        st.c.close()
        c = sqlite3.connect(p)                  # giả máy cũ: đã chọn 'giữ như Facebook', chưa qua bản 0.4.2
        c.execute("DELETE FROM settings WHERE key='privacy_public_v1'")
        c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('profile_privacy','\"\"')")
        c.commit(); c.close()
        st = Store(p)
        assert st.get("profile_privacy") == "public"
        st.set(profile_privacy="friends")
        st.c.close()
        st = Store(p)
        assert st.get("profile_privacy") == "friends"   # đổi 1 lần thôi, không ghi đè lựa chọn sau đó
        st.c.close()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
