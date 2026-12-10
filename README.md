# teletofb — Telegram bot → Fanpage Facebook

Lấy bài (chữ, ảnh, album, video) mà **bot Telegram** của bạn nhận được — trong chat riêng, nhóm hoặc kênh — và đăng
lên **Fanpage Facebook** bạn chọn. Facebook chạy trong **trình duyệt vân tay ShardX** (mỗi tài khoản 1 hồ sơ riêng:
dấu vân tay cố định + cookie + proxy tuỳ chọn). Tool chạy độc lập: Python riêng (`.venv`), nhân ShardX riêng
(`data/shardx`), dữ liệu riêng (`data/`).

## Cài và chạy

**Cách 1 — bản cài đặt:** chạy `teletofb-setup.exe` (mục Releases). Tool cài vào
`%LOCALAPPDATA%\teletofb`, tạo lối tắt ở Desktop và Start Menu. Lần cài đầu cần mạng (tải Python + thư viện).

**Cách 2 — từ mã nguồn:**

1. `setup.bat` — cài môi trường Python riêng bằng [uv](https://docs.astral.sh/uv/) + tải trình duyệt ShardX (~200 MB, kiểm SHA256).
2. `run.bat` — mở app. `run.bat console` = kèm cửa sổ log.

## Dùng

Lần đầu mở, tab **Bài viết** hiện danh sách **Bắt đầu** (4 bước, bấm *Làm bước này* là tới đúng chỗ):

1. **Kết nối › Facebook**: bấm thêm tài khoản → tự đăng nhập Facebook trong cửa sổ ShardX (tool không đọc mật
   khẩu) → tool tự tìm các Fanpage bạn quản lý rồi đóng cửa sổ.
2. **Kết nối › Bot Telegram**: dán token bot (từ @BotFather) → Thêm bot (Enter cũng được).
3. Ngay trong thẻ bot: tick **Page** bài của bot sẽ đăng lên; mục *Nhóm / kênh nguồn* cho lọc nhóm và cho biết bot
   có đọc được mọi tin không (admin / đã tắt privacy).
4. Thêm bot làm quản trị viên nhóm / kênh nguồn (hoặc nhắn thẳng cho bot). Bài vào **Chờ duyệt** → sửa chữ →
   **Thử (không đăng)** → **Đăng**. Hoặc bật *Tự động đăng bài mới* trong Cài đặt.

Bot trả lời ngay dưới tin gốc: 📥 đã nhận, ✅ đã đăng (kèm link), ❌ lỗi.

### Cài đặt đáng chú ý

- **Gộp tin liên tiếp**: các tin của cùng người gửi trong N giây (mặc định 60) thành 1 bài — ảnh 1 tin, chữ 1 tin
  vẫn ra 1 bài Facebook. Album luôn gộp.
- **Bài có video: đăng thành Reel**: bài có 1 video (+ tối đa 1 ảnh) đăng thành Reel, ảnh làm ảnh bìa.
- **Tải video > 20 MB** (tab Kết nối): Bot API chỉ cho tải ≤ 20 MB. Bấm *Lấy tự động* → nhập số điện thoại
  Telegram → nhập mã Telegram gửi về app → tool tự đăng nhập my.telegram.org, tạo app nếu chưa có, lưu API ID / Hash
  (không mở trình duyệt). Phiên được nhớ: lần sau *Lấy lại mã* không cần nhập mã. Có mã xong, các bài đang kẹt vì
  video lớn tự tải lại (và tự vào hàng đăng nếu bật Tự động đăng). Dự phòng: mở my.telegram.org trong trình duyệt,
  hoặc nhập tay.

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
| `teletofb/tgapi.py` | Lấy API ID / Hash từ my.telegram.org (HTTP: số điện thoại + mã; dự phòng: trình duyệt) |
| `teletofb/worker.py` | Các luồng chạy nền (bot, đăng bài, thông báo) |
| `teletofb/store.py` | SQLite |
| `teletofb/web.py`, `static/index.html` | Giao diện |
| `installer/` | Tạo `teletofb-setup.exe` (IExpress có sẵn trong Windows) |

`data/` chứa token bot, API Hash, phiên đăng nhập và hồ sơ trình duyệt — không bao giờ đưa lên git (`.gitignore`).
