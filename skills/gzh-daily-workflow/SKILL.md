---
name: gzh-daily-workflow
description: 公众号每日推文检测+AI简报+长图+飞书推送全流程。通过 WeFlow 检测公众号更新，用 dajiala API 拉取正文生成AI摘要HTML，转长图推送飞书。首次使用需配置 WeFlow/dajiala/飞书CLI/公众号列表。触发词：公众号工作流、配置公众号检测、公众号每日简报、公众号长图推送。
---

# 公众号每日工作流

## 概述

完整流程：WeFlow 检测公众号更新 → dajiala API 拉取文章正文 → 生成 AI 摘要 HTML → 转长图 → 推送飞书。

支持手动运行和定时自动化任务。所有配置首次设置后自动保存，后续无需重复输入。

## 前置条件

| 依赖 | 说明 | 首次配置 |
|------|------|---------|
| WeFlow | 微信数据本地 API 服务（需在 PC 安装 WeFlow 客户端并登录微信） | 端口 + Access Token |
| dajiala.com API | 公众号文章正文获取（付费，约0.03元/篇） | 注册充值获取 API key |
| lark-cli | 飞书命令行工具（npm 全局安装） | 安装 + 登录飞书应用 |
| Python 3.x | 运行数据收集和 HTML 生成脚本 | 通常已有 |
| Node.js + Playwright | HTML 转长图截图 | 安装 playwright 包 |
| Edge/Chrome 浏览器 | Playwright 截图用 | Windows 通常有 Edge |

## 首次配置引导（智能体执行）

**当用户首次使用此 skill 时，按以下步骤引导配置。每完成一步，保存到 `scripts/config.json`。**

### 步骤 1：WeFlow 配置

1. 询问用户是否已安装 WeFlow 客户端并登录微信
2. 引导用户在 WeFlow 设置 → HTTP API 服务中找到端口和 Access Token
3. 验证连通性：`curl -s "http://127.0.0.1:{port}/api/v1/health" -H "Authorization: Bearer {token}"`
4. 再验证 token：`curl -s "http://127.0.0.1:{port}/api/v1/contacts?limit=1" -H "Authorization: Bearer {token}"`
5. 若 health 不通 → 提示启动 WeFlow；若返回 -3999 → 提示登录微信
6. 保存：`{"weflow_port": 5031, "weflow_token": "xxx"}`

### 步骤 2：dajiala API key 配置

1. 引导用户访问 https://www.dajiala.com 注册账号并充值
2. 在个人中心获取 API key（格式 JZLxxxxxxxxxxxx）
3. 保存：`{"dajiala_key": "JZLxxx"}`

### 步骤 3：公众号列表配置

1. 询问用户要检测哪些公众号（支持批量输入，逗号或换行分隔）
2. 保存为列表：`{"accounts": ["__WECHAT_ACCOUNT_11__", "__WECHAT_ACCOUNT_13__", ...]}`
3. 建议用户先确认这些公众号已在微信中订阅（WeFlow 只能读取已订阅的号）

### 步骤 4：飞书 CLI 配置

1. 引导用户安装 lark-cli：`npm install -g lark-cli`
2. 引导用户绑定飞书应用：`lark-cli auth login`
3. 获取自己的 open_id：`lark-cli api GET /open-apis/authen/v1/user_info` → 取 `data.open_id`
4. 验证 bot 能发消息：`lark-cli im +messages-send --as bot --user-id {open_id} --text "测试" --dry-run`
5. 若缺少 scope，引导用户：`lark-cli auth login --scope "im:message"`
6. 保存：`{"lark_open_id": "ou_xxx", "lark_identity": "bot"}`

### 步骤 5：Playwright 安装（HTML转长图用）

1. 检查 Node.js 是否可用
2. 创建 workspace 目录（若不存在）：`mkdir -p ~/.workbuddy/binaries/node/workspace`
3. 安装 playwright（跳过浏览器下载，用系统 Edge）：
   ```
   cd ~/.workbuddy/binaries/node/workspace
   PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm install playwright
   ```
4. 检查系统 Edge：Windows 默认在 `C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe`
5. 保存：`{"playwright_path": "~/.workbuddy/binaries/node/workspace/node_modules", "node_path": "node路径", "browser": "msedge"}`

### 步骤 6：时间窗口配置（可选，有默认值）

1. 告知用户默认调度方案：
   - 每周一到周五 09:35 运行
   - 周二~周五：检测前一天 09:30 → 当天 09:30
   - 周一：检测上周五 09:30 → 周一 09:30（覆盖周末）
   - 周六周日不运行
2. 询问用户是否需要调整（运行时间、时间窗口起点）
3. 保存：`{"schedule_time": "09:35", "window_start": "09:30"}`

### 配置文件格式（scripts/config.json）

```json
{
  "weflow_port": 5031,
  "weflow_token": "用户的WeFlow Access Token",
  "dajiala_key": "JZLxxxxxxxxxxxx",
  "accounts": ["公众号1", "公众号2"],
  "lark_open_id": "ou_xxxxx",
  "lark_identity": "bot",
  "playwright_node_modules": "~/.workbuddy/binaries/node/workspace/node_modules",
  "node_exe": "node可执行文件路径",
  "browser_channel": "msedge",
  "schedule_time": "09:35",
  "window_start": "09:30",
  "screenshot_width": 800,
  "screenshot_scale": 2,
  "configured": true
}
```

## 工作流程

### 阶段一：检测有更新的公众号（WeFlow）

1. 从 `scripts/config.json` 读取 WeFlow 端口和 token
2. 验证连通性（/health + /contacts?limit=1）
3. 拉取 `/api/v1/contacts?limit=2000`，在 official 类型中模糊匹配用户的公众号列表
4. 对每个匹配到的公众号，用 `/api/v1/messages?talker={gh_id}&limit=50` 拉取最近消息（并发12线程）
5. 按 createTime 过滤出时间窗口内的消息
6. 识别公众号文章（localType=21474836529 或 content 含 `<appmsg>`）
7. 提取 title 和 url（注意 CDATA 包裹）：
   - `r"<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>"`
   - `r"<url>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</url>"`
8. 保存到 `stage1_result.json`：`{"details": {"公众号名": [{"title":"标题","time":时间戳,"content":"完整XML"}]}}`
9. 若无更新，告知用户，不进入阶段二

### 阶段二：拉取正文生成AI简报（dajiala）

⚠️ **必须用 collect_by_urls.py，不要用 collect.py + post_condition**（post_condition 只返回"今天"发文，跨天会遗漏）

1. 从 config.json 读取 dajiala key
2. 运行：`python scripts/collect_by_urls.py --input stage1_result.json`
   - 脚本从 stage1_result.json 读取 URL，直接调 article_detail 取正文
   - 输出 brief_data.json（0遗漏，0.03元/篇）
3. 读取 brief_data.json，为每篇文章生成 3-5 句 AI 摘要（80-150字）
4. 写入 summaries.json：`{"文章url": "摘要文本"}`
5. 运行：`python scripts/build_html.py` 生成 daily_brief.html

### 阶段三：HTML 转长图

1. 从 config.json 读取 Node 路径和 playwright 路径
2. 运行截图脚本：
   ```
   NODE_PATH={playwright路径} {node路径} scripts/screenshot.js
   ```
   - 使用系统 Edge 浏览器，fullPage 截图
   - 输出 daily_brief.png

### 阶段四：推送飞书

1. 从 config.json 读取 lark_open_id
2. 发送长图：
   ```
   lark-cli im +messages-send --as bot --user-id {open_id} --image daily_brief.png
   ```
3. 也可同时发送 HTML 文件：
   ```
   lark-cli im +messages-send --as bot --user-id {open_id} --file daily_brief.html
   ```

## 自动化任务创建

配置完成后，可创建定时自动化任务。根据 config.json 中的 schedule_time 和 window_start 生成 RRULE：

- 默认：`FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=9;BYMINUTE=35`
- 时间窗口逻辑根据 window_start 计算

自动化 prompt 模板（从 config.json 动态填充）：

```
执行公众号每日工作流（配置已保存在 ~/.workbuddy/skills/gzh-daily-workflow/scripts/config.json）。

【公众号列表】{accounts}
【时间窗口】根据今天星期几：{window_logic}

阶段一：用 WeFlow API 检测有更新的公众号
- WeFlow 端口 {weflow_port}，token 从 config.json 读取
- 拉取 /contacts?limit=2000 匹配公众号
- 并发拉取消息(limit=50)，按时间窗口过滤
- 提取文章 title+url，保存 stage1_result.json

阶段二：拉取正文生成AI简报
- 用 scripts/collect_by_urls.py --input stage1_result.json（跳过 post_condition）
- dajiala key 从 config.json 读取
- 为每篇生成3-5句摘要写入 summaries.json
- 运行 scripts/build_html.py 生成 daily_brief.html

阶段三：HTML 转长图
- 运行 scripts/screenshot.js（用系统 Edge + Playwright）
- 输出 daily_brief.png

阶段四：推送飞书
- lark-cli im +messages-send --as bot --user-id {lark_open_id} --image daily_brief.png

若 WeFlow 未运行则提示用户启动；若 dajiala 余额不足则提示充值。
```

## 手动运行

用户说"跑一下公众号简报"或"检测今天公众号更新"时，执行完整的四阶段流程。
用户说"配置公众号工作流"时，执行首次配置引导。

## 注意事项

- WeFlow 数据全程本地，不外传
- dajiala API 是付费服务（仅 article_detail 0.03元/篇），阶段二只处理有更新的公众号
- API 时间过滤参数无效，必须用 createTime 本地过滤
- 公众号文章的 content 是 `<appmsg>` XML，title/url 用 `<![CDATA[...]]>` 包裹
- 截图用 deviceScaleFactor: 2 保证清晰度
- 飞书发送用 bot 身份（user 身份可能缺少 im:message scope）

## 分发说明

将整个 `gzh-daily-workflow` 目录打包为 zip 发给朋友。朋友解压到 `~/.workbuddy/skills/` 后，在 WorkBuddy 中说"配置公众号工作流"即可启动引导。

朋友需要自行准备：
1. WeFlow 客户端（已登录微信）
2. dajiala.com 账号和余额
3. 飞书账号和 lark-cli
4. Node.js 和 Python 环境
