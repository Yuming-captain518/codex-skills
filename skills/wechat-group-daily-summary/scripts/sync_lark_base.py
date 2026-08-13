#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 topics.json.resources 幂等同步到飞书多维表格。

优化点：
- 一次云端筛选查完本批全部唯一键，不逐条查重。
- Windows 直接调用 lark-cli 的 Node 入口，避免 PowerShell 中文参数乱码。
- 新资源单次批量创建；默认跳过已存在记录，需要时用 --update-existing 更新。
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = SKILL_DIR / "lark_base_config.json"
WRITABLE_FIELDS = [
    "资源名称", "资源链接", "唯一键", "资源类型", "来源群", "分享时间", "分享人",
    "它是什么", "解决什么问题", "群友怎么用", "照着做", "门槛与费用",
    "注意事项", "群聊依据", "验证状态", "收录日报",
]


def fail(message, code=1):
    print(f"[ERROR] {message}", file=sys.stderr)
    raise SystemExit(code)


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def find_lark_launcher():
    """返回可由 subprocess 直接执行且不会损坏 Unicode argv 的命令前缀。"""
    if os.name == "nt":
        node = shutil.which("node.exe") or shutil.which("node")
        appdata = os.environ.get("APPDATA")
        if node and appdata:
            run_js = Path(appdata) / "npm" / "node_modules" / "@larksuite" / "cli" / "scripts" / "run.js"
            if run_js.exists():
                return [node, str(run_js)]
    direct = shutil.which("lark-cli")
    if direct:
        return [direct]
    fail("未找到 lark-cli。请先安装并完成飞书用户身份授权。")


class LarkCLI:
    def __init__(self, identity="user"):
        self.launcher = find_lark_launcher()
        self.identity = identity
        self.env = os.environ.copy()
        self.env["LARKSUITE_CLI_NO_UPDATE_NOTIFIER"] = "1"
        self.env["LARKSUITE_CLI_NO_SKILLS_NOTIFIER"] = "1"

    def run(self, args):
        cmd = self.launcher + args + ["--as", self.identity, "--format", "json"]
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=self.env, timeout=120,
        )
        raw = proc.stdout if proc.returncode == 0 else proc.stderr
        try:
            result = json.loads(raw)
        except json.JSONDecodeError:
            fail(f"lark-cli 返回了非 JSON 内容：{raw[-500:]}")
        if proc.returncode != 0 or result.get("ok") is not True:
            error = result.get("error") or {}
            hint = error.get("hint")
            detail = f"{error.get('message', '调用失败')}"
            if hint:
                detail += f"；{hint}"
            fail(detail)
        return result.get("data") or {}


def resource_key(resource):
    return resource.get("url") or f"title:{resource.get('source_title', '')}"


def raw_resource_key(resource):
    return resource.get("url") or f"title:{resource.get('title', '')}"


def classify_type(resource, raw):
    title = resource.get("title", "").lower()
    url = resource.get("url", "").lower()
    caution = resource.get("caution", "")
    kind = raw.get("kind", "")
    if "高风险" in caution:
        return "高风险信息"
    if kind == "文件" or not resource.get("url"):
        return "文件"
    if "github.com" in url:
        return "GitHub/代码"
    if any(word in title for word in ("课程", "会议", "直播", "回放")):
        return "课程/会议"
    if any(word in title for word in ("排行榜", "工具", "平台")):
        return "工具/平台"
    return "文章/文档"


def validation_status(resource):
    caution = resource.get("caution", "")
    usage = resource.get("how_group_uses", "")
    if "高风险" in caution:
        return "高风险不建议"
    unverified_markers = ("暂时没有", "暂无", "未说明", "仅分享", "未核实", "没有针对")
    if any(marker in usage for marker in unverified_markers):
        return "群内分享未验证"
    tested_markers = ("已", "成功", "实测", "配置", "使用", "封装")
    return "群友已实测" if any(marker in usage for marker in tested_markers) else "待进一步验证"


def prepare_records(topics, categorized, report_name):
    raw_index = {raw_resource_key(r): r for r in categorized.get("all_resources", [])}
    records = []
    for resource in topics.get("resources", []):
        key = resource_key(resource)
        raw = raw_index.get(key)
        if raw is None:
            fail(f"categorized.json 中找不到资源元数据：{key}")
        steps = "\n".join(f"{i}. {step}" for i, step in enumerate(resource.get("steps", []), 1))
        records.append({
            "资源名称": resource.get("title", ""),
            "资源链接": resource.get("url") or None,
            "唯一键": key,
            "资源类型": classify_type(resource, raw),
            "来源群": raw.get("group", ""),
            "分享时间": f"{raw.get('date_str', '')} {raw.get('time_str', '')}",
            "分享人": raw.get("sender", ""),
            "它是什么": resource.get("what", ""),
            "解决什么问题": resource.get("use_case", ""),
            "群友怎么用": resource.get("how_group_uses", ""),
            "照着做": steps,
            "门槛与费用": resource.get("cost_and_requirements", ""),
            "注意事项": resource.get("caution") or None,
            "群聊依据": resource.get("evidence", ""),
            "验证状态": validation_status(resource),
            "收录日报": report_name,
        })
    return records


def chunks(items, size=200):
    for index in range(0, len(items), size):
        yield items[index:index + size]


def main():
    parser = argparse.ArgumentParser(description="幂等同步群聊资源到飞书多维表格")
    parser.add_argument("--topics", required=True, help="topics.json 路径")
    parser.add_argument("--data", required=True, help="categorized.json 路径")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG), help="lark_base_config.json 路径")
    parser.add_argument("--report-name", default="", help="收录日报名称；默认取窗口结束日期")
    parser.add_argument("--update-existing", action="store_true", help="同时更新已存在的唯一键记录")
    parser.add_argument("--dry-run", action="store_true", help="只读取并输出计划，不写入")
    args = parser.parse_args()

    config = load_json(args.config)
    if not config.get("enabled"):
        print("[SKIP] 飞书资源库同步未启用")
        return
    topics = load_json(args.topics)
    categorized = load_json(args.data)
    window_end = (categorized.get("window") or {}).get("end_dt", "")[:10]
    report_name = args.report_name or f"{window_end} 微信群聊总结"
    desired = prepare_records(topics, categorized, report_name)
    if not desired:
        print("[OK] 本次没有资源，无需同步")
        return

    cli = LarkCLI(config.get("identity", "user"))
    base_token = config["base_token"]
    table_id = config["table_id"]
    field_data = cli.run([
        "base", "+field-list", "--base-token", base_token, "--table-id", table_id,
    ])
    field_ids = {f["name"]: f["id"] for f in field_data.get("fields", [])}
    missing_fields = [name for name in WRITABLE_FIELDS if name not in field_ids]
    if missing_fields:
        fail(f"资源表缺少字段：{', '.join(missing_fields)}")

    unique_id = field_ids[config.get("unique_field", "唯一键")]
    keys = [record["唯一键"] for record in desired]
    filter_json = json.dumps({
        "logic": "or",
        "conditions": [[unique_id, "==", key] for key in keys],
    }, ensure_ascii=False, separators=(",", ":"))
    query = cli.run([
        "base", "+record-list", "--base-token", base_token, "--table-id", table_id,
        "--filter-json", filter_json, "--field-id", unique_id, "--limit", "200",
    ])
    existing = {}
    for record_id, row in zip(query.get("record_id_list", []), query.get("data", [])):
        if row:
            existing[str(row[0])] = record_id

    new_records = [record for record in desired if record["唯一键"] not in existing]
    update_records = [record for record in desired if record["唯一键"] in existing]
    print(f"[*] 资源 {len(desired)} 条：新增 {len(new_records)}，已存在 {len(update_records)}")
    if args.dry_run:
        print(json.dumps({
            "new_keys": [r["唯一键"] for r in new_records],
            "existing_keys": [r["唯一键"] for r in update_records],
            "would_update_existing": bool(args.update_existing),
        }, ensure_ascii=False, indent=2))
        return

    ordered_ids = [field_ids[name] for name in WRITABLE_FIELDS]
    for batch in chunks(new_records):
        payload = {
            "fields": ordered_ids,
            "rows": [[record[name] for name in WRITABLE_FIELDS] for record in batch],
        }
        cli.run([
            "base", "+record-batch-create", "--base-token", base_token, "--table-id", table_id,
            "--json", json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        ])

    updated = 0
    if args.update_existing:
        for record in update_records:
            payload = {field_ids[name]: record[name] for name in WRITABLE_FIELDS}
            cli.run([
                "base", "+record-upsert", "--base-token", base_token, "--table-id", table_id,
                "--record-id", existing[record["唯一键"]],
                "--json", json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            ])
            updated += 1
    print(f"[OK] 飞书资源库同步完成：新增 {len(new_records)}，更新 {updated}，跳过 {len(update_records) - updated}")


if __name__ == "__main__":
    main()
