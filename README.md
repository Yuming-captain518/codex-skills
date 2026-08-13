# Codex Skills Collection

经过脱敏处理的个人 Codex Skills 合集。仓库不包含真实 Token、API Key、Webhook、群聊名称、公众号关注列表或本机绝对路径。

This is a sanitized personal Codex skills collection. Real tokens, API keys, webhooks, private group names, account watchlists, and local absolute paths are not included.

## 本次发布的 Skills

| Skill | 简单作用 |
|---|---|
| [`build-product-poster-pairs`](skills/build-product-poster-pairs/) | 根据参考图和产品资料生成两套产品海报方案 |
| [`smart-daily-report`](skills/smart-daily-report/) | 汇总当天 Codex 工作，生成职场日报和次日计划 |
| [`wechat-group-daily-summary`](skills/wechat-group-daily-summary/) | 拉取微信群消息并生成群聊日报、HTML 和长图 |
| [`raching-moments-copy`](skills/raching-moments-copy/) | 为 RACHING 美晶产品海报生成朋友圈文案 |
| [`weflow-wechat-extract`](skills/weflow-wechat-extract/) | 通过 WeFlow 搜索、读取和导出微信聊天记录 |
| [`wechat-video-fetch`](skills/wechat-video-fetch/) | 采集微信视频号视频并导出素材清单 |
| [`generate-avatar-prompt`](skills/generate-avatar-prompt/) | 把简短人物描述扩写成高质量头像提示词 |
| [`gzh-daily-workflow`](skills/gzh-daily-workflow/) | 检测公众号更新，生成摘要、长图并推送飞书 |

## 原有 Skill（保持不变）

- [`retro-halftone-poster`](skills/retro-halftone-poster/) — 将中文文案转化为复古编辑风格半色调海报策略和图像提示词。

## 安装 / Installation

详细的中英双语步骤见 [INSTALL.md](INSTALL.md)。每个 Skill 位于 `skills/<skill-name>`，可以单独安装。

See [INSTALL.md](INSTALL.md) for bilingual installation instructions. Each skill lives in `skills/<skill-name>` and can be installed independently.

## 配置与隐私

- 复制相应的 `*.example.json` 后，仅在本机填写真实配置。
- 不要提交 Token、API Key、Webhook、群聊名称、公众号列表或私有飞书资源标识。
- 私密配置应放在环境变量、被忽略的本地配置文件或系统凭据存储中。

## License

MIT. Third-party services and APIs referenced by individual skills remain subject to their own terms.
