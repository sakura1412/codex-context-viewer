# Codex 用量统计

在 Codex 桌面端查看会话上下文、模型额度、Token 历史和 API 费用估算。安装后，Codex 会启动插件自带的本地 MCP 服务并显示看板。

## 安装

需要支持 MCP Apps 的 **Codex 桌面端**、Codex CLI，以及命令行可用的 **Python 3.9 或更新版本**（`python3 --version` 可以检查）。以下命令添加本仓库的插件市场并安装插件。

```sh
codex plugin marketplace add sakura1412/codex-context-viewer
codex plugin add codex-context-viewer@codex-context-viewer
```

也可以只执行第一条命令，重新打开 Codex，在「插件」中选择 **Codex Context Viewer** 来源，安装 **Codex 用量统计**。安装后重新打开 Codex，让桌面端重新发现入口。

## 打开看板

| 位置 | 用法 |
| --- | --- |
| Codex 左侧栏 | 在 **探索（Explore）→ 用量统计** 打开历史用量总览。可以通过条目的菜单选择 **固定到侧边栏**，以后从左栏直接进入。 |
| 聊天右侧面板 | 在聊天右侧的新增标签菜单里选 **更多工具 → 插件与 MCP → 会话用量**，查看当前聊天。 |

如果左栏还找不到入口，可用 Codex 插件深链直接打开看板。在 macOS 终端运行：

```sh
open 'codex://plugins/codex-context-viewer@codex-context-viewer/app/open_overview'
```

如果深链也无法打开，先检查「插件」中的 **Codex 用量统计** 是否已启用，并运行 `codex mcp get codex-context-viewer` 检查本地服务注册。

右侧面板通过 Codex 提供的聊天 ID 匹配会话。未完成首个模型请求时，可以等日志写入后刷新，或从会话下拉框选择其他有记录的会话。

## 统计口径

| 面板 | 指标与来源 |
| --- | --- |
| 当前会话 | 最近请求的上下文占用和上限。最近完成回合的平均输出速度、首 Token 延迟、耗时和输出。会话明细含输入、缓存、输出、推理 Token，以及日志可识别的消息、工具调用和附件数量。 |
| 模型额度 | Codex 返回的共享额度池、剩余比例和重置时间。可以通过 **查询账号额度** 请求 Codex 的官方 App Server。日志中已有的快照也可查看，过期时标为等待更新。 |
| 历史用量 | 桌面端、CLI 和其他来源的每日、每周和累计热力图，以及今日、本月、本年和累计 Token。新日志按逐请求记录计数，旧日志使用累计差值。存在日志的子代理用量计入历史。 |
| 费用参考 | 按标准 API 价目估算 USD 成本，涵盖已知长上下文费率与 30 分钟缓存写入。可手填月订阅费做对照。内置价目日期为 2026-11-27，估算的可计价覆盖率随模型而变。 |

本地用量数据来自 `CODEX_HOME`（默认 `~/.codex`）中的现有会话和归档日志。面板注明哪些本机会话索引缺少用量日志。统计放在 MCP App 的专用响应元数据里，工具文本仅返回加载状态。界面资源随插件分发，主动查额度时调用本机 Codex CLI 的只读接口。

## 更新和卸载

```sh
codex plugin marketplace upgrade codex-context-viewer
codex plugin add codex-context-viewer@codex-context-viewer
```

卸载时运行 `codex plugin remove codex-context-viewer@codex-context-viewer`，再按需移除市场源 `codex plugin marketplace remove codex-context-viewer`。

## 开发验证

```sh
python3 -m unittest discover -s tests -v
node --check plugins/codex-context-viewer/resources/dashboard.js
node --check plugins/codex-context-viewer/resources/bridge.js
```

交互参考 [Antigravity Context Viewer](https://github.com/elviscjn-cjn/antigravity-context-viewer)。集成与计价参考 [OpenAI MCP Extensions](https://github.com/openai/mcp-extensions/blob/main/docs/spec.md#mcp-app-entrypoints)、[Codex App Server](https://learn.chatgpt.com/docs/app-server#6-rate-limits-chatgpt) 和 [OpenAI API 价格](https://developers.openai.com/api/docs/pricing)。
