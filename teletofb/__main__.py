"""Chạy teletofb:  python -m teletofb [--port 8766] [--browser]
Mở cửa sổ app riêng (pywebview); --browser = mở trong trình duyệt mặc định. Đã chạy rồi thì chỉ mở lại giao diện."""
from __future__ import annotations

import argparse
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
        print("teletofb đang chạy rồi — mở giao diện", url)
        webbrowser.open(url)
        return

    import uvicorn
    from . import web, worker
    from .store import Store
    st = Store()
    wk = worker.Worker(st)
    wk.start()
    app = web.create(st, wk)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=a.port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True, name="web")
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    st.log(f"teletofb chạy tại {url}")

    if a.headless:
        t.join()
        return
    if not a.browser:
        try:
            import webview
            webview.create_window("teletofb — Telegram → Facebook", url, width=1240, height=860, min_size=(900, 600))
            webview.start()
            wk.stop.set()
            server.should_exit = True
            return
        except Exception as e:      # noqa: BLE001 — không có WebView2 / pywebview: dùng trình duyệt
            print("Không mở được cửa sổ app, dùng trình duyệt:", e)
    webbrowser.open(url)
    try:
        t.join()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
