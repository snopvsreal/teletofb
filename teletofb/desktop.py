"""Chạy nền trên Windows: biểu tượng ở khay hệ thống + tự chạy khi bật máy.
- Đóng cửa sổ app = thu xuống khay (tool vẫn nhận / đăng bài). Thoát hẳn: chuột phải biểu tượng › Thoát.
- Tự chạy: 1 file .vbs trong thư mục Startup của tài khoản Windows (không cần quyền admin, xoá là hết)."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STARTUP = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / \
    "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
LAUNCHER = STARTUP / "teletofb.vbs"

show_hook = None        # hàm hiện cửa sổ app (đặt khi chạy cửa sổ riêng) — dùng khi mở app lần 2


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


def _icon_image():
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((2, 2, 62, 62), fill=(37, 99, 235, 255))
    d.polygon([(16, 30), (48, 16), (40, 48), (32, 38), (26, 44), (27, 35)], fill=(255, 255, 255, 255))
    return img


def start_tray(on_show, on_quit):
    """Biểu tượng khay (chạy luồng riêng). Không có pystray / lỗi -> None (đóng cửa sổ thì thoát như cũ)."""
    try:
        import pystray
        icon = pystray.Icon("teletofb", _icon_image(), "teletofb — đang chạy nền", menu=pystray.Menu(
            pystray.MenuItem("Mở teletofb", lambda icon, item: on_show(), default=True),
            pystray.MenuItem("Thoát hẳn (ngừng nhận / đăng bài)", lambda icon, item: on_quit())))
        icon.run_detached()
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
            form.Invoke(Action(lambda: (winchrome.install(form), winchrome.enable_drag_regions(form))))
    except Exception as e:      # noqa: BLE001 — thiếu phần này cửa sổ vẫn dùng được (nút tự vẽ vẫn chạy)
        print("Không bật được khung cửa sổ tự vẽ:", e, flush=True)
    window.load_url(url)
