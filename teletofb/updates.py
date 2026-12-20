"""Cập nhật teletofb ngay trong app (như dytool): hỏi bản phát hành mới nhất trên GitHub, tải teletofb-setup.exe,
BẮT BUỘC khớp SHA256 (asset.digest của GitHub), rồi chạy bộ cài. Bộ cài (install.cmd) tự tắt bản đang chạy, chép mã
mới, giữ nguyên data\\, cài thư viện rồi mở lại app — không cần làm gì thêm.

Chỉ cập nhật khi app chạy từ chỗ bộ cài đặt (%LOCALAPPDATA%\\teletofb): chạy từ mã nguồn (git) thì chỉ báo có bản mới.
Không cập nhật khi đang đăng thật một bài (bị tắt giữa chừng = bài "chưa rõ đã lên")."""
from __future__ import annotations

import contextlib
import hashlib
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "snopvsreal/teletofb"
ASSET = re.compile(r"^teletofb-setup(-[\d.]+)?\.exe$", re.I)
CHECK_EVERY = 6 * 3600
UA = {"User-Agent": "teletofb-updater", "Accept": "application/vnd.github+json"}

# trạng thái cho giao diện
state = {"latest": None, "checked_at": 0, "error": "", "job": "", "msg": "", "pct": None}
_lock = threading.Lock()


def installed() -> str:
    try:
        m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', (ROOT / "pyproject.toml").read_text("utf-8"))
        return m.group(1) if m else ""
    except OSError:
        return ""


def ver(s: str | None) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", (s or "").lstrip("vV").split("-")[0])[:4])


def newer(latest: str | None, cur: str | None) -> bool:
    return bool(latest) and ver(latest) > ver(cur)


def install_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "teletofb"


def can_self_update() -> bool:
    """Chỉ bản cài bằng teletofb-setup.exe mới tự cập nhật được (bộ cài luôn cài vào %LOCALAPPDATA%\\teletofb)."""
    try:
        return sys.platform == "win32" and ROOT.resolve() == install_dir().resolve()
    except OSError:
        return False


def parse_release(rel: dict) -> dict | None:
    a = next((x for x in rel.get("assets") or [] if ASSET.match(x.get("name") or "")), None)
    if not a or not rel.get("tag_name"):
        return None
    d = a.get("digest") or ""
    return {"version": rel["tag_name"].lstrip("vV"), "page": rel.get("html_url") or "",
            "notes": (rel.get("body") or "")[:3000], "url": a["browser_download_url"], "file": a["name"],
            "size": a.get("size") or 0, "sha256": d[7:].lower() if d.startswith("sha256:") else ""}


def check(force: bool = False) -> dict:
    """Hỏi bản mới nhất (tối đa 1 lần / phút khi bấm Kiểm tra lại; tự động: 6 giờ / lần)."""
    import httpx
    with _lock:
        if not force and time.time() - state["checked_at"] < CHECK_EVERY:
            return snapshot()
        if force and time.time() - state["checked_at"] < 60 and state["latest"]:
            return snapshot()
        state["checked_at"] = int(time.time())
    try:
        r = httpx.get(f"https://api.github.com/repos/{REPO}/releases/latest", headers=UA, follow_redirects=True,
                      timeout=httpx.Timeout(20, connect=10))
        if r.status_code in (403, 429):
            raise RuntimeError("GitHub đang giới hạn số lần hỏi — thử lại sau ít phút")
        r.raise_for_status()
        info = parse_release(r.json())
        if not info:
            raise RuntimeError("Bản phát hành mới nhất không có file teletofb-setup.exe")
        state.update(latest=info, error="")
    except Exception as e:      # noqa: BLE001 — mất mạng / GitHub lỗi: chỉ báo, không ảnh hưởng app
        state["error"] = f"Không kiểm tra được bản mới: {e}"[:300]
    return snapshot()


def snapshot() -> dict:
    cur = installed()
    lt = state["latest"]
    return {"current": cur, "latest": lt, "available": bool(lt) and newer(lt["version"], cur),
            "can_update": can_self_update(), "checked_at": state["checked_at"], "error": state["error"],
            "job": state["job"], "msg": state["msg"], "pct": state["pct"]}


def loop(stop: threading.Event) -> None:
    """Luồng nền: kiểm tra 30 giây sau khi mở app, rồi 6 giờ / lần."""
    if stop.wait(30):
        return
    while True:
        check()
        if stop.wait(CHECK_EVERY):
            return


def _download(info: dict, dest: Path) -> None:
    import httpx
    tmp = dest.with_suffix(".part")
    h = hashlib.sha256()
    done = 0
    with httpx.stream("GET", info["url"], headers={"User-Agent": UA["User-Agent"]}, follow_redirects=True,
                      timeout=httpx.Timeout(60, connect=15)) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length") or info.get("size") or 0)
        with open(tmp, "wb") as f:
            for chunk in r.iter_bytes(1 << 16):
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if total:
                    state["pct"] = min(99, done * 100 // total)
    if h.hexdigest() != info["sha256"]:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("File tải về không khớp mã SHA256 — đã huỷ, không cài")
    os.replace(tmp, dest)


def extract(exe: Path, stage: Path) -> Path:
    """Giải nén bộ cài IExpress (/Q /C /T:) ra thư mục riêng. Không để chính teletofb-setup.exe tự chạy install.cmd:
    đo 2026-12-18, chạy thường thì IExpress có lúc thoát luôn mà không giải nén / không cài gì (mã thoát 0)."""
    import shutil
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    # chuỗi lệnh tự ghép: đường dẫn có dấu cách thì phải là /T:"C:\a b" (subprocess sẽ bọc cả "/T:C:\a b" -> IExpress
    # không nhận ra tham số)
    subprocess.run(f'"{exe}" /Q /C /T:"{stage}"', timeout=180, creationflags=0x08000000)  # CREATE_NO_WINDOW
    for _ in range(60):         # IExpress có thể trả về trước khi ghi xong file
        if (stage / "install.cmd").exists() and (stage / "payload.zip").exists():
            return stage
        time.sleep(0.5)
    raise RuntimeError("Không giải nén được bộ cài")


def launch(stage: Path, env: dict | None = None) -> subprocess.Popen:
    """Chạy install.cmd trong cửa sổ console riêng (người dùng thấy tiến trình), tách khỏi app: install.cmd tắt app
    đang chạy, chép bản mới, cài thư viện rồi mở lại teletofb."""
    flags = 0x00000010 | 0x00000200          # CREATE_NEW_CONSOLE | CREATE_NEW_PROCESS_GROUP
    args = dict(cwd=str(stage), close_fds=True, env={**os.environ, **(env or {})})
    try:
        return subprocess.Popen(["cmd", "/c", str(stage / "install.cmd")], creationflags=flags | 0x01000000, **args)
    except OSError:             # job object không cho BREAKAWAY
        return subprocess.Popen(["cmd", "/c", str(stage / "install.cmd")], creationflags=flags, **args)


WAIT_POST_S = 20 * 60        # đang đăng dở 1 bài: chờ tối đa ngần này rồi mới cài


def _clean_old(d: Path, keep: str) -> None:
    """Xoá bộ cài / thư mục giải nén của các lần cập nhật trước (không thì data\\updates lớn dần)."""
    import shutil
    for p in d.iterdir():
        if keep in p.name:
            continue
        if p.is_dir() and p.name.startswith("stage-"):
            shutil.rmtree(p, ignore_errors=True)
        elif p.name.startswith("teletofb-setup") and p.suffix in (".exe", ".part"):
            p.unlink(missing_ok=True)


def start_update(busy: callable, wk) -> None:
    """Tải + kiểm tra + chạy bộ cài ở luồng nền. busy() -> lý do không cập nhật được lúc này ("" = được).
    wk (Worker): trước khi cài thì tạm dừng nhận việc đăng mới và chờ bài đang đăng xong (bộ cài tắt app — tắt giữa
    lúc đăng = bài "chưa rõ đã lên"). Lỗi ở bất kỳ bước nào -> cho đăng tiếp như cũ."""
    snap = snapshot()
    info = snap["latest"]
    if not snap["can_update"]:
        raise ValueError("Bản này chạy từ mã nguồn — tải bộ cài mới ở trang GitHub để cập nhật")
    if not snap["available"]:
        raise ValueError("Đang dùng bản mới nhất")
    if not info.get("sha256"):
        raise ValueError("Bản phát hành không có mã SHA256 để kiểm tra file — cập nhật bằng tay ở trang GitHub")
    with _lock:                 # bấm 2 lần liền -> chỉ 1 luồng cập nhật
        if state["job"] in ("downloading", "installing"):
            raise ValueError("Đang cập nhật")
        why = busy()
        if why:
            raise ValueError(why)
        state.update(job="downloading", msg=f"Đang tải bản {info['version']}…", pct=0)

    def run():
        paused = False
        try:
            d = ROOT / "data" / "updates"
            d.mkdir(parents=True, exist_ok=True)
            with contextlib.suppress(OSError):
                _clean_old(d, info["version"])
            exe = d / f"teletofb-setup-{info['version']}.exe"
            _download(info, exe)
            stage = extract(exe, d / f"stage-{info['version']}")
            wk.pause_posting()
            paused = True
            end = time.time() + WAIT_POST_S
            while wk.posting_now():
                if time.time() > end:
                    raise RuntimeError("bài đang đăng chưa xong sau 20 phút — thử cập nhật lại sau")
                state.update(job="downloading", msg="Chờ đăng xong bài đang đăng rồi cài…", pct=None)
                time.sleep(3)
            state.update(job="installing", msg=f"Đang cài bản {info['version']} — app sẽ tự mở lại", pct=None)
            launch(stage)
            wk.stop.set()           # bộ cài sắp tắt app: không nhận thêm tin / việc
        except Exception as e:  # noqa: BLE001
            if paused:
                wk.resume_posting()
            state.update(job="error", msg=f"Cập nhật lỗi: {e}"[:300], pct=None)

    threading.Thread(target=run, daemon=True, name="update").start()
