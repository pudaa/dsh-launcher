# DSH 输入性能本地补丁

DSH 0.3.0-rc.5 的输入框在两类场景下会卡顿：

- HTML 关闭标签（如 `</u>`）里的 `/` 被 `boundaryOk` 当成斜杠命令触发；从 `/` 起每次按键都重绘补全菜单并强制布局。
- `@` 引用每个按键都请求文件、会话和第三方候选；补全菜单在每次候选更新时同步读取 `getBoundingClientRect` / `scrollHeight`，当前 profile 中的大量 `:has()` 规则会把布局成本放大到每键 100ms 以上。

鲸坞在启动 DSH 前通过 `dsh_host/input_patch.py` 对**已安装的官方 npm 包**打最小本地补丁。补丁只支持 `@deepseek-ai/dsh@0.3.0-rc.5`；版本不符或文件哈希不符时拒绝写入并正常启动，不修改 DSH_HOME 和用户数据。DSH 升级后若上游已修复或文件变化，补丁自动跳过。

## 补丁内容

| 位置 | 改动 | 目的 |
|---|---|---|
| `dsh-client-ui-input-trigger/lib/client.js` | `/` 前一个字符是 `<` 时不再触发斜杠命令 | 修复 `</u>`、`</div>` 等关闭标签逐字输入卡顿 |
| 同上 | `MenuView` 的溢出提示改为在候选组/数量或最大高度变化后下一帧测量，不再每次状态更新同步读 `scrollHeight` | 去掉补全菜单每次更新的强制布局 |
| `dsh-client-ui-primitives/lib/client.js` | `useAnchoredMaxHeight` 只在打开、卡片尺寸变化、resize/scroll 后测量，并用 rAF 合批 | 去掉候选更新时的 `getBoundingClientRect` 强制布局 |
| `dsh-client-ui-reference/lib/client.js` | 非空 `@` 查询延迟 120ms 再发 RPC，空查询保持立即请求；新按键会中止旧请求 | 连续输入只发最后一次文件/会话候选请求 |
| `dsh-session-reference/lib/index.js` | 会话候选索引短缓存 3s（构建完成才开始计时） | 避免每个按键重扫全部会话和投影，命中后候选从约 100ms 降到约 20ms |

## 使用与回滚

正常启动 DSH 时自动应用（`dsh_host/contract.launch()` 在拉起进程前调用），已打补丁时跳过；`dsh_host/input_patch.py` 也可单独执行：

```bash
# 查看/应用（幂等）
python dsh_host/input_patch.py apply --pkg-root "<...>/node_modules/@deepseek-ai/dsh" --version 0.3.0-rc.5

# 回滚到安装包原版
python dsh_host/input_patch.py rollback --pkg-root "<...>/node_modules/@deepseek-ai/dsh" --version 0.3.0-rc.5

# 机制自测（合成文件，不需要安装 DSH）
python dsh_host/input_patch.py selftest
```

写入使用临时文件 + `os.replace` 原子替换；每个文件都有原始/补丁后 SHA-256 双重校验。

## 实测（0.3.0-rc.5，复制真实 profile 的隔离环境，QtWebEngine 6.11.3 / Chromium 140）

- 输入 `**<u>示例文本</u>**`：补丁前从 `</` 起每键约 189–245ms，15 个字符总耗时约 1.4s；补丁后 `/` 不再弹菜单，除首键外每键约 10–17ms，15 个字符总耗时约 0.33s。首键约 140ms 来自草稿从空到非空的选区恢复布局，是另一个问题。
- 快速连续输入 `@dsh`（每 70ms 一键）：通过 CDP 流水线发送 4 个按键，总墙钟约 0.59s，只触发 2 次 `fileReferences/list` 与 2 次 `sessionReferenceResolver/candidates`（空查询 + 防抖后的最终查询）；会话候选命中缓存时约 13–20ms。
- 当前 profile 的 `:has()` 规则约 207 条。补丁后 `@` 在 QtWebEngine 下逐键仍约 90–300ms（Chromium 约 60–110ms），剩余主因是这些规则导致的样式重算，详见后续工作。

## 尚未解决（后续工作）

1. **CSS `:has()` 清理**：需要 DSH 官方与第三方插件把祖先/通配 `:has()` 改为显式 `data-*` / class 状态属性。受控实验删掉 173 条规则后 `@` 中位从 123.7ms 降到 33ms，但这是测量上界，不能直接当补丁上线。
2. **超大工作区文件索引冷启动**：`dsh-file-reference-local` 仍是 50,000 条全树 BFS，首次非空查询在 `D:\Codes\ai-workbench`、`C:\Users\21591` 约 2.4–2.8s；本次防抖只减少重复请求，未改变冷扫描。
3. 长会话历史重渲染、输入法长任务、空草稿首键的选区恢复布局，分别见讨论 #14939/#16191/#16935 等。

## 与社区方案的关系

本补丁是针对 0.3.0-rc.5 的最小本地修复，未合并上游。社区同类工作：

- [Discussion #17007](https://github.com/deepseek-ai/deepseek-harness/discussions/17007) 与 [Turroise/dsh-linux-input-perf](https://github.com/Turroise/dsh-linux-input-perf)：面向 0.4.0-rc.1/rc.2 的 Linux 大目录索引与 120ms 防抖补丁。
- [Discussion #15657](https://github.com/deepseek-ai/deepseek-harness/discussions/15657)：`@` 引用、输入订阅、`:has()`、会话列表缓存等 41 文件 fork 改动。
- [Discussion #13358](https://github.com/deepseek-ai/deepseek-harness/discussions/13358)：斜杠触发误判与整键卡顿。

以上社区方案均未合入官方，且版本/平台与本机不同；本模块不依赖它们。