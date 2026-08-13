#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
微信群聊每日总结 - 一体化脚本

用法:
  # 1. 拉取并解析消息（默认按北京时间 09:05 自动计算滚动窗口）
  python daily_summary.py fetch --output-dir <dir>

  # 也可显式指定窗口
  python daily_summary.py fetch --start-ts <unix> --end-ts <unix> --output-dir <dir>

  # 2. 生成 HTML 报告（需要先写好 topics.json）
  python daily_summary.py build --data <categorized.json> --topics <topics.json> --output <report.html>

凭据: 自动从 ~/.workbuddy/MEMORY.md 的「WeFlow 凭据」段读取 token 和 port。
若 MEMORY.md 中无凭据，报错退出。
"""
import argparse
import html
import json
import os
import re
import sys
import time
import urllib.request
import urllib.error
import urllib.parse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta
from pathlib import Path

# ==================== 常量 ====================
CN_TZ = timezone(timedelta(hours=8))
HOME = str(Path.home())
MEMORY_PATH = os.path.join(HOME, ".workbuddy", "MEMORY.md")

DEFAULT_GROUPS = [
    {"key": "agent",  "name": "__WECHAT_GROUP_01_NAME__",            "talker": "__WECHAT_GROUP_01_TALKER__"},
    {"key": "codex",  "name": "__WECHAT_GROUP_02_NAME__",     "talker": "__WECHAT_GROUP_02_TALKER__"},
    {"key": "course", "name": "__WECHAT_GROUP_03_NAME__",         "talker": "__WECHAT_GROUP_03_TALKER__"},
]

LIMIT_PER_PAGE = 500
MAX_WORKERS = 12
MAX_OFFSET_PROBE = 20000  # 最大探测 offset，避免无限拉取
DEFAULT_CUTOFF_TIME = "09:05"

# 配置文件路径（跨平台）
CONFIG_PATH = os.path.expanduser("~/.weflow-daily/config.json")

URL_RE = re.compile(r'https?://[^\s<>\"\']+')

# localType -> 处理策略（基于 2026-07 实测）
KIND_LABEL_CN = {
    'text': '文本', 'image': '图片', 'emoji': '表情', 'voice': '语音',
    'video': '视频', 'file': '文件', 'article': '公众号文章',
    'system': '系统', 'recall': '撤回', 'action': '拍一拍',
    'chat_record': '聊天记录', 'announcement': '公告',
    'contact_card': '名片', 'mini_program': '小程序',
    'product': '商品', 'unsupported': '不支持展示', 'appmsg_other': 'App卡片',
}


# ==================== 配置加载 ====================
def load_config(config_path=None):
    """加载 config.json。返回 dict 或 None。"""
    path = config_path or CONFIG_PATH
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"[WARN] 读取 config.json 失败: {e}", file=sys.stderr)
        return None


# ==================== 凭据加载 ====================
def load_credentials(config=None):
    """凭据优先级: config.json > ~/.workbuddy/MEMORY.md。
    返回 (token, port, config)。
    """
    # 优先从 config.json 读
    if config and config.get("weflow", {}).get("token"):
        wf = config["weflow"]
        token = wf["token"]
        port = wf.get("port", 5031)
        if token and not token.startswith("<"):
            return token, port

    # 退化到 MEMORY.md（兼容旧用户）
    if os.path.exists(MEMORY_PATH):
        with open(MEMORY_PATH, encoding="utf-8") as f:
            text = f.read()
        m_section = re.search(
            r'(?:^|\n)###\s*WeFlow[^#\n]*?凭据[^#]*?(?=\n###|\Z)',
            text, re.S
        )
        if m_section:
            section = m_section.group(0)
            m_tok = re.search(r'Token[^`]*`([0-9a-f]+)`', section)
            m_port = re.search(r'端口[^:]*:\s*(\d+)', section)
            if m_tok:
                token = m_tok.group(1)
                port = int(m_port.group(1)) if m_port else 5031
                return token, port

    die(f"未找到 WeFlow 凭据。请:\n"
        f"  1. 运行 install.py 完成配置引导，或\n"
        f"  2. 在 WeFlow 设置 → HTTP API 服务里复制 Access Token，\n"
        f"     填入 ~/.weflow-daily/config.json 的 weflow.token 字段")


def die(msg, code=1):
    print(f"[ERROR] {msg}", file=sys.stderr)
    sys.exit(code)


# ==================== HTTP ====================
def http_get(url, token, timeout=60):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def health_check(token, port):
    try:
        url = f"http://127.0.0.1:{port}/api/v1/health"
        d = http_get(url, token, timeout=5)
        return d.get("status") == "ok"
    except Exception:
        return False


# ==================== 拉取 ====================
def fetch_messages_for_group(talker, token, port, start_ts, end_ts):
    """拉取一个群在 [start_ts, end_ts) 时间窗内的所有消息。
    用 limit=500 并发分页 + 客户端时间过滤。
    """
    base = f"http://127.0.0.1:{port}/api/v1"
    # Step 1: 探测总量（offset=0, limit=500 一次拿最新 500 条，看时间分布）
    first = http_get(f"{base}/messages?talker={talker}&limit={LIMIT_PER_PAGE}&offset=0", token)
    all_msgs = list(first.get("messages", []))
    has_more = first.get("hasMore", False)

    if not all_msgs:
        return []

    # 如果第一批的最旧消息已经在窗口起点之前，无需继续拉
    oldest_in_first = all_msgs[-1].get("createTime", 0)
    if oldest_in_first < start_ts or not has_more:
        pass  # 第一批够了
    else:
        # 并发拉后续分页（offset 增量 500）
        offsets = list(range(LIMIT_PER_PAGE, MAX_OFFSET_PROBE + 1, LIMIT_PER_PAGE))
        results = {}
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
            futs = {ex.submit(http_get,
                              f"{base}/messages?talker={talker}&limit={LIMIT_PER_PAGE}&offset={off}",
                              token): off for off in offsets}
            for fut in as_completed(futs):
                off = futs[fut]
                try:
                    d = fut.result()
                    ms = d.get("messages", [])
                    results[off] = ms
                    if not ms or not d.get("hasMore"):
                        break  # 后续也是空的
                except Exception as e:
                    print(f"  [warn] offset={off} 失败: {e}", file=sys.stderr)
        # 按 offset 顺序合并
        for off in sorted(results.keys()):
            all_msgs.extend(results[off])

    # 去重 by (localId, serverId)
    seen = set()
    deduped = []
    for m in all_msgs:
        k = (m.get("localId"), m.get("serverId"))
        if k in seen: continue
        seen.add(k)
        deduped.append(m)

    # 时间窗过滤
    in_window = [m for m in deduped
                 if start_ts <= m.get("createTime", 0) < end_ts]
    return in_window


def fetch_group_member_labels(talker, group_name, token, port):
    """读取群成员名称，返回可匹配 senderUsername 的映射。"""
    base = f"http://127.0.0.1:{port}/api/v1/group-members"
    query = urllib.parse.urlencode({
        "chatroomId": talker,
        "includeMessageCounts": "false",
    })
    labels = {talker.casefold(): group_name}
    try:
        data = http_get(f"{base}?{query}", token, timeout=30)
        for member in data.get("members", []):
            label = next((str(member.get(k) or "").strip() for k in
                          ("groupNickname", "remark", "displayName", "nickname", "alias", "wxid")
                          if str(member.get(k) or "").strip()), "")
            if not label:
                continue
            for field in ("wxid", "alias"):
                identity = str(member.get(field) or "").strip()
                if identity:
                    labels[identity.casefold()] = label
        print(f"  群成员名称: {len(data.get('members', []))} 人，映射 {len(labels)} 个标识")
    except Exception as exc:
        print(f"  [warn] 群成员名称读取失败，将保留原始发送者标识: {exc}", file=sys.stderr)
    return labels


def resolve_sender_name(sender, labels):
    """按完整 ID、别名或尾部 ID 解析显示名称。"""
    raw = str(sender or "").strip()
    if not raw or raw == "?":
        return "系统/未知"
    folded = raw.casefold()
    if folded in labels:
        return labels[folded]
    matches = {label for identity, label in labels.items()
               if len(folded) >= 6 and (identity.endswith(folded) or folded.endswith(identity))}
    return next(iter(matches)) if len(matches) == 1 else raw


# ==================== 解析 ====================
def strip_xml_header(s):
    if not s: return ""
    return re.sub(r'<\?xml[^>]*\?>', '', s).strip()


def extract_appmsg_fields(content):
    """从 <appmsg> XML 提取 type/title/des/url。"""
    if not content or '<' not in content:
        return None
    body = strip_xml_header(content)
    m = re.search(r'<type>(\d+)</type>', body)
    atype = int(m.group(1)) if m else None

    def field(tag):
        mm = re.search(rf'<{tag}>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</{tag}>', body, re.S)
        return mm.group(1).strip() if mm else ""

    return {
        'type': atype,
        'title': field('title'),
        'des': field('des'),
        'url': field('url').replace('&amp;', '&'),
        'body': body,
    }


def classify_msg(m):
    """返回分类字典。"""
    lt = m.get('localType')
    content = m.get('content') or ''
    r = {'localType': lt, 'kind': 'unknown', 'text': '', 'url': '',
         'file_name': '', 'article': None, 'chat_record': '', 'system_note': ''}

    if lt == 1:
        r['kind'] = 'text'; r['text'] = content
    elif lt == 3: r['kind'] = 'image'
    elif lt == 47: r['kind'] = 'emoji'
    elif lt == 34: r['kind'] = 'voice'
    elif lt == 43: r['kind'] = 'video'
    elif lt == 10000:
        r['kind'] = 'system'; r['system_note'] = content
    elif lt == 10002: r['kind'] = 'recall'
    elif lt == 42:
        r['kind'] = 'contact_card'
        am = extract_appmsg_fields(content)
        if am: r['text'] = am['title']
    elif lt == 21474836529:
        am = extract_appmsg_fields(content)
        if am and am['title']:
            r['kind'] = 'article'
            r['article'] = {'title': am['title'], 'des': am['des'], 'url': am['url']}
        else:
            r['kind'] = 'text'; r['text'] = content
    elif lt == 244813135921:
        # 引用回复 (appmsg type=57)：WeFlow 已把 title 提取到 content，所以 content 可能就是纯文本
        am = extract_appmsg_fields(content)
        if am and am['title']:
            r['kind'] = 'text'; r['text'] = am['title']
        else:
            r['kind'] = 'text'; r['text'] = content
    elif lt == 25769803825:
        am = extract_appmsg_fields(content)
        if am and am['title']:
            r['kind'] = 'file'; r['file_name'] = am['title']
        else:
            r['kind'] = 'file'; r['file_name'] = content  # 文件名可能直接在 content
    elif lt == 266287972401:
        am = extract_appmsg_fields(content)
        r['kind'] = 'action'
        r['text'] = am['title'] if am and am['title'] else content
    elif lt == 81604378673:
        am = extract_appmsg_fields(content)
        if am:
            r['kind'] = 'chat_record'
            r['chat_record'] = am['des'] or content
            r['text'] = am['title']
        else:
            r['kind'] = 'text'; r['text'] = content
    elif lt == 373662154801:
        am = extract_appmsg_fields(content)
        if am:
            r['kind'] = 'announcement'
            r['text'] = am['des'] or am['title'] or content
        else:
            r['kind'] = 'announcement'; r['text'] = content
    elif lt == 219043332145:
        r['kind'] = 'unsupported'
    else:
        am = extract_appmsg_fields(content)
        if am:
            t = am['type']
            if t == 6:
                r['kind'] = 'file'; r['file_name'] = am['title']
            elif t == 5:
                r['kind'] = 'article'
                r['article'] = {'title': am['title'], 'des': am['des'], 'url': am['url']}
            elif t == 33:
                r['kind'] = 'mini_program'; r['text'] = am['title']
            elif t == 36:
                r['kind'] = 'product'; r['text'] = am['title']; r['url'] = am['url']
            else:
                r['kind'] = 'appmsg_other'
                r['text'] = am['title']; r['url'] = am['url']
        else:
            r['kind'] = 'text'; r['text'] = content

    # 提取文本内的 URL
    if r['text']:
        urls = URL_RE.findall(r['text'])
        if urls and not r['url']:
            r['urls_in_text'] = urls
    return r


def parse_group_msgs(msgs, sender_labels=None):
    """对消息列表做分类，附加时间字段。"""
    parsed = []
    for m in msgs:
        cls = classify_msg(m)
        ct = m.get('createTime')
        cls['time'] = ct
        cls['time_str'] = datetime.fromtimestamp(ct, CN_TZ).strftime('%H:%M:%S') if ct else '?'
        cls['hour'] = datetime.fromtimestamp(ct, CN_TZ).hour if ct else None
        cls['date_str'] = datetime.fromtimestamp(ct, CN_TZ).strftime('%Y-%m-%d') if ct else '?'
        cls['sender_id'] = m.get('senderUsername') or '?'
        cls['sender'] = resolve_sender_name(cls['sender_id'], sender_labels or {})
        cls['isSend'] = m.get('isSend', False)
        parsed.append(cls)
    return sorted(parsed, key=lambda x: x.get('time') or 0)


def extract_resources(group_name, msgs):
    """从解析后的消息中提取所有资源。"""
    out = []
    for m in msgs:
        before_count = len(out)
        if m['kind'] == 'article' and m.get('article'):
            out.append({'group': group_name, 'kind': '公众号文章',
                        'title': m['article']['title'], 'url': m['article']['url'],
                        'des': m['article']['des'], 'time_str': m['time_str'],
                        'sender': m['sender']})
        elif m['kind'] == 'file':
            out.append({'group': group_name, 'kind': '文件',
                        'title': m['file_name'], 'url': '', 'des': '',
                        'time_str': m['time_str'], 'sender': m['sender']})
        elif m['kind'] == 'text' and m.get('urls_in_text'):
            for u in m['urls_in_text']:
                idx = m['text'].find(u)
                ctx = m['text'][max(0, idx-60):min(len(m['text']), idx+len(u)+80)]
                out.append({'group': group_name, 'kind': '链接(文本)',
                            'title': u, 'url': u, 'des': ctx,
                            'time_str': m['time_str'], 'sender': m['sender']})
        elif m['kind'] == 'product':
            out.append({'group': group_name, 'kind': '商品',
                        'title': m['text'], 'url': m['url'], 'des': '',
                        'time_str': m['time_str'], 'sender': m['sender']})
        elif m['kind'] == 'mini_program':
            out.append({'group': group_name, 'kind': '小程序',
                        'title': m['text'], 'url': m['url'], 'des': '',
                        'time_str': m['time_str'], 'sender': m['sender']})
        elif m['kind'] == 'chat_record':
            for u in URL_RE.findall(m['chat_record']):
                out.append({'group': group_name, 'kind': '链接(聊天记录)',
                            'title': u, 'url': u, 'des': m['chat_record'][:300],
                            'time_str': m['time_str'], 'sender': m['sender']})
        for item in out[before_count:]:
            item['date_str'] = m.get('date_str', '')
    return out


def build_transcript(msgs):
    """生成纯文本 transcript 供 LLM 阅读做话题分析。"""
    lines = []
    for m in msgs:
        if m['kind'] == 'text':
            lines.append(f"[{m['time_str']}] {m['sender'][-12:]}: {m['text']}")
        elif m['kind'] == 'article' and m.get('article'):
            lines.append(f"[{m['time_str']}] {m['sender'][-12:]}: [文章]{m['article']['title']} - {m['article']['url']}")
        elif m['kind'] == 'file':
            lines.append(f"[{m['time_str']}] {m['sender'][-12:]}: [文件]{m['file_name']}")
        elif m['kind'] == 'chat_record':
            lines.append(f"[{m['time_str']}] {m['sender'][-12:]}: [聊天记录]{m['chat_record'][:200]}")
        elif m['kind'] == 'announcement':
            lines.append(f"[{m['time_str']}] {m['sender'][-12:]}: [公告]{m['text'][:200]}")
    return "\n".join(lines)


# ==================== fetch 子命令 ====================
def calculate_window(run_date=None, cutoff_time=DEFAULT_CUTOFF_TIME):
    """按北京时间计算工作日滚动窗口。

    周一覆盖上周五到本周一；周二至周五覆盖前一日到当日。
    run_date 可为 YYYY-MM-DD；省略时使用北京时间当天。
    """
    try:
        hour, minute = (int(x) for x in cutoff_time.split(":", 1))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError
    except (TypeError, ValueError):
        die(f"无效的 --cutoff-time: {cutoff_time}，应为 HH:MM")

    if run_date:
        try:
            day = datetime.strptime(run_date, "%Y-%m-%d").date()
        except ValueError:
            die(f"无效的 --run-date: {run_date}，应为 YYYY-MM-DD")
    else:
        day = datetime.now(CN_TZ).date()

    end_dt = datetime(day.year, day.month, day.day, hour, minute, tzinfo=CN_TZ)
    start_days = 3 if end_dt.weekday() == 0 else 1
    start_dt = end_dt - timedelta(days=start_days)
    return int(start_dt.timestamp()), int(end_dt.timestamp())


def cmd_fetch(args):
    config = load_config(getattr(args, 'config', None))
    token, port = load_credentials(config)
    print(f"[OK] 凭据已加载: port={port}, token=***{token[-6:]}")

    if not health_check(token, port):
        die(f"WeFlow 服务在 127.0.0.1:{port} 不可达。请启动 WeFlow 客户端。")

    if (args.start_ts is None) != (args.end_ts is None):
        die("--start-ts 与 --end-ts 必须同时提供，或都省略以自动计算窗口")
    if args.start_ts is None:
        args.start_ts, args.end_ts = calculate_window(args.run_date, args.cutoff_time)

    start_dt = datetime.fromtimestamp(args.start_ts, CN_TZ)
    end_dt = datetime.fromtimestamp(args.end_ts, CN_TZ)
    print(f"[OK] 时间窗: {start_dt.strftime('%Y-%m-%d %H:%M')} ~ {end_dt.strftime('%Y-%m-%d %H:%M')}")

    # 输出目录优先级: --output-dir > config.output_base_dir > 当前目录
    output_dir = None
    if args.output_dir and args.output_dir != '.':
        output_dir = os.path.abspath(args.output_dir)
    elif config and config.get("output_base_dir"):
        output_dir = os.path.expanduser(config["output_base_dir"])
    else:
        output_dir = os.path.abspath(".")
    raw_dir = os.path.join(output_dir, "raw_msgs")
    os.makedirs(raw_dir, exist_ok=True)
    print(f"[*] 输出目录: {output_dir}")

    # 群聊优先级: --groups > config.groups > DEFAULT_GROUPS
    groups = DEFAULT_GROUPS
    if args.groups:
        items = []
        for pair in args.groups.split(","):
            if ":" in pair:
                n, t = pair.split(":", 1)
                items.append({"key": re.sub(r'[^a-z0-9]', '', n.lower())[:20] or f"g{len(items)}",
                              "name": n, "talker": t})
        groups = items
    elif config and config.get("groups"):
        groups = config["groups"]

    categorized = {}
    all_resources = []

    for g in groups:
        key = g['key']
        print(f"\n=== 拉取 {g['name']} ({g['talker']}) ===")
        sender_labels = fetch_group_member_labels(g['talker'], g['name'], token, port)
        msgs = fetch_messages_for_group(g['talker'], token, port, args.start_ts, args.end_ts)
        print(f"  窗口内消息数: {len(msgs)}")
        if not msgs:
            categorized[key] = {'name': g['name'], 'talker': g['talker'], 'msgs': []}
            continue
        parsed = parse_group_msgs(msgs, sender_labels)
        # 保存 raw
        with open(os.path.join(raw_dir, f"{key}_raw.json"), "w", encoding="utf-8") as f:
            json.dump(msgs, f, ensure_ascii=False, indent=2)
        # 保存 parsed
        with open(os.path.join(raw_dir, f"{key}_parsed.json"), "w", encoding="utf-8") as f:
            json.dump(parsed, f, ensure_ascii=False, indent=2)
        # transcript
        transcript = build_transcript(parsed)
        with open(os.path.join(raw_dir, f"{key}_transcript.txt"), "w", encoding="utf-8") as f:
            f.write(transcript)
        # 资源
        resources = extract_resources(g['name'], parsed)
        all_resources.extend(resources)
        # 统计
        kind_counter = Counter(m['kind'] for m in parsed)
        sender_counter = Counter(m['sender'] for m in parsed if m['kind'] not in ('system', 'action'))
        print(f"  类型分布: {dict(kind_counter)}")
        print(f"  发言人数: {len(sender_counter)}")
        print(f"  资源数: {len(resources)}")
        categorized[key] = {
            'name': g['name'], 'talker': g['talker'],
            'sender_labels': sender_labels,
            'msg_count': len(parsed),
            'time_start': parsed[0]['time_str'] if parsed else '-',
            'time_end': parsed[-1]['time_str'] if parsed else '-',
            'sender_count': len(sender_counter),
            'top_senders': sender_counter.most_common(8),
            'hour_counter': dict(sorted(Counter(m['hour'] for m in parsed if m['hour'] is not None).items())),
            'kind_counter': dict(kind_counter),
            'msgs': parsed,
        }

    # 保存汇总
    out_path = os.path.join(output_dir, "categorized.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({'groups': categorized, 'all_resources': all_resources,
                  'window': {'start_ts': args.start_ts, 'end_ts': args.end_ts,
                             'start_dt': start_dt.isoformat(), 'end_dt': end_dt.isoformat()}},
                  f, ensure_ascii=False, indent=2)
    print(f"\n[OK] 已保存: {out_path}")
    print(f"[OK] 原始数据: {raw_dir}/")
    print(f"[OK] 总资源数: {len(all_resources)}")
    print(f"\n下一步:")
    print(f"  1. 阅读 {raw_dir}/*_transcript.txt，合并连续讨论并过滤低信息量消息")
    print(f"  2. 写 topics.json（资源说明）和 knowledge_digest.json（上下文完整的__KNOWLEDGE_TABLE_NAME__）")
    print(f"  3. 按 SKILL.md 的 V2 流程生成群聊知识简报并同步飞书__KNOWLEDGE_TABLE_NAME__")


# ==================== build 子命令 ====================
def short_sender(s):
    if not s or s == '?': return '系统/未知'
    if s.startswith('wxid_'): return 'wxid_' + s[-6:]
    return s[-12:] if len(s) > 12 else s


def sender_label(s, label_map=None):
    if not s: return '系统'
    if label_map:
        return resolve_sender_name(s, {str(k).casefold(): v for k, v in label_map.items()})
    return short_sender(s)


def badge(label, value, color="#3b82f6"):
    return f'<span class="badge" style="background:{color}1a;color:{color};border:1px solid {color}33">{label}: <b>{value}</b></span>'


def active_members_html(top_senders, label_map=None):
    if not top_senders: return '<p class="muted">无数据</p>'
    max_n = top_senders[0][1]
    bars = []
    for sender, n in top_senders:
        pct = int(n / max_n * 100) if max_n else 0
        label = sender_label(str(sender), label_map)
        bars.append(f'''<div class="bar-row"><div class="bar-label" title="{html.escape(label)}">{html.escape(label)}</div><div class="bar-track"><div class="bar-fill" style="width:{pct}%"></div></div><div class="bar-num">{n}</div></div>''')
    return ''.join(bars)


def hour_dist_html(hour_counter):
    if not hour_counter: return '<p class="muted">无数据</p>'
    # JSON 反序列化后 key 变成字符串，统一转 int
    normalized = {int(k): v for k, v in hour_counter.items()}
    hours = list(range(24))
    max_v = max(normalized.values()) if normalized else 1
    bars = []
    for h in hours:
        v = normalized.get(h, 0)
        pct = int(v / max_v * 100) if max_v else 0
        bars.append(f'<div class="hour-col" title="{h:02d}:00 - {v}条"><div class="hour-bar" style="height:{pct}%"></div><div class="hour-val">{v if v else ""}</div><div class="hour-label">{h:02d}</div></div>')
    return f'<div class="hour-chart">{"".join(bars)}</div>'


def topic_time_label(t, msgs=None):
    raw = str(t.get('time', ''))
    if re.search(r'\d{4}-\d{2}-\d{2}', raw):
        return raw
    times = re.findall(r'(\d{1,2}):(\d{2})', raw)
    explicit_date = str(t.get('date', '')).strip()
    start_date = explicit_date
    if not start_date and times:
        prefix = f'{int(times[0][0]):02d}:{times[0][1]}'
        match = next((m for m in (msgs or []) if str(m.get('time_str', '')).startswith(prefix)), None)
        start_date = str((match or {}).get('date_str', ''))
    if not start_date:
        return raw
    if len(times) >= 2:
        start_minutes = int(times[0][0]) * 60 + int(times[0][1])
        end_minutes = int(times[-1][0]) * 60 + int(times[-1][1])
        end_date = start_date
        if end_minutes < start_minutes:
            try:
                end_date = (datetime.strptime(start_date, '%Y-%m-%d') + timedelta(days=1)).strftime('%Y-%m-%d')
            except ValueError:
                pass
        return f'{start_date} {int(times[0][0]):02d}:{times[0][1]} – {end_date} {int(times[-1][0]):02d}:{times[-1][1]}'
    return f'{start_date} {raw}'


def topic_card(t, idx, label_map=None, msgs=None):
    tags_html = ''.join(f'<span class="tag">{html.escape(tg)}</span>' for tg in t.get('tags', []))
    key_msgs_html = ''
    for km in t.get('key_msgs', []):
        who = html.escape(sender_label(str(km.get('who', '?')), label_map))
        text = html.escape(str(km.get('text', '')))
        key_msgs_html += f'<div class="keymsg"><span class="who">{who}</span><span class="arrow">›</span><span class="msgtext">{text}</span></div>'
    full_time = topic_time_label(t, msgs)
    return f'''<article class="topic-card"><div class="topic-head"><span class="topic-num">#{idx}</span><div class="topic-title">{html.escape(t['title'])}</div><div class="tags">{tags_html}</div></div><div class="topic-time">🗓 {html.escape(full_time)}</div><div class="topic-body"><p class="topic-summary">{t['summary']}</p>{key_msgs_html}</div></article>'''


def resource_key(r):
    """优先按 URL 匹配资源说明；文件等无 URL 资源按标题匹配。"""
    return (r.get('url') or '').strip() or ('title:' + str(r.get('title', '')).strip())


def resource_guide_html(guide):
    if not guide:
        return '<div class="resource-missing">群内只留下了资源本身，暂时没有足够上下文说明具体怎么用。</div>'
    parts = []
    fields = [
        ('这是啥', guide.get('what')),
        ('能干嘛', guide.get('use_case')),
        ('群友怎么用', guide.get('how_group_uses')),
        ('门槛/费用', guide.get('cost_and_requirements')),
        ('注意', guide.get('caution')),
    ]
    for label, value in fields:
        if value:
            parts.append(f'<div class="guide-line"><b>{label}：</b>{html.escape(str(value))}</div>')
    steps = [str(s) for s in guide.get('steps', []) if s]
    if steps:
        step_html = ''.join(f'<li>{html.escape(s)}</li>' for s in steps)
        parts.append(f'<div class="guide-line"><b>照着做：</b><ol class="guide-steps">{step_html}</ol></div>')
    evidence = guide.get('evidence')
    if evidence:
        parts.append(f'<div class="guide-evidence">群聊依据：{html.escape(str(evidence))}</div>')
    return '<div class="resource-guide">' + ''.join(parts) + '</div>'


def resource_datetime(r, group_data=None):
    date_str = str(r.get('date_str', '') or '')
    if not date_str and group_data:
        target_time = str(r.get('time_str', ''))
        target_sender = str(r.get('sender', ''))
        match = next((m for m in group_data.get('msgs', [])
                      if str(m.get('time_str', '')) == target_time
                      and str(m.get('sender', '')) == target_sender), None)
        if not match:
            match = next((m for m in group_data.get('msgs', [])
                          if str(m.get('time_str', '')) == target_time), None)
        date_str = str((match or {}).get('date_str', ''))
    time_str = str(r.get('time_str', '') or '')[:5]
    return f'{date_str} {time_str}'.strip()


def resource_table(resources, label_map=None, guide_index=None, group_data=None):
    if not resources:
        return '<p class="muted">本群该窗口内未分享资源。</p>'
    cards = []
    for i, r in enumerate(resources, 1):
        url = r.get('url', '')
        guide = (guide_index or {}).get(resource_key(r))
        display_title = guide.get('title') if guide and guide.get('title') else r['title']
        title = html.escape(str(display_title))
        if url and url.startswith('http'):
            link_cell = f'<a href="{html.escape(url)}" target="_blank" rel="noopener" title="{html.escape(url)}">{title}</a>'
        else:
            link_cell = f'<span class="resource-name">{title}</span>'
        guide_html = resource_guide_html(guide)
        sender = sender_label(str(r.get('sender', '?')), label_map)
        full_dt = resource_datetime(r, group_data)
        cards.append(f'''<article class="resource-card"><div class="resource-card-head"><span class="resource-index">{i:02d}</span><div class="resource-title-wrap"><div class="resource-title">{link_cell}</div><div class="resource-meta"><span class="kind-pill">{html.escape(str(r['kind']))}</span><span>🗓 {html.escape(full_dt)}</span><span>分享人：{html.escape(sender)}</span></div></div></div>{guide_html}</article>''')
    return f'''<div class="resource-list">{''.join(cards)}</div>'''


def cmd_build(args):
    with open(args.data, encoding="utf-8") as f:
        data = json.load(f)
    with open(args.topics, encoding="utf-8") as f:
        topics_data = json.load(f)
    # topics_data 格式: {"agent": [...], "codex": [...], "course": [...], "resources": [...]}
    guide_index = {}
    for guide in topics_data.get('resources', []):
        key = (guide.get('url') or '').strip() or ('title:' + str(guide.get('source_title') or guide.get('title', '')).strip())
        if key:
            guide_index[key] = guide

    groups_data = data['groups']
    all_resources = data.get('all_resources', [])
    window = data.get('window', {})

    # 计算总统计
    total_msgs = sum(g.get('msg_count', 0) for g in groups_data.values())
    total_senders = sum(g.get('sender_count', 0) for g in groups_data.values())
    total_resources = len(all_resources)

    # 颜色方案
    group_colors = {
        "agent": "#3b82f6",
        "codex": "#f59e0b",
        "course": "#10b981",
        "ai_agent_architect_7": "#8b5cf6",
        "ai_quality_video_2": "#ec4899",
    }

    # 侧边栏
    toc_items = []
    for key, gd in groups_data.items():
        color = group_colors.get(key, "#3b82f6")
        resource_count = sum(1 for r in all_resources if r['group'] == gd['name'])
        toc_items.append(f'<a href="#{key}" class="toc-item" style="border-left:3px solid {color}"><span class="toc-name">{html.escape(gd["name"])}</span><span class="toc-meta">{gd.get("msg_count",0)} 条 · {gd.get("sender_count",0)} 人 · {resource_count} 资源</span></a>')

    win_start = window.get('start_dt', '?')
    win_end = window.get('end_dt', '?')
    sidebar_html = f'''<aside class="sidebar"><div class="sidebar-brand"><div class="brand-icon">💬</div><div class="brand-text">群聊日报<br/><span class="brand-sub">{win_start[:10]} ~ {win_end[:10]}</span></div></div><div class="toc"><a href="#summary" class="toc-item"><span class="toc-name">总览</span><span class="toc-meta">{total_msgs} 条消息</span></a>{"".join(toc_items)}<a href="#cross" class="toc-item"><span class="toc-name">资源汇总</span><span class="toc-meta">{total_resources} 条</span></a></div><div class="sidebar-foot"><div>数据来源：本地 WeFlow API</div><div>共 {len(groups_data)} 群 · {total_senders} 位发言人</div></div></aside>'''

    # 每个群 section
    group_sections = []
    for key, gd in groups_data.items():
        msgs = gd.get('msgs', [])
        top_senders = gd.get('top_senders', [])
        hour_counter = gd.get('hour_counter', {})
        kind_counter = gd.get('kind_counter', {})
        peak_hour = max(hour_counter.items(), key=lambda x: x[1]) if hour_counter else (None, 0)
        resource_count = sum(1 for r in all_resources if r['group'] == gd['name'])
        topics = topics_data.get(key, [])
        group_resources = [r for r in all_resources if r['group'] == gd['name']]
        sender_labels = gd.get('sender_labels', {})

        topic_cards_html = ''.join(topic_card(t, i+1, sender_labels, msgs) for i, t in enumerate(topics))
        kind_pills = ''.join(f'<span class="kind-pill">{KIND_LABEL_CN.get(k,k)} ×{v}</span>' for k, v in kind_counter.items() if k not in ('system', 'recall', 'action'))

        peak_str = f"{int(peak_hour[0]):02d}:00（{peak_hour[1]}条）" if peak_hour[0] is not None else '-'
        group_start_date = str(msgs[0].get('date_str', '')) if msgs else ''
        group_end_date = str(msgs[-1].get('date_str', '')) if msgs else ''
        full_span = f"{group_start_date} {gd.get('time_start','-')[:5]} → {group_end_date} {gd.get('time_end','-')[:5]}"
        section = f'''<section id="{key}" class="group-section"><div class="group-header"><h2>{html.escape(gd['name'])}</h2><div class="group-meta">{badge('消息数', gd.get('msg_count',0), '#3b82f6')}{badge('时间跨度', full_span, '#10b981')}{badge('发言人数', gd.get('sender_count',0), '#8b5cf6')}{badge('资源数', resource_count, '#f59e0b')}{badge('高峰时段', peak_str, '#ef4444')}</div><div class="kind-breakdown">{kind_pills}</div></div><div class="two-col"><div class="panel"><h3>📊 活跃成员 Top</h3>{active_members_html(top_senders, sender_labels)}</div><div class="panel"><h3>🕐 消息时段分布</h3>{hour_dist_html(hour_counter)}</div></div><div class="panel topic-panel"><h3>🗂 话题脉络 & 关键观点</h3>{topic_cards_html if topic_cards_html else '<p class="muted">无话题数据。</p>'}</div><div class="panel resource-panel"><h3>📦 资源怎么用（共 {resource_count} 条）</h3><p class="muted">每条资源都说明：它是什么、能解决什么问题、群友怎么用，以及你可以怎样照着做。</p>{resource_table(group_resources, sender_labels, guide_index, gd)}</div></section>'''
        group_sections.append(section)

    # 跨群资源索引：仅做快速导航，不再使用容易挤压重叠的宽表格。
    cross_cards = []
    group_names_list = [gd['name'] for gd in groups_data.values()]
    for i, r in enumerate(all_resources, 1):
        url = r.get('url', '')
        guide = guide_index.get(resource_key(r))
        display_title = guide.get('title') if guide and guide.get('title') else r['title']
        title = html.escape(str(display_title))
        if url and url.startswith('http'):
            link_cell = f'<a href="{html.escape(url)}" target="_blank" rel="noopener">{title}</a>'
        else:
            link_cell = f'<span class="resource-name">{title}</span>'
        gi = group_names_list.index(r['group']) if r['group'] in group_names_list else 0
        group_entry = next((gd for gd in groups_data.values() if gd['name'] == r['group']), {})
        sender = sender_label(str(r.get('sender', '?')), group_entry.get('sender_labels', {}))
        full_dt = resource_datetime(r, group_entry)
        use_case = html.escape(str((guide or {}).get('use_case', '群内未补充具体应用场景。')))
        cross_cards.append(f'''<article class="cross-card"><div class="cross-top"><span class="resource-index">{i:02d}</span><span class="group-pill group-{gi}">{html.escape(r['group'])}</span><span class="cross-date">🗓 {html.escape(full_dt)}</span></div><div class="cross-title">{link_cell}</div><div class="cross-use">{use_case}</div><div class="cross-foot">{html.escape(str(r['kind']))} · 分享人：{html.escape(sender)}</div></article>''')

    cross_table = f'<div class="cross-grid">{"".join(cross_cards)}</div>'

    # 标题日期
    try:
        win_start_short = datetime.fromisoformat(win_start).strftime('%m月%d日')
        win_end_short = datetime.fromisoformat(win_end).strftime('%m月%d日')
        title_str = f"{win_start_short} ~ {win_end_short}" if win_start_short != win_end_short else win_start_short
    except Exception:
        title_str = win_start[:10]

    now_str = datetime.now(CN_TZ).strftime('%Y-%m-%d %H:%M')

    html_out = f'''<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"><title>群聊总结 · {title_str}</title>
<style>
:root {{ --bg:#f8fafc; --card:#ffffff; --border:#e2e8f0; --text:#1e293b; --muted:#64748b; --accent:#3b82f6; --shadow:0 1px 3px rgba(15,23,42,.06),0 1px 2px rgba(15,23,42,.04); --shadow-lg:0 10px 30px rgba(15,23,42,.08); }}
* {{ box-sizing:border-box; }}
body {{ margin:0; padding:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif; background:var(--bg); color:var(--text); font-size:14px; line-height:1.6; -webkit-font-smoothing:antialiased; }}
.layout {{ display:flex; min-height:100vh; width:100%; }}
.sidebar {{ width:230px; flex:0 0 230px; background:var(--card); border-right:1px solid var(--border); position:sticky; top:0; height:100vh; overflow-y:auto; padding:24px 16px; }}
.sidebar-brand {{ display:flex; align-items:center; gap:12px; padding:8px 8px 20px; margin-bottom:16px; border-bottom:1px solid var(--border); }}
.brand-icon {{ font-size:32px; }}
.brand-text {{ font-size:16px; font-weight:700; line-height:1.3; }}
.brand-sub {{ font-size:12px; color:var(--muted); font-weight:500; }}
.toc {{ display:flex; flex-direction:column; gap:4px; }}
.toc-item {{ display:flex; flex-direction:column; gap:2px; padding:10px 12px; border-radius:8px; text-decoration:none; color:var(--text); transition:all .15s; border-left:3px solid transparent; }}
.toc-item:hover {{ background:#f1f5f9; }}
.toc-name {{ font-weight:600; font-size:14px; }}
.toc-meta {{ font-size:11px; color:var(--muted); }}
.sidebar-foot {{ margin-top:24px; padding-top:16px; border-top:1px solid var(--border); font-size:11px; color:var(--muted); line-height:1.5; }}
.main {{ flex:1 1 auto; min-width:0; width:calc(100% - 230px); padding:36px 40px; max-width:1180px; }}
.hero {{ background:linear-gradient(135deg,#6366f1 0%,#8b5cf6 50%,#ec4899 100%); color:white; padding:32px 36px; border-radius:16px; margin-bottom:32px; box-shadow:var(--shadow-lg); }}
.hero h1 {{ margin:0 0 8px; font-size:28px; font-weight:800; }}
.hero .sub {{ font-size:14px; opacity:.9; margin-bottom:20px; }}
.hero-stats {{ display:grid; grid-template-columns:repeat(4,1fr); gap:12px; }}
.hero-stat {{ background:rgba(255,255,255,.15); padding:14px 16px; border-radius:10px; backdrop-filter:blur(8px); }}
.hero-stat .num {{ font-size:24px; font-weight:800; line-height:1; }}
.hero-stat .lbl {{ font-size:11px; opacity:.9; margin-top:4px; }}
.group-section {{ margin-bottom:56px; scroll-margin-top:20px; }}
.group-header {{ margin-bottom:20px; }}
.group-header h2 {{ font-size:22px; margin:0 0 12px; font-weight:800; }}
.group-meta {{ display:flex; flex-wrap:wrap; gap:8px; margin-bottom:10px; }}
.badge {{ display:inline-flex; align-items:center; gap:4px; padding:4px 10px; border-radius:999px; font-size:12px; font-weight:500; }}
.kind-breakdown {{ display:flex; flex-wrap:wrap; gap:6px; }}
.panel {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:20px 24px; margin-bottom:20px; box-shadow:var(--shadow); }}
.panel h3 {{ margin:0 0 16px; font-size:16px; font-weight:700; }}
.two-col {{ display:grid; grid-template-columns:1fr 1fr; gap:20px; }}
.bar-row {{ display:grid; grid-template-columns:140px 1fr 40px; align-items:center; gap:10px; margin-bottom:6px; }}
.bar-label {{ font-size:12px; color:var(--text); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
.bar-track {{ background:#f1f5f9; height:18px; border-radius:4px; overflow:hidden; }}
.bar-fill {{ background:linear-gradient(90deg,#3b82f6,#8b5cf6); height:100%; border-radius:4px; }}
.bar-num {{ font-size:12px; font-weight:600; text-align:right; color:var(--muted); }}
.hour-chart {{ display:flex; align-items:flex-end; gap:2px; height:100px; padding-top:12px; }}
.hour-col {{ flex:1; display:flex; flex-direction:column; align-items:center; justify-content:flex-end; height:100%; position:relative; }}
.hour-bar {{ width:80%; background:linear-gradient(180deg,#ec4899,#f43f5e); border-radius:3px 3px 0 0; min-height:2px; transition:all .2s; }}
.hour-col:hover .hour-bar {{ background:linear-gradient(180deg,#be185d,#be123c); }}
.hour-val {{ font-size:9px; color:var(--muted); position:absolute; top:-12px; }}
.hour-label {{ font-size:9px; color:var(--muted); margin-top:4px; }}
.topic-card {{ background:#fafbfc; border:1px solid var(--border); border-radius:10px; padding:16px 18px; margin-bottom:12px; transition:all .2s; }}
.topic-card:hover {{ border-color:var(--accent); box-shadow:0 4px 12px rgba(59,130,246,.08); }}
.topic-head {{ display:flex; align-items:center; gap:8px; margin-bottom:8px; flex-wrap:wrap; }}
.topic-num {{ background:var(--accent); color:white; width:24px; height:24px; border-radius:6px; display:inline-flex; align-items:center; justify-content:center; font-size:12px; font-weight:700; }}
.topic-time {{ font-size:11px; color:var(--muted); font-family:monospace; }}
.topic-title {{ font-size:15px; font-weight:700; flex:1; }}
.tags {{ display:flex; gap:4px; flex-wrap:wrap; }}
.tag {{ font-size:10px; padding:2px 8px; border-radius:4px; background:#eef2ff; color:#4338ca; font-weight:500; }}
.topic-summary {{ margin:8px 0; color:#334155; }}
.keymsg {{ display:flex; gap:8px; align-items:flex-start; padding:6px 10px; margin-top:6px; background:white; border-left:3px solid #cbd5e1; border-radius:4px; font-size:13px; }}
.keymsg .who {{ font-weight:600; color:#475569; flex-shrink:0; min-width:80px; }}
.keymsg .arrow {{ color:#cbd5e1; }}
.keymsg .msgtext {{ color:#475569; flex:1; }}
.resource-list {{ display:flex; flex-direction:column; gap:16px; margin-top:18px; }}
.resource-card {{ border:1px solid var(--border); border-radius:14px; padding:18px 20px; background:#fff; overflow:hidden; }}
.resource-card-head {{ display:flex; gap:14px; align-items:flex-start; padding-bottom:14px; margin-bottom:14px; border-bottom:1px solid var(--border); }}
.resource-index {{ flex:0 0 auto; display:inline-flex; align-items:center; justify-content:center; width:32px; height:32px; border-radius:9px; background:#eef2ff; color:#4338ca; font-size:12px; font-weight:800; }}
.resource-title-wrap {{ flex:1; min-width:0; }}
.resource-title {{ font-size:16px; font-weight:750; line-height:1.45; overflow-wrap:anywhere; }}
.resource-title a, .resource-name {{ color:var(--accent); text-decoration:none; overflow-wrap:anywhere; word-break:break-word; }}
.resource-meta {{ display:flex; flex-wrap:wrap; gap:8px 14px; margin-top:7px; color:var(--muted); font-size:12px; }}
.resource-guide {{ color:var(--text); line-height:1.7; overflow-wrap:anywhere; }}
.guide-line {{ margin-bottom:5px; }}
.guide-line b {{ color:#334155; }}
.guide-steps {{ margin:4px 0 6px 20px; padding:0; }}
.guide-steps li {{ margin:2px 0; }}
.guide-evidence {{ margin-top:7px; padding:7px 9px; border-left:3px solid #cbd5e1; background:#f8fafc; color:var(--muted); font-size:12px; }}
.resource-missing {{ color:#b45309; background:#fffbeb; border:1px solid #fde68a; border-radius:8px; padding:10px 12px; }}
.cross-grid {{ display:grid; grid-template-columns:1fr; gap:12px; }}
.cross-card {{ min-width:0; border:1px solid var(--border); border-radius:12px; padding:14px; background:#fff; overflow:hidden; }}
.cross-top {{ display:flex; align-items:center; flex-wrap:wrap; gap:8px; margin-bottom:9px; }}
.cross-date {{ color:var(--muted); font-size:11px; }}
.cross-title {{ font-weight:700; font-size:14px; line-height:1.45; overflow-wrap:anywhere; }}
.cross-title a {{ color:var(--accent); text-decoration:none; overflow-wrap:anywhere; }}
.cross-use {{ margin-top:7px; color:#475569; font-size:12px; line-height:1.55; }}
.cross-foot {{ margin-top:9px; color:var(--muted); font-size:11px; }}
.kind-pill {{ display:inline-block; padding:2px 8px; border-radius:4px; font-size:11px; font-weight:500; background:#f1f5f9; color:#475569; }}
.group-pill {{ display:inline-block; padding:2px 10px; border-radius:999px; font-size:11px; font-weight:600; color:white; background:#64748b; }}
.group-0 {{ background:#3b82f6; }} .group-1 {{ background:#f59e0b; }} .group-2 {{ background:#10b981; }} .group-3 {{ background:#8b5cf6; }} .group-4 {{ background:#ec4899; }}
.muted {{ color:var(--muted); font-size:13px; }}
@media (max-width:900px) {{ .sidebar {{ display:none; }} .main {{ width:100%; max-width:none; padding:24px 16px; }} .two-col,.cross-grid {{ grid-template-columns:1fr; }} .hero-stats {{ grid-template-columns:repeat(2,1fr); }} .panel {{ padding:18px 16px; }} .resource-card {{ padding:16px; }} .keymsg {{ display:block; }} .keymsg .who {{ display:block; margin-bottom:3px; }} .keymsg .arrow {{ display:none; }} }}
</style></head><body>
<div class="layout">
{sidebar_html}
<div class="main">
<section id="summary" class="hero"><h1>群聊总结 · {title_str}</h1><div class="sub">基于本地 WeFlow 微信数据接口拉取，时间窗：{win_start} ~ {win_end}</div><div class="hero-stats"><div class="hero-stat"><div class="num">{total_msgs}</div><div class="lbl">总消息数</div></div><div class="hero-stat"><div class="num">{total_senders}</div><div class="lbl">发言人数</div></div><div class="hero-stat"><div class="num">{total_resources}</div><div class="lbl">资源/链接/文件</div></div><div class="hero-stat"><div class="num">{len(groups_data)}</div><div class="lbl">群聊</div></div></div></section>
{"".join(group_sections)}
<section id="cross" class="panel resource-panel"><h3>🌐 跨群资源汇总（共 {total_resources} 条）</h3><p class="muted" style="margin-top:0">按时间顺序汇总三个群该窗口内分享的全部文件、链接、公众号文章。点击链接可在新窗口打开。</p>{cross_table}</section>
<div class="muted" style="text-align:center; padding:24px 0 8px; font-size:12px;">数据拉取：WeFlow HTTP API · 生成时间：{now_str} · 全程本地处理，无外传</div>
</div></div></body></html>'''

    with open(args.output, "w", encoding="utf-8") as f:
        f.write(html_out)
    print(f"[OK] HTML 已生成: {args.output}")
    print(f"     大小: {len(html_out)} 字符")


# ==================== 主入口 ====================
def main():
    parser = argparse.ArgumentParser(description="微信群聊每日总结工具", formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='cmd', required=True)

    p_fetch = sub.add_parser('fetch', help='拉取并解析消息')
    p_fetch.add_argument('--start-ts', type=int, default=None, help='时间窗起点（Unix 秒，北京时间）；与 --end-ts 同时省略时自动计算')
    p_fetch.add_argument('--end-ts', type=int, default=None, help='时间窗终点（Unix 秒，北京时间）；与 --start-ts 同时省略时自动计算')
    p_fetch.add_argument('--cutoff-time', type=str, default=DEFAULT_CUTOFF_TIME, help=f'自动窗口截止时间（默认 {DEFAULT_CUTOFF_TIME}）')
    p_fetch.add_argument('--run-date', type=str, default=None, help='自动窗口运行日期 YYYY-MM-DD（默认北京时间当天）')
    p_fetch.add_argument('--output-dir', type=str, default='.', help='输出目录（默认当前目录或 config.output_base_dir）')
    p_fetch.add_argument('--groups', type=str, default='', help='自定义群列表，格式: name1:talker1,name2:talker2')
    p_fetch.add_argument('--config', type=str, default=None, help=f'config.json 路径（默认 {CONFIG_PATH}）')

    p_build = sub.add_parser('build', help='生成 HTML 报告')
    p_build.add_argument('--data', type=str, required=True, help='categorized.json 路径')
    p_build.add_argument('--topics', type=str, required=True, help='topics.json 路径')
    p_build.add_argument('--output', type=str, required=True, help='输出 HTML 路径')

    args = parser.parse_args()
    if args.cmd == 'fetch':
        cmd_fetch(args)
    elif args.cmd == 'build':
        cmd_build(args)


if __name__ == '__main__':
    main()
