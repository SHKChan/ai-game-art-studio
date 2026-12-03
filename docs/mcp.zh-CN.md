# MCP：让 Agent 自己使用工作室（P3）

对 Agent 说一句「本地有 AI Game Art Studio」，它就能挂上工具、拉起工作室并开始干活；你只在界面里审查。
状态：**已实现，离线测试通过**（握手、工具、图片、Agent 通道、注册文件）。还没有在 PC 上用真实的 Claude Code / Codex 会话试过。

## 让 Agent 看到它

| Agent 在哪里运行 | 怎么做 |
|---|---|
| 在本仓库里打开 Claude Code | 什么都不用做：会自动识别 `.mcp.json`（第一次需要确认） |
| 在其他目录里用 Claude Code / Codex | `python -m artstudio mcp install --client claude\|codex\|all`（用户级） |
| 撤销 | `python -m artstudio mcp uninstall [--client ...]` |
| 检查 | `python -m artstudio mcp status`（注册情况、工作室是否在运行），`mcp tools`（工具列表） |

Claude Code：有 `claude` 命令时用 `claude mcp add-json --scope user`，否则直接改 `~/.claude.json`（会留 `*.artstudio-backup` 备份）。
Codex：在 `~/.codex/config.toml` 写入带标记的 `[mcp_servers.ai-game-art-studio]`，`tool_timeout_sec = 3700`，
让 `wait_for_review` 可以等待。Codex 的配置项没有在真实 Codex 上核对过，安装后请运行 `codex mcp list` 确认。

## 工作方式

- 工具表就是 `artstudio/ops.py`（与命令行、HTTP 同一份）；人工决定（批准、接收、素材源描述、选参考图）不会出现，也会被拒绝。
- 第一次调用工具时读取 `<workspace>/run/studio.json`；工作室没在运行就在后台启动 `serve --auto-port`（日志
  `<workspace>/run/studio.log`，会读取 `.env`），之后复用；Agent 会话结束后工作室继续运行。第一次的结果会告诉你地址。
- Agent 通道 `/api/agent/*` 需要每次启动新生成的令牌（只写在 `run/studio.json`），带 `Origin` 头的请求一律拒绝。
- 结果里的图片（`forge_preview`、`preview=true`、`asset_preview`、`review_get images=true`）以 MCP 图片返回，整数倍最近邻放大。
- `studio_guide` 返回 Agent 使用说明；提示词：`new_character_3d`、`forge_batch`、`rework_from_review`。

## 像素工坊：重做与版本

`forge_redo` 用合并后的配方在**同一个素材 ID** 上重新生成；旧结果完整保存为一个版本（帧、源帧、配方、像素补丁）。
`asset_versions` 查看，`asset_restore` 恢复（恢复前当前状态也会存成新版本）。精灵编辑器里手改的像素留在旧版本里。

## 生成素材的审查收件箱（「接收」门）

`submit_for_review` 把素材放进收件箱，`review_queue` 与 3D 审查门一起列出（`kind: asset`）。你在界面（或命令行
`review decide --i-am-human`）接收或返工并写备注；返工后 Agent 从 `status: rejected` 读到备注，用 `forge_redo` 重做，
素材自动回到收件箱（轮次 +1）。`wait_for_review` 等待你的决定。收件箱界面在 P4。
