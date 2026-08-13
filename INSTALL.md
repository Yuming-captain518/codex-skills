# 安装向导 / Installation Guide

## 方法一：让 Codex 安装 / Ask Codex to install

把下面这句话发给 Codex，并将 `<skill-name>` 替换为表格中的名称：

```text
请从 GitHub 仓库 Yuming-captain518/codex-skills 的 skills/<skill-name> 安装这个 Skill。
```

Send this prompt to Codex, replacing `<skill-name>` with a listed skill:

```text
Install the skill at skills/<skill-name> from the GitHub repository Yuming-captain518/codex-skills.
```

## 方法二：使用内置安装脚本 / Built-in installer

Windows PowerShell：

```powershell
python "$env:USERPROFILE\.codex\skills\.system\skill-installer\scripts\install-skill-from-github.py" `
  --repo Yuming-captain518/codex-skills `
  --path skills/<skill-name> `
  --name <skill-name>
```

macOS / Linux：

```bash
python "${CODEX_HOME:-$HOME/.codex}/skills/.system/skill-installer/scripts/install-skill-from-github.py" \
  --repo Yuming-captain518/codex-skills \
  --path skills/<skill-name> \
  --name <skill-name>
```

可安装名称 / Available names:

```text
build-product-poster-pairs
smart-daily-report
wechat-group-daily-summary
raching-moments-copy
weflow-wechat-extract
wechat-video-fetch
generate-avatar-prompt
gzh-daily-workflow
```

安装后重新启动 Codex，使新 Skill 被发现。若该 Skill 带有 `*.example.json`，复制为对应的不带 `.example` 的文件，并仅在本机填写真实值。

Restart Codex after installation. If the skill includes a `*.example.json`, copy it to the matching filename without `.example` and populate it locally only.
