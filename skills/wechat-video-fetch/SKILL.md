---
name: wechat-video-fetch
description: Collect WeChat Channels (Weixin Shipinhao / video account) videos through Beeize/Jifengyun scrapers, export CSV/JSON results, and download videos locally by publish date. Use when the user asks to search a WeChat Channels account by name, get its username/finderName, run the account video-list scraper, configure a Beeize API key, produce a spreadsheet of a video account's works, or download the account videos.
---

# WeChat Video Fetch

Use this skill to turn a WeChat Channels account name into a CSV table of that account's videos and a local folder of downloaded MP4 files.

## Workflow

1. If the user has not configured a Beeize token, run the configuration command below.
2. Run the bundled script with the account name and desired video count.
3. By default, the script downloads each video from the CSV download URL into a Desktop folder named after the selected video account.
4. Local video filenames use publish date: `YYYY-MM-DD.mp4`; if multiple videos share a date, the script appends time as `YYYY-MM-DD_HHMMSS.mp4` to avoid overwrites.
5. Report the selected account, `username/finderName`, video count, CSV/JSON paths, local video folder, and failed download count.
6. If matching is uncertain, do not guess silently; show the candidates from the script error and ask which account is correct.

## First-Time Configuration

Prefer storing a path to the user's key file instead of copying the secret into the config:

```powershell
python <LOCAL_PATH> configure --key-file "<LOCAL_PATH>"
```

The script writes private config to:

```text
%USERPROFILE%\.codex\wechat-video-fetch\config.json
```

Never print the token value. It is also valid to use environment variable `BEEIZE_API_TOKEN` for one-off runs.

## Run Collection

Default: fetch all pages (`page_number = 0` in Beeize). If the user gives a desired number of videos, use `--count`; the script converts it to the required page count and trims the CSV to exactly that many rows when possible.

```powershell
python <LOCAL_PATH> run "account name" --output-dir "<LOCAL_PATH>"
```

This command is an end-to-end collection by default: it exports the spreadsheet/JSON and downloads MP4 files into `Desktop\<video account name>\`.

Collect a specific number of videos:

```powershell
python <LOCAL_PATH> run "account name" --count 30 --output-dir "<LOCAL_PATH>"
```

Use `--pages 1`, `--pages 4`, etc. only when the user explicitly wants to control Beeize page turns directly. Do not ask the user to convert counts to pages.

Use `--no-video-download` only when the user explicitly asks for metadata/table output without local videos.

Use `--video-output-dir "D:\some\folder"` only when the user explicitly requests a different local video folder.

Use `--download-media` only when the user explicitly asks Beeize itself to download media files. This is separate from the default local download step that follows the CSV `下载链接`.

## Outputs

The script writes:

- `*.csv`: UTF-8 BOM spreadsheet for Excel.
- `*.json`: full raw result payload.
- `*_summary.json`: selected account, run IDs, counts, output paths, and local video download summary.
- `Desktop\<video account name>\*.mp4`: downloaded videos named by publish date.

CSV columns include author nickname, `username/finderName`, work ID, publish time, description, like/comment/favorite/forward counts, duration, download URL, and cover URL.

## Confirmed Beeize Details

- API base: `https://api.beeize.com`
- Storage result base: `https://console.beeize.com/api/storages/result`
- Account search scraper: `755r23ex9mv7lh95f`
- Video list scraper: `hx5r23ex9mv7kz0vt`
