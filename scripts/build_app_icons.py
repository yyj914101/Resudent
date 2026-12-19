# -*- coding: utf-8 -*-
"""Patch 193E：把两张 2048x2048 原图（纯白底圆角方标）转换为透明多分辨率图标资源。

用法（应用根 Residenttext/cunwuguanli-main 下执行）：
    python scripts/build_app_icons.py

输入（原图，纯白背景）：
    static/img/favicon.png      服务端（政务深蓝）
    static/img/client_icon.png  客户端（科技青蓝）

输出：
    static/favicon.ico
    static/img/app_icon.ico
    static/img/app_icon.png     512x512 透明
    static/client_icon.ico
    static/img/client_icon.png  512x512 透明（覆盖原图）

算法：
  1. 从四角 BFS 泛洪，仅把与外部连通的白色（R,G,B >= 235）设为透明，图标内部纯白楼宇不受影响；
  2. 对与透明区相邻的 1px 浅色抗锯齿边缘做半透明柔边（按与白色的混合比例反推 alpha 并还原颜色）；
  3. 按非透明外接框居中裁切，四周保留 3% 透明边距并缩放到 512；
  4. 导出 7 档 Windows 标准 ICO 与 512 PNG。
"""
import os
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IMG_DIR = os.path.join(ROOT, "static", "img")
STATIC_DIR = os.path.join(ROOT, "static")

WHITE_THRESHOLD = 235
ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
PNG_SIZE = 512
MARGIN_RATIO = 0.03


def remove_white_background(img, threshold=WHITE_THRESHOLD):
    """从四角泛洪去白底，并对 1px 抗锯齿边缘做半透明柔边。返回新 RGBA 图像。"""
    img = img.convert("RGBA")
    width, height = img.size
    pixels = img.load()
    mask = bytearray(width * height)
    boundary = set()

    stack = [(0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1)]
    while stack:
        x, y = stack.pop()
        idx = y * width + x
        if mask[idx]:
            continue
        r, g, b, _a = pixels[x, y]
        if r < threshold or g < threshold or b < threshold:
            continue
        mask[idx] = 1
        if x > 0:
            stack.append((x - 1, y))
        if x + 1 < width:
            stack.append((x + 1, y))
        if y > 0:
            stack.append((x, y - 1))
        if y + 1 < height:
            stack.append((x, y + 1))
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if 0 <= nx < width and 0 <= ny < height:
                nidx = ny * width + nx
                if not mask[nidx]:
                    nr, ng, nb, _na = pixels[nx, ny]
                    if nr < threshold or ng < threshold or nb < threshold:
                        boundary.add((nx, ny))

    for y in range(height):
        row = y * width
        for x in range(width):
            if mask[row + x]:
                pixels[x, y] = (0, 0, 0, 0)

    for x, y in boundary:
        r, g, b, _a = pixels[x, y]
        lowest = min(r, g, b)
        if lowest >= threshold:
            continue
        # 边缘像素 = t*图标色 + (1-t)*白；取最低通道反推 t。
        t = (255.0 - lowest) / (255.0 - 30.0)
        if t <= 0.05:
            pixels[x, y] = (0, 0, 0, 0)
            continue
        t = min(t, 1.0)
        alpha = int(round(t * 255))

        def _unmix(channel):
            value = (channel - (1.0 - t) * 255.0) / t
            return max(0, min(255, int(round(value))))

        pixels[x, y] = (_unmix(r), _unmix(g), _unmix(b), alpha)

    return img


def crop_pad_resize(img, out_size=PNG_SIZE, margin=MARGIN_RATIO):
    """按非透明外接框居中裁切，四周留 margin 透明边距，再缩放到 out_size 正方形。"""
    bbox = img.getbbox()
    if not bbox:
        raise ValueError("icon image is fully transparent")
    cropped = img.crop(bbox)
    cw, ch = cropped.size
    side = max(cw, ch)
    canvas_side = int(round(side * (1.0 + 2.0 * margin)))
    canvas = Image.new("RGBA", (canvas_side, canvas_side), (0, 0, 0, 0))
    canvas.paste(cropped, ((canvas_side - cw) // 2, (canvas_side - ch) // 2))
    if canvas_side != out_size:
        canvas = canvas.resize((out_size, out_size), Image.LANCZOS)
    return canvas


def save_ico(img, path):
    img.save(path, format="ICO", sizes=ICO_SIZES)


def main():
    favicon_src = os.path.join(IMG_DIR, "favicon.png")
    client_src = os.path.join(IMG_DIR, "client_icon.png")
    # 先整体读入内存，避免 client_icon.png 作为输入与输出同路径时被提前覆盖。
    with Image.open(favicon_src) as f_src:
        favicon_img = f_src.convert("RGBA")
    with Image.open(client_src) as c_src:
        client_img = c_src.convert("RGBA")

    favicon_final = crop_pad_resize(remove_white_background(favicon_img))
    client_final = crop_pad_resize(remove_white_background(client_img))

    favicon_final.save(os.path.join(IMG_DIR, "app_icon.png"), format="PNG")
    save_ico(favicon_final, os.path.join(STATIC_DIR, "favicon.ico"))
    save_ico(favicon_final, os.path.join(IMG_DIR, "app_icon.ico"))

    client_final.save(os.path.join(IMG_DIR, "client_icon.png"), format="PNG")
    save_ico(client_final, os.path.join(STATIC_DIR, "client_icon.ico"))

    print("favicon.png -> static/favicon.ico, static/img/app_icon.ico, static/img/app_icon.png")
    print("client_icon.png -> static/client_icon.ico, static/img/client_icon.png")


if __name__ == "__main__":
    main()
