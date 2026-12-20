"""Chạy teletofb:  python -m teletofb [--port 8766] [--browser]
Mở cửa sổ app riêng (pywebview); --browser = mở trong trình duyệt mặc định. Đã chạy rồi thì chỉ mở lại giao diện."""
from __future__ import annotations

import argparse
import contextlib
import socket
import sys
import threading
import time
import webbrowser


def _busy(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main() -> None:
    if sys.stdout is None or sys.stderr is None:     # pythonw (run.bat): không có console -> print() sẽ lỗi; ghi ra file
        from pathlib import Path
        d = Path(__file__).resolve().parent.parent / "data"
        d.mkdir(parents=True, exist_ok=True)
        f = open(d / "teletofb.log", "a", encoding="utf-8", buffering=1)    # noqa: SIM115 — mở suốt đời tiến trình
        sys.stdout = sys.stdout or f
        sys.stderr = sys.stderr or f
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:       # noqa: BLE001 — pythonw: không có stdout
            pass
    ap = argparse.ArgumentParser(prog="teletofb")
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--browser", action="store_true", help="mở trong trình duyệt thay vì cửa sổ riêng")
    ap.add_argument("--headless", action="store_true", help="chỉ chạy nền, không mở giao diện")
    ap.add_argument("--tray", action="store_true", help="khởi động ẩn ở khay hệ thống (tự chạy khi bật máy)")
    ap.add_argument("--install-engine", action="store_true", help="chỉ tải nhân trình duyệt ShardX rồi thoát (bộ cài dùng)")
    a = ap.parse_args()
    if a.install_engine:
        from . import browsers
        if browsers.engine_installed():
            print("Nhân trình duyệt ShardX đã có sẵn.")
            return
        print("Đang tải nhân trình duyệt ShardX (~200 MB)…", flush=True)
        try:
            browsers.install_engine()
        except browsers.BrowserError as e:
            print(e, flush=True)
            sys.exit(1)
        print("Đã cài nhân trình duyệt ShardX.")
        return
    url = f"http://127.0.0.1:{a.port}/"
    if _busy(a.port):
        if a.tray:
            return              # tự chạy khi bật máy nhưng app đã mở rồi
        print("teletofb đang chạy rồi — mở giao diện", url)
        try:                    # app đang ẩn ở khay -> bảo nó hiện cửa sổ
            import httpx
            if httpx.get(url + "api/show", timeout=3).json().get("shown"):
                return
        except Exception:       # noqa: BLE001
            pass
        webbrowser.open(url)
        return

    import uvicorn
    from . import web, worker
    from .store import Store
    st = Store()
    wk = worker.Worker(st)
    wk.start()
    from . import updates
    threading.Thread(target=updates.loop, args=(wk.stop,), daemon=True, name="update-check").start()
    app = web.create(st, wk)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=a.port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True, name="web")
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    st.log(f"teletofb chạy tại {url}")
    from . import desktop
    with contextlib.suppress(Exception):
        desktop.autostart_first_run(st)

    if a.headless:
        t.join()
        return
    quitting = threading.Event()

    def status() -> str:
        """1 dòng cho khay: bot đang nhận tin / lỗi, bài đang đăng / chờ đăng."""
        bots = [b for b in st.bots() if b["enabled"]]
        bad = [b for b in bots if (worker.bot_state.get(b["id"]) or {}).get("error")]
        c = st.counts()
        parts = [f"⚠ {len(bad)} bot lỗi nhận tin" if bad else
                 (f"{len(bots)} bot đang nhận tin" if bots else "Chưa bật bot nào")]
        if c.get("job_running"):
            parts.append("đang đăng bài")
        if c.get("job_queued"):
            parts.append(f"{c['job_queued']} lượt chờ đăng")
        if c.get("post_pending"):
            parts.append(f"{c['post_pending']} bài chờ duyệt")
        return " · ".join(parts)

    def shutdown():
        quitting.set()
        wk.stop.set()
        server.should_exit = True

    if not a.browser:
        try:
            import webview
            if sys.platform == "win32":     # taskbar nhóm theo app teletofb, không theo python
                with contextlib.suppress(Exception):
                    import ctypes
                    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("teletofb.app")
            # cửa sổ không thanh tiêu đề Windows (như dytool): thanh trên của trang là thanh tiêu đề, 3 nút tự vẽ
            api = desktop.WindowApi()
            bg = "#111513" if desktop.windows_dark() else "#f2f3f1"
            w, h = desktop.window_size()
            win = webview.create_window("teletofb", html=f'<body style="margin:0;background:{bg}"></body>',
                                        width=w, height=h, min_size=(1100, 680), background_color=bg,
                                        frameless=True, easy_drag=False, js_api=api, hidden=a.tray)
            api._window = win
            hinted = []

            def show():
                win.show()
                with contextlib.suppress(Exception):     # chỉ khôi phục khi đang thu nhỏ (đang phóng to thì giữ)
                    from System.Windows.Forms import FormWindowState
                    if win.native.WindowState == FormWindowState.Minimized:
                        win.restore()

            def quit_all():
                quitting.set()
                win.destroy()

            icon = desktop.start_tray(show, quit_all, status)

            def on_event(title, body, kind):
                if icon:
                    icon.notify(body or " ", title)     # thông báo Windows góc màn hình (cả khi app ẩn ở khay)
                desktop.flash_taskbar()
            wk.on_event = on_event

            def on_closing():
                # đóng cửa sổ = thu xuống khay: tool vẫn nhận / đăng bài (Cài đặt › Đóng cửa sổ vẫn chạy nền)
                if quitting.is_set() or not icon or not st.get("close_to_tray"):
                    return True
                win.hide()
                if not hinted:
                    hinted.append(1)
                    with contextlib.suppress(Exception):
                        icon.notify("teletofb vẫn chạy nền ở đây. Bấm đúp biểu tượng để mở lại, chuột phải › "
                                    "Thoát hẳn để tắt.", "teletofb")
                return False

            win.events.closing += on_closing
            desktop.show_hook = show
            webview.start(desktop.load_frameless, (win, url))
            shutdown()
            if icon:
                icon.stop()
            return
        except Exception as e:      # noqa: BLE001 — không có WebView2 / pywebview: dùng trình duyệt
            print("Không mở được cửa sổ app, dùng trình duyệt:", e)
    icon = desktop.start_tray(lambda: webbrowser.open(url), shutdown, status)
    if icon:
        wk.on_event = lambda title, body, kind: icon.notify(body or " ", title)
    if not a.tray:
        webbrowser.open(url)
    try:
        while t.is_alive() and not quitting.is_set():
            t.join(1)
    except KeyboardInterrupt:
        pass
    shutdown()
    if icon:
        icon.stop()


if __name__ == "__main__":
    main()
