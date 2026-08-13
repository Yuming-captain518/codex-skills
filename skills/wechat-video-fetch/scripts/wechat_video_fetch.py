#!/usr/bin/env python3
"""Fetch WeChat Channels account videos through Beeize scrapers.

Usage:
    python wechat_video_fetch.py "视频号账号名称"
"""

from __future__ import annotations

import argparse
import csv
import getpass
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


API_BASE = "https://api.beeize.com"
CONSOLE_BASE = "https://console.beeize.com"

ACCOUNT_SEARCH_SCRAPER_ID = "755r23ex9mv7lh95f"
VIDEO_LIST_SCRAPER_ID = "hx5r23ex9mv7kz0vt"
ITEMS_PER_PAGE = 15

DEFAULT_CONFIG_FILE = (
    Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    / "wechat-video-fetch"
    / "config.json"
)
TERMINAL_STATUSES = {"SUCCEEDED", "FAILED", "TIMEOUT", "ABORTED"}
DOWNLOAD_WORKERS = 4


def parse_publish_time(value: Any) -> datetime | None:
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def split_pinned_downloads(
    videos: list[dict[str, Any]], pinned_age_days: int | None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not pinned_age_days:
        return videos, []
    cutoff = datetime.now() - timedelta(days=pinned_age_days)
    parsed = [parse_publish_time(video_row(item).get("发布时间")) for item in videos]
    recent_count = sum(1 for value in parsed if value and value >= cutoff)
    # Avoid treating an inactive account's entire first page as pinned. An old
    # item is only an outlier when the same page also contains several recent works.
    if recent_count < 3:
        return videos, []
    downloadable: list[dict[str, Any]] = []
    pinned: list[dict[str, Any]] = []
    for item, published in zip(videos, parsed):
        (pinned if published and published < cutoff else downloadable).append(item)
    return downloadable, pinned


class BeeizeError(RuntimeError):
    pass


def read_config(config_file: Path = DEFAULT_CONFIG_FILE) -> dict[str, Any]:
    if not config_file.exists():
        return {}
    try:
        return json.loads(config_file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BeeizeError(f"Config file is not valid JSON: {config_file}") from exc


def write_config(config: dict[str, Any], config_file: Path = DEFAULT_CONFIG_FILE) -> Path:
    config_file.parent.mkdir(parents=True, exist_ok=True)
    config_file.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    return config_file


def read_token(path: str | None = None) -> str:
    env_token = os.environ.get("BEEIZE_API_TOKEN", "").strip()
    if env_token:
        return env_token

    config = read_config()
    token = str(config.get("token") or "").strip()
    if token:
        return token

    key_file = path or config.get("key_file")
    if not key_file:
        raise BeeizeError(
            "Beeize token is not configured. Run: "
            "python scripts/wechat_video_fetch.py configure --key-file <path>"
        )

    token = Path(str(key_file)).read_text(encoding="utf-8").strip()
    if not token:
        raise BeeizeError(f"Key file is empty: {key_file}")
    return token


def http_json(
    method: str,
    url: str,
    token: str,
    body: dict[str, Any] | None = None,
    timeout: int = 120,
) -> dict[str, Any]:
    data = None
    headers = {"beeize-api-token": token}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"

    attempts = 5 if method == "GET" else 1
    for attempt in range(1, attempts + 1):
        request = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(request, timeout=timeout) as response:
                raw = response.read()
            break
        except HTTPError as exc:
            text = exc.read().decode("utf-8", errors="replace")
            raise BeeizeError(f"HTTP {exc.code} from {url}: {text}") from exc
        except (URLError, ConnectionError) as exc:
            if attempt == attempts:
                raise BeeizeError(f"Network error for {url}: {exc}") from exc
            delay = attempt * 3
            print(f"temporary network error; retry GET {attempt}/{attempts} in {delay}s")
            time.sleep(delay)

    try:
        return json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        preview = raw[:500].decode("utf-8", errors="replace")
        raise BeeizeError(f"Non-JSON response from {url}: {preview}") from exc


def run_scraper(
    token: str,
    scraper_id: str,
    input_data: dict[str, Any],
    timeout_secs: int = 600,
    memory_mbytes: int = 2048,
) -> dict[str, Any]:
    payload = {
        "input": input_data,
        "runOptions": {
            "buildTag": "latest",
            "timeoutSecs": timeout_secs,
            "memoryMbytes": memory_mbytes,
        },
    }
    result = http_json(
        "POST",
        f"{API_BASE}/v1/scrapers/{scraper_id}/run",
        token,
        body=payload,
        timeout=60,
    )
    if result.get("code") != 0:
        raise BeeizeError(f"Run scraper failed: {result}")
    return result["data"]


def get_run(token: str, run_id: str) -> dict[str, Any]:
    result = http_json("GET", f"{API_BASE}/v1/runs/{run_id}", token, timeout=60)
    if result.get("code") != 0:
        raise BeeizeError(f"Get run failed: {result}")
    return result["data"]


def wait_for_run(token: str, run_id: str, max_wait_secs: int = 900) -> dict[str, Any]:
    deadline = time.monotonic() + max_wait_secs
    last_status = None
    while True:
        run = get_run(token, run_id)
        status = run.get("status")
        if status != last_status:
            print(f"run {run_id}: {status}")
            last_status = status
        if status in TERMINAL_STATUSES:
            if status != "SUCCEEDED":
                raise BeeizeError(f"Run ended with status {status}: {run_id}")
            return run
        if time.monotonic() > deadline:
            raise BeeizeError(f"Timed out waiting for run: {run_id}")
        time.sleep(5)


def get_storage_results(
    token: str,
    storage_id: str,
    run_id: str,
    limit: int = 100,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    offset = 0
    total: int | None = None

    while total is None or offset < total:
        params = urlencode(
            {
                "storageId": storage_id,
                "runId": run_id,
                "storageType": 0,
                "limit": min(limit, 100),
                "offset": offset,
            }
        )
        result = http_json(
            "GET",
            f"{CONSOLE_BASE}/api/storages/result?{params}",
            token,
            timeout=180,
        )
        if result.get("code") != 0:
            raise BeeizeError(f"Get storage results failed: {result}")

        data = result.get("data") or {}
        page_items = data.get("items") or []
        total = int(data.get("total") or len(page_items))
        items.extend(page_items)

        if not page_items:
            break
        offset += len(page_items)

    return items


def strip_html(text: Any) -> str:
    if text is None:
        return ""
    return re.sub(r"<[^>]+>", "", str(text)).strip()


def safe_windows_name(text: Any, fallback: str) -> str:
    name = re.sub(r'[\\/:*?"<>|]+', "_", strip_html(text)).strip().strip(".")
    return name or fallback


def desktop_path() -> Path:
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as key:
                value, _ = winreg.QueryValueEx(key, "Desktop")
            return Path(os.path.expandvars(value))
        except Exception:
            pass
    return Path.home() / "Desktop"


def normalize_name(text: Any) -> str:
    return "".join(ch for ch in strip_html(text).lower() if ch.isalnum())


def first_media(item: dict[str, Any]) -> dict[str, Any]:
    media = (((item.get("objectDesc") or {}).get("media")) or [])
    return media[0] if media else {}


def account_nickname(item: dict[str, Any]) -> str:
    return strip_html(item.get("nickname") or (item.get("Contact") or {}).get("nickname"))


def choose_account(search_items: list[dict[str, Any]], account_name: str) -> dict[str, Any]:
    if not search_items:
        raise BeeizeError(f"No account found for: {account_name}")

    normalized = normalize_name(account_name)
    for item in search_items:
        candidate = normalize_name(account_nickname(item))
        if candidate == normalized:
            return item

    for item in search_items:
        candidate = normalize_name(account_nickname(item))
        if normalized and candidate and (normalized in candidate or candidate in normalized):
            return item

    scored = sorted(
        (
            (
                SequenceMatcher(None, normalized, normalize_name(account_nickname(item))).ratio(),
                item,
            )
            for item in search_items
        ),
        key=lambda pair: pair[0],
        reverse=True,
    )
    if scored and scored[0][0] >= 0.82:
        return scored[0][1]

    candidates = []
    for score, item in scored[:5]:
        candidates.append(
            {
                "nickname": account_nickname(item),
                "username": account_username(item) if (item.get("username") or (item.get("Contact") or {}).get("username")) else "",
                "score": round(score, 3),
            }
        )
    raise BeeizeError(
        "No confident account match. Candidates: "
        + json.dumps(candidates, ensure_ascii=False)
    )


def search_account(token: str, account_name: str, exact: bool) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    search_run = run_scraper(
        token,
        ACCOUNT_SEARCH_SCRAPER_ID,
        {
            "start_urls": [{"url": account_name, "_key": 0}],
            "keyword_match": exact,
        },
    )
    search_run = wait_for_run(token, search_run["id"])
    search_items = get_storage_results(token, search_run["datasetId"], search_run["id"])
    return search_run, search_items


def account_username(item: dict[str, Any]) -> str:
    contact = item.get("Contact") or item.get("contact") or {}
    username = item.get("username") or contact.get("username") or item.get("finderName")
    if not username:
        raise BeeizeError(f"Search result does not contain username/finderName: {item}")
    return str(username)


def resolve_page_number(count: int | None, pages: int | None) -> tuple[int, int | None]:
    if count is not None and count < 0:
        raise BeeizeError("--count must be 0 or a positive integer")
    if pages is not None and pages < 0:
        raise BeeizeError("--pages must be 0 or a positive integer")

    if count is not None:
        if count == 0:
            return 0, None
        return (count + ITEMS_PER_PAGE - 1) // ITEMS_PER_PAGE, count

    if pages is not None:
        return pages, None

    return 0, None


def video_row(item: dict[str, Any]) -> dict[str, Any]:
    media = first_media(item)
    contact = item.get("contact") or {}
    description = item.get("description") or (item.get("objectDesc") or {}).get("description")
    return {
        "作者昵称": strip_html(item.get("nickname") or contact.get("nickname")),
        "username/finderName": item.get("finderName") or item.get("username") or contact.get("username"),
        "作品ID": item.get("displayid") or item.get("id"),
        "发布时间": item.get("publish_time") or "",
        "描述": strip_html(description),
        "点赞数": item.get("likeCount"),
        "评论数": item.get("commentCount"),
        "收藏数": item.get("fav_count"),
        "转发数": item.get("forwardCount"),
        "视频时长秒": media.get("videoPlayLen") or media.get("duration"),
        "下载链接": item.get("download_url") or media.get("url"),
        "封面链接": media.get("coverUrl") or media.get("thumbUrl") or media.get("fullCoverUrl"),
    }


def video_download_plan(videos: list[dict[str, Any]], output_dir: Path) -> list[dict[str, Any]]:
    rows = [video_row(item) for item in videos]
    date_counts: dict[str, int] = {}
    for row in rows:
        published = str(row.get("发布时间") or "").strip()
        if published:
            date_name = published.split()[0]
        else:
            date_name = "unknown-date"
        date_counts[date_name] = date_counts.get(date_name, 0) + 1

    plan = []
    for index, row in enumerate(rows, start=1):
        url = str(row.get("下载链接") or "").strip()
        published = str(row.get("发布时间") or "").strip()
        work_id = str(row.get("作品ID") or index).strip()
        if not url:
            continue
        if published:
            date_name = published.split()[0]
            if date_counts.get(date_name, 0) > 1 and len(published.split()) > 1:
                time_name = re.sub(r"[^0-9]", "", published.split()[1])
                filename = f"{date_name}_{time_name}.mp4"
            else:
                filename = f"{date_name}.mp4"
        else:
            filename = f"unknown-date_{safe_windows_name(work_id, str(index))}.mp4"
        plan.append({"url": url, "target": output_dir / filename})
    return plan


def download_video_file(url: str, target: Path) -> tuple[str, Path, int, str]:
    if target.exists() and target.stat().st_size > 0:
        return "skipped", target, target.stat().st_size, ""

    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(target.suffix + ".part")
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"
        ),
        "Accept": "video/mp4,video/*,*/*;q=0.8",
    }
    last_error = ""
    for attempt in range(1, 4):
        try:
            request = Request(url, headers=headers)
            with urlopen(request, timeout=90) as response, part.open("wb") as file:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    file.write(chunk)
            if part.stat().st_size == 0:
                raise BeeizeError("downloaded empty file")
            part.replace(target)
            return "downloaded", target, target.stat().st_size, ""
        except Exception as exc:
            last_error = str(exc)
            if part.exists():
                part.unlink()
            time.sleep(attempt * 2)
    return "failed", target, 0, last_error


def download_videos(videos: list[dict[str, Any]], output_dir: Path) -> dict[str, Any]:
    plan = video_download_plan(videos, output_dir)
    results: list[tuple[str, Path, int, str]] = []
    if not plan:
        return {
            "videoDir": str(output_dir),
            "total": 0,
            "ok": 0,
            "downloaded": 0,
            "skipped": 0,
            "failed": 0,
            "failures": [],
        }

    print(f"download videos: {len(plan)} files -> {output_dir}")
    with ThreadPoolExecutor(max_workers=DOWNLOAD_WORKERS) as pool:
        futures = [
            pool.submit(download_video_file, item["url"], item["target"])
            for item in plan
        ]
        for done, future in enumerate(as_completed(futures), start=1):
            result = future.result()
            results.append(result)
            status, target, size, error = result
            if status == "failed":
                print(f"[{done}/{len(plan)}] FAILED {target.name}: {error}")
            else:
                print(f"[{done}/{len(plan)}] {status.upper()} {target.name} {size} bytes")

    failures = [
        {"file": str(target), "error": error}
        for status, target, _, error in results
        if status == "failed"
    ]
    return {
        "videoDir": str(output_dir),
        "total": len(plan),
        "ok": sum(1 for status, *_ in results if status in {"downloaded", "skipped"}),
        "downloaded": sum(1 for status, *_ in results if status == "downloaded"),
        "skipped": sum(1 for status, *_ in results if status == "skipped"),
        "failed": len(failures),
        "failures": failures,
    }


def write_outputs(
    output_dir: Path,
    account_name: str,
    search_run: dict[str, Any],
    account_item: dict[str, Any],
    video_run: dict[str, Any],
    videos: list[dict[str, Any]],
    page_number: int,
    requested_count: int | None,
    fetched_count: int,
) -> tuple[Path, Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_name = re.sub(r'[\\/:*?"<>|\s]+', "_", account_name).strip("_") or "account"

    raw_path = output_dir / f"{safe_name}_{timestamp}.json"
    csv_path = output_dir / f"{safe_name}_{timestamp}.csv"
    summary_path = output_dir / f"{safe_name}_{timestamp}_summary.json"

    raw_payload = {
        "accountName": account_name,
        "searchRun": search_run,
        "selectedAccount": account_item,
        "videoRun": video_run,
        "collection": {
            "requestedCount": requested_count,
            "pageNumber": page_number,
            "fetchedVideoCount": fetched_count,
            "exportedVideoCount": len(videos),
            "itemsPerPage": ITEMS_PER_PAGE,
        },
        "videos": videos,
    }
    raw_path.write_text(json.dumps(raw_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    rows = [video_row(item) for item in videos]
    fieldnames = list(rows[0].keys()) if rows else list(video_row({}).keys())
    with csv_path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    summary = {
        "accountName": account_name,
        "selectedNickname": strip_html(
            account_item.get("nickname") or (account_item.get("Contact") or {}).get("nickname")
        ),
        "usernameOrFinderName": account_username(account_item),
        "searchRunId": search_run.get("id"),
        "videoRunId": video_run.get("id"),
        "requestedCount": requested_count,
        "pageNumber": page_number,
        "fetchedVideoCount": fetched_count,
        "videoCount": len(videos),
        "csv": str(csv_path),
        "rawJson": str(raw_path),
    }
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return csv_path, raw_path, summary_path


def configure(args: argparse.Namespace) -> int:
    config = read_config()
    if args.key_file:
        key_file = str(Path(args.key_file).expanduser())
        token = Path(key_file).read_text(encoding="utf-8").strip()
        if not token:
            raise BeeizeError(f"Key file is empty: {key_file}")
        config = {"key_file": key_file}
    else:
        token = args.token or getpass.getpass("beeize-api-token: ").strip()
        if not token:
            raise BeeizeError("Token is empty")
        config = {"token": token}

    config_path = write_config(config)
    # Probe auth without printing the secret.
    http_json("GET", f"{API_BASE}/v1/runs?limit=1&offset=0&asc=0", token, timeout=60)
    print(f"configured: {config_path}")
    print("token check: ok")
    return 0


def run(args: argparse.Namespace) -> int:
    token = read_token(args.key_file)

    if args.finder_name:
        search_run = {}
        account_item = {
            "nickname": args.nickname or args.account_name,
            "username": args.finder_name,
        }
        print(f"reuse finderName: {args.finder_name}")
    else:
        exact = not args.no_exact
        print(f"search account: {args.account_name} (exact={exact})")
        search_run, search_items = search_account(token, args.account_name, exact)
        if not search_items and exact:
            print("exact search returned 0 accounts, retrying fuzzy search")
            search_run, search_items = search_account(token, args.account_name, False)
        account_item = choose_account(search_items, args.account_name)
    username = account_username(account_item)
    nickname = strip_html(account_item.get("nickname") or (account_item.get("Contact") or {}).get("nickname"))
    print(f"selected account: {nickname} / {username}")

    page_number, requested_count = resolve_page_number(args.count, args.pages)
    count_label = "all" if requested_count is None else requested_count
    print(f"fetch videos: count={count_label}, pages={page_number}")
    if args.video_run_id:
        print(f"resume video run: {args.video_run_id}")
        video_run = {"id": args.video_run_id}
    else:
        video_run = run_scraper(
            token,
            VIDEO_LIST_SCRAPER_ID,
            {
                "start_urls": [{"url": username, "_key": 0}],
                "page_number": page_number,
                "last_buffer": "",
                "download_media": args.download_media,
            },
        )
    max_wait_secs = 3600 if page_number == 0 else max(900, page_number * 180)
    video_run = wait_for_run(token, video_run["id"], max_wait_secs=max_wait_secs)
    videos = get_storage_results(token, video_run["datasetId"], video_run["id"])
    fetched_count = len(videos)
    if requested_count is not None:
        videos = videos[:requested_count]

    csv_path, raw_path, summary_path = write_outputs(
        Path(args.output_dir),
        args.account_name,
        search_run,
        account_item,
        video_run,
        videos,
        page_number,
        requested_count,
        fetched_count,
    )
    video_download_summary = None
    if not args.no_video_download:
        video_dir_name = safe_windows_name(nickname or args.account_name, "videos")
        video_output_dir = Path(args.video_output_dir) if args.video_output_dir else desktop_path() / video_dir_name
        downloadable_videos, pinned_videos = split_pinned_downloads(videos, args.skip_pinned_days)
        if pinned_videos:
            dates = [video_row(item).get("发布时间") for item in pinned_videos]
            print(f"skip pinned downloads: {len(pinned_videos)} older than {args.skip_pinned_days} days: {dates}")
        video_download_summary = download_videos(downloadable_videos, video_output_dir)
        video_download_summary["pinnedSkipped"] = len(pinned_videos)
        video_download_summary["pinnedItems"] = [
            {
                "workId": video_row(item).get("作品ID"),
                "publishTime": video_row(item).get("发布时间"),
                "description": video_row(item).get("描述"),
            }
            for item in pinned_videos
        ]
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        summary["localVideos"] = video_download_summary
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"done: {len(videos)} videos")
    print(f"csv: {csv_path}")
    print(f"raw: {raw_path}")
    print(f"summary: {summary_path}")
    if video_download_summary:
        print(f"videos: {video_download_summary['videoDir']}")
        print(
            "video download: "
            f"ok={video_download_summary['ok']} failed={video_download_summary['failed']}"
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Fetch WeChat Channels videos through Beeize.")
    subparsers = parser.add_subparsers(dest="command")

    configure_parser = subparsers.add_parser("configure", help="Store Beeize token configuration")
    configure_group = configure_parser.add_mutually_exclusive_group(required=True)
    configure_group.add_argument("--key-file", help="Path to a file containing beeize-api-token")
    configure_group.add_argument(
        "--token",
        nargs="?",
        const="",
        help="beeize-api-token value; omit the value to enter interactively",
    )
    configure_parser.set_defaults(func=configure)

    run_parser = subparsers.add_parser("run", help="Fetch videos for a WeChat Channels account")
    run_parser.add_argument("account_name", help="视频号账号名称，例如：人民日报")
    run_parser.add_argument("--key-file", help="临时使用指定 beeize-api-token 文件，不写入配置")
    run_parser.add_argument("--finder-name", help="已知 username/finderName 时跳过账号搜索，节省搜索额度")
    run_parser.add_argument("--nickname", help="与 --finder-name 一起使用的账号昵称")
    run_parser.add_argument("--video-run-id", help="接续已创建的视频采集任务，避免重复创建和计费")
    amount_group = run_parser.add_mutually_exclusive_group()
    amount_group.add_argument("--count", type=int, help="采集视频条数，0 表示全部")
    amount_group.add_argument("--pages", type=int, help="按翻页次数采集，0 表示全部，约 15 条/页")
    run_parser.add_argument("--output-dir", default="outputs", help="输出目录")
    run_parser.add_argument("--download-media", action="store_true", help="让采集器下载媒体文件")
    run_parser.add_argument(
        "--no-video-download",
        action="store_true",
        help="只采集表格/JSON，不按下载链接下载本地视频",
    )
    run_parser.add_argument(
        "--video-output-dir",
        help="本地视频下载目录；默认是桌面上的视频号名称文件夹",
    )
    run_parser.add_argument("--no-exact", action="store_true", help="账号搜索不启用精准匹配")
    run_parser.add_argument(
        "--skip-pinned-days",
        type=int,
        help="仅下载发布时间在最近 N 天内的视频；更早的首屏项目按置顶处理，仍保留在 CSV/JSON",
    )
    run_parser.set_defaults(func=run)

    return parser


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # Backward compatible shorthand: script.py "账号名" --pages 0
    if argv and argv[0] not in {"configure", "run", "-h", "--help"}:
        argv.insert(0, "run")

    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 2
    return args.func(args)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BeeizeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
