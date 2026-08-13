#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
HTML → PNG 长图渲染（用 Playwright headless）

用法:
  python render_image.py --html <report.html> --png <output.png> [--width 1200]

依赖:
  pip install playwright
  playwright install chromium

跨平台：Windows / macOS / Linux 均可。
"""
import argparse
import io
import os
import sys
import json
import subprocess
from pathlib import Path

MAX_SINGLE_SHOT_HEIGHT = 12000
SCREENSHOT_CHUNK_HEIGHT = 8000


def check_playwright():
    """检测 Playwright 是否安装。"""
    try:
        import playwright
        return True
    except ImportError:
        return False


def install_playwright():
    """提示安装 Playwright。"""
    print("[!] Playwright 未安装。正在自动安装...")
    print("    运行: pip install playwright")
    try:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "playwright"])
        edge = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
        if not (sys.platform == "win32" and edge.exists()):
            print("[OK] Playwright 已安装。正在安装 Chromium 浏览器...")
            subprocess.check_call([sys.executable, "-m", "playwright", "install", "chromium"])
            print("[OK] Chromium 已安装。")
        else:
            print("[OK] Playwright 已安装，将使用系统 Edge。")
        return True
    except subprocess.CalledProcessError as e:
        print(f"[ERROR] 安装失败: {e}")
        print(f"\n请手动运行:")
        print(f"  pip install playwright")
        print(f"  playwright install chromium")
        return False


async def render_html_to_png(html_path, png_path, width=1200):
    """用 Playwright 把 HTML 渲染成全页 PNG。"""
    from playwright.async_api import async_playwright

    # 跨平台 file:// URL
    html_abs = os.path.abspath(html_path)
    if sys.platform == "win32":
        file_url = f"file:///{html_abs.replace(os.sep, '/')}"
    else:
        file_url = f"file://{html_abs}"

    async with async_playwright() as p:
        try:
            if sys.platform == "win32":
                browser = await p.chromium.launch(channel="msedge", headless=True)
            else:
                browser = await p.chromium.launch(headless=True)
        except Exception:
            browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            viewport={"width": width, "height": 800},
            # Chromium/Edge 的超长页面在 2x DPI 下可能超过位图高度上限，
            # 导致 full_page 截图从中段开始重复拼接。报告本身已按 1200px
            # 宽度排版，1x 可保持可读性并稳定渲染周末长报告。
            device_scale_factor=1,
        )
        page = await context.new_page()
        await page.goto(file_url, wait_until="networkidle")
        # 等待字体加载
        await page.evaluate("document.fonts.ready")
        # 额外等待 500ms 确保渲染完成
        await page.wait_for_timeout(500)
        full_height = int(await page.evaluate(
            "Math.max(document.body.scrollHeight, document.documentElement.scrollHeight)"
        ))
        if full_height <= MAX_SINGLE_SHOT_HEIGHT:
            await page.screenshot(path=png_path, full_page=True, type="png")
        else:
            # Edge/Chromium 在超长页面上偶尔会把中段重复拼进 full_page
            # 截图。改为按文档坐标分段截图，再用 Pillow 无重叠拼接。
            from PIL import Image
            await page.add_style_tag(content=".sidebar{position:absolute!important;}")
            segments = []
            for y in range(0, full_height, SCREENSHOT_CHUNK_HEIGHT):
                height = min(SCREENSHOT_CHUNK_HEIGHT, full_height - y)
                await page.set_viewport_size({"width": width, "height": height})
                await page.evaluate("y => window.scrollTo(0, y)", y)
                await page.wait_for_timeout(50)
                png_bytes = await page.screenshot(type="png")
                with Image.open(io.BytesIO(png_bytes)) as image:
                    segments.append(image.convert("RGB"))
            stitched = Image.new("RGB", (width, full_height), "white")
            y = 0
            for segment in segments:
                stitched.paste(segment, (0, y))
                y += segment.height
            stitched.save(png_path, format="PNG", optimize=True)
        await browser.close()


def render(html_path, png_path, width=1200, auto_install=True):
    """主入口。返回 True 成功，False 失败。"""
    if not os.path.exists(html_path):
        print(f"[ERROR] HTML 文件不存在: {html_path}")
        return False

    if not check_playwright():
        if auto_install:
            if not install_playwright():
                return False
        else:
            print("[ERROR] Playwright 未安装。请运行: pip install playwright && playwright install chromium")
            return False

    import asyncio
    print(f"[*] 渲染中: {html_path} → {png_path} (width={width})")
    try:
        asyncio.run(render_html_to_png(html_path, png_path, width))
        size_kb = os.path.getsize(png_path) / 1024
        print(f"[OK] PNG 已生成: {png_path} ({size_kb:.0f} KB)")
        return True
    except Exception as e:
        print(f"[ERROR] 渲染失败: {e}")
        return False


def main():
    parser = argparse.ArgumentParser(description="HTML → PNG 长图渲染")
    parser.add_argument("--html", required=True, help="HTML 文件路径")
    parser.add_argument("--png", required=True, help="输出 PNG 路径")
    parser.add_argument("--width", type=int, default=1200, help="渲染宽度（像素，默认 1200）")
    parser.add_argument("--config", default=None, help="config.json 路径（读 image 配置）")
    parser.add_argument("--no-auto-install", action="store_true", help="Playwright 未装时不自动安装")
    args = parser.parse_args()

    width = args.width
    if args.config:
        config_path = os.path.expanduser(args.config)
        if os.path.exists(config_path):
            with open(config_path, encoding="utf-8") as f:
                cfg = json.load(f)
            img_cfg = cfg.get("image", {})
            width = img_cfg.get("viewport_width", width)

    success = render(args.html, args.png, width, auto_install=not args.no_auto_install)
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
