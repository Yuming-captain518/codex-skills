---
name: wechat-group-daily-summary
description: 每日拉取指定微信群（默认 __WECHAT_GROUP_01_NAME__ / __WECHAT_GROUP_02_NAME__ / __WECHAT_GROUP_03_NAME__）的时间窗消息，自动解析群成员名称，分类提取资源并生成 HTML 和图片总结报告。用户提到每日群聊总结、生成群聊日报、微信群日报、拉取昨日群聊或群聊总结时使用。
---

# 微信群聊每日总结

基于本地 WeFlow HTTP API 拉取指定微信群的时间窗消息，自动分类、提取资源，结合 LLM 话题分析，生成 HTML 报告。

## 何时使用
- 用户说：「每日群聊总结」「生成群聊日报」「拉取昨日群聊」「群聊总结」
- 配合定时任务自动跑（每周一~五 09:05）
- 一次性拉取某段时间窗（自定义起止时间）

## 默认目标群
- **__WECHAT_GROUP_01_NAME__** (`__WECHAT_GROUP_01_TALKER__`)
- **__WECHAT_GROUP_02_NAME__** (`__WECHAT_GROUP_02_TALKER__`)
- **__WECHAT_GROUP_03_NAME__** (`__WECHAT_GROUP_03_TALKER__`)

可用 `--groups name1:talker1,name2:talker2` 覆盖。

## 一体化脚本
路径：`<skill-dir>/scripts/daily_summary.py`

两个子命令：

### 1. fetch — 拉取并解析
```bash
python <skill-dir>/scripts/daily_summary.py fetch --output-dir <输出目录>
```
- 默认按北京时间 09:05 自动计算滚动窗口；仅自定义窗口时才传 `--start-ts` 和 `--end-ts`
- 凭据自动从 `~/.workbuddy/MEMORY.md` 的「WeFlow 凭据」段读取 token 和 port
- 用 `curl /api/v1/health` 探活，不通则报错提示启动 WeFlow
- 并发（max_workers=12）按 chatroom 拉 `limit=500+offset`，客户端按 `createTime` 过滤时间窗
- 自动分类 localType，提取资源（文件/链接/公众号文章/小程序/商品/聊天记录中的链接）
- 通过 WeFlow `group-members` 接口把发送者 ID 转成群昵称、备注名或微信昵称；报告不得直接展示 wxid
- 输出：
  - `<output-dir>/categorized.json`（结构化数据，含 stats、msgs、all_resources）
  - `<output-dir>/raw_msgs/<key>_raw.json`（原始消息备份）
  - `<output-dir>/raw_msgs/<key>_parsed.json`（解析后消息）
  - `<output-dir>/raw_msgs/<key>_transcript.txt`（纯文本 transcript，供 LLM 阅读做话题分析）

### 2. build — 生成 HTML
```bash
python <skill-dir>/scripts/daily_summary.py build \
  --data <categorized.json> --topics <topics.json> --output <report.html>
```

## 当前默认输出：V2 知识简报

默认不再生成“按群统计 + 简短摘要”的主报告，而是把连续讨论整理成可检索的__KNOWLEDGE_TABLE_NAME__。旧版 `daily_summary.py build` 仅保留兼容，不作为日常默认交付。

V2 主阅读路径固定为：

1. 今日最值得看 3 条
2. 按知识类型展开的上下文卡片
3. 去重后的精选资料
4. 群消息统计附录

每个__KNOWLEDGE_TABLE_NAME__必须保存：问题背景、核心问题、讨论过程、结论、行动建议、适用边界、2～5 条关键原话、来源群、完整时间、价值评分和可信度。不得只写脱离上下文的一句话摘要。

内容类型使用：`认知与判断 / 方法与工作流 / Skill / Agent 实战 / 问题与解决方案 / 工具与产品 / 案例与经验 / 文章与资料 / 风险与待验证`。

价值评分和可信度分开：

- 价值 8～10：今日必读；6～7：值得关注；0～5：资料备查或隐藏。
- 可信度 A：官方或已验证；B：教练回答或多人共识；C：单人实测；D：待验证；R：高风险或过期。

V2 额外输出 `<output-dir>/knowledge_digest.json`，结构见工作区模板：
`D:\Documents\New project 2\automation_outputs\微信群日报\2026-08-13-redesign-test\knowledge_digest.json`。

生成新版报告：

```powershell
$cfg = Get-Content -Raw -Encoding UTF8 <skill-dir>/lark_base_config.json | ConvertFrom-Json
python $cfg.knowledge_sync.builder_script `
  --data <output-dir>/categorized.json `
  --knowledge <output-dir>/knowledge_digest.json `
  --topics <output-dir>/topics.json `
  --output <output-dir>/群聊知识简报.html
```

同步时先继续运行原有 `sync_lark_base.py` 沉淀去重资源，再运行 V2 同步器，把知识写入“__KNOWLEDGE_TABLE_NAME__”、日报写入“__DAILY_TABLE_NAME__”：

```powershell
python $cfg.knowledge_sync.sync_script `
  --knowledge <output-dir>/knowledge_digest.json `
  --data <output-dir>/categorized.json `
  --topics <output-dir>/topics.json `
  --config <skill-dir>/lark_base_config.json `
  --html-path <output-dir>/群聊知识简报.html `
  --png-path <output-dir>/群聊知识简报.png `
  --status 正式
```

飞书唯一键：__KNOWLEDGE_TABLE_NAME__使用 `知识ID`，__DAILY_TABLE_NAME__使用 `wechat-digest:<YYYY-MM-DD>`；重复运行必须新增 0、跳过已有记录。

## 完整工作流（V2 共 7 步）

### Step 1: 计算时间窗
由脚本按当前日期计算 `start-ts` 和 `end-ts`（北京时间 UTC+8，Unix 秒）。
**默认滚动窗口（按图片规范）**：
- 周一运行 → 窗口 = [上周五 09:05, 本周一 09:05)（覆盖周末）
- 周二~周五运行 → 窗口 = [昨天 09:05, 今天 09:05)

不要手算时间戳。默认直接运行 `fetch`；需要复现某天时传运行日期：
```bash
python <skill-dir>/scripts/daily_summary.py fetch \
  --run-date 2026-07-29 --cutoff-time 09:05 \
  --output-dir "<output-dir>"
```

### Step 2: 拉取并解析
```bash
python <skill-dir>/scripts/daily_summary.py fetch --output-dir "<output-dir>"
```

### Step 3: 阅读并写 topics.json 与 knowledge_digest.json
读取 `<output-dir>/raw_msgs/*_transcript.txt`，先按时间、回复关系、@对象、重复实体和问题延续合并连续讨论。资源说明写入 `<output-dir>/topics.json`，上下文完整的__KNOWLEDGE_TABLE_NAME__写入 `<output-dir>/knowledge_digest.json`。

过滤表情、欢迎、复读和无信息量附和，但如果一条闲聊解释了问题背景、使用条件、失败原因或观点分歧，就保留在__KNOWLEDGE_TABLE_NAME__上下文中。

- 一次并行读取各群 transcript 与 `categorized.json.all_resources`，不要逐文件来回读取。
- 外部链接只批量探测一次；打不开就标记“未核实”，不要反复改用搜索绕行，除非缺失信息会改变安全判断。
- 跳过寒暄、欢迎、纯表情和无后续价值的短对话；同一连续讨论合并为一个话题。

格式：
```json
{
  "agent": [
    {
      "time": "2026-07-27 08:37–10:14",
      "title": "话题标题",
      "tags": ["标签1", "标签2"],
      "summary": "话题概述，可含 <b>HTML 加粗</b>。",
      "key_msgs": [
        {"who": "发言人", "text": "原话引用"}
      ]
    }
  ],
  "codex": [...],
  "course": [...],
  "resources": [
    {
      "url": "https://example.com/tool",
      "source_title": "无链接文件的原始文件名；有 URL 时可省略",
      "title": "资源的人话名称",
      "what": "一句大白话说明它是什么，不照抄网页标题。",
      "use_case": "它适合解决什么具体问题，写到业务动作和产出。",
      "how_group_uses": "群友实际怎么用；必须来自上下文，不能凭空编造。若群里只转发未说明，就明确写‘群内仅分享，暂无实操反馈’。",
      "steps": ["第一步做什么", "第二步做什么", "第三步得到什么"],
      "cost_and_requirements": "是否付费、需要账号/API/编程基础或其他门槛；不确定就写未核实。",
      "caution": "风险、限制和不适用场景；无明显风险可留空。",
      "evidence": "支撑上述判断的一句群友原话"
    }
  ]
}
```

#### 资源说明强制规范
- 每条有实际价值的链接、文件、文章都应有一条 `resources` 说明；重复 URL 只写一次。
- 不允许只复述链接标题或网页简介，必须回答：**是什么、解决什么问题、群友怎么用、读者如何照做、门槛与风险**。
- 全部使用大白话；首次出现 API、WSS、ASR、MCP 等术语时，顺手解释它在这里是干什么的。
- `how_group_uses` 必须以该资源前后消息为依据。没有上下文时明确标注“群内未说明”，不得脑补。
- `steps` 应是 2～4 个可执行动作，写到“打开哪里、输入什么、得到什么”，避免“学习研究一下”之类空话。
- 涉及漏洞利用、绕过付费、虚假支付、账号滥用或高封号风险的资源，不提供操作步骤；改写为风险说明和合规替代方案。
- 普通聊天里出现但没有实际用途的链接可以不写资源说明。

### Step 4: 生成 V2 HTML
使用上方 `knowledge_sync.builder_script`，输出 `<output-dir>/群聊知识简报.html`。旧版 `daily_summary.py build` 只在兼容历史数据时使用。

### Step 5: 同步资源与知识到飞书多维表格
若技能目录存在 `lark_base_config.json` 且 `enabled=true`，先使用内置同步脚本。它会读取真实字段、一次查询本批全部唯一键并批量创建，Windows 下直接调用 Node 入口以避免中文参数乱码。

```bash
python <skill-dir>/scripts/sync_lark_base.py \
  --data <output-dir>/categorized.json \
  --topics <output-dir>/topics.json
```

只有同一唯一键出现了更完整的新说明时，才追加 `--update-existing`。脚本失败且需要人工恢复时，再读取并使用 `lark-base` / `lark-shared` skill。

- 当前资源库：`__BASE_NAME__ / __TABLE_NAME__`
- 写入前必须先用 `+field-list` 读取真实字段结构。
- 使用“唯一键”查重：有 URL 时唯一键为 URL；无 URL 文件为 `title:<原始文件名>`。
- 已存在的唯一键不得重复创建。信息更完整时更新原记录；新唯一键才批量创建。
- 写入字段至少包括：资源名称、资源链接、唯一键、资源类型、来源群、分享时间、分享人、它是什么、解决什么问题、群友怎么用、照着做、门槛与费用、注意事项、群聊依据、验证状态、收录日报。
- 非正规订阅、漏洞利用、虚假支付等内容统一标记为“高风险不建议”。
- 飞书 user 身份授权过期时，转 `lark-shared` 恢复授权，不得静默改用 bot 新建另一份资源库。

资源同步成功后，再运行 V2 知识同步器。当前 Base 中三张表分别承担：`__TABLE_NAME__` 保存唯一资源；`__KNOWLEDGE_TABLE_NAME__` 保存可检索结论及完整上下文；`__DAILY_TABLE_NAME__` 按日期回顾 Top 3 和日报文件。

### Step 6: 渲染、检查与展示
```bash
python <skill-dir>/scripts/render_image.py \
  --html <output-dir>/群聊知识简报.html \
  --png <output-dir>/群聊知识简报.png --width 1200
```

目视检查 PNG 后，向用户提供 HTML、PNG、`knowledge_digest.json` 和 `topics.json` 的可点击路径。

### Step 7: 幂等验证

同一批数据首次同步后再运行一次 V2 同步器，正确结果必须为知识新增 0、__DAILY_TABLE_NAME__新增 0。若出现重复，停止后续同步并先修正唯一键。

## 性能规则
- 抓取、飞书同步、渲染分别记录耗时；慢时先定位阶段，不要把总耗时归因于 WeFlow。
- WeFlow 健康检查只做一次；同一运行内不重复加载凭据或成员映射。
- 飞书查重使用一个 `logic=or` 云端筛选，不对每个 URL 单独发请求。
- 新资源使用单次批量创建；默认跳过已存在记录，避免每日重复更新。
- 生成 HTML 后直接渲染一次；只有目视检查发现问题才修改并重渲染。

## localType 处理策略（已在脚本中固化）

| localType | 处理 | 说明 |
|---|---|---|
| 1 | 文本 | 直接用 content |
| 3, 47, 34, 43 | 跳过 | 图片/表情/语音/视频，无文本 |
| 10000 | 系统 | join/invite 等，跳过 |
| 10002 | 撤回 | 跳过 |
| 42 | 名片 | 用 title |
| 21474836529 或 appmsg type=5 | 公众号文章 | title/des/url |
| 244813135921 或 appmsg type=57 | 引用回复 | title 是回复正文，当文本处理 |
| 25769803825 或 appmsg type=6 | 文件 | title=文件名 |
| 266287972401 或 appmsg type=62 | 拍一拍 | 跳过 |
| 81604378673 或 appmsg type=19 | 聊天记录 | des 含合并的记录正文，**含 URL，需专门提取** |
| 373662154801 或 appmsg type=87 | 群公告 | des 是公告正文 |
| 219043332145 或 appmsg type=51 | 不支持展示 | 跳过 |
| 未知大数值 | 看 content | 含 `<appmsg>` 按 `<type>` 二次分类；不含则当文本 |

## 话题梳理维度建议
- **__WECHAT_GROUP_01_NAME__**：模型/工具实战、Skill 上架、Token 优化、Bug 反馈、商业化讨论
- **Codex 群**：账号/卡券售后、Agent 内存管理、工具对比、网络问题
- **Course 群**：编程实战反思、Skill/MCP 封装、爬虫、行业新闻

每个话题至少 1 条 key_msg 引用原话，便于回溯。

## HTML 排版规范
- 报告中出现的每一个时间都必须带日期，统一使用 `YYYY-MM-DD HH:MM`；跨日范围的起止两端都写日期。
- 长文本、资源使用说明禁止放入横向多列表格。资源必须使用纵向卡片，每张卡片独占一行并自然换行。
- HTML 在 1200px 桌面宽度及手机宽度下都不得横向溢出、遮挡或重叠。
- 页面侧栏与正文必须设置 `min-width: 0` 和合理的响应式断点；不可依赖固定最小宽度撑开正文。
- 生成 PNG 后必须目视检查日期、长链接、资源卡片、页尾是否存在截断、重叠或重复拼接。

## 安全说明
- 数据全程本地，WeFlow API 仅监听 127.0.0.1
- token 勿外传、勿提交公开仓库
- 用户分享截图注意打码 token

## 依赖
- Python 3.10+（仅用标准库）
- WeFlow 客户端运行中，已扫码登录微信
- 用户级 `~/.workbuddy/MEMORY.md` 中已保存 WeFlow 凭据
- 启用飞书同步时需要已授权的 `lark-cli`
- 生成 PNG 时需要 Playwright；`render_image.py` 可自动安装缺失的浏览器运行时
