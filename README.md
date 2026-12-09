# teletofb — Telegram bot → Fanpage Facebook

Lấy bài (chữ, ảnh, album, video) mà **bot Telegram** của bạn nhận được — trong chat riêng, nhóm hoặc kênh — và đăng
lên **Fanpage Facebook** bạn chọn. Facebook chạy trong **trình duyệt vân tay ShardX** (mỗi tài khoản 1 hồ sơ riêng:
dấu vân tay cố định + cookie + proxy tuỳ chọn). Tool chạy độc lập: Python riêng (`.venv`), nhân ShardX riêng
(`data/shardx`), dữ liệu riêng (`data/`).

## Cài và chạy

**Cách 1 — bản cài đặt:** chạy `teletofb-setup.exe` (mục Releases). Tool cài vào
`%LOCALAPPDATA%\teletofb`, tạo lối tắt ở Desktop và Start Menu. Lần cài đầu cần mạng (tải Python + thư viện).

**Cách 2 — từ mã nguồn:**

1. `setup.bat` — cài môi trường Python riêng bằng [uv](https://docs.astral.sh/uv/) (1 lần, hoặc khi cập nhật).
2. `run.bat` — mở app. Lần đầu tự tải nhân ShardX (~200 MB, kiểm SHA256). `run.bat console` = kèm cửa sổ log.

## Dùng

1. **Tài khoản › Facebook**: bấm thêm tài khoản → tự đăng nhập Facebook trong cửa sổ ShardX (tool không đọc mật
   khẩu) → tool tự tìm các Fanpage bạn quản lý rồi đóng cửa sổ.
2. **Tài khoản › Bot Telegram**: dán token bot (từ @BotFather) → Thêm bot. Mỗi bot có công tắc bật / tắt riêng.
3. **Bot → Page**: tick Page cho từng bot — bài bot nào nhận thì đăng lên Page của bot đó. Có thể lọc chỉ lấy tin từ
   một số nhóm / kênh; cột quyền cho biết bot có đọc được mọi tin không (admin / đã tắt privacy).
4. Gửi / chuyển tiếp bài cho bot, hoặc đăng trong nhóm / kênh có bot. Bài vào **Chờ duyệt** → sửa chữ →
   **Thử (không đăng)** → **Đăng**. Hoặc bật *Tự động đăng bài mới* trong Cài đặt.

Bot trả lời ngay dưới tin gốc: 📥 đã nhận, ✅ đã đăng (kèm link), ❌ lỗi.

### Cài đặt đáng chú ý

- **Gộp tin liên tiếp**: các tin của cùng người gửi trong N giây (mặc định 60) thành 1 bài — ảnh 1 tin, chữ 1 tin
  vẫn ra 1 bài Facebook. Album luôn gộp.
- **Bài có video: đăng thành Reel**: bài có 1 video (+ tối đa 1 ảnh) đăng thành Reel, ảnh làm ảnh bìa.
- **Tải video > 20 MB**: Bot API chỉ cho tải ≤ 20 MB. Bấm *Đăng nhập Telegram để lấy tự động* (hoặc nhập tay
  API ID / API Hash từ my.telegram.org) → tool tải file tới 2 GB qua MTProto, vẫn bằng token bot.

## Cách hoạt động

```
Bot Telegram (Bot API, mỗi bot 1 luồng) ─► data/teletofb.db (bài; ảnh/video tải về data/media)
                                                   │
Fanpage ◄── Business Suite › Tạo bài viết / Tạo thước phim ◄── hồ sơ ShardX của tài khoản Facebook
```

- Mỗi bài × mỗi Page = 1 việc đăng; không tự đăng 1 bài 2 lần lên cùng Page.
- Đăng lần lượt, nghỉ giữa 2 lượt (mặc định 5 phút).
- An toàn: dừng nếu Business Suite chuyển sang Page khác / ô *Đăng lên* không đúng tên Page.
- Ảnh chụp mỗi lượt đăng: `data/logs/`. Link bài video được tìm lại vài phút sau (Facebook xử lý video nền).

## Mã nguồn

| File | Việc |
|---|---|
| `teletofb/browsers.py` | Nhân ShardX: tải (kiểm SHA256), tạo / mở hồ sơ vân tay, gắn Playwright qua CDP |
| `teletofb/fb.py` | Facebook: đăng nhập, quét Page, đăng bài / Reel qua Business Suite, tìm link bài |
| `teletofb/tg.py` | Bot API: nhận tin, tải file, trả lời |
| `teletofb/bigfile.py` | Tải file > 20 MB qua MTProto (pyrofork) bằng token bot |
| `teletofb/tgapi.py` | Lấy API ID / Hash từ my.telegram.org |
| `teletofb/worker.py` | Các luồng chạy nền (bot, đăng bài, thông báo) |
| `teletofb/store.py` | SQLite |
| `teletofb/web.py`, `static/index.html` | Giao diện |
| `installer/` | Tạo `teletofb-setup.exe` (IExpress có sẵn trong Windows) |

`data/` chứa token bot, API Hash, phiên đăng nhập và hồ sơ trình duyệt — không bao giờ đưa lên git (`.gitignore`).
