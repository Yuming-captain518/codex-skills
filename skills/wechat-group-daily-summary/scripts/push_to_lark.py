#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
飞书推送封装 - 通过 lark-cli 把文件/图片/文本推送给本人

用法:
  # 推送文件
  python push_to_lark.py file --path <文件路径> [--config ~/.weflow-daily/config.json]

  # 推送图片
  python push_to_lark.py image --path <图片路径> [--config ~/.weflow-daily/config.json]

  # 推送 Markdown 文本
  python push_to_lark.py markdown --text "## 标题\n内容"

  # 推送完整报告（文件 + 图片 + 说明，一条龙）
  python push_to_lark.py report --html <report.html> [--png <report.png>] [--config ~/.weflow-daily/config.json]

依赖:
  - lark-cli 已安装并绑定飞书应用（npm install -g lark-cli）
  - config.json 中的 lark.open_id 已配置

跨平台：Windows / macOS / Linux。
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

DEFAULT_CONFIG_PATH = os.path.expanduser("~/.weflow-daily/config.json")


def make_idempotency_key(kind, path=None, text=None):
    """为同一内容生成稳定键，超时重试不会重复发送。"""
    digest = hashlib.sha256()
    if path:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                digest.update(chunk)
    else:
        digest.update((text or "").encode("utf-8"))
    return f"wechat-daily-{kind}-{digest.hexdigest()[:32]}"


def load_config(config_path=None):
    """加载配置文件。"""
    path = config_path or DEFAULT_CONFIG_PATH
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def check_lark_cli(cli_path="lark-cli"):
    """检测 lark-cli 是否可用。"""
    try:
        result = subprocess.run(
            [cli_path, "whoami"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10
        )
        return result.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def send_file(file_path, open_id, use_bot=True, cli_path="lark-cli"):
    """发送文件消息。file_path 必须是 cwd 相对路径（lark-cli 限制）。"""
    file_dir = os.path.dirname(os.path.abspath(file_path))
    file_name = os.path.basename(file_path)
    if not os.path.exists(file_path):
        print(f"[ERROR] 文件不存在: {file_path}")
        return False

    cmd = [cli_path, "im", "+messages-send"]
    cmd.extend(["--as", "bot" if use_bot else "user", "--user-id", open_id,
                "--file", file_name, "--idempotency-key", make_idempotency_key("file", file_path)])

    print(f"[*] 发送文件: {file_name} → {open_id[:16]}...")
    try:
        result = subprocess.run(cmd, cwd=file_dir, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        if result.returncode == 0:
            try:
                resp = json.loads(result.stdout)
                if resp.get("ok"):
                    print(f"[OK] 文件已发送。message_id={resp.get('data',{}).get('message_id','?')}")
                    return True
                else:
                    print(f"[ERROR] 发送失败: {resp.get('error', {}).get('message', '未知错误')}")
                    return False
            except json.JSONDecodeError:
                print(f"[OK] 文件已发送（无 JSON 响应）")
                return True
        else:
            print(f"[ERROR] 命令失败: {result.stderr}")
            return False
    except subprocess.TimeoutExpired:
        print("[ERROR] 发送超时（120s）")
        return False


def send_image(image_path, open_id, use_bot=True, cli_path="lark-cli"):
    """发送图片消息。"""
    file_dir = os.path.dirname(os.path.abspath(image_path))
    file_name = os.path.basename(image_path)
    if not os.path.exists(image_path):
        print(f"[ERROR] 图片不存在: {image_path}")
        return False

    cmd = [cli_path, "im", "+messages-send"]
    cmd.extend(["--as", "bot" if use_bot else "user", "--user-id", open_id,
                "--image", file_name, "--idempotency-key", make_idempotency_key("image", image_path)])

    print(f"[*] 发送图片: {file_name}")
    try:
        result = subprocess.run(cmd, cwd=file_dir, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        if result.returncode == 0:
            try:
                resp = json.loads(result.stdout)
                if resp.get("ok"):
                    print(f"[OK] 图片已发送。message_id={resp.get('data',{}).get('message_id','?')}")
                    return True
                else:
                    print(f"[ERROR] 发送失败: {resp.get('error', {}).get('message', '未知错误')}")
                    return False
            except json.JSONDecodeError:
                return True
        if result.stderr:
            print(f"[ERROR] 图片发送失败: {result.stderr.strip()}")
        return False
    except subprocess.TimeoutExpired:
        print("[ERROR] 发送超时")
        return False


def send_markdown(text, open_id, use_bot=True, cli_path="lark-cli"):
    """发送 Markdown 富文本消息。"""
    cmd = [cli_path, "im", "+messages-send"]
    cmd.extend(["--as", "bot" if use_bot else "user", "--user-id", open_id,
                "--markdown", text, "--idempotency-key", make_idempotency_key("markdown", text=text)])

    print(f"[*] 发送 Markdown 消息 ({len(text)} 字符)")
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        if result.returncode == 0:
            try:
                resp = json.loads(result.stdout)
                if resp.get("ok"):
                    print(f"[OK] Markdown 已发送。message_id={resp.get('data',{}).get('message_id','?')}")
                    return True
                else:
                    print(f"[ERROR] 发送失败: {resp.get('error', {}).get('message', '未知错误')}")
                    if "scope" in str(resp.get("error", {})):
                        print("\n[提示] 缺少 IM 权限。请运行:")
                        print('  lark-cli auth login --scope "im:message.send_as_user im:message"')
                    return False
            except json.JSONDecodeError:
                return True
        return False
    except subprocess.TimeoutExpired:
        return False


def push_report(html_path, png_path=None, config=None):
    """推送完整报告：图片（如有）→ HTML 文件 → Markdown 说明。"""
    if not config:
        print("[ERROR] 无配置文件，无法推送")
        return False

    lark_cfg = config.get("lark", {})
    if not lark_cfg.get("enabled", False):
        print("[*] 飞书推送未启用，跳过")
        return True

    open_id = lark_cfg.get("open_id", "")
    use_bot = lark_cfg.get("use_bot", True)
    cli_path = lark_cfg.get("cli_path", "lark-cli")

    if not open_id or open_id.startswith("<"):
        print("[ERROR] lark.open_id 未配置。请在 config.json 中填写你的飞书 open_id")
        return False

    if not check_lark_cli(cli_path):
        print(f"[ERROR] lark-cli 不可用: {cli_path}")
        print("  请安装: npm install -g lark-cli")
        return False

    # 1. 发图片（如果存在且配置了 image）
    results = []
    if png_path and os.path.exists(png_path):
        image_ok = send_image(png_path, open_id, use_bot, cli_path)
        if not image_ok:
            print("[WARN] 图片消息发送失败，改为以 PNG 文件发送")
            image_ok = send_file(png_path, open_id, use_bot, cli_path)
        results.append(image_ok)

    # 2. 发 HTML 文件
    results.append(send_file(html_path, open_id, use_bot, cli_path))

    # 3. 发 Markdown 说明
    base_name = os.path.basename(html_path)
    size_kb = os.path.getsize(html_path) / 1024
    md = f"""## 📊 微信群聊总结报告

**文件**: `{base_name}` ({size_kb:.0f} KB)
{"**长图**: 已随附 PNG，可直接预览" if png_path else "**使用**: 下载 HTML 后用浏览器打开"}

报告由 `wechat-group-daily-summary` skill 自动生成。
"""
    results.append(send_markdown(md, open_id, use_bot, cli_path))
    return all(results)


def main():
    parser = argparse.ArgumentParser(description="飞书推送工具")
    parser.add_argument("--config", default=None, help="config.json 路径")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_file = sub.add_parser("file", help="推送文件")
    p_file.add_argument("--path", required=True)

    p_img = sub.add_parser("image", help="推送图片")
    p_img.add_argument("--path", required=True)

    p_md = sub.add_parser("markdown", help="推送 Markdown")
    p_md.add_argument("--text", required=True)

    p_report = sub.add_parser("report", help="推送完整报告（图片+文件+说明）")
    p_report.add_argument("--html", required=True)
    p_report.add_argument("--png", default=None)

    args = parser.parse_args()
    config = load_config(args.config)

    if args.cmd in ("file", "image") and not config:
        print("[ERROR] 需要 config.json 中的 lark.open_id")
        sys.exit(1)

    if args.cmd == "file":
        lark = config.get("lark", {})
        ok = send_file(args.path, lark["open_id"], lark.get("use_bot", True), lark.get("cli_path", "lark-cli"))
    elif args.cmd == "image":
        lark = config.get("lark", {})
        ok = send_image(args.path, lark["open_id"], lark.get("use_bot", True), lark.get("cli_path", "lark-cli"))
    elif args.cmd == "markdown":
        lark = config.get("lark", {})
        ok = send_markdown(args.text, lark["open_id"], lark.get("use_bot", True), lark.get("cli_path", "lark-cli"))
    elif args.cmd == "report":
        ok = push_report(args.html, args.png, config)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
