"""Trình duyệt vân tay của teletofb = nhân ShardX chạy nhúng qua SDK Python `shardx` (chép + rút gọn từ
dytool/browsers.py). Không cần cài app ShardBrowser hay dytool.

- Nhân trình duyệt + thư viện dấu vân tay: tự tải lần đầu (~200 MB) về teletofb/data/shardx, nguồn là bản sao trên
  GitHub snopvsreal/shardx-engine, BẮT BUỘC khớp SHA256 GitHub công bố.
- Mỗi tài khoản (Facebook / Telegram) có 1 hồ sơ riêng: data/shardx/profiles/<id>/ (dấu vân tay cố định + cookie).
  Hồ sơ của tài khoản ghi ở data/accounts/<id>/browser.json.
- Mở hồ sơ: SDK chạy nhân với cổng CDP -> Playwright connect_over_cdp. Hồ sơ đang mở sẵn (cửa sổ đăng nhập chưa
  đóng) -> nối vào phiên đó, không mở lần 2.
"""
from __future__ import annotations

import contextlib
import json
import re
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
SDK_DIR = DATA / "shardx"
PROFILES_DIR = SDK_DIR / "profiles"
FILE = "browser.json"
META = "teletofb.json"


class BrowserError(RuntimeError):
    pass


_sdk = None
_sdk_lock = threading.Lock()
_stdout_fixed = False


@contextlib.contextmanager
def _quiet():
    """SDK in ký tự '→' ra stdout: đổi stdout / stderr sang UTF-8 1 lần (pythonw: stdout = None, bỏ qua)."""
    global _stdout_fixed
    if not _stdout_fixed:
        import sys
        for s in (sys.stdout, sys.stderr):
            with contextlib.suppress(Exception):
                s.reconfigure(encoding="utf-8", errors="replace")
        _stdout_fixed = True
    yield


def sdk():
    global _sdk
    with _sdk_lock:
        if _sdk is None:
            try:
                from shardx import ShardX
            except ImportError as e:
                raise BrowserError(f"Thiếu thư viện shardx — chạy lại setup.bat ({e})") from e
            SDK_DIR.mkdir(parents=True, exist_ok=True)
            _sdk = ShardX(cache_dir=str(SDK_DIR), profiles_dir=str(PROFILES_DIR))
            _use_mirror(_sdk.runtime)
        return _sdk


# ---------------- nguồn tải nhân: bản sao trên GitHub, kiểm SHA256 ----------------
MIRROR_REPO = "snopvsreal/shardx-engine"
TAG_PREFIX = "shardx-"


def _mirror_assets() -> dict:
    import httpx
    r = httpx.get(f"https://api.github.com/repos/{MIRROR_REPO}/releases?per_page=30", follow_redirects=True,
                  headers={"Accept": "application/vnd.github+json"}, timeout=httpx.Timeout(20, connect=10))
    r.raise_for_status()
    rels = [x for x in r.json() if str(x.get("tag_name", "")).startswith(TAG_PREFIX) and not x.get("draft")]
    if not rels:
        raise BrowserError(f"Chưa có bản sao nhân trình duyệt nào trên github.com/{MIRROR_REPO}")
    rel = max(rels, key=lambda x: x.get("published_at") or "")
    return {a["name"]: a for a in rel.get("assets", [])}


def _fetch_verified(asset: dict, dest: Path) -> Path:
    import hashlib
    import os
    import httpx
    digest = str(asset.get("digest") or "")
    if not digest.startswith("sha256:"):
        raise BrowserError(f"{asset.get('name')}: GitHub không công bố mã SHA256 — không dùng")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    h = hashlib.sha256()
    try:
        with httpx.stream("GET", asset["browser_download_url"], follow_redirects=True,
                          timeout=httpx.Timeout(60, connect=15)) as r:
            r.raise_for_status()
            with tmp.open("wb") as f:
                for chunk in r.iter_bytes(1 << 16):
                    f.write(chunk)
                    h.update(chunk)
        if h.hexdigest() != digest[7:].lower():
            raise BrowserError(f"{asset.get('name')}: mã SHA256 không khớp — không dùng")
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    return dest


def _use_mirror(rt) -> None:
    import shutil
    import zipfile
    state: dict = {}

    def assets() -> dict:
        if "assets" not in state:
            state["assets"] = _mirror_assets()
        return state["assets"]

    def fetch_manifest() -> dict:
        try:
            a = assets().get("runtime.json")
            if not a:
                return {}
            p = _fetch_verified(a, rt.root / ".mirror-runtime.json")
            state["manifest"] = json.loads(p.read_text("utf-8"))
            p.unlink(missing_ok=True)
            return state["manifest"]
        except Exception as e:      # noqa: BLE001 — mất mạng: giữ nhân đang có
            print(f"Không đọc được danh sách phiên bản nhân trên GitHub: {e}", flush=True)
            return {}

    def download(arch, dest: Path, unpacks: bool = False):
        a = assets().get(arch.key)
        if not a:
            raise BrowserError(f"Bản sao trên github.com/{MIRROR_REPO} thiếu {arch.key}")
        tmp = _fetch_verified(a, dest / f".{arch.key}.tmp")
        etag = ((state.get("manifest") or {}).get("archives") or {}).get(arch.key, "")
        return tmp, etag

    def install_fingerprints() -> None:
        from shardx.runtime import FINGERPRINTS_ARCHIVE, FINGERPRINTS_TOP_DIR, RETIRED_TEMPLATES
        a = assets().get(FINGERPRINTS_ARCHIVE.key)
        if not a:
            raise BrowserError(f"Bản sao trên github.com/{MIRROR_REPO} thiếu {FINGERPRINTS_ARCHIVE.key}")
        staging = rt.fingerprints_dir / ".staging"
        shutil.rmtree(staging, ignore_errors=True)
        tmp = _fetch_verified(a, staging / "bundle.zip")
        with zipfile.ZipFile(tmp) as z:
            z.extractall(staging)
        src = staging / FINGERPRINTS_TOP_DIR
        for p in (src if src.exists() else staging).iterdir():
            if p.suffix == ".json":
                shutil.copy(p, rt.fingerprints_dir / p.name)
        for old in RETIRED_TEMPLATES:
            (rt.fingerprints_dir / f"{old}.json").unlink(missing_ok=True)
        shutil.rmtree(staging, ignore_errors=True)

    rt._fetch_manifest = fetch_manifest
    rt._download = download
    rt._install_fingerprints = install_fingerprints


def engine_installed() -> bool:
    return any(SDK_DIR.glob("ShardX-*/chrome.exe")) or any(SDK_DIR.glob("ShardX-*/*/Contents/MacOS/*"))


engine_state = {"state": "idle", "error": ""}       # idle | installing | ready | error
_install_thread: threading.Thread | None = None


def install_engine() -> None:
    engine_state.update(state="installing", error="")
    try:
        with _quiet():
            sdk().runtime.install()
        engine_state.update(state="ready")
    except Exception as e:      # noqa: BLE001
        engine_state.update(state="error", error=str(e))
        raise BrowserError(f"Không tải được nhân trình duyệt ShardX: {e}") from e


def install_engine_background() -> threading.Thread:
    """Mở app: tải / cập nhật nhân ở nền (lần đầu ~200 MB)."""
    global _install_thread
    if _install_thread is not None and _install_thread.is_alive():
        return _install_thread

    def run():
        with contextlib.suppress(BrowserError):
            install_engine()
    _install_thread = threading.Thread(target=run, daemon=True, name="shardx-install")
    _install_thread.start()
    return _install_thread


def wait_install(timeout: float = 1800) -> None:
    t = _install_thread
    if t is not None and t.is_alive() and t is not threading.current_thread():
        t.join(timeout)
    if not engine_installed():
        install_engine()


# ---------------- hồ sơ ----------------
def _valid_id(pid) -> bool:
    return isinstance(pid, str) and re.fullmatch(r"[0-9a-f]{32}", pid) is not None


def get_choice(acc_dir: Path) -> dict:
    try:
        c = json.loads((acc_dir / FILE).read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    if not _valid_id(c.get("profile_id")) or not (PROFILES_DIR / c["profile_id"]).is_dir():
        return {}
    return c


def set_choice(acc_dir: Path, profile_id: str, profile_name: str = "") -> None:
    if not _valid_id(profile_id):
        raise BrowserError("Mã hồ sơ trình duyệt không hợp lệ")
    acc_dir.mkdir(parents=True, exist_ok=True)
    (acc_dir / FILE).write_text(json.dumps({"profile_id": profile_id, "profile_name": profile_name},
                                           ensure_ascii=False), "utf-8")


VI_NAV = {"language": "vi-VN", "accept_language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
          "languages": ["vi-VN", "vi", "en-US", "en"]}


def create_profile(name: str, vietnamese: bool = True) -> dict:
    """Hồ sơ mới: mẫu dấu vân tay Windows thật + phần cứng ngẫu nhiên (SDK create_profile). Múi giờ theo IP.
    vietnamese: giao diện tiếng Việt cố định (bộ dò nút Facebook viết theo chữ tiếng Việt)."""
    wait_install()
    s = sdk()
    try:
        with _quiet():
            p = s.create_profile(platform="Windows")
    except Exception as e:      # noqa: BLE001
        raise BrowserError(f"Không tạo được hồ sơ trình duyệt: {e}") from e
    cfg = p.config
    cfg["timezone"] = "auto"
    nav = cfg.setdefault("navigator", {})
    if vietnamese:
        nav.update(VI_NAV)
        cfg["icu_locale"] = "vi-VN"
    else:
        nav["language"] = "auto"
    with _quiet():
        s.save_profile(p)
    write_meta(p.id, name=name, created=int(time.time()))
    return {"profile_id": p.id, "profile_name": name}


def ensure_profile(acc_dir: Path, name: str, vietnamese: bool = True) -> dict:
    c = get_choice(acc_dir)
    if c:
        return c
    c = create_profile(name, vietnamese=vietnamese)
    set_choice(acc_dir, c["profile_id"], c["profile_name"])
    return c


def read_meta(pid: str) -> dict:
    try:
        m = json.loads((PROFILES_DIR / pid / META).read_text("utf-8"))
        return m if isinstance(m, dict) else {}
    except (OSError, ValueError):
        return {}


def write_meta(pid: str, **upd) -> dict:
    if not _valid_id(pid):
        raise BrowserError("Mã hồ sơ không hợp lệ")
    m = read_meta(pid)
    for k, v in upd.items():
        if v is None:
            m.pop(k, None)
        else:
            m[k] = v
    d = PROFILES_DIR / pid
    tmp = d / (META + ".tmp")
    tmp.write_text(json.dumps(m, ensure_ascii=False, indent=1), "utf-8")
    tmp.replace(d / META)
    return m


def delete_profile(acc_dir: Path) -> None:
    """Xoá hồ sơ của tài khoản (đóng trước nếu đang mở)."""
    import shutil
    c = get_choice(acc_dir)
    if c:
        d = PROFILES_DIR / c["profile_id"]
        close_window(c["profile_id"])
        for _ in range(20):             # nhân còn đang thoát, giữ khoá file -> chờ rồi xoá lại (tối đa ~10 s)
            time.sleep(0.5)
            shutil.rmtree(d, ignore_errors=True)
            if not d.exists():
                break
    shutil.rmtree(acc_dir, ignore_errors=True)


def _proxy_reachable(url: str) -> None:
    import socket
    from urllib.parse import urlsplit
    u = urlsplit(url)
    try:
        with socket.create_connection((u.hostname, u.port), timeout=6):
            return
    except OSError as e:
        raise BrowserError(f"Không kết nối được proxy {u.hostname}:{u.port} ({e})") from e


def normalize_proxy(text: str) -> str:
    """'host:port', 'host:port:user:pass', 'http://user:pass@host:port', 'socks5://…' -> URL proxy, '' = không dùng."""
    t = (text or "").strip()
    if not t:
        return ""
    if "://" in t:
        return t
    parts = t.split(":")
    if len(parts) == 2:
        return f"http://{parts[0]}:{parts[1]}"
    if len(parts) == 4:
        return f"http://{parts[2]}:{parts[3]}@{parts[0]}:{parts[1]}"
    raise BrowserError("Proxy sai dạng — dùng host:port hoặc host:port:user:pass")


def _launch_kwargs(pid: str) -> dict:
    meta = read_meta(pid)
    kw: dict = {"webrtc": "auto"}
    if meta.get("proxy"):
        _proxy_reachable(meta["proxy"])
        kw["proxy"] = meta["proxy"]
    return kw


_SESSION_FILES = ("Current Session", "Current Tabs", "Last Session", "Last Tabs")


def fresh_session(pid: str) -> None:
    """Mở hồ sơ là phiên mới (không khôi phục tab cũ, không hỏi 'Khôi phục trang?'). Cookie giữ nguyên."""
    d = PROFILES_DIR / pid / "Default"
    if not d.is_dir():
        return
    with contextlib.suppress(OSError):
        sess = d / "Sessions"
        if sess.is_dir():
            for f in sess.iterdir():
                if f.is_file() and (f.name.startswith(("Session_", "Tabs_")) or f.name in _SESSION_FILES):
                    f.unlink(missing_ok=True)
        for name in _SESSION_FILES:
            (d / name).unlink(missing_ok=True)
    pref = d / "Preferences"
    try:
        prefs = json.loads(pref.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    prefs.setdefault("session", {})["restore_on_startup"] = 5
    prof = prefs.setdefault("profile", {})
    prof["exit_type"] = "Normal"
    prof["exited_cleanly"] = True
    with contextlib.suppress(OSError):
        tmp = pref.with_suffix(".tt.tmp")
        tmp.write_text(json.dumps(prefs, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        tmp.replace(pref)


def _running_cdp(udd: Path) -> str | None:
    """Hồ sơ đang chạy -> địa chỉ CDP của phiên đó, không thì None."""
    import urllib.request
    try:
        with open(udd / "lockfile", "rb"):
            return None
    except FileNotFoundError:
        return None
    except PermissionError:
        pass
    except OSError:
        return None
    try:
        port = int((udd / "DevToolsActivePort").read_text("utf-8").splitlines()[0].strip())
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1.0) as r:
            return json.loads(r.read()).get("webSocketDebuggerUrl")
    except (OSError, ValueError, IndexError):
        return None


def is_running(pid: str) -> bool:
    return _valid_id(pid) and _running_cdp(PROFILES_DIR / pid) is not None


_opened: dict = {}        # hồ sơ mở bằng nút "Mở trình duyệt": id -> BrowserSession


def open_window(pid: str, url: str = "") -> None:
    """Mở cửa sổ hồ sơ cho người dùng tự xem / thao tác (không gắn Playwright). Đang mở -> chỉ mở thêm tab url."""
    if not _valid_id(pid) or not (PROFILES_DIR / pid).is_dir():
        raise BrowserError("Không có hồ sơ này")
    d = PROFILES_DIR / pid
    if not _running_cdp(d):
        wait_install()
        fresh_session(pid)
        s = sdk()
        try:
            with _quiet():
                _opened[pid] = s.launch(s.open_profile(pid), cdp=True, headless=False, **_launch_kwargs(pid))
        except BrowserError:
            raise
        except Exception as e:      # noqa: BLE001
            raise BrowserError(f"Không mở được hồ sơ: {e}") from e
    if url:
        import urllib.parse
        import urllib.request
        ws = None
        for _ in range(60):
            ws = _running_cdp(d)
            if ws:
                break
            time.sleep(0.5)
        if not ws:
            raise BrowserError("Hồ sơ chưa mở xong — thử lại sau vài giây")
        port = urllib.parse.urlparse(ws).port
        req = urllib.request.Request(f"http://127.0.0.1:{port}/json/new?{urllib.parse.quote(url, safe=':/?=&#')}",
                                     method="PUT")
        with contextlib.suppress(OSError):
            urllib.request.urlopen(req, timeout=5).close()


def close_window(pid: str) -> None:
    s = _opened.pop(pid, None)
    if s is not None:
        with contextlib.suppress(Exception):
            s.stop()
        return
    ws = _running_cdp(PROFILES_DIR / pid) if _valid_id(pid) else None
    if ws:
        from shardx.browser import _close_over_cdp
        with contextlib.suppress(Exception):
            _close_over_cdp(ws)


_MUTE_JS = """(() => {
  const play = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function () { this.muted = true; return play.apply(this, arguments); };
})();"""

_plocks: dict = {}
_plocks_guard = threading.Lock()
_inuse: dict[str, int] = {}


def _profile_lock(pid: str) -> threading.Lock:
    with _plocks_guard:
        return _plocks.setdefault(pid, threading.Lock())


def _attach_ws(s, pid: str, headless: bool):
    ws = _running_cdp(PROFILES_DIR / pid)
    if ws:
        return ws, None
    wait_install()
    fresh_session(pid)
    try:
        with _quiet():
            kw = _launch_kwargs(pid)
            kw["extra_args"] = [*kw.get("extra_args", []), "--mute-audio"]
            sess = s.launch(s.open_profile(pid), cdp=True, headless=bool(headless), **kw)
    except BrowserError:
        raise
    except Exception as e:      # noqa: BLE001
        raise BrowserError(f"Không mở được hồ sơ trình duyệt: {e}") from e
    if not sess.cdp_url and sess.process and sess.process.poll() is None and sess.user_data_dir:
        with contextlib.suppress(Exception):
            from shardx.browser import _read_cdp_endpoint
            sess.cdp_url = _read_cdp_endpoint(Path(sess.user_data_dir), timeout=45.0)
    if not sess.cdp_url:
        sess.stop()
        raise BrowserError("Nhân trình duyệt ShardX không mở cổng điều khiển (CDP) — thử lại")
    return sess.cdp_url, sess


def attach(pw, acc_dir: Path, headless: bool):
    """Mở hồ sơ của tài khoản, gắn Playwright, trả về BrowserContext. ctx.close() đóng hồ sơ nếu chính lần này mở nó;
    hồ sơ người dùng đang mở sẵn thì chỉ đóng các tab lần này mở ra."""
    choice = get_choice(acc_dir)
    if not choice:
        raise BrowserError("Tài khoản chưa có hồ sơ trình duyệt — bấm Đăng nhập")
    pid = choice["profile_id"]
    s = sdk()
    with _profile_lock(pid):
        ws, sess = _attach_ws(s, pid, headless)
        _inuse[pid] = _inuse.get(pid, 0) + 1
    browser = None
    try:
        browser = pw.chromium.connect_over_cdp(ws)
        ctx = browser.contexts[0] if browser.contexts else browser.new_context()
    except Exception:           # trả lại bộ đếm + đóng nhân vừa mở, không thì hồ sơ bị coi là "đang dùng" mãi
        if browser is not None:
            with contextlib.suppress(Exception):
                browser.close()
        with _profile_lock(pid):
            _inuse[pid] = max(0, _inuse.get(pid, 1) - 1)
            if sess is not None and not _inuse[pid]:
                with contextlib.suppress(Exception):
                    sess.stop()
        raise
    ctx._tt_shared = sess is None
    made: list = []
    if sess is None:
        _new_page = ctx.new_page

        def new_page():
            pg = _new_page()
            made.append(pg)
            return pg
        ctx.new_page = new_page
        with contextlib.suppress(Exception):
            ctx.add_init_script(_MUTE_JS)

    def close(keep_open: bool = False):
        for pg in ([] if keep_open else made):
            with contextlib.suppress(Exception):
                if not pg.is_closed():
                    pg.close()
        with _profile_lock(pid):
            _inuse[pid] = max(0, _inuse.get(pid, 1) - 1)
            busy = _inuse[pid] > 0
        with contextlib.suppress(Exception):
            browser.close()             # chỉ ngắt Playwright
        if sess is not None and not keep_open:
            if busy:                    # luồng khác còn dùng hồ sơ -> giao cho nút Đóng / lần đóng sau
                _opened[pid] = sess
                return
            with contextlib.suppress(Exception):
                sess.stop()             # đóng nhân như ShardBrowser (CDP Browser.close -> lưu cookie)
        elif sess is not None and keep_open:
            _opened[pid] = sess
    ctx.close = close
    return ctx


def work_page(ctx):
    """Tab để việc tự động dùng: hồ sơ do chính lần này mở -> tab đầu; hồ sơ người dùng đang mở -> tab mới."""
    if getattr(ctx, "_tt_shared", False):
        return ctx.new_page()
    # nhân vừa bật: tab khởi động có thể chưa kịp hiện với Playwright -> chờ tối đa 10 s rồi dùng chính tab đó
    # (không thì new_page() mở thêm 1 CỬA SỔ thứ 2 bên cạnh cửa sổ tab trống)
    if ctx.pages:
        return ctx.pages[0]
    try:
        return ctx.wait_for_event("page", timeout=10_000)     # đợi Playwright nhận tab khởi động
    except Exception:       # noqa: BLE001
        return ctx.pages[0] if ctx.pages else ctx.new_page()
