# -*- coding: utf-8 -*-
"""
公众号每日简报 - 按 URL 列表取正文（跳过 post_condition）
用于配合 weflow-wechat-extract：WeFlow 已检测到有更新的文章URL，直接用URL取正文。
避免 post_condition "只返回当天发文" 导致跨天文章遗漏的问题。

用法:
  python collect_by_urls.py --input stage1_result.json
  python collect_by_urls.py --input stage1_result.json --key JZLxxxx

输入 JSON 格式（weflow 阶段一输出）:
{
  "details": {
    "公众号名": [
      {"title": "标题", "time": 1234567890, "content": "<appmsg>...<url>...</url>...</appmsg>"},
      ...
    ]
  }
}

输出: brief_data.json（与 collect.py 格式兼容，可直接用 build_html.py 生成HTML）
"""
import json, urllib.request, urllib.parse, time, re, os, argparse, sys
from datetime import datetime, timezone, timedelta

if sys.platform == "win32" and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE = "https://www.dajiala.com/fbmain/monitor/v3"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(SCRIPT_DIR, "config.json")

def load_key(cli_key):
    if cli_key:
        config = {}
        if os.path.exists(CONFIG_PATH):
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                config = json.load(f)
        config["key"] = cli_key
        config["dajiala_key"] = cli_key
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=2)
        print(f"key已保存到 {CONFIG_PATH}")
        return cli_key
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            config = json.load(f)
            return config.get("key") or config.get("dajiala_key", "")
    return None

def api_article_detail(article_url, key):
    url = f"{BASE}/article_detail"
    params = urllib.parse.urlencode({"url": article_url, "key": key, "mode": "1"})
    req = urllib.request.Request(f"{url}?{params}")
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            if attempt < 2: time.sleep(1)
            else: return {"code": -999, "msg": str(e), "content": ""}

def clean_html(text):
    if not text: return ""
    text = re.sub(r'<img[^>]*/?>', '', text)
    text = re.sub(r'<[^>]+>', '', text)
    text = re.sub(r'&nbsp;', ' ', text)
    text = re.sub(r'&amp;', '&', text)
    text = re.sub(r'&lt;', '<', text)
    text = re.sub(r'&gt;', '>', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()

def extract_url(content):
    """从 appmsg XML 中提取文章 URL"""
    if not content: return ""
    m = re.search(r"<url>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</url>", content, re.S)
    return m.group(1).strip() if m else ""

def save_brief(path, articles, errors, remain_money):
    """原子写入进度，确保中断后可续跑，避免重复付费。"""
    payload = {
        "date": datetime.now().strftime("%Y-%m-%d"),
        "articles": articles,
        "errors": errors,
        "remain_money": remain_money,
        "source": "weflow_urls + article_detail",
    }
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)

def main():
    parser = argparse.ArgumentParser(description="按URL列表取文章正文（跳过post_condition）")
    parser.add_argument("--input", required=True, help="阶段一结果JSON文件路径")
    parser.add_argument("--key", help="dajiala.com API key（首次使用需配置，之后自动保存）")
    parser.add_argument("--no-resume", action="store_true", help="忽略已有 brief_data.json，全部重新拉取（会重复计费）")
    args = parser.parse_args()

    key = load_key(args.key)
    if not key:
        print("错误：未配置API key。请通过 --key 参数传入dajiala.com的key")
        sys.exit(1)

    # 读取阶段一结果
    with open(args.input, "r", encoding="utf-8") as f:
        stage1 = json.load(f)

    details = stage1.get("details", {})
    work_dir = os.getcwd()
    tz = timezone(timedelta(hours=8))

    # 收集所有文章（账号 + URL + 标题 + 时间）
    articles_to_fetch = []
    for account, arts in details.items():
        for art in arts:
            url = extract_url(art.get("content", ""))
            if url:
                articles_to_fetch.append({
                    "account": account,
                    "title": art.get("title", ""),
                    "url": url,
                    "weflow_time": art.get("time", 0),
                })

    print(f"工作目录: {work_dir}")
    print(f"待取正文文章数: {len(articles_to_fetch)}")
    print("=" * 60)
    print("直接用WeFlow提取的URL调 article_detail（跳过 post_condition）")
    print("=" * 60)

    brief_path = os.path.join(work_dir, "brief_data.json")
    all_articles = []
    remain_money = None
    errors = []

    cached = {}
    if not args.no_resume and os.path.exists(brief_path):
        try:
            with open(brief_path, "r", encoding="utf-8") as f:
                previous = json.load(f)
            cached = {a.get("url"): a for a in previous.get("articles", []) if a.get("url")}
            remain_money = previous.get("remain_money")
            if cached:
                print(f"检测到断点缓存: {len(cached)} 篇，已完成 URL 将跳过计费")
        except Exception as e:
            print(f"[WARN] 断点缓存读取失败，将重新拉取: {e}")

    for i, item in enumerate(articles_to_fetch):
        if item["url"] in cached:
            all_articles.append(cached[item["url"]])
            print(f"  [{i+1:2d}/{len(articles_to_fetch)}] [{item['account']}] 已缓存，跳过")
            continue

        detail = api_article_detail(item["url"], key)
        code = detail.get("code", -1)
        remain = detail.get("remain_money")
        if remain is not None: remain_money = remain

        if code == 0:
            art_data = {
                "title": detail.get("title", item["title"]),
                "url": item["url"],
                "digest": detail.get("desc", ""),
                "post_time_str": detail.get("pubtime", ""),
                "position": 1,
                "original": detail.get("copyright_stat", 0),
                "item_show_type": 0,
                "_account": item["account"],
                "_mp_name": detail.get("nick_name", item["account"]),
                "_head_img": detail.get("mp_head_img", ""),
                "_content_full": clean_html(detail.get("content", "")),
                "_author": detail.get("author", ""),
                "_ip": detail.get("ip_wording", ""),
            }
            all_articles.append(art_data)
            t_str = datetime.fromtimestamp(item["weflow_time"], tz).strftime("%m-%d %H:%M")
            print(f"  [{i+1:2d}/{len(articles_to_fetch)}] [{item['account']}] {t_str} | {art_data['title'][:35]}... {len(art_data['_content_full'])}字  余额{remain}")
        else:
            errors.append({"name": item["account"], "url": item["url"], "code": code, "msg": detail.get("msg", "")})
            print(f"  [{i+1:2d}/{len(articles_to_fetch)}] [{item['account']}] 失败 code={code} {detail.get('msg','')}  余额{remain}")
        save_brief(brief_path, all_articles, errors, remain_money)
        time.sleep(0.25)

    print(f"\n完成: {len(all_articles)}/{len(articles_to_fetch)} 篇成功, 余额 {remain_money}")

    # 保存数据（格式与 collect.py 兼容）
    save_brief(brief_path, all_articles, errors, remain_money)
    print(f"\n数据已保存: {brief_path}")
    print(f"下一步: 为每篇文章生成AI摘要写入 summaries.json，然后运行 build_html.py")

if __name__ == "__main__":
    main()
