"""Tải file Telegram > 20 MB (giới hạn của Bot API) qua MTProto — vẫn đăng nhập bằng token bot, không cần tài khoản.

Cần API ID + API Hash (my.telegram.org › API development tools). Tải thẳng theo file_id của Bot API (tối đa 2 GB).
"""
from __future__ import annotations

import asyncio
import logging
import threading
from pathlib import Path

from .store import DATA

SESSIONS = DATA / "mtproto"
_lock = threading.Lock()            # 1 phiên / bot: không cho 2 lượt tải dùng chung file session cùng lúc
logging.getLogger("pyrogram").setLevel(logging.WARNING)


class BigFileError(RuntimeError):
    pass


def download(token: str, api_id: int | str, api_hash: str, file_id: str, dest: Path,
             timeout_s: float = 1800) -> Path:
    if not api_id or not api_hash:
        raise BigFileError("File > 20 MB — cần API ID + API Hash: tab Kết nối › Tải video lớn › Lấy tự động")
    try:
        api_id = int(api_id)
    except (TypeError, ValueError):
        raise BigFileError("API ID phải là số (lấy ở my.telegram.org)") from None
    from pyrogram import Client        # import muộn: chỉ cần khi có file lớn
    from pyrogram.errors import RPCError

    SESSIONS.mkdir(parents=True, exist_ok=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    name = f"bot{token.split(':', 1)[0]}_{api_id}"

    async def run() -> str:
        async with Client(name, api_id=api_id, api_hash=api_hash, bot_token=token,
                          workdir=str(SESSIONS), no_updates=True) as app:
            return await app.download_media(file_id, file_name=str(dest))

    with _lock:
        try:
            got = asyncio.run(asyncio.wait_for(run(), timeout_s))
        except asyncio.TimeoutError:
            raise BigFileError("Tải file lớn quá lâu (hết thời gian chờ)") from None
        except RPCError as e:
            msg = str(e)
            if "API_ID" in msg.upper():
                raise BigFileError("API ID / API Hash không đúng — kiểm tra lại ở my.telegram.org") from e
            raise BigFileError(f"Telegram báo lỗi khi tải file lớn: {msg[:200]}") from e
        except BigFileError:
            raise
        except Exception as e:      # noqa: BLE001
            raise BigFileError(f"Tải file lớn lỗi: {type(e).__name__}: {str(e)[:200]}") from e
    if not got or not Path(got).is_file():
        raise BigFileError("Tải file lớn xong nhưng không thấy file")
    return Path(got)
