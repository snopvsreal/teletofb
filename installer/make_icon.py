"""Vẽ icon app teletofb (cùng hình logo trong giao diện: máy bay giấy trắng trên nền xanh thương hiệu #0f766e).
Ra teletofb/static/icon.ico (16 → 256 px, cho cửa sổ / taskbar / lối tắt) và icon.png (256 px, cho khay + favicon).
Chạy lại khi đổi logo:  .venv\\Scripts\\python.exe installer\\make_icon.py"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

OUT = Path(__file__).resolve().parent.parent / "teletofb" / "static"
S = 1024                    # vẽ to rồi thu nhỏ cho mịn
TOP, BOTTOM = (20, 139, 128), (11, 95, 88)       # #148b80 -> #0b5f58 (quanh #0f766e)
# máy bay giấy, cùng đường vẽ với logo SVG 24×24 trong index.html: M5 11.5 19 5.5l-3 13-4.5-4-2.5 2.5.5-4z
PLANE = [(5, 11.5), (19, 5.5), (16, 18.5), (11.5, 14.5), (9, 17), (9.5, 13)]
FOLD = [(9.5, 13), (19, 5.5), (11.5, 14.5)]        # mặt gấp phía dưới (tối hơn một chút) cho có khối


def draw(size: int) -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    # nền: ô vuông bo góc, chuyển màu nhẹ từ trên xuống
    grad = Image.new("RGBA", (S, S))
    gd = ImageDraw.Draw(grad)
    for y in range(S):
        t = y / (S - 1)
        gd.line([(0, y), (S, y)], fill=tuple(round(a + (b - a) * t) for a, b in zip(TOP, BOTTOM)) + (255,))
    pad = round(S * (0.06 if size >= 32 else 0.02))   # icon nhỏ: lấp gần kín ô cho rõ
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((pad, pad, S - pad, S - pad), radius=round(S * 0.22), fill=255)
    img.paste(grad, (0, 0), mask)

    def pts(poly, scale, ox, oy):
        return [(ox + x * scale, oy + y * scale) for x, y in poly]
    scale = S * 0.86 / 24                              # logo chiếm ~86% ô
    ox = oy = (S - 24 * scale) / 2 + S * 0.004
    # bóng đổ mềm dưới máy bay (chỉ ở cỡ lớn, cỡ nhỏ làm nhoè)
    if size >= 48:
        sh = Image.new("L", (S, S), 0)
        ImageDraw.Draw(sh).polygon(pts(PLANE, scale, ox + S * 0.012, oy + S * 0.022), fill=90)
        sh = sh.filter(ImageFilter.GaussianBlur(S * 0.02))
        shadow = Image.new("RGBA", (S, S), (4, 40, 36, 255))
        img.paste(shadow, (0, 0), Image.composite(sh, Image.new("L", (S, S), 0), mask))
    d = ImageDraw.Draw(img)
    d.polygon(pts(PLANE, scale, ox, oy), fill=(255, 255, 255, 255))
    if size >= 32:
        d.polygon(pts(FOLD, scale, ox, oy), fill=(214, 236, 232, 255))
    return img.resize((size, size), Image.LANCZOS)


def main():
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    imgs = [draw(n) for n in sizes]
    big = imgs[-1]
    big.save(OUT / "icon.ico", sizes=[(n, n) for n in sizes], append_images=imgs[:-1])
    big.save(OUT / "icon.png")
    print("OK", OUT / "icon.ico", OUT / "icon.png")


if __name__ == "__main__":
    main()
