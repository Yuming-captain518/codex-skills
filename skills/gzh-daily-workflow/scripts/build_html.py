# -*- coding: utf-8 -*-
"""
公众号每日简报 - HTML生成脚本
读取 brief_data.json + summaries.json，生成纯文字整齐排版的HTML简报

用法:
  python build_html.py                      # 在含 brief_data.json 和 summaries.json 的目录运行
  python build_html.py --work-dir /path     # 指定工作目录
"""
import json, os, argparse, sys
from datetime import datetime
from collections import defaultdict

def esc(text):
    if not text: return ""
    return (str(text).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))

def type_label(val):
    return {0: "", 5: "视频", 7: "音乐", 8: "图片", 10: "文字", 11: "转载"}.get(val, "")

def main():
    parser = argparse.ArgumentParser(description="生成HTML简报")
    parser.add_argument("--work-dir", default=".", help="工作目录（含brief_data.json和summaries.json）")
    args = parser.parse_args()
    work_dir = os.path.abspath(args.work_dir)

    brief_path = os.path.join(work_dir, "brief_data.json")
    if not os.path.exists(brief_path):
        print(f"错误: 找不到 {brief_path}，请先运行 collect.py")
        sys.exit(1)
    with open(brief_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    summaries = {}
    sum_path = os.path.join(work_dir, "summaries.json")
    if os.path.exists(sum_path):
        with open(sum_path, "r", encoding="utf-8") as f:
            summaries = json.load(f)
    else:
        print(f"警告: 找不到 {sum_path}，简报将不含AI摘要")

    articles = data.get("articles", [])
    errors = data.get("errors", [])
    date_str = data.get("date", datetime.now().strftime("%Y-%m-%d"))
    remain = data.get("remain_money", "")

    groups = defaultdict(list)
    for art in articles:
        groups[art.get("_mp_name", art.get("_account", ""))].append(art)

    total_accounts = len(groups)
    total_articles = len(articles)
    no_post_accounts = []
    # 推断未发文账号：在errors中code=0但无数据的，以及不在groups里的
    account_set = set(a.get("_account", "") for a in articles)
    found_set = set(a.get("_account", "") for a in articles)
    error_names = set(e["name"] for e in errors if e.get("code") == 105)
    not_found = [e["name"] for e in errors if e.get("code") == 105]

    cards_html = []
    for mp_name, arts in groups.items():
        arts_html = []
        for art in arts:
            title = esc(art.get("title", ""))
            digest = esc(art.get("digest", ""))
            url = esc(art.get("url", ""))
            post_time = esc(art.get("post_time_str", ""))
            author = esc(art.get("_author", ""))
            ip = esc(art.get("_ip", ""))
            orig = art.get("original", 0)
            item_type = art.get("item_show_type", 0)
            pos = art.get("position", 1)
            summary = summaries.get(art.get("url", ""), "")

            tags = []
            if orig == 1: tags.append('<span class="tag tag-orig">原创</span>')
            if orig == 2: tags.append('<span class="tag tag-repost">转载</span>')
            if type_label(item_type): tags.append(f'<span class="tag tag-type">{type_label(item_type)}</span>')
            if pos > 1: tags.append(f'<span class="tag tag-pos">第{pos}条</span>')
            tags_html = " ".join(tags)

            meta_parts = []
            if post_time: meta_parts.append(post_time)
            if author: meta_parts.append(f"作者: {author}")
            if ip: meta_parts.append(f"IP: {ip}")
            meta_html = " · ".join(meta_parts)

            summary_html = f'<div class="summary">{esc(summary)}</div>' if summary else ""

            arts_html.append(f'''
        <div class="article">
          <div class="article-head">
            <span class="num">{pos}.</span>
            <a href="{url}" target="_blank" class="title">{title}</a>
            {tags_html}
          </div>
          {f'<div class="digest">{digest}</div>' if digest else ''}
          {summary_html}
          <div class="meta-row">
            <span class="meta">{meta_html}</span>
            <a href="{url}" target="_blank" class="read-link">阅读原文 →</a>
          </div>
        </div>''')

        cards_html.append(f'''
    <section class="account">
      <div class="account-head">▍ {esc(mp_name)} <span class="count">· {len(arts)} 篇</span></div>
      {''.join(arts_html)}
    </section>''')

    no_post_html = ""
    if not_found:
        no_post_html = f'''
    <div class="info info-warn">
      <div class="info-title">未匹配到公众号（{len(not_found)} 个，需核对名称或改用biz参数）</div>
      <div class="info-content">{' · '.join(not_found)}</div>
    </div>'''

    html = f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>公众号每日简报 · {date_str}</title>
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  body {{ font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
         background: #f5f5f7; color: #1d1d1f; line-height: 1.7; font-size: 14px; }}
  .container {{ max-width: 760px; margin: 0 auto; padding: 24px 20px 60px; }}
  .header {{ padding: 32px 24px; background: #1d1d1f; color: #fff;
            border-radius: 12px; margin-bottom: 24px; text-align: center; }}
  .header h1 {{ font-size: 22px; font-weight: 600; margin-bottom: 6px; letter-spacing: 1px; }}
  .header .date {{ font-size: 13px; opacity: 0.7; margin-bottom: 18px; }}
  .header .stats {{ display: flex; justify-content: center; gap: 32px; }}
  .header .stat {{ text-align: center; }}
  .header .stat-num {{ font-size: 22px; font-weight: 600; }}
  .header .stat-label {{ font-size: 11px; opacity: 0.6; margin-top: 2px; }}
  .account {{ background: #fff; border-radius: 10px; margin-bottom: 16px;
              box-shadow: 0 1px 2px rgba(0,0,0,0.04); overflow: hidden; }}
  .account-head {{ padding: 12px 20px; background: #fafafa; font-size: 14px;
                   font-weight: 600; color: #1d1d1f; border-bottom: 1px solid #ececec; }}
  .account-head .count {{ font-weight: 400; color: #888; font-size: 12px; }}
  .article {{ padding: 16px 20px; border-bottom: 1px solid #f0f0f0; }}
  .article:last-child {{ border-bottom: none; }}
  .article-head {{ display: flex; align-items: baseline; gap: 8px; margin-bottom: 8px; flex-wrap: wrap; }}
  .num {{ color: #999; font-size: 13px; font-weight: 500; flex-shrink: 0; }}
  .title {{ font-size: 15px; font-weight: 600; color: #1d1d1f; text-decoration: none; line-height: 1.5; }}
  .title:hover {{ color: #667eea; text-decoration: underline; }}
  .tag {{ font-size: 10px; padding: 1px 6px; border-radius: 3px; font-weight: 500; flex-shrink: 0; }}
  .tag-orig {{ background: #e8f5e9; color: #2e7d32; }}
  .tag-repost {{ background: #fff3e0; color: #e65100; }}
  .tag-type {{ background: #e3f2fd; color: #1565c0; }}
  .tag-pos {{ background: #f3e5f5; color: #7b1fa2; }}
  .digest {{ font-size: 12px; color: #888; margin-bottom: 8px; font-style: italic; padding-left: 22px; }}
  .summary {{ background: #f5f7fb; border-left: 3px solid #667eea; padding: 10px 14px;
              font-size: 13px; color: #3a3a4a; line-height: 1.75; margin: 8px 0 10px;
              border-radius: 0 4px 4px 0; }}
  .meta-row {{ display: flex; justify-content: space-between; align-items: center;
               padding-left: 22px; margin-top: 6px; font-size: 11px; color: #aaa; }}
  .meta {{ flex: 1; }}
  .read-link {{ color: #667eea; text-decoration: none; font-size: 12px; font-weight: 500; flex-shrink: 0; }}
  .read-link:hover {{ text-decoration: underline; }}
  .info {{ background: #fff; border-radius: 10px; padding: 12px 20px; margin-bottom: 16px;
           box-shadow: 0 1px 2px rgba(0,0,0,0.04); }}
  .info-warn {{ border-left: 3px solid #ff9500; }}
  .info-title {{ font-size: 13px; font-weight: 600; margin-bottom: 4px; color: #515154; }}
  .info-content {{ font-size: 12px; color: #888; line-height: 1.7; }}
  .footer {{ text-align: center; padding: 24px 0; font-size: 11px; color: #aaa; }}
</style>
</head>
<body>
<div class="container">
  <div class="header">
    <h1>公众号每日简报</h1>
    <div class="date">{date_str}</div>
    <div class="stats">
      <div class="stat"><div class="stat-num">{total_accounts}</div><div class="stat-label">个公众号发文</div></div>
      <div class="stat"><div class="stat-num">{total_articles}</div><div class="stat-label">篇文章</div></div>
    </div>
  </div>
  {''.join(cards_html)}
  {no_post_html}
  <div class="footer">数据源：dajiala.com · post_condition + article_detail · AI 摘要<br>剩余余额 ¥{remain}</div>
</div>
</body>
</html>'''

    out_path = os.path.join(work_dir, "daily_brief.html")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"HTML简报已生成: {out_path}")
    print(f"发文公众号: {total_accounts} 个, 文章: {total_articles} 篇")

if __name__ == "__main__":
    main()
