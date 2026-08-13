# 分发与安装指南

## 打包

将整个 `gzh-daily-workflow` 目录打包为 zip：

```bash
cd ~/.workbuddy/skills
zip -r gzh-daily-workflow.zip gzh-daily-workflow/
```

⚠️ 打包前确认 `scripts/config.json` 中不包含你的个人凭据（token/key/open_id），应重置为模板状态：
```json
{"configured": false, "weflow_token": "", "dajiala_key": "", "accounts": [], "lark_open_id": "", ...}
```

## 朋友安装步骤

### 1. 解压 skill

```bash
# 解压到用户级 skills 目录
unzip gzh-daily-workflow.zip -d ~/.workbuddy/skills/
```

### 2. 在 WorkBuddy 中启动配置引导

新开一个 WorkBuddy 对话，说：

> "配置公众号工作流"

智能体会加载 gzh-daily-workflow skill，引导完成以下配置：

| 配置项 | 说明 | 获取方式 |
|--------|------|---------|
| WeFlow 端口 | 默认 5031 | WeFlow 客户端 → 设置 → HTTP API |
| WeFlow Token | Access Token | 同上 |
| dajiala API key | JZL 开头 | dajiala.com 注册充值后获取 |
| 公众号列表 | 要检测的公众号名称 | 逗号或换行分隔，需已在微信订阅 |
| 飞书 open_id | ou_ 开头 | lark-cli 登录后自动获取 |
| Node.js 路径 | node 可执行文件 | 自动检测或手动指定 |

### 3. 朋友需要自行准备的环境

| 依赖 | 获取方式 |
|------|---------|
| WeFlow 客户端 | 下载安装，登录微信 PC 版 |
| dajiala 账号 | 访问 dajiala.com 注册充值 |
| lark-cli | `npm install -g lark-cli` 然后 `lark-cli auth login` |
| Node.js | 下载安装 18+ 版本 |
| Python | 下载安装 3.x 版本 |
| Playwright | 配置引导中自动安装 |
| Edge/Chrome | Windows 通常已有 Edge |

### 4. 配置完成后

朋友可以说：
- "跑一下公众号简报" → 手动执行一次完整流程
- "创建公众号定时检测" → 创建自动化任务（工作日 9:35 自动运行）

## 注意事项

- 每个人的 WeFlow token、dajiala key、飞书 open_id 都不同，必须各自配置
- 公众号列表因人而异，需确认已在微信中订阅
- dajiala 是付费服务，费用约 0.03元/篇（仅有更新的号才扣费）
- 飞书发送用 bot 身份（user 身份可能缺少权限）
- Playwright 用系统 Edge，无需额外下载浏览器
