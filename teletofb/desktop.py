"""Chạy nền trên Windows: biểu tượng ở khay hệ thống + tự chạy khi bật máy.
- Đóng cửa sổ app = thu xuống khay (tool vẫn nhận / đăng bài). Thoát hẳn: chuột phải biểu tượng › Thoát.
- Tự chạy: 1 file .vbs trong thư mục Startup của tài khoản Windows (không cần quyền admin, xoá là hết)."""
from __future__ import annotations

import contextlib
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STARTUP = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / \
    "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
LAUNCHER = STARTUP / "teletofb.vbs"
ICON_ICO = Path(__file__).resolve().parent / "static" / "icon.ico"      # vẽ bằng installer/make_icon.py
ICON_PNG = ICON_ICO.with_suffix(".png")

show_hook = None        # hàm hiện cửa sổ app (đặt khi chạy cửa sổ riêng) — dùng khi mở app lần 2
HWND = 0                # cửa sổ app (để nháy nút trên taskbar khi có bài mới)


def flash_taskbar() -> None:
    """Nháy nút teletofb trên taskbar (như tin nhắn mới) tới khi người dùng mở cửa sổ. Cửa sổ đang ẩn / đang xem
    thì thôi."""
    if sys.platform != "win32" or not HWND:
        return
    with contextlib.suppress(Exception):
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        if not u.IsWindowVisible(HWND) or u.GetForegroundWindow() == HWND:
            return

        class FLASHWINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                        ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]
        fi = FLASHWINFO(ctypes.sizeof(FLASHWINFO), HWND, 0x3 | 0xC, 0, 0)    # FLASHW_ALL | FLASHW_TIMERNOFG
        u.FlashWindowEx(ctypes.byref(fi))


def _pythonw() -> Path:
    p = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    return p if p.is_file() else Path(sys.executable).with_name("pythonw.exe")


def autostart_enabled() -> bool:
    return LAUNCHER.is_file()


def set_autostart(on: bool) -> None:
    if not on:
        LAUNCHER.unlink(missing_ok=True)
        return
    if not STARTUP.is_dir():
        raise OSError(f"Không thấy thư mục Startup của Windows ({STARTUP})")
    # UTF-16 có BOM: Windows Script Host đọc đúng đường dẫn có dấu tiếng Việt
    LAUNCHER.write_text(
        'Set s = CreateObject("WScript.Shell")\r\n'
        f's.CurrentDirectory = "{ROOT}"\r\n'
        f's.Run """{_pythonw()}"" -m teletofb --tray", 0, False\r\n', encoding="utf-16")


def installed_copy() -> bool:
    """Bản đã cài bằng bộ cài (%LOCALAPPDATA%\\teletofb), không phải bản chạy từ mã nguồn."""
    base = os.environ.get("LOCALAPPDATA")
    try:
        return bool(base) and ROOT.resolve() == (Path(base) / "teletofb").resolve()
    except OSError:
        return False


def autostart_first_run(st) -> None:
    """Lần đầu chạy bản đã cài: bật Tự chạy khi bật máy (tool phải chạy thì mới nhận được tin Telegram — Telegram chỉ
    giữ tin 24 giờ). Chỉ làm 1 lần: người dùng tắt đi thì giữ nguyên."""
    if st.get("autostart_init") or not installed_copy() or sys.platform != "win32":
        return
    st.set(autostart_init=True)
    if not autostart_enabled():
        try:
            set_autostart(True)
            st.log("Đã bật Tự chạy khi bật máy — teletofb chạy ngầm ở khay để không lỡ tin Telegram "
                   "(tắt ở Cài đặt nếu không muốn)")
        except OSError as e:
            print("Không bật được tự chạy:", e, flush=True)


def _icon_image():
    from PIL import Image
    try:
        return Image.open(ICON_PNG).convert("RGBA").resize((64, 64), Image.LANCZOS)
    except OSError:             # thiếu file icon: ô xanh thương hiệu cho khỏi trống
        return Image.new("RGBA", (64, 64), (15, 118, 110, 255))


def set_window_icon(form) -> None:
    """Icon teletofb cho cửa sổ + taskbar (mặc định WinForms lấy icon của pythonw.exe). Gọi trên luồng giao diện."""
    try:
        from System.Drawing import Icon
        if ICON_ICO.is_file():
            form.Icon = Icon(str(ICON_ICO))
    except Exception as e:      # noqa: BLE001
        print("Không đặt được icon cửa sổ:", e, flush=True)


def start_tray(on_show, on_quit, status=None):
    """Biểu tượng khay (chạy luồng riêng). Không có pystray / lỗi -> None (đóng cửa sổ thì thoát như cũ).
    status(): 1 dòng tình trạng (bot nhận tin, bài chờ đăng…) — hiện khi rê chuột và ở đầu menu, cập nhật 15 s/lần."""
    try:
        import pystray
        line = {"t": "Đang chạy nền"}

        def toggle_autostart(icon, item):
            try:
                set_autostart(not autostart_enabled())
            except OSError as e:
                icon.notify(f"Không đổi được Tự chạy khi bật máy: {e}", "teletofb")

        icon = pystray.Icon("teletofb", _icon_image(), "teletofb — đang chạy nền", menu=pystray.Menu(
            pystray.MenuItem("Mở teletofb", lambda icon, item: on_show(), default=True),
            pystray.MenuItem(lambda item: line["t"], None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Tự chạy khi bật máy", toggle_autostart, checked=lambda item: autostart_enabled()),
            pystray.MenuItem("Thoát hẳn (ngừng nhận / đăng bài)", lambda icon, item: on_quit())))
        icon.run_detached()
        if status:
            import threading

            def refresh():
                while True:             # luồng nền: tắt app là dừng theo
                    try:
                        t = status()
                        if t != line["t"]:
                            line["t"] = t
                            icon.title = f"teletofb — {t}"[:127]      # tooltip khay tối đa 128 ký tự
                            icon.update_menu()
                    except Exception:       # noqa: BLE001 — icon đã dừng / DB bận: thử lại lần sau
                        pass
                    time.sleep(15)
            threading.Thread(target=refresh, daemon=True, name="tray-status").start()
        return icon
    except Exception as e:      # noqa: BLE001
        print("Không tạo được biểu tượng khay:", e, flush=True)
        return None


# ---------------- cửa sổ không thanh tiêu đề (giống dytool, winchrome.py) ----------------
def windows_dark() -> bool:
    """Windows đang ở chế độ tối cho app (Settings > Personalization > Colors)?"""
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


class WindowApi:
    """Gọi từ trang (`window.pywebview.api.…`): 3 nút cửa sổ tự vẽ ở góc trên phải. Thuộc tính bắt đầu bằng `_`
    không lộ ra JavaScript."""

    def __init__(self):
        self._window = None

    def win(self, act: str):
        from . import winchrome
        w = self._window
        if act == "min":
            w.minimize()
        elif act == "max":
            w.restore() if winchrome.is_maximized(w.native) else w.maximize()
        elif act == "close":            # như nút ✕ của Windows: sự kiện closing quyết định thu xuống khay hay thoát
            from System import Action
            w.native.Invoke(Action(w.native.Close))
        return self.state()

    def state(self) -> dict:
        from . import winchrome
        try:
            return {"max": winchrome.is_maximized(self._window.native)}
        except Exception:       # noqa: BLE001
            return {"max": False}

    def bg(self, color: str):
        """Màu nền trang (sáng / tối) -> màu nền cửa sổ (thoáng thấy lúc kéo đổi kích thước), cho liền màu."""
        import re
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color or ""):
            return
        try:
            from System import Action
            from System.Drawing import ColorTranslator
            f = self._window.native
            f.Invoke(Action(lambda: setattr(f, "BackColor", ColorTranslator.FromHtml(color))))
        except Exception as e:      # noqa: BLE001
            print("Không đổi được màu nền cửa sổ:", e, flush=True)


def window_size() -> tuple[int, int]:
    """Cỡ mặc định theo màn hình: ~85% rộng × 85% cao, không quá 1600×1000, không nhỏ hơn cỡ tối thiểu."""
    w, h = 1440, 900
    try:
        import webview
        scr = webview.screens[0]
        w = max(1100, min(1600, int(scr.width * 0.85)))
        h = max(700, min(1000, int(scr.height * 0.85)))
    except Exception:       # noqa: BLE001
        pass
    return w, h


def load_frameless(window, url: str) -> None:
    """Cửa sổ đã hiện (trang trống) -> bật đổi kích thước bằng mép, snap, kéo bằng app-region rồi mới tải giao diện
    (cài đặt vùng kéo của WebView2 chỉ có hiệu lực từ lần tải trang kế)."""
    try:
        if sys.platform == "win32":
            from System import Action
            from . import winchrome
            window.events.shown.wait(20)
            window.events.loaded.wait(20)       # trang trống đã vẽ = WebView2 khởi tạo xong, form đã có
            form = window.native
            for _ in range(50):
                if form is not None:
                    break
                time.sleep(0.1)
                form = window.native
            def setup():
                global HWND
                set_window_icon(form)
                HWND = int(form.Handle.ToInt64())
                winchrome.install(form)
                winchrome.enable_drag_regions(form)
            form.Invoke(Action(setup))
    except Exception as e:      # noqa: BLE001 — thiếu phần này cửa sổ vẫn dùng được (nút tự vẽ vẫn chạy)
        print("Không bật được khung cửa sổ tự vẽ:", e, flush=True)
    window.load_url(url)
