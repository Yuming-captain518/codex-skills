---
name: weflow-wechat-extract
description: 通过本机 WeFlow HTTP API 搜索并拉取微信私聊、群聊、公众号的联系人、会话和历史消息，支持按名称、条数和时间范围筛选并导出 JSON。用户提到“拉聊天记录”“查微信聊天”“总结某人/某群聊天”“导出微信消息”“读取 WeFlow 数据”时使用。
---

# WeFlow 微信聊天记录

使用 `scripts/weflow_chat.py` 读取本机 WeFlow 数据。凭据保存在用户本机配置目录，不写入 Skill、工作区或输出文件。

## 工作流

1. 先运行健康检查：

   ```powershell
   python "$env:USERPROFILE\.codex\skills\weflow-wechat-extract\scripts\weflow_chat.py" health
   ```

2. 用户只给名称时，先搜索目标并消除歧义：

   ```powershell
   python "$env:USERPROFILE\.codex\skills\weflow-wechat-extract\scripts\weflow_chat.py" contacts --query "目标名称"
   ```

3. 拉取记录。默认最多 5000 条；用户未指定条数或时间时，先问清范围，或在总结类请求中合理采用最近 500 条并明确说明：

   ```powershell
   python "$env:USERPROFILE\.codex\skills\weflow-wechat-extract\scripts\weflow_chat.py" pull --target "目标名称" --max 500 --output "聊天记录.json"
   ```

   时间范围使用本地时间 ISO 格式：

   ```powershell
   python "$env:USERPROFILE\.codex\skills\weflow-wechat-extract\scripts\weflow_chat.py" pull --target "目标名称" --since "2026-07-01" --until "2026-07-18" --max 10000 --output "聊天记录.json"
   ```

4. 读取导出的 JSON 后再执行用户要求的总结、检索或分析。除非用户明确要求，不复制媒体文件，不上传原始聊天数据，不输出 Access Token。

## 常用命令

- `sessions --query 关键词`：搜索最近会话。
- `messages --talker wxid或群ID --limit 100 --offset 0`：按会话 ID 读取一页消息。
- `pull --talker ID ...`：已知 ID 时跳过联系人解析。
- `config --show`：仅显示地址和配置路径，永不显示 Token。

## 处理规则

- 搜索名称时依次匹配 `displayName`、`remark`、`nickname`、`alias`、`username`；精确匹配优先。
- 多个目标同名时列出候选并请用户选择，不擅自读取错误会话。
- `createTime` 是 Unix 秒；脚本会补充 `createTimeLocal`。
- 消息通常按新到旧返回；导出时按时间升序排列并按 `localId + serverId` 去重。
- 如果健康检查成功但数据接口提示未登录，提醒用户打开 WeFlow 并保持微信登录。
- API 只应监听 `127.0.0.1`。若地址改成局域网或公网，先提醒隐私风险。

## 首次或凭据失效时

仅在配置缺失或接口返回 401/403 时，请用户到 WeFlow「设置 → API 服务」重新生成 Token，然后在本机执行：

```powershell
python "$env:USERPROFILE\.codex\skills\weflow-wechat-extract\scripts\weflow_chat.py" config --base-url "http://127.0.0.1:5031" --token "新Token"
```

不要把 Token 写进对话回复、日志、报告、代码仓库或 Skill 文件。
