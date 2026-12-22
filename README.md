# teletofb — Telegram bot → Facebook (trang cá nhân + Fanpage)

Lấy bài (chữ, ảnh, album, video) mà **bot Telegram** của bạn nhận được — trong chat riêng, nhóm hoặc kênh — và đăng
lên **trang cá nhân** của tài khoản Facebook và / hoặc các **Fanpage** bạn chọn. Facebook chạy trong **trình duyệt vân tay ShardX** (mỗi tài khoản 1 hồ sơ riêng:
dấu vân tay cố định + cookie + proxy tuỳ chọn). Tool chạy độc lập: Python riêng (`.venv`), nhân ShardX riêng
(`data/shardx`), dữ liệu riêng (`data/`).

## Cài và chạy

**Cách 1 — bản cài đặt:** chạy `teletofb-setup.exe` (mục Releases). Tool cài vào
`%LOCALAPPDATA%\teletofb`, tạo lối tắt ở Desktop và Start Menu. Lần cài đầu cần mạng (tải Python + thư viện).

**Cập nhật ngay trong app** (từ 0.4.1): tool tự hỏi bản mới trên GitHub khi mở và 6 giờ / lần; có bản mới thì thanh
trạng thái hiện *Có bản x.y.z* và mục **Cài đặt › Cập nhật** có nút *Cập nhật lên x.y.z*. Tool tải bộ cài, kiểm tra
SHA256 rồi chạy: app tắt một lát rồi tự mở lại, dữ liệu (`data\`) giữ nguyên. Đang đăng dở một bài thì chờ xong mới
cập nhật. Bản chạy từ mã nguồn chỉ báo có bản mới, không tự cập nhật.

**Cách 2 — từ mã nguồn:**

1. `setup.bat` — cài môi trường Python riêng bằng [uv](https://docs.astral.sh/uv/) + tải trình duyệt ShardX (~200 MB, kiểm SHA256).
2. `run.bat` — mở app. `run.bat console` = kèm cửa sổ log.

## Dùng

Lần đầu mở, **Trang chủ** hiện danh sách **Bắt đầu** (4 bước, bấm *Làm bước này* là tới đúng chỗ):

1. **Kết nối › Facebook**: bấm thêm tài khoản → tự đăng nhập Facebook trong cửa sổ ShardX (tool không đọc mật
   khẩu) → tool tự thêm **trang cá nhân** của tài khoản và tìm các Fanpage bạn quản lý rồi đóng cửa sổ.
2. **Kết nối › Bot Telegram**: dán token bot (từ @BotFather) → Thêm bot (Enter cũng được).
3. Ngay trong thẻ bot: tick **nơi đăng** (trang cá nhân / Page) bài của bot sẽ lên; mục *Nhóm / kênh nguồn* cho lọc nhóm và cho biết bot
   có đọc được mọi tin không (admin / đã tắt privacy).
4. Thêm bot làm quản trị viên nhóm / kênh nguồn (hoặc nhắn thẳng cho bot). Cài mới thì bài mới mặc định **tự đăng**; máy cập nhật từ bản cũ giữ như trước (tắt *Tự động đăng bài mới* trong Cài đặt
   nếu muốn duyệt từng bài: bài vào **Chờ duyệt** → sửa chữ → **Thử (không đăng)** → **Đăng**).

**Lấy tin do bot khác gửi trong nhóm**: Telegram mặc định không giao tin của bot cho bot khác. Mở @BotFather, chọn bot
của teletofb, bật *Bot-to-Bot Communication Mode*; bot cũng phải là quản trị viên nhóm (hoặc đã tắt privacy). teletofb
bỏ qua tin của các bot đã thêm vào chính nó, và không trả lời bài do bot khác gửi (tránh 2 bot đáp nhau vô tận).

Bot trả lời ngay dưới tin gốc: 📥 đã nhận, ✅ đã đăng (kèm link), ❌ lỗi.

**Hôm nay** (giao diện giống dytool): lời chào + số bài chờ duyệt, khối *Cần bạn xử lý* (mỗi việc kèm nút sửa), dải
số liệu chờ duyệt / cần kiểm tra / đang chờ đăng / đã đăng hôm nay / lỗi (bấm để mở đúng danh sách), lưới bài chờ
duyệt có ảnh với nút *Đăng* / *Bỏ qua*, dòng thời gian hoạt động gần đây kèm link bài, danh sách nơi đăng và công tắc
*Tự động đăng* / từng bot. Thẻ cuối menu trái cho biết tool đang chạy hay cần xử lý; thanh trên có nút thu menu và
‹ › (Alt+← / Alt+→).

### Cài đặt đáng chú ý

- **Gộp tin liên tiếp**: các tin của cùng người gửi trong N giây (mặc định 60) thành 1 bài — ảnh 1 tin, chữ 1 tin
  vẫn ra 1 bài Facebook. Album luôn gộp.
- **Bài có video: đăng thành Reel** (chỉ Fanpage): bài có 1 video (+ tối đa 1 ảnh) đăng thành Reel, ảnh làm ảnh bìa.
  Trang cá nhân luôn đăng như bài viết thường (ảnh + video chung 1 bài), quyền xem = mặc định của tài khoản.
- **Tải video > 20 MB** (tab Kết nối): Bot API chỉ cho tải ≤ 20 MB. Bấm *Lấy tự động* → nhập số điện thoại
  Telegram → nhập mã Telegram gửi về app → tool tự đăng nhập my.telegram.org, tạo app nếu chưa có, lưu API ID / Hash
  (không mở trình duyệt). Phiên được nhớ: lần sau *Lấy lại mã* không cần nhập mã. Có mã xong, các bài đang kẹt vì
  video lớn tự tải lại (và tự vào hàng đăng nếu bật Tự động đăng). Dự phòng: mở my.telegram.org trong trình duyệt,
  hoặc nhập tay.
- **Chạy nền** (Cài đặt): đóng cửa sổ chỉ thu teletofb xuống khay (góc phải taskbar), tool vẫn nhận / đăng bài;
  tắt hẳn: chuột phải biểu tượng › *Thoát hẳn*. *Tự chạy khi bật máy*: thêm `teletofb.vbs` vào thư mục Startup
  của Windows (bỏ tick là xoá).
- **Cảnh báo qua Telegram** (Cài đặt): nhắn `/start` cho bot từ Telegram của bạn rồi chọn chat đó. Tool báo khi
  Facebook hết phiên / bắt xác minh, bot không nhận bài > 5 phút, bài không chắc đã lên, bài lỗi sau khi tự thử lại,
  hàng đăng kẹt, ổ đĩa còn < 1 GB — và báo lại khi đã ổn. Mỗi chuyện chỉ báo 1 lần.

## Cách hoạt động

```
Bot Telegram (Bot API, mỗi bot 1 luồng) ─► data/teletofb.db (bài; ảnh/video tải về data/media)
                                                   │
Fanpage ◄── Business Suite › Tạo bài viết / Tạo thước phim ◄── hồ sơ ShardX của tài khoản Facebook
Trang cá nhân ◄── facebook.com › "Bạn đang nghĩ gì?" ◄────────────┘
```

- Mỗi bài × mỗi Page = 1 việc đăng; không tự đăng 1 bài 2 lần lên cùng Page.
- Lỗi **trước** khi bấm Đăng (mạng, trang chậm, nút chưa hiện): tự thử lại sau 1, 5, 15 phút rồi mới báo lỗi.
- Lỗi **sau** khi bấm Đăng, hoặc tool tắt giữa lúc đăng: bài thành *Cần kiểm tra* — tool tự dò bài trên Page
  15 phút (thấy bài **đăng sau lúc đó, trùng nội dung** là chuyển *Đã đăng*; bài chỉ có ảnh/video không có chữ thì
  không tự đoán), không bao giờ tự đăng lại; không thấy thì bạn bấm *Đã lên rồi* hoặc *Chưa lên — đăng lại*.
- Facebook hiện hộp nhắc *bật thông báo đẩy* che trang: tool tự bấm Đóng rồi đăng tiếp.
- Facebook hết phiên / bắt xác minh: bài của tài khoản đó **tạm dừng** (vẫn giữ trong hàng), đăng nhập lại là đăng
  tiếp.
- Đăng lần lượt, nghỉ giữa 2 lượt (mặc định 5 phút).
- An toàn: dừng nếu Business Suite chuyển sang Page khác / ô *Đăng lên* không đúng tên Page; trang cá nhân: dừng nếu
  hồ sơ đăng nhập tài khoản khác hoặc đang dùng Facebook với tư cách 1 Trang.
- Quyền riêng tư bài trang cá nhân (Cài đặt): giữ như Facebook đang chọn / Công khai / Bạn bè / Chỉ mình tôi. Chỉ đặt
  cho bài đó, không đổi mặc định của tài khoản; không đặt được thì dừng, không đăng.
- Ảnh chụp mỗi lượt đăng: `data/logs/`. Link bài video được tìm lại vài phút sau (Facebook xử lý video nền).

## Mã nguồn

| File | Việc |
|---|---|
| `teletofb/browsers.py` | Nhân ShardX: tải (kiểm SHA256), tạo / mở hồ sơ vân tay, gắn Playwright qua CDP |
| `teletofb/fb.py` | Facebook: đăng nhập, quét Page, đăng bài / Reel qua Business Suite, đăng lên trang cá nhân, tìm link bài |
| `teletofb/tg.py` | Bot API: nhận tin, tải file, trả lời |
| `teletofb/bigfile.py` | Tải file > 20 MB qua MTProto (pyrofork) bằng token bot |
| `teletofb/tgapi.py` | Lấy API ID / Hash từ my.telegram.org (HTTP: số điện thoại + mã; dự phòng: trình duyệt) |
| `teletofb/worker.py` | Các luồng chạy nền (bot, đăng bài, thông báo, cảnh báo) |
| `teletofb/desktop.py` | Biểu tượng khay hệ thống, tự chạy khi bật máy |
| `teletofb/store.py` | SQLite |
| `teletofb/web.py`, `static/index.html` | Giao diện |
| `installer/` | Tạo `teletofb-setup.exe` (IExpress có sẵn trong Windows) |

`data/` chứa token bot, API Hash, phiên đăng nhập và hồ sơ trình duyệt — không bao giờ đưa lên git (`.gitignore`).
