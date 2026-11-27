# Codex 用量查看器

macOS 本地查看器。Codex 在前台时，圆环胶囊贴在窗口右上角。点击上下文、额度、今日 Token 或速度可打开相应面板。系统菜单栏的圆饼图标也可以打开查看器、移动或隐藏胶囊。

## 安装

需要 **macOS 13 或更新版本**、Xcode 命令行工具和 **Python 3.9 或更新版本**。如果还没装命令行工具，先在终端运行 `xcode-select --install` 并完成系统安装。

在终端克隆仓库、构建并打开查看器。

```sh
git clone https://github.com/sakura1412/codex-context-viewer.git
cd codex-context-viewer
./build.sh
open "build/Codex Context Viewer.app"
```

构建完成后，也可以双击 `build/Codex Context Viewer.app`。切回 Codex，点击窗口右上角的统计胶囊。如果胶囊遮住了工具按钮，可以从 macOS 菜单栏的圆饼图标调整顶栏位置。

查看器独立运行，可以从系统菜单栏退出。位置、主题、热力图色阶、选中的会话和手填订阅价格保存在查看器的 macOS 偏好设置里。

## 统计口径

| 面板 | 指标与来源 |
| --- | --- |
| 当前会话 | 最近一次请求的上下文占用和上限。最近完成回合的整轮平均输出速度、首 Token 延迟、耗时和输出。会话明细含输入、缓存、输出、推理 Token，以及日志可识别的消息、工具调用和附件数量。 |
| 模型额度 | Codex 返回的共享额度池、剩余比例和重置时间。可通过官方 App Server 接口查询。日志里也有最近一次已记录快照，过期后标为等待更新。 |
| 历史用量 | 从 `CODEX_HOME`（默认 `~/.codex`）的本地会话和归档日志统计。支持桌面端、CLI、其他来源，以及每天、每周和累计活动热力图。可用的逐请求记录优先，旧日志使用累计差值。统计包含有日志的子代理用量。 |
| 费用参考 | USD 标准 API 价目估算，包含已知长上下文档及 30 分钟缓存写入。可手填月订阅费进行对照。内置价目是 2026-11-27 的估算基准，面板显示可计价覆盖率。实际订阅或 API 账单以账号为准。 |

系统提供的窗口标题能唯一匹配本机桌面会话时，面板会跟随所匹配的会话。没有可用标题时会提示正在显示最近有记录的会话，仍可在面板里手动选择。历史热力图只使用存在记录时间的日志，缺失日志的会话索引会在面板注明。正在生成时会显示上一个完成回合的平均速度，首 Token 延迟与流式速度依赖日志提供的时间信息。

查看器通过 macOS 普通窗口实现悬浮显示，Codex 安装包和会话文件以只读方式使用。面板的本地统计支持离线读取，主动查询额度由 Codex CLI 发起。查看器不会生成新的模型请求。

## 验证

```sh
python3 -m unittest discover -s tests -v
node --check resources/dashboard.js
```

交互参考 [Antigravity Context Viewer](https://github.com/elviscjn-cjn/antigravity-context-viewer)。数据协议和价格参考 [Codex App Server](https://learn.chatgpt.com/docs/app-server#6-rate-limits-chatgpt) 和 [OpenAI API 价格](https://developers.openai.com/api/docs/pricing)。
