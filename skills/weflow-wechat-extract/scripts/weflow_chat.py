#!/usr/bin/env python3
"""Local WeFlow chat API client. Standard library only."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


CONFIG_PATH = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Codex" / "weflow-chat" / "config.json"


def fail(message: str, code: int = 1) -> None:
    print(json.dumps({"success": False, "error": message}, ensure_ascii=False, indent=2), file=sys.stderr)
    raise SystemExit(code)


def load_config() -> dict[str, str]:
    if not CONFIG_PATH.exists():
        fail(f"配置不存在，请先运行 config 命令：{CONFIG_PATH}")
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"无法读取配置：{exc}")
    if not data.get("base_url") or not data.get("token"):
        fail("配置缺少 base_url 或 token")
    return data


def save_config(base_url: str, token: str) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(
        json.dumps({"base_url": base_url.rstrip("/"), "token": token}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    try:
        os.chmod(CONFIG_PATH, 0o600)
    except OSError:
        pass


def api_get(path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = load_config()
    url = f"{cfg['base_url']}/api/v1/{path.lstrip('/')}"
    if params:
        url += "?" + urlencode({k: v for k, v in params.items() if v is not None})
    request = Request(url, headers={"Authorization": f"Bearer {cfg['token']}", "Accept": "application/json"})
    try:
        with urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        if exc.code in (401, 403):
            fail("WeFlow 鉴权失败，请重新生成 Token 并运行 config 命令", 2)
        detail = exc.read().decode("utf-8", errors="replace")
        fail(f"WeFlow HTTP {exc.code}: {detail[:500]}", 2)
    except URLError as exc:
        fail(f"无法连接 WeFlow：{exc.reason}。请确认 WeFlow 已启动且 API 服务已开启", 2)
    except json.JSONDecodeError:
        fail("WeFlow 返回的不是有效 JSON", 2)


def emit(data: Any, output: str | None = None) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2)
    if output:
        path = Path(output).expanduser().resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")
        print(json.dumps({"success": True, "output": str(path), "count": data.get("count") if isinstance(data, dict) else None}, ensure_ascii=False, indent=2))
    else:
        print(text)


def parse_time(value: str | None, *, end: bool = False) -> int | None:
    if not value:
        return None
    normalized = value.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        fail(f"无效时间：{value}，请使用 YYYY-MM-DD 或 ISO 8601")
    if len(normalized) == 10 and end:
        dt = dt.replace(hour=23, minute=59, second=59)
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return int(dt.timestamp())


def local_time(timestamp: Any) -> str | None:
    try:
        return datetime.fromtimestamp(int(timestamp), tz=timezone.utc).astimezone().isoformat(timespec="seconds")
    except (TypeError, ValueError, OSError):
        return None


def searchable(contact: dict[str, Any]) -> str:
    fields = ("displayName", "remark", "nickname", "alias", "username", "groupName")
    return "\n".join(str(contact.get(k, "")) for k in fields).casefold()


def find_contacts(query: str, limit: int = 2000) -> list[dict[str, Any]]:
    contacts = api_get("contacts", {"limit": limit}).get("contacts", [])
    needle = query.casefold().strip()
    matches = [c for c in contacts if needle in searchable(c)]
    exact = [c for c in matches if any(str(c.get(k, "")).casefold() == needle for k in ("displayName", "remark", "nickname", "alias", "username", "groupName"))]
    return exact or matches


def resolve_target(target: str) -> dict[str, Any]:
    matches = find_contacts(target)
    if not matches:
        fail(f"未找到联系人或群聊：{target}")
    if len(matches) > 1:
        compact = [{k: c.get(k) for k in ("username", "displayName", "remark", "nickname", "type") if c.get(k)} for c in matches[:20]]
        fail("匹配到多个目标，请改用更精确名称或 --talker。候选：" + json.dumps(compact, ensure_ascii=False))
    return matches[0]


def fetch_messages(talker: str, maximum: int, since: int | None, until: int | None) -> list[dict[str, Any]]:
    page_size = min(500, maximum)
    offset = 0
    collected: list[dict[str, Any]] = []
    while len(collected) < maximum:
        data = api_get("messages", {"talker": talker, "limit": page_size, "offset": offset})
        batch = data.get("messages", [])
        if not batch:
            break
        for message in batch:
            ts = int(message.get("createTime") or 0)
            if (since is None or ts >= since) and (until is None or ts <= until):
                item = dict(message)
                item["createTimeLocal"] = local_time(ts)
                collected.append(item)
                if len(collected) >= maximum:
                    break
        oldest = min((int(m.get("createTime") or 0) for m in batch), default=0)
        if since is not None and oldest and oldest < since:
            break
        if not data.get("hasMore") or len(batch) < page_size:
            break
        offset += len(batch)
    unique: dict[str, dict[str, Any]] = {}
    for message in collected:
        key = f"{message.get('localId', '')}:{message.get('serverId', '')}"
        unique[key] = message
    return sorted(unique.values(), key=lambda m: int(m.get("createTime") or 0))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="读取本机 WeFlow 微信聊天数据")
    sub = parser.add_subparsers(dest="command", required=True)

    config = sub.add_parser("config", help="保存或查看本机连接配置")
    config.add_argument("--base-url", default="http://127.0.0.1:5031")
    config.add_argument("--token")
    config.add_argument("--show", action="store_true")

    sub.add_parser("health", help="检查 WeFlow API")

    contacts = sub.add_parser("contacts", help="搜索联系人、群聊或公众号")
    contacts.add_argument("--query", default="")
    contacts.add_argument("--limit", type=int, default=2000)

    sessions = sub.add_parser("sessions", help="列出最近会话")
    sessions.add_argument("--query", default="")
    sessions.add_argument("--limit", type=int, default=2000)

    messages = sub.add_parser("messages", help="按 talker ID 读取单页消息")
    messages.add_argument("--talker", required=True)
    messages.add_argument("--limit", type=int, default=100)
    messages.add_argument("--offset", type=int, default=0)
    messages.add_argument("--output")

    pull = sub.add_parser("pull", help="拉取并导出一个会话的消息")
    target = pull.add_mutually_exclusive_group(required=True)
    target.add_argument("--target", help="联系人、群聊或公众号名称")
    target.add_argument("--talker", help="wxid、群聊 ID 或公众号 ID")
    pull.add_argument("--max", type=int, default=5000)
    pull.add_argument("--since")
    pull.add_argument("--until")
    pull.add_argument("--output")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    if args.command == "config":
        if args.show:
            cfg = load_config()
            emit({"success": True, "base_url": cfg["base_url"], "config_path": str(CONFIG_PATH), "token_configured": bool(cfg.get("token"))})
        elif args.token:
            save_config(args.base_url, args.token)
            emit({"success": True, "base_url": args.base_url.rstrip("/"), "config_path": str(CONFIG_PATH), "token_configured": True})
        else:
            fail("请提供 --token，或使用 --show")
    elif args.command == "health":
        emit(api_get("health"))
    elif args.command == "contacts":
        matches = find_contacts(args.query, args.limit) if args.query else api_get("contacts", {"limit": args.limit}).get("contacts", [])
        emit({"success": True, "count": len(matches), "contacts": matches})
    elif args.command == "sessions":
        rows = api_get("sessions", {"limit": args.limit}).get("sessions", [])
        if args.query:
            needle = args.query.casefold()
            rows = [row for row in rows if needle in searchable(row)]
        emit({"success": True, "count": len(rows), "sessions": rows})
    elif args.command == "messages":
        data = api_get("messages", {"talker": args.talker, "limit": min(args.limit, 500), "offset": args.offset})
        for item in data.get("messages", []):
            item["createTimeLocal"] = local_time(item.get("createTime"))
        emit(data, args.output)
    elif args.command == "pull":
        if args.max <= 0:
            fail("--max 必须大于 0")
        contact = resolve_target(args.target) if args.target else None
        talker = args.talker or str(contact.get("username"))
        messages = fetch_messages(talker, args.max, parse_time(args.since), parse_time(args.until, end=True))
        emit({"success": True, "talker": talker, "target": contact, "count": len(messages), "messages": messages}, args.output)


if __name__ == "__main__":
    main()
