# DSH 桌面壳设计说明

面向"DSH 处于 developer preview、每代都可能破坏兼容"这一前提做的适配层改造。
最后更新：2026-09-20

---

## 1. 分层职责

```
L2  dsh_host/updater.py    更新器    DSH 更新，只走官方 npm 通道
    dsh_host/provision.py  环境供给  首次运行补齐 Node 与 DSH
    dsh_host/selfupdate.py 自更新    桌面壳自身更新，走 GitHub Release
L1  dsh_host/compat.py     适配表   版本区间 → 探测顺序与降级策略（数据）
L0  dsh_host/contract.py   契约层   唯一允许知道 DSH 内部结构的地方
    dsh_host/config.py     路径     所有路径的唯一权威定义处
    dsh_host/version.py    版本     桌面壳版本号，只定义一次
    dsh_gui_qt.py          界面     只做界面 + 流程编排
```

**铁律：L0 以上的代码不得出现 DSH 的私有路径、私有文件名、私有日志格式。**
新增功能时如果发现需要知道 DSH 内部细节，那说明该加一个契约能力，而不是在界面里写 `if`。

**两个版本号相互独立**：

| | 版本号 | 更新源 | 换掉的是什么 |
|---|---|---|---|
| DSH | 如 `0.1.6-alpha.2` | npm registry | `%LOCALAPPDATA%\DSH-Web\node-global\` 里的程序 |
| 桌面壳 | `HOST_VERSION`，如 `2.0.0` | GitHub Release | **正在运行的这个 exe** |

界面上必须分开呈现。合成一个"检查更新"会让用户以为更新完界面就该变。

---

## 2. 六处硬编码耦合点的迁移对照

| # | 改造前 | 风险 | 改造后 |
|---|---|---|---|
| 1 | `DSH_HOME = r"D:\AppData\dsh"` 写死 | 忽略环境变量，换机即失效 | `resolve_home()`：配置文件 → 环境变量 → `~/.dsh`，全不命中则交给 DSH 自己决定 |
| 2 | 扫 PATH 找 `node_modules/@deepseek-ai/dsh/lib/bin.js` | 只认 npm 全局扁平布局 | `resolve_install()` 四路探测：环境变量/配置 → PATH 上的 `dsh` 包装 → `npm prefix -g` → 已知回退；命中结果缓存到 `install.json` |
| 3 | `PORT = 3080` 写死 | 端口冲突整类故障 | 3080 优先；被占用时先做 HTTP 指纹判断是不是自家服务，是则接管，否则降级 `--port 0` |
| 4 | 从 DSH 日志正则抓 `token=` | 0.1.6 恰好改了启动诊断输出 | 读**我们自己 spawn 的子进程 stdout**，解析官方输出行 `dsh web: <url>` |
| 5 | `netstat -ano` 文本解析停服 | 状态词受系统语言影响 | `stop()`：自己记录的 PID 优先，端口反查兜底；反查按列位置取 PID，不匹配状态词，并对映像名做校验 |
| 6 | 写死 `.credentials.yaml.lock` | 私有文件名耦合 | 收进适配表 `stale_locks`，降级为"可选优化"，清不掉也不影响启动 |

---

## 3. 关键发现：官方稳定契约

实测（0.1.5-rc.2）确认了四个可以放心依赖的官方接口：

| 接口 | 实测输出 | 用途 |
|---|---|---|
| `dsh --version` | `0.1.5-rc.2` | 版本探测，比读 `package.json` 稳 |
| `dsh web --port 0` | 由系统分配空闲端口 | 消除端口冲突 |
| `dsh web` stdout | `dsh web: http://127.0.0.1:1744/?token=xxxx` | **端口 + 令牌一次拿全** |
| 裸 `GET /` | `401` + `dsh web authentication required` | 识别端口上是不是自家服务 |

第 3 条是本轮最有价值的发现：它把"读 DSH 私有日志 + 正则抓令牌 + 硬编码端口"三件事一起消掉了。
这一行是官方对用户可见的输出（401 提示语本身就说 "reopen the URL printed by dsh web"），
比日志内部格式稳定得多。

### 3.1 时序陷阱（已修，勿回退）

**症状**：服务就绪但 `url` 为空字符串，首屏直接是 401 页。

**原因**：DSH 写 `dsh web: <url>` 与开始监听几乎同一瞬间。若就绪判定只看 TCP，
就会在读到 URL 之前返回"就绪"，拿到空 URL。

**处置**：`wait_ready()` 在 TCP 判定就绪后，还必须走一遍 `_finalize_url()`——
在 `url_grace`（默认 3s）内补读 URL 行；仍拿不到则兜底为裸 URL，**绝不返回空串**。

这个缺陷是概率性的（取决于轮询相位），静态检查和单次运行都看不出来，
是在真机跑打包产物时暴露的。`tools/contract_selftest.py` 已加断言：
**URL 必须带 `token=`**。

### 3.2 令牌可用性对照（实测）

| 请求 | 状态码 |
|---|---|
| 带正确令牌 | `303`（跳转，随后带 cookie） |
| 裸 `/` | `401` |
| 错误令牌 | `401` |

**2026-12-19 更正**：`looks_like_dsh()` 走 `urllib`，带令牌请求的 303 会被自动跟随到登录页
（无 cookie → 401），最终看到的是 401 响应体。DSH 0.3 的登录页把 `<dsh-device-pairing>` 放在约 4.9 KB 处，
而 `probe_http()` 原来只读 4096 字节，导致活着并正常响应的 DSH 也被判为"不像 DSH"——更新重启的
新实例因此另起服务。现在读取上限改为 64 KB；回归断言见 `contract_selftest.py::service_fingerprint_checks`。
详见 §23。


---

## 4. 更新机制

### 4.1 为什么只走 npm

- DSH CLI **没有** update/upgrade 子命令（`lib/bin.js` 中不存在）
- 官方 README 指定的分发渠道就是 npm：`npx @deepseek-ai/dsh web`
- 因此：**更新 = `npm install -g @deepseek-ai/dsh@<版本>`，回滚 = 装回旧版本号**

不做"拉源码替换"或"复制目录备份"——手工替换会破坏 npm 依赖树与 bin 包装的自洽性，
下一次更新必然出问题。回滚走同一条官方通道，只是版本号不同。

### 4.2 通道策略

官方同时维护**三个** dist-tag。它们是三条并行推进的线，不是"稳定／预览"两级：

| tag | 语义 | 2026-09-24 实测值 | 可见条件 |
|---|---|---|---|
| `latest` | 稳定通道 | 0.1.5-rc.3 | 默认跟随 |
| `next` | 候选通道（下一正式版的备选，RC 线） | 0.1.7-rc.2 | 勾选「加入预览计划」后 |
| `alpha` | 尝鲜通道（更早期的测试线） | 0.1.7-alpha.2 | 同上 |

「加入预览计划」是显式 opt-in（对应托盘的可勾选菜单项）。开启后在
`latest / next / alpha` 三者中取**版本最高**的一个；关闭后只跟 `latest`。

**取"最高"而不是写死优先某个 tag，是有代价换来的结论：**

- 2026-09 之前这里只读 `latest` + `alpha`，把 `next` 标成"暂不暴露"。
  上游随后把 RC 线放在 `next` 上，于是 `0.1.7-rc.1` / `0.1.7-rc.2`
  **整条 RC 线在界面上完全不可见**——已装 `0.1.7-alpha.2` 的用户
  被告知"已是最新"，而官方其实已经连发两个更晚的候选版。
- 通道之间的先后顺序会随上游发布流程变化，写死顺序迟早再错一次。
  所以代码里 `PRERELEASE_TAGS` 只声明"哪些 tag 算预览"，高低交给版本号比较。
- 特殊情形：若预览线反而**落后**于稳定线（提版顺序变过），仍然只给稳定版，
  免得"开启预览"变成"被降级"。

关闭预览计划时，托盘若发现当前版本高于稳定版，出现「回归稳定版 \<版本\>」，
一键切回——**没有方便的回滚，预览计划就不成立**。

另外，凡是"跟稳定版"的路径（含「已是最新」提示和「回归稳定版」对话框），
都必须顺带报出预览通道上是否有更高版本。**只说"已是最新"是不诚实的**，
这正是 RC 线被漏掉时用户的体感。

### 4.3 更新事务

```
停服 → npm install -g @deepseek-ai/dsh@<目标> → 校验 dsh --version
     → 重启服务 → 成功
                 ↘ 任一步失败 → npm 装回原版本 → 重启 → 报错
```

停服是必需的：Windows 上服务运行期间 `node_modules` 可能被占用，且即使装上，
运行中的进程仍持有旧模块。

### 4.4 服务生命周期（实测行为）

服务用 `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP` 启动，语义是**脱离控制台**：

| 场景 | 服务是否存活 |
|---|---|
| 应用正常退出（关窗 → 托盘 → 退出） | ✅ 存活 |
| 应用被强杀（`taskkill /T`、任务管理器结束进程树） | ❌ 一并终止 |
| 应用崩溃 | ❌ 一并终止 |

原因是 `DETACHED_PROCESS` 只脱离控制台，**不脱离父进程所属的 Job Object**，
强杀进程树时子进程照样被带走。这是可接受的：外骨骼被强杀后留下一个没有 UI 的
孤儿 node 进程反而更糟——下次启动会把陈旧服务"接管"成当前服务。
清缓存与排障时按"应用被强杀 ⇒ 服务也没了"来预期即可。


---

### 4.5 反馈原则（踩过坑才写下来的）

**手动操作的结果必须落在应用内，且无条件。**

出过一次真实的观感故障：用户点「检查更新」后"一点反应没有"。查下来是三件事叠加：

| 原因 | 说明 |
|---|---|
| 唯一的反馈是托盘气泡 | `QSystemTrayIcon.showMessage` 的气泡在屏幕角落、几秒即消；用户视线在鼠标位置，容易错过 |
| 气泡可能被系统拦掉 | Windows「通知」设置 / 专注助手可以直接不显示 |
| 失败时完全静默 | 早期实现里 `CheckWorker` 是 `except Exception: pass`——理由是"网络问题不该变成弹窗"，但那是**自动检查**的理由，套到手动检查上就变成了无反馈 |
| `_checking` 竞态 | 启动后 3 秒会自动检查一次；若用户在它跑完前点击手动检查，会被守卫直接吞掉，同样毫无反馈 |

**现在的规则**：

```
手动检查 → 有更新  → 打开更新窗口（应用内）
         → 无更新  → 应用内提示，并列出当前版本 / 检查通道 / 预览通道最新值
         → 失败    → 应用内告警 + 原因 + 指向 host.log
         → 正在检查 → 应用内提示"请稍候"（不吞掉点击）

自动检查 → 有更新  → 托盘气泡（不打扰为主）
         → 其余    → 静默（不弹窗）
```

配套：`host_log()` 记录"用户看得见的现象"背后的每一步——加载、检查、更新、失败。
在此之前 `config.host_log()` 定义了却从没写过东西，导致"点了没反应"事后无从查起。

回归断言见 `tools/gui_selftest.py` 的「手动检查更新的反馈路径」一节，
五条用例覆盖手动/自动 × 各种结果。

---

### 4.6 更新会不会丢聊天记录

**用户数据全在 `%DSH_HOME%` 下**，这是官方 `dsh --profile web --dump-config` 导出的真实配置：

```yaml
- id: session-persistence-jsonl
  config:
    root: !!js dshHomePath('sessions')     # 聊天记录，一个会话一个 JSONL
- id: storage-json
  config:
    root: !!js dshHomePath('storages')     # 工作区注册表
```

| 内容 | 位置 |
|---|---|
| 聊天记录 | `%DSH_HOME%\sessions\`（懒创建） |
| 工作区注册表 | `%DSH_HOME%\storages\workspace.json`（带 `"version": 2` 单元版本号） |
| 登录凭据 | `%DSH_HOME%\.credentials.yaml` |
| DSH 自己的依赖 | `%DSH_HOME%\profiles\`（**可重建**，实测 200MB / 3.1 万文件） |
| 桌面壳登录态 | `%LOCALAPPDATA%\DSH-Web\profile\` |

更新是 `npm install -g @deepseek-ai/dsh@<版本>`，只动 `<prefix>\node_modules\` 与 npm 的 bin 包装，
与 `%DSH_HOME%` 不相交。我们的代码对 `%DSH_HOME%` 也只有**一个**写入点：
`clear_stale_locks()` 删陈旧的 `.credentials.yaml.lock`。

**不靠"设计上不该动"来交差。** 每次更新在停服后、安装后各取一次
`contract.home_fingerprint()`（文件数 + 总字节数，只统计不复制），
一旦更新后反而变少就明确报出来。统计有上限（60000 项 / 20 秒），
**超出上限时报告"未做比对"，不把"没查"伪装成"查过了"。**

> 为什么不做快照：`%DSH_HOME%` 的规模不可预估——光 `profiles\` 一项就是 200MB，
> 而它还是可重建的依赖。按用户的话说，"我们无法想象这会在未来给存储带来什么压力"。
> 只统计不复制，零存储成本地回答同一个问题。

### 4.7 必须说清的边界：回滚不保证格式可逆

会话格式是**带代次的**，仓库里 `persistence-changes/` 光 9 月 11–14 号就有 4 条变更记录，
并有 `historical-formats/`、`migration-verifier.ts`，以及专门的
`SessionFormatUnsupportedError`（"新构建拒绝解读旧格式"）。

| 操作 | 数据风险 |
|---|---|
| 升级 | 低——旧记录会被迁移或兼容读取 |
| **升上去再回滚** | **中**——新版写出的会话，旧版可能打不开 |

所以 `update_to()` 里的「失败自动回滚」保护的是**应用能启动**，
**不保护数据格式的可逆性**。这一条明确写在更新对话框里（用面向使用者的说法），
不作为隐含假设。

---

## 4.8 桌面壳自更新（2026-09-20 加）

走 GitHub Release，与 DSH 的 npm 通道完全无关。

### 为什么不能直接覆盖自己

Windows 不允许覆盖正在运行的 exe（文件被锁）。标准解法是找一个"局外进程"
在退出后做替换。这里用 `.bat` 而不是再打包一个 updater.exe：

- 零额外依赖，不用为更新功能再造一个 120MB 的 exe
- 天然可审计，出问题用户能自己打开 bat 看懂它在干什么
- 用 `move`（同目录重命名）而非 `copy`，**不需要管理员权限**

流程：下载到临时文件 → 校验 → 写 bat → 用户点「立即重启」→ 进程退出 →
bat 等待 PID 消失 → `move` 备份旧版 → `move` 放入新版 → 重启 → 自删除。

### bat 的五个坑（都踩过，勿回退）

| # | 坑 | 症状 | 正确做法 |
|---|---|---|---|
| 1 | **路径用正斜杠** | `move` 静默失败，文件根本没换，且无任何报错 | `os.path.normpath()` 强制反斜杠。实测 `move C:/x/a.exe` 不工作 |
| 2 | **`>nul 2>&1` 污染 errorlevel** | `if errorlevel 1` 误判，明明成功也走失败分支 | 只重定向 stdout（`>nul`），让 stderr 原样输出 |
| 3 | **`del "%~f0"` 放在中间** | 报 `The batch file cannot be found`，后续行全读不到 | 必须放最后，且前面用 `goto fin` 保证一定走到 |
| 4 | **PID 为 0 时进等待循环** | `tasklist /FI "PID eq 0"` 匹配到系统空闲进程，死等到超时，替换永不发生 | PID 无效时直接跳过等待 |
| 5 | **`find` 解析到 Git Bash 的版本** | 只在自己机器上复现，正常 cmd 环境无此问题 | 写 `find.exe` |

第 1 条最阴——`move` 失败时不报错、不返回非零之外的信息，表现是"更新流程全跑完了但版本没变"。
回归断言：`tools/gui_selftest.py` 的 `host_update_checks()` 会检查生成的 bat 里路径全是反斜杠。

### 查询的三路降级（2026-10-19 加）

**症状**：连续点「检查桌面壳更新」，弹出"无法获取发行信息（可能是网络问题，或尚未发布任何版本）"，
但仓库明明有 v2.3.0。

**根因**：GitHub API 未登录限额 60 次/小时/IP。实测 `GET /repos/.../releases/latest`
返回 `403 API rate limit exceeded`、`X-RateLimit-Remaining: 0`。旧代码把 403 的
错误 JSON 当普通响应解析，找不到 `tag_name`，只能报一句泛化错误。

**三路降级**（`fetch_latest_release`）：

1. GitHub API —— 有 release body / 资产大小，但吃 60 次/小时配额；
2. `releases/latest` 的 302 跳转 —— 从 `Location` 里的 `/tag/vX.Y.Z` 取版本；
3. `releases.atom` —— 不占配额，还能取到说明与发布时间。

后两路都走 `github.com` 普通页面。资产地址按
`/releases/download/<tag>/DSH-Web.exe` 拼；下载阶段仍然校验 MZ 与 5MB 下限，
所以即使 GitHub 给的是错误页也进不了替换流程。Atom 与 302 的 tag 必须一致，
否则只带版本号、不把旧说明挂到新版本上。

回归断言：`tools/gui_selftest.py::host_update_checks()` 用固定 Atom 样本
验证解析、资产 URL、API 失败降级、Atom 不可用时仅 302 降级，全程不联网。

> 注：这只解决"查询"。GitHub Release 下载走 `github.com` →
> `release-assets.githubusercontent.com`，与 API 配额无关；实测 120MB 资产
> 可正常 HEAD 到 Content-Length。

**可选 GitHub 只读 Token（2026-12-19 加）**：控制面板「常规 → GitHub 访问」可以填一个只读 Token
（`settings.json` 的 `github_token`，默认空 = 匿名）。`dsh_host/github.py` 只对
`https://api.github.com/...` 的请求加 `Authorization: Bearer <token>`，把匿名 60 次/小时/IP
提升到该账号配额；`github.com` 页面、Release 资产下载、重定向后的 CDN 与其它域名一律不带，
避免把凭据带出 GitHub API。Token 不写日志、不拼 URL；保存后下一次检查立即生效，无需重启。
桌面壳更新检查（`selfupdate`）与 DSH 更新说明（`updater.fetch_release_notes`）共用这个头。
「生成只读令牌」打开 GitHub 新建经典 PAT 页面且不带任何 scope（只能读公开数据）。

更新说明的格式：API 的 `body` 是 markdown，Atom fallback 的 `content` 是 HTML。
界面统一交给 `dsh_theme.NotesView`（QTextBrowser）渲染，实现细节与 Qt 坑
见 `docs/ui-guidelines.md` §12。

### 安全边界

只从**官方 GitHub Release** 拉取，且：

1. 校验 tag 与请求的版本号一致（防止被指向别的 release）
2. 校验是有效 PE 文件（`MZ` 头）——GitHub 出错时会返回 HTML，这一步能拦住
3. 体积下限 5MB——错误页 / 空文件不可能通过
4. 替换前把当前 exe 备份为 `DSH-Web.exe.old`，失败可人工改回

**没有做代码签名校验。** 若将来要对外大规模分发，应加签名（需证书）
或至少校验 SHA-256（可在 Release 资产里附带校验文件）。

### 数据影响

**零。** 桌面壳更新只替换 exe 本身，不碰 `%LOCALAPPDATA%\DSH-Web\`
（配置与登录态）也不碰 `DSH_HOME`（会话记录）。这一点写在更新对话框里。

---

## 5. 遇到破坏性更新怎么处置（实操手册）

假设 0.1.7 改了 URL 输出格式，症状是启动卡在"等待服务就绪"直到超时。

1. 先跑自测定位断在哪一环：

   ```
   python tools/contract_selftest.py --keep
   ```

   `--keep` 保留 `.tmp-selftest/`，里面有 `svc.log`（DSH 的真实 stdout）。

2. 看 `svc.log` 里 URL 变成了什么样。

3. **不用改 Python、不用重新打包**——在
   `%LOCALAPPDATA%\DSH-Web\compat.json` 里覆盖正则：

   ```json
   {
     "overrides": [
       {
         "range": ">=0.1.7",
         "note": "0.1.7 改了 URL 输出格式",
         "url_regexes": ["https?://127\\.0\\.0\\.1:\\d+/[^\\s\"']*"]
       }
     ]
   }
   ```

   改完重启桌面壳即生效。

4. 如果连"怎么启动"都变了（新增/改名参数），覆盖 `cli` 段：

   ```json
   { "overrides": [ { "range": ">=0.1.7",
       "cli": { "web": ["serve"], "port": ["--listen-port"] } } ] }
   ```

外部 `compat.json` 与内置表**合并**（只写要改的键），优先级：
内置默认 < 内置区间覆盖 < 外部默认 < 外部区间覆盖。

---

## 6. 首次运行引导（零到可用）

用户拿到的只是一个 exe。如果这台机器上没有 Node.js、或者没装 DSH，
程序不应该只说"启动失败"，而应该把人带过去。这条路径叫**环境供给**
（`dsh_host/provision.py` + 契约层的 `diagnose()`）。

### 6.1 关键约束：npm 的全局 prefix 等于 node.exe 所在目录

```
npm/node_modules/@npmcli/config/lib/index.js:331
  // c:\node\node.exe --> prefix=c:\node\
  this.globalPrefix = dirname(this.execPath)
```

所以在用官方 MSI 装 Node 的机器上，`npm install -g` 的目标是
`C:\Program Files\nodejs` —— **需要管理员权限**。引导流程如果照搬这条命令，
在真实用户机上会直接失败。这是整个引导流程成败的关键点。

**处置**：用 `--prefix` 指向我们自己管理的用户可写目录：

```
%LOCALAPPDATA%\DSH-Web\node-global
```

代价要说清楚：这里的 `dsh` 不在用户 PATH 上，终端里敲 `dsh` 用不了。
这是刻意取舍——桌面壳不需要 PATH，而免权限才是分发的前提。
想强制用别处的安装，在设置里指定 `dsh_bin`。

### 6.2 实测数据

| 项目 | 结果 |
|---|---|
| `npm install -g --prefix <私有目录>` | 成功，`added 518 packages` |
| 首次安装耗时 | **约 13 分钟** |
| 占用空间 | **259MB** |
| 安装后布局 | `dsh` / `dsh.cmd` / `dsh.ps1` + `node_modules/@deepseek-ai/dsh/lib/bin.js` |
| DSH 对 Node 的版本要求 | **无**（`package.json` 没有 `engines` 字段） |

**13 分钟这个数字是界面要求**：必须有流式进度，并明确告知"可以先去忙别的"。
否则用户会以为卡死而中途关掉，留下半个 `node_modules`。

因为 DSH 没声明版本要求，我们**不设版本下限**——装最新 LTS，然后实跑
`dsh --version` 验证。能跑就认，不替上游发明约束。

### 6.3 缺 Node 时怎么装

默认走 winget（微软官方包管理器，Node 由 OpenJS 官方发布）：

```
winget install --id OpenJS.NodeJS.LTS --exact \
  --accept-package-agreements --accept-source-agreements \
  --disable-interactivity --silent
```

已实测本机 winget 可用，`OpenJS.NodeJS.LTS` → 24.19.0。

装完后当前进程**看不到新 PATH**（环境变量变更不向已运行的进程传播），
所以 `provision.refresh_path_from_registry()` 会从注册表重读用户级 + 机器级 PATH
补进本进程，避免要求用户重启程序。读取注册表不需要管理员权限。

> 未实测项：MSI 作用域是全机，**预期会弹一次 UAC**。这条是推断，不是实测结论。

### 6.4 两类"没装"必须分开报

诊断层要区分这两种，因为它们给用户的建议完全不同：

| 情况 | 报告 |
|---|---|
| 根本没装 DSH | 「未安装」→ 引导安装 |
| 装了但 `dsh --version` 跑不起来 | 「找到了但无法运行，通常是 Node.js 版本过旧或安装不完整」 |

后者正是"不设版本下限"的配套：既然不拦版本，就必须在失败时给出可读的原因，
而不是笼统说"未检测到"。

---

## 7. 目录规划（已落地）

历史上 `%LOCALAPPDATA%\DSH-Web\` 同时承担两个角色——Nuitka 解包目录与桌面壳数据目录，
29 个 DLL 与 `logs/`、`qt-profile/` 混放。风险是解包目录按设计就是"排障时可随手清掉"的缓存，
清缓存会连带丢掉登录态与配置。现已分家：

```
%LOCALAPPDATA%\DSH-Web\                  桌面壳数据根（只归我们）
    settings.json                        宿主配置
    compat.json                          适配表外部覆盖（可手改，改完即生效）
    install.json                         安装定位缓存
    service.json                         服务运行时状态
    logs\
        dsh-web.log                      DSH 服务 stdout/stderr
        host.log                         桌面壳自身日志
    profile\                             QtWebEngine 持久 profile（登录态）
    node-global\                         首次运行引导安装的 DSH（私有 npm prefix，见第 6 节）

%LOCALAPPDATA%\DSH-Web-runtime\          Nuitka onefile 解包目录（纯缓存，可随时删）
```

卸载时删掉 `DSH-Web\` 即可，不影响系统里其它 Node.js 安装。

**边界规则（新增代码请遵守）**

- 所有路径只在 `dsh_host/config.py` 定义，其余模块一律 import，
  **不得自行拼 `LOCALAPPDATA`**（改造前路径散落在 config / compat / contract / GUI 四处）
- 删 `runtime_dir()` 永远安全；删 `data_root()` 会丢配置与登录态
- 桌面壳数据永不写进 `DSH_HOME`

打包参数已同步改为 `--onefile-tempdir-spec={CACHE_DIR}/DSH-Web-runtime`（见第 7 节）。

---

## 8. 打包与发布

### 8.1 本地打包

**构建解释器不能用 conda 系**。用 anaconda（哪怕建 venv + `--system-site-packages`）
会让 Nuitka 报 `flavor 'Anaconda Python'`，其 PySide6 插件枚举 conda 元数据时
抛 `KeyError: 'files'` 直接崩。用 python.org 的独立解释器。

实测可用的组合：**Python 3.13.14 + PySide6 6.11.2 + Nuitka 4.2.1**（2026-09-22 升级）。

> **为什么从 6.9.3 升到 6.11.2（2026-09-22）**：QtWebEngine 的内核版本决定网页兼容性——
> Qt **6.9.x = Chromium 130**、6.10.x = 134、**6.11.x = 140**。
> DSH 0.1.6-alpha.2 的前端（`client.pdf.js` 内嵌 PDF.js 6.3.289）用到
> `Uint8Array.fromBase64`（Chromium 140+）等 API，Chromium 130 上会失效，
> 表现为侧边栏文件预览报 **「文件资源服务不可用」**。
> 升级后实测恢复（老大人工核验 README.md 预览正常渲染）。
> 排查全过程见 `docs/file-preview-unavailable-triage.md`。
>
> 打包实测（2026-09-22，同一台机器）：PySide6 6.11.2 下 Nuitka 打包**无阻塞问题**——
> onefile 压缩比 26.76%（467 MB → 125 MB），`--lto=yes` 正常，
> WebEngine 全套资源（`QtWebEngineProcess.exe` / `icudtl.dat` /
> `qtwebengine_resources*.pak` / `v8_context_snapshot.bin` / 357 个翻译文件）均被正确收集。

```
python -m nuitka --onefile ^
  --windows-console-mode=disable ^
  --windows-icon-from-ico=assets/icon.ico ^
  --include-data-dir=assets=assets ^
  --enable-plugin=pyside6 ^
  --include-package=dsh_host ^
  --onefile-tempdir-spec={CACHE_DIR}/DSH-Web-runtime ^
  --output-dir=build --output-filename=DSH-Web.exe --lto=yes ^
  dsh_gui_qt.py
```

> **`--include-data-dir=assets=assets` 不能省**（2026-09-22 补记，本地命令此前漏了这条）。
> `--windows-icon-from-ico` 只是把图标写进 exe 自身的 PE 资源（资源管理器看到的那个），
> 而运行时 `QIcon("assets/icon.ico")` 是去**文件系统**读的 —— onefile 不会自动带上
> `assets/`。少了这行，图标在源码里能用、**打包后静默失效**（不报错，只是没图标）。
> CI 的 `.github/workflows/release.yml` 一直有这条，并靠"在产物上做资源自检"兜底验证。

> `--include-package=dsh_host` 虽然 Nuitka 通常能自动跟随导入，但显式声明更稳妥——
> 漏收包的表现是打出来的 exe 运行时 ImportError，很难在打包阶段察觉。

**`--windows-icon-from-ico` 指向 `assets/icon.ico`**（2026-09-20 从根目录移入 `assets/`）。
同理界面层读图标的路径也用 `os.path.join(ROOT, "assets", "icon.ico")`。

**构建时不要混入 `rm`**：Nuitka 会产生数千个中间文件，安全删除保护会拦截大批量
`rm` 且让 `&&` 链整体挂起（表现为卡住不报错）。清理单独执行。

### 8.2 发布流程（推荐走这条）

版本号只在 `dsh_host/version.py` 定义一次：

```
1. 改 HOST_VERSION（如 2.0.0 → 2.0.1）
2. git commit && git push
3. git tag v2.0.1 && git push origin v2.0.1
4. GitHub Actions 自动构建 → 跑自测 → 创建 Release → 附带 DSH-Web.exe
```

`.github/workflows/release.yml` 会在构建前**校验 tag 与源码里的版本号一致**，
不一致直接失败——避免发出去的 exe 自称的版本和 tag 对不上，
那会让客户端的自更新判断彻底错乱。

工作流还会跑两个自测脚本，任何一个失败都不发布。

手动触发（`workflow_dispatch`）只构建、不建 Release，产物作为 artifact 供下载，
用来验证构建环境是否正常。

**部署**：Release 附带的 `DSH-Web.exe` 是单个约 120MB 的 onefile 产物，
复制到桌面即可。桌面上那个 `DSH-Web.exe` 就是这个 onefile 产物本身，不是快捷方式。

---

## 9. 自测

| 脚本 | 覆盖范围 | 用哪个解释器 |
|---|---|---|
| `tools/contract_selftest.py` | 安装定位、prefix 层级、通道查询、启动/就绪/URL/停止全链路，以及环境自检与探测回归（node 与 bin.js 分离、显式覆盖绕过缓存、私有 prefix 优先级）。**通道判定离线回归**（`channel_logic_checks()`，用固定 tag 组合，**精简模式也跑**——它是唯一进 CI 的通道守卫） | 任意 Python 3.10+ |
| `tools/gui_selftest.py` | MainWindow 启动流程、接管已有服务、WebEngine 懒加载、菜单状态、引导窗口三状态渲染，**托盘菜单结构语义**、**桌面壳自更新纯逻辑**（版本比较、bat 生成要素、反斜杠规范化、自删除位置、PID=0 分支）、**标题栏取色与配色**（含 WCAG 对比度择优与真实采样规模的杂色门槛） | 需 PySide6（无头，`QT_QPA_PLATFORM=offscreen`） |
| `tools/dwm_verify.py` | **实机**验证 DWM 上色：GDI 截屏逐行采样核对像素、算法链路、真实采样规模下的取色门槛 | 需 PySide6 + 真实窗口（会闪现） |
| `tools/titlebar_e2e.py` | **端到端**验证 `_apply_titlebar` 接线：config → blend → contrast_text → 四个 DWM 调用 → 像素落地 | 需 PySide6 + 真实窗口（会闪现） |
| `tools/selfupdate_e2e.py` | **端到端**验证自更新全链路：`running_as_exe` 判定（含 Nuitka 的 `__compiled__`）、`current_exe` 不指向解释器、download 的体积/PE 校验（正反两向）、apply 写出并拉起 bat、bat 真的替换目标并留 `.old` | 任意 Python 3.10+ |
| `tools/startup_profile.py` | **启动性能基线**：把启动链路拆成可归因的几段各自计时，并标出哪段是我们的、哪段是上游的。改启动路径后跑它对比 | 任意 Python 3.10+ |
| `tools/fetch_icons.py` | 从 Lucide 抓图标生成内联模块 `dsh_icons.py`；`--check` 校验图标是否齐全 | 需联网 |
| `dsh_panel.selftest_checks()` | 控制面板：**配色等于官方令牌（明暗两套）**、`#RRGGBBAA`→`#AARRGGBB` 转换、图标齐全与渲染比例、固定尺寸与无边框、五页签与懒构建、状态行覆盖、**四角透明（圆角生效）**、**切主题后仍透明且中央变浅**、**标题栏按钮底色是深色**、淡入动画收尾、后台线程收尾、不含 Emoji、从托盘搬来的开关存在 | 需 PySide6（无头） |

两个无头脚本都用临时 `DSH_HOME`，不会碰正在使用的 `D:\AppData\dsh`。
**每次 DSH 更新后建议跑一遍 `contract_selftest.py`**，用来第一时间发现破坏性变更落在哪一环。

后两个脚本需要真实窗口（DWM 要求窗口映射到屏幕），不进 CI；
改动标题栏相关代码后手动跑一次。

CI 里用 `DSH_SELFTEST_LITE=1` / `DSH_GUI_SELFTEST_STATIC=1` 走纯逻辑分支——
**用显式开关而不是"检测不到就跳过"**，后者会让本机漏跑变成静默通过。

> **写取色/阈值类的测试时，必须用真实采样规模造数据。**
> 见 10.2 节末尾的计数器例子——拿小图验门槛会得出差两个数量级的结论。

---

## 10. 后续优化方向

### 10.1 冷启动

实测服务就绪约 7-8 秒，其中绝大部分是 DSH 自身的插件加载，我方可控的有三处：

| 项 | 现状 | 可省 |
|---|---|---|
| 版本探测在关键路径上 | `resolve_install()` 缓存命中后仍 spawn `dsh --version` 复验 | ~0.3-0.5s |
| 单实例检测等待 | `waitForConnected(300)` 固定等 300ms | ~0.15s |
| WebEngine 预热 | 服务就绪后才创建 profile/view（串行） | 首屏主观等待 |

另有一条**依赖上游**的：0.1.6 官方声明"减少 CLI 及 Web 启动等候时间"——
升级本身就是冷启动优化。

### 10.2 标题栏自适应配色（已实现，2026-09-20）

用系统原生标题栏 + DWM 上色，**不做完全自绘**。
这样拖动、缩放、Aero Snap、Snap Layouts、右键系统菜单、
多显示器 DPI **全部由系统维持**，零维护成本。

实现落在 `dsh_host/dwm.py`（纯逻辑 + DWM 封装），界面侧调用点两个：
`MainWindow._sample_titlebar_color()` 取色、`_apply_titlebar()` 上色。

#### 取色：走截图，不走 DOM

| 路 | 做法 | 评价 |
|---|---|---|
| A ✅ | `QWebEngineView.grab()` 截图 → 取顶部若干行像素 → 统计主色 | 只依赖"渲染出来的像素" |
| B ❌ | 注入 JS 读 `document.body` 的 computed style | 精确但**依赖 DSH 的 DOM 结构** → 违反分层铁律，而 DSH 是 developer preview，DOM 随时会变 |

选 A。三个实现细节：

**1. 取众数，不取平均。** 把颜色量化到 16 级一档再统计出现最多的那一档。
求平均会把高饱和主色和背景色混成一片灰——**那正是"突兀"的来源**。

**2. 低饱和度像素降权。** 饱和度低于 6% 的像素（页面留白、滚动条、灰边）
权重减半。否则大面积灰底会盖过真正的主题色。

**3. 只取顶部 6% 高度、左右各让开 2%。** 避开滚动条与窗口圆角。
只取顶部是因为要匹配的是"界面顶部的观感"。

#### 上色：三个属性必须一起设

| 属性 | 值 | 不设的后果 |
|---|---|---|
| `DWMWA_CAPTION_COLOR` (35) | 取到的主色（可降饱和一点） | 标题栏还是系统色 |
| `DWMWA_TEXT_COLOR` (36) | 按底色**算对比度**择优 | **浅底上白字，读不了** |
| `DWMWA_USE_IMMERSIVE_DARK_MODE` (20) | 按底色亮度 | 系统绘制的关闭按钮/边框高光配不上色 |
| `DWMWA_BORDER_COLOR` (34) | 底色**同族偏移**（亮压暗 / 暗提亮 22%） | 边框是一条中性灰异色线，彩色标题栏旁很扎眼 |

#### 边框色：同族，但不能同色（2026-10-24 修）

原实现把标题栏底色**原样**给边框，本意是"融为一体"。问题是取色结果在浅色主题下
就是 `#ffffff` —— 边框于是也纯白，盖在另一个纯白应用上时窗口边界完全消失
（实测对比度 1.00）。用户原话：*"在其他纯白色应用上面很难区分边界"*。

关键事实（`build/probe_border_color.py` 实测，build 26100）：**标题栏色与边框色
没有任何联动**。只设 `CAPTION_COLOR` 时，边框像素纹丝不动，仍是系统默认的
`#C8C8C8`。所以那圈白边是本项目自己画的，改它不会碰到自适应取色的任何一环。

方向必须**由亮度决定**，不能一律压暗 —— 边框是靠"与背后那个面"的色差被看见的，
不是靠"比标题栏深"。深色标题栏一律压暗等于朝深色桌面靠拢：`#242A38` 压暗 12%
得 `#202531`，与 `#1B1B1D` 的桌面几乎同色（1.20），越修越看不见。

| 底色 | 12% | 18% | 22% | 系统默认 |
|---|---|---|---|---|
| `#FFFFFF`（对纯白背景） | 1.32 | 1.53 | **1.69** | 1.84 |
| `#242A38`（对 `#1B1B1D`） | 1.76 | 2.13 | **2.45** | 9.35 ← 发亮描边 |

取 22%：亮色下最接近系统默认的观感，深色下又不至于像一圈发光的轮廓。
强度是单个常数（`dwm.BORDER_TINT_RATIO`），要调只改一处。

**为什么不直接交还系统**（`DWMWA_COLOR_DEFAULT`）：系统默认边框跟随**系统**应用
主题，不跟窗口自己的暗色模式 —— 实测深色标题栏下它照样画 `#C8C8C8`（对比度 9.35），
而且中性灰配彩色标题栏正是当初要躲的「异色线」。附带代价：显式设色后 DWM 不再按
窗口激活状态自动换边框色（官方文档写明由 app 负责），本项目标题栏本身也不区分
激活态，保持一致即可。

#### 文字色判据：算对比度，不要用阈值二选一

```python
def contrast_text(bg, dark=(24,26,31), light=(240,242,245)):
    return dark if (contrast_ratio(bg, dark) >= contrast_ratio(bg, light)) else light
```

**为什么不用"亮度过阈值就换色"**（早期实现）：

1. **结果不连续** —— 背景在阈值附近动一点，文字色整个翻转。
2. **不保证可读** —— 它只回答"背景算深还是浅"，不回答"这字色够不够看清"。

实测扫描整个灰阶，旧判据在 **120-127 这 8 个点上选错**：

| 灰阶 | 旧选（浅字）对比度 | 新选（深字）对比度 |
|---|---|---|
| 121 | 3.88 | 4.00 |
| **127** | **3.57** ← 明显不达标 | **4.35** |

算对比度取值高的那个，结果连续、且给出可证明更优的解。

**对比度计算必须走 WCAG 公式**，不能拿 BT.601 亮度比大小：

```python
# sRGB 线性化（gamma 解码），不能省
c = ch / 255
lin = c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
# 相对亮度
L = 0.2126*lin(r) + 0.7152*lin(g) + 0.0722*lin(b)
# 对比度比值（0.05 是环境光补偿项）
ratio = (max(La,Lb) + 0.05) / (min(La,Lb) + 0.05)     # 1.0 ~ 21.0
```

直接用 sRGB 数值比大小是常见错误：sRGB 是 gamma 编码过的，
同样差 50 个数值，在暗部比亮部实际差得多。

`dwm.luminance()`（BT.601）**仅用于**"要不要给系统开暗色模式"这类粗判，
不再参与文字色抉择。

**主色降饱和 35%** 再上色（`config: titlebar_mute`）。

必须是**降饱和**（往它自己的灰度拉），不能是"往固定深灰 blend"：

| 取到的界面色 | 往深灰 blend 35%（错） | 降饱和 35%（对） |
|---|---|---|
| `#ffffff`（浅色主题） | **`#acadae`** 灰 ❌ | `#ffffff` ✅ |
| `#f5f5f7` | `#a6a6a9` ❌ | `#f5f5f6` ✅ |
| `#22c1a3`（品牌色） | `#1c8472` | `#48af9c`（亮度不变 142，饱和 .62→.40） |
| `#151517` | `#141517` | `#151516` ✅ |

> **老大实机发现的 bug**：浅色主题下"界面是白的、标题栏是灰的"。
> 日志铁证：取色 `#ffffff`（完全正确），上色却成了 `#acadae`
> —— 就是"往固定深灰拉"造成的。中性色（白/灰/黑）降饱和后应当
> **保持不变**，因为它们的灰度就是自己。

原理：降饱和把颜色往**自身 BT.601 亮度**对应的灰色拉，
所以只降彩度、不改明暗，观感"退后"但不脏。
早期方案往固定深灰拉，对鲜艳色尚可，对中性浅色是灾难。

#### 主题跟踪：低频 + 只读计算样式 + 变了才动

DSH 的主题可能在运行中切换（不用重启），所以启动时取一次色不够。

**关键是让"跟踪"比"取色"便宜一个量级**：

| 做法 | 代价 |
|---|---|
| ~~定期截图取色~~ | 跨进程回读整幅位图，**重** ❌ |
| **只跑 L1（JS 读 computed style）** | 查 CSSOM，几十次调用**微秒级** ✅ |
| 颜色**真的变了**才动 DWM（容差 `THEME_CHANGE_TOL`） | 绝大多数 tick 是空转 |
| 窗口最小化/不可见时跳过 | 没人在看就不跟 |

- 间隔 `config: theme_watch_ms`，默认 **8000ms**，`0` = 关闭跟踪
- 有下限 `_THEME_WATCH_MIN_MS = 1500ms` —— 防止有人设成 50ms 变成忙轮询
- 变更判定带容差，避免渐变/抗锯齿噪声导致反复重设 DWM 属性

#### 时序：立即试 + 退避重试（不要固定死等）

`loadFinished` 只代表 DOM 就绪，**样式和首绘可能还没完成**。

早期实现用 `QTimer.singleShot(4000, ...)` 死等 4 秒 —— 结果老大反馈
**"加载完网页后有一些明显的延迟"**，正是这 4 秒空等。

现在改成 **loadFinished 触发 + 失败退避重试**：

```
loadFinished(ok) → _schedule_titlebar_probe(0)
     ↓ 250ms 后第一次尝试
  三层取色 ──成功──→ 上色，结束
     └──失败──→ 按 _TB_RETRY_MS 退避后重试（400/600/900/1300/1800/2400ms）
```

总预算约 **7.7 秒**，而正常情况**第一次（250ms）就成功** ——
因为有了空白检测（见下），能区分"页面还没画出来"和"页面本身是纯色"，
所以可以在渲染完成的瞬间上色，而不是干等一个猜出来的固定时长。

**不做持续监听**：截图是重操作，而界面主题在使用中基本不变。

取色全程 try/except 包住且失败只写日志——标题栏保持系统默认，
不影响任何功能。菜单里有开关可关掉（视觉偏好因人而异）。

#### 图标必须跟着标题栏深浅走

**黑色图标在深色标题栏上等于看不见**（老大实机发现）。

系统默认是浅色主题时，黑色图标本来没问题；但**是我们把标题栏改成深色
的**，所以图标也得跟着换：

| 状态 | 图标 |
|---|---|
| 取色后底色是深色 | `assets/icon-light.ico`（**白色**） |
| 取色后底色是浅色 | `assets/icon-dark.ico`（深色 #181a1f） |
| 未接管标题栏（开关关闭／取色失败） | 跟随**系统**主题（读注册表 `AppsUseLightTheme`） |

两份 ico 由 `tools/make_icons.py` 从 `assets/deepseek.svg` 生成，
**每个文件内含 16~256 共 9 个尺寸** —— 单尺寸 ICO 在小图标下会糊。

注意 SVG 源文件的 `fill="currentColor"`：脱离上下文时它默认渲染成
**黑色**，所以生成时必须显式替换颜色。

重设图标会让任务栏图标闪一下，所以用 `_icon_dark_bg` 记住上次状态，
同色不重复设置。图标设置失败**不能影响上色**，单独 try 住。

#### 性能预算（实测，勿退化）

整条链路跑在 **GUI 线程**上，耗时直接体现为界面卡顿。所以每一环都量过：

| 环节 | 1200x800 | 备注 |
|---|---|---|
| `grab + toImage + RGBA8888` | ~4.9 ms | 固定成本，无法再省 |
| 切片拷贝顶部 6% | ~0.03 ms | **整图拷贝要 1.0 ms（5.7MB）** |
| `dominant_color` 统计 | ~1.2 ms | 优化前 19.6 ms |
| **合计** | **~6.1 ms** | 属于"一次性的轻微停顿" |

两个优化点（都实测验证过效果）：

**① 用 memoryview 直接切片，绝不整图转 bytes。**

```python
mv = img.constBits()
if isinstance(mv, (bytes, bytearray)):
    mv = memoryview(mv)
elif getattr(mv, "itemsize", 1) != 1:
    mv = mv.cast("B")            # 默认视图元素是 4 字节结构体，必须 cast

stride = img.bytesPerLine()      # 不一定等于 width*4
data = b"".join(bytes(mv[y*stride + x0*4 : y*stride + (x0+span)*4])
                for y in range(rows))
```

只拷顶部 6% 而非整图：

| 做法 | 耗时 | 峰值内存 |
|---|---|---|
| `bytes(img.constBits())` 再切 | 1.025 ms | 5.7 MB |
| memoryview 直接切 | **0.033 ms** | **0.33 MB** |

→ **快 31 倍，峰值内存降 17 倍**，结果逐位一致。4K 下差距更大
（整图 33MB）。

这一步容易白做：只优化 `dominant_color` 而留着上面那句整图
`bytes()`，省的量会被整图拷贝完全抵消。

必须用 `bytesPerLine()` 而不是假设 `width*4` —— 行有对齐填充时两者不等。

**② `dominant_color` 内部走 C 层操作。**

| 手法 | 作用 |
|---|---|
| `bytes.find(b"\x00", 3, end)` | C 层查透明像素，绝大多数截图无透明 → 完全跳过 Python 循环 |
| 带步长切片 `buf[0::4]` + bytearray 步长赋值 | 剔除 A 通道、交织 RGB，全在 C 层 |
| `bytes.translate(_QUANT_TABLE)` | 量化查表，一次处理整块数据 |
| 分桶前降采样到 `_MAX_VOTES` | 投票点数 5.5 万 → 几千 |

实测：**19.6 ms → 1.2 ms（约 13 倍）**，且随分辨率近乎线性
（2560x1440 也只 3 ms）。

回归护栏写在 `gui_selftest.py`：断言 < 40 ms。
阈值故意留宽，只拦"退化回逐像素循环"这种量级的问题，不做精确计时断言。

#### 验证方法（踩过两个坑，务必照此办）

**坑一：这三个属性是「只写」的，不能回读。**

对 `DWMWA_CAPTION_COLOR(35)` / `TEXT_COLOR(36)` / `BORDER_COLOR(34)` 调用
`DwmGetWindowAttribute`，**恒返回 `E_INVALIDARG (0x80070057)`**。
这不代表设置失败——这些属性微软压根不支持读。

> 曾经拿"设置后回读比对"当验收标准，看到 `E_INVALIDARG` 就判定
> "DWM 上色不可用"，白花了时间排查一个根本不存在的问题。
> **功能一直是好的，是验收方式错了。**

**坑二：Qt 的 `grabWindow` 不能用来验证。**

`QScreen.grabWindow(winId)` 在本机（Windows 11 24H2 / build 26200）
返回整片 `#f3f3f3`，**所有行都是同一个颜色**——真窗口不可能这样，
说明拿到的是陈旧/空白的合成表面。

**正确做法：Win32 GDI 截屏。**

```
PrintWindow(hwnd, memdc, PW_RENDERFULLCONTENT)   # 必须用 2，否则只画客户区
  ↓
GetDIBits(...)  →  BGRA 缓冲
  ↓
逐行采样中心列，看设定色是否出现
```

实测证据（上色 `#242a38`）：

| 阶段 | y=1..37（标题栏） | y=39+（客户区） |
|---|---|---|
| 上色前 | `#f3f3f3` | `#f3f3f3` |
| 上色后 | `#242a38` **逐像素精确** | `#f3f3f3` |

38 行像素与设定值零偏差，这才叫验证通过。

可复跑的脚本：`tools/dwm_verify.py`（17 项，含算法链路与像素级验收）。

#### 主色调统计：灰像素处理

界面顶部通常是**大面积中性灰底 + 小面积高饱和主题色**。按像素数投票的话，
灰底必然压倒主题色，取到的主色调就是灰——标题栏跟着变灰，等于没做自适应。

所以分两轮：先在有彩像素里取众数；只有确实无彩时才退回灰像素定色。

**但"有彩"要有门槛，否则抗锯齿杂色会带偏标题栏。**

如实测：深灰底 + 只有 1 列彩色像素，会取到那个彩色，
一个**深色主题**的界面被带成亮青标题栏。那些像素来自图标边缘的
次像素渲染，不代表主题色。

| 方案 | 实测结果 |
|---|---|
| 灰像素降权 0.5 | 2:1 的像素数优势仍让灰胜出（取到 `(24,24,24)`）❌ |
| "有彩像素 ≥ 24 个"数量门槛 | **不可移植**：同样 48 个像素，小窗口里是可观的一条带，1200x800 窗口里只是 0.09% ❌ |
| **有彩像素占比 ≥ 0.5%** | ✅ |

**只看占比，不看绝对数量。** 真实调用一次采样 4w~12w 像素
（`rows = 6%高` × `宽 - 4%`），0.5% 相当于 200~600 个像素——
这个量级才是"界面上真有一块彩色"。

实测（按真实采样规模 55296 像素）：

| 彩色占比 | 结果 |
|---|---|
| 0.09%（1 列） | 退回灰色 ✅ |
| 0.35% | 退回灰色 ✅ |
| 0.52% | 认出主题色（边界） |
| 1% ~ 50% | 认出主题色 ✅ |

> **验证门槛时务必用真实采样规模造数据。**
> 我最初拿 80×8（640 像素）试，看着挺合理；换算到真实规模才发现
> 差了**两个数量级**——48 个像素在 640 里是 7.5%，在 55296 里是 0.087%。

#### 若将来要真去除系统标题栏

`Qt.FramelessWindowHint` 之后，拖动与缩放**必须**用
`QWindow.startSystemMove()` / `startSystemResize(edges)` —— 底层走 Win32
`SC_MOVE` / `SC_SIZE`，保留全部系统行为，**不要自己算鼠标位移**。

自查清单：最大化是否遮住任务栏、Snap Layouts 悬停菜单是否可用、
双击标题栏是否最大化、右键标题栏是否弹出系统菜单、跨显示器 DPI 变化是否错位。
这些细节靠自己实现基本做不干净——这也是继续用原生标题栏的原因。

## 11. 官方桌面端出现之后（2026-09-24 核实）

### 11.1 事实

**官方确实有桌面端，不是谣言。** 证据：

| 证据 | 内容 |
|---|---|
| 仓库目录 | `apps/desktop`（Electron 壳）+ `apps/desktop-host`，均在本体 monorepo 内 |
| 包名／版本 | `@deepseek-ai/dsh-desktop`，`"private": true`，版本号与 `@deepseek-ai/dsh` **同步**（当前 0.1.7-rc.2） |
| 官方 release notes | 0.1.7-rc.1/rc.2 里大量桌面端条目：首次使用引导、关窗后台运行、托盘、快捷键、安装包启动修复、macOS 拖窗…… |
| 打包 | electron-builder，Windows NSIS + macOS ICNS/DMG，硬签名（硬件令牌 + 时间戳），appId `com.deepseek.harness` |
| 内置运行时 | 自带独立分发的 Python、Node.js、pnpm；Office 技能默认注册 |
| 进程边界 | 独占 `$DSH_HOME/profiles/desktop`，单实例锁；与 CLI 共享产品数据但不共享可执行包 |

但它**目前没有公开分发入口**：

- `private: true` → 不发 npm；
- GitHub Release **零附件资产**（实测 0 个）；
- 官网 https://deepseek.com/harness 只给 `npx` 与源码两条路；
- `electron-builder` 的 publish 用 `{provider:'generic', url: update.publicUrl}`，
  地址由**构建期环境变量**注入（`.env.windows.example` 里的
  `DOWNLOAD_PROD_COS_BUCKET` 等），即走自有 COS 通道。

> ⚠️ 需要注意区分：公网上已出现 `deepseekdsh.com`、`deepseekagent.io`、
> `github.com/emomg/deepseek-harness-desktop` 等"DSH Desktop"站点，
> 它们**自称社区项目、明确声明非官方**（有的还捆着 0.1.5-rc.1 这种旧内核）。
> 不要把这类站点当成官方发行渠道，更不要照它改我们的设计。

### 11.2 对本项目的判断：不寿终正寝，但要重新定位

官方桌面端确实覆盖了本项目最核心的那件事——**把 Web UI 装进原生窗口、
不用让用户自己装 Node**。但它没覆盖本项目真正花力气的地方：

| 本项目的着力点 | 官方桌面端 | 结论 |
|---|---|---|
| 复用**用户已装**的 DSH（含其 DSH_HOME、已登录态、已有会话） | 独占 `profiles/desktop`，自带全套运行时，与 CLI 的包不共享 | 定位不同，不是替代 |
| 更新只走官方 npm 通道 + 失败自动回滚 + 数据指纹前后比对 | 整体作为签名单元更新，dsh 版本不可单独选 | 本项目能"锁版本/回滚到任意版本" |
| 通道可见性（latest/next/alpha 三条线都摊开给用户看） | 由服务端更新策略决定，用户不选版本 | 本项目更透明 |
| 单 exe、体积小、秒级启动 | 自带 Python+Node+pnpm，安装包体积大 | 本项目轻 |
| 界面层零耦合（对 DSH 的假设全收在 `contract.py` / `compat.py`） | 官方壳与 dsh 同版本绑定，可以随便用内部细节 | 本项目在 DSH 破坏性更新下更抗打 |

**同时必须承认的差距**（官方桌面端已经做到而我们没有）：

- 原生托盘 + 关窗后台运行 + 退出前任务影响确认
- 快捷键系统（可查看/搜索/自定义/恢复）+ 侧栏同步显示键位
- 内置 Python/Node/pnpm 运行时，真正**零依赖**（我们首次运行要装 Node ~13 分钟）
- 硬签名安装包 + 安装器接管退出
- macOS 支持（我们只有 Windows）

**所以真正的风险不是"被替代"，而是两条：**

1. **上游可能停止公开 npm 分发**——若桌面端成为唯一推荐形态，
   `dsh web` 这条路可能降级或被弱化，本项目赖以生存的契约
   （`dsh web --port 0 --no-open` 的 stdout URL）就有消失风险。
2. **重复投入**——若官方桌面端将来公开下载，本项目不该再去追平
   托盘/快捷键/内置运行时这些已被覆盖的能力。

### 11.3 建议的取舍（待老大定）

- **保留**：更新事务（锁版本、回滚、数据指纹）、通道可见性、
  契约层与适配表的解耦设计。这些是官方壳明确不做的。
- **停止投入**：托盘/快捷键/自绘标题栏这类"壳的体验功能"的继续打磨——
  收益会随官方桌面端公开而递减。
- **明确边界**：把自己定位成**"给已有 DSH 环境套一层可控的窗口"**，
  而不是"另一个 DSH 发行版"。前者是差异化，后者是硬碰硬。
- **持续做**：每次 DSH 更新后跑 `tools/contract_selftest.py`。
  上游越强，本项目的价值越集中于"契约探测"这一件事。


## 12. 控制面板（2026-09-30 起）

### 12.1 为什么托盘菜单不够用了

托盘 menu 只能放"点一下就完事"的项。需求一旦涉及「看状态 / 填配置 / 读提示」，
它就撑不住：没有分组、没有滚动、放不下说明文字、无法呈现多项检测结果。
所以自绘一个面板，托盘只留一个入口「控制面板…」。

### 12.2 技术取舍

| 决策 | 理由 |
|---|---|
| **原生 QWidget，不用 QtWebEngine** | 用 HTML/CSS 能白拿 Web 的图标与动效生态，但**每多一个 WebEngine 实例多 100~300MB 内存**，与"低占用"直接冲突（主窗口已经有一个在跑 DSH Web UI） |
| **无边框 + `setFixedSize(880, 600)`** | 尺寸固定之后窗口行为**只剩拖动**一件：不需要 resize、最大化、Snap Layouts、跨屏 DPI 迁移，也不必为面板保留 DWM 标题栏取色那套逻辑。用"放弃可缩放"换掉大量窗口行为代码 |
| **拖动用 `startSystemMove()`** | 走 Win32 的 `SC_MOVE`，保留系统行为。**不要自己算鼠标位移**，否则多显示器/DPI/贴边都会出问题 |
| **主窗口保持原生标题栏** | 它承载 DSH Web UI，用户需要最大化和贴边。两个窗口各取所需，不一刀切 |
| **自绘圆角 + 半透明底** | 见下方 §12.3 |
| **页面懒创建** | 五个页面里有联网的、有遍历文件系统的，不该在打开面板时就全跑一遍 |

### 12.3 圆角：为什么自绘而不等 DWM

Windows 11 的 DWM 能给窗口原生圆角，一个调用就行，还带原生阴影。**但我们没用它**：

1. **不可验证。** DWM 圆角是窗口管理器合成的：`PrintWindow(PW_RENDERFULLCONTENT)`
   抓的是窗口自己的绘制、看不到合成结果；本机实测屏幕抓图也拿不到窗口
   （Qt 的 `QScreen.grabWindow` 在本机本就不可靠，见 `dwm.py` 里记录的旧坑）。
   结果是"属性设成功但没生效"**根本查不出来**。
2. **半径会被切小。** DWM 给的是系统半径（约 8px），而我们按官方规范取 R16。
   两者同时生效时，DWM 会把我们的 16px 圆角裁成 8px——反而更差。
   所以 `dwm.set_round_corners()` 写完又删掉了，不留这个有害选项。

自绘的做法与代价：

- `WA_TranslucentBackground` + `paintEvent` 里画圆角路径，**侧栏/标题栏/状态条三块色带
  都在圆角裁剪路径内绘制**，所以四个角能正确透出桌面。
- **子控件一律透明底**（样式表里 `QWidget { background: transparent }` + 各容器显式透明）。
  漏一个子控件的底色，就会看到直角把圆角盖住。
- 代价是**丢掉系统阴影**。官方风格本来就是"平面 + 描边"而不是投影，所以用 1px 描边
  （官方 `border-l2` 令牌）替代。

**可验证性**：`panel.grab()` 渲染的是控件自己的绘制（含透明通道），所以
"角上是否透明"在离屏环境里就能断言——这条已经进自测（见 §12.7）。

半径取值（对齐官方《统一圆角规范》`docs/ui-radius.zh.md`）：

| 部位 | 半径 | 依据 |
|---|---|---|
| 窗口 | R16 | 原生窗口比 Web 的 R28 主面板容器克制一档 |
| 卡片 | R12 | 官方"分组内容"档 |
| 控件（按钮/导航项） | R8 | 官方"紧凑控件"档 |

### 12.4 配色：逐条取自官方语义令牌

面板的明暗两套配色**不是我们调的**，而是照抄 DSH 官方前端的语义令牌
（`@deepseek-ai/dsh-client-ui-theme` 的 `--dsw-alias-*` / `--dsw-specific-*`），
本地安装位置：

```
%DSH_HOME%\profiles\node_modules\@deepseek-ai\dsh-client-ui-theme\lib\client.js
```

两个选择器分别是浅色主题（裸 `body`）与深色主题（`body[data-ds-dark-theme]`）。
取令牌的方式是正则解析该文件里的自定义属性块，并**递归展开 `var()` 链**。

关键取值（括号内为官方令牌名）：

| 用途 | 浅色 | 深色 | 令牌 |
|---|---|---|---|
| 面板底 | `#ffffff` | `#151517` | `alias-bg-base` |
| 卡片 | `#ffffff` | `#232324` | `alias-bg-layer-1` |
| 侧栏 | `#f9fafb` | `#1b1b1c` | `specific-sidebar-fill` |
| 主文字 | `#0f1115` | `#f9fafb` | `alias-label-primary` |
| 次文字 | `#61666b` | `#cfd3d6` | `alias-label-secondary` |
| 描边 | `#0000001a` | `#ffffff1f` | `alias-border-l2` |
| 导航选中 | `#ebeef2` | `#43454a` | `specific-sidebar-nav-item-active` |
| 强调 | `#4176e6` | `#679efe` | `alias-link` |
| 主按钮 | `#0f1115` 底白字 | `#f9fafb` 底深字 | `alias-button-primary-fill` |

两个必须知道的细节：

1. **浅色主题的 `bg-layer-1/2/3` 全是纯白。** 官方在浅色下**用描边分层，不用底色**；
   深色下才靠 `#232324`/`#2c2c2e`/`#353638` 浮起。跟着做才不会"看起来像另一个产品"。
2. **CSS 的八位色和 Qt 的不一样。** 官方给的是 `#RRGGBBAA`，Qt 样式表要
   `#AARRGGBB`，字节序相反。面板里统一走 `_css()` 转换，这样上表的字面量可以和
   官方源码**逐字对上**，改版时直接搜令牌名即可。

**明暗由谁决定**：主窗口在 `_apply_titlebar()` 里已有的判定
（`dwm.is_dark(标题栏底色)`）——面板不自己判断主题，免得两处不一致。
该结果同时写入 `config.last_theme_dark`，面板下次打开时直接用，
不会"先亮一下再翻黑"。

### 12.5 动效

Qt 没有 Web 那种现成动效库，缓动曲线与时长都得自己定。只做三个原语：

| 原语 | 曲线 / 时长 | 用途 |
|---|---|---|
| `fade_in` | OutCubic / 140ms | 页面切换（**整页一次**） |
| `StatusDot` 脉冲 | InOutSine / 1400ms 循环 | "未检测"的呼吸光晕 |
| `animate_color` | OutQuad / 180ms | 状态色过渡 |

**不做"逐条错开淡入"（stagger）。** 上一版有它，观感问题是"切换页签时文字在浮动"——
每一行依次浮现，看起来像界面没稳定下来。整页一次性短淡入才是稳的。

另外两条踩过的坑，已加回归断言：

1. **淡入动画的 effect 不能盲目撤掉。** 快速连点导航会让多个 `fade_in` 叠在同
   一个控件上，先结束的那个若直接 `setGraphicsEffect(None)`，会把后开始那个动画
   依赖的 effect 一起摘走，透明度再也推不动——页面**永远一片空白**。
   必须判 `widget.graphicsEffect() is eff` 再撤。
2. **后台线程必须显式收尾。** 状态检测页用 `QThread` 跑检测（遍历 DSH_HOME 可能
   上万文件，不能放界面线程）。线程在解释器退出时还活着会让 Qt 直接 **abort**，
   而 abort 会丢掉**未刷出的 stdout 缓冲**——表现是"脚本零输出、退出码 127"，
   CI 因此判失败，且现象极具误导性（真因在 C++ 层）。
   注意 `QThread.quit()` 只退事件循环、**打断不了 `run()` 里的同步代码**，只能 `wait()`。

### 12.6 托盘只留必要项（2026-09-30 精简）

托盘 menu 放不了说明文字，而"回滚到上一版本"这种有风险的动作应该带上下文，
不该藏在二级菜单里点一下就执行。所以：

```
托盘保留                          搬进控制面板
─────────────                    ──────────────────────
显示主窗口                        加入预览计划    → 概览・更新与外观
控制面板…                          标题栏跟随配色  → 概览・更新与外观
检查 DSH 更新…                     回归稳定版      → 概览
检查桌面壳更新…                     回滚到上一版本  → 概览
打开日志目录                       准备运行环境…   → 本机部署（降级为兜底）
关于 DSH Launcher
退出
```

- 搬走的那些 `QAction` **仍然保留在代码里**：面板走同一套回调
  （`_panel_set_flag` / `_panel_action` 转发到 `_toggle_prerelease`、`_go_stable` 等），
  `_refresh_menu` 也照旧同步它们的文字与可用性。**不另写一份实现**，否则两边迟早分叉。
- "准备运行环境…"是**能力搬家、不是删除**：从"日常入口"降级成"不想自己装时的兜底"，
  且要点进"本机部署"页才看得到。这与"引导而不代劳"的方向一致。
- 自测里加了一条**反向断言**：这些设置项**不应**再出现在托盘菜单里（防回退）。

### 12.7 状态检测只报告、不修复

按老大的决定，本阶段只如实报告每一项是否正常，不做一键修复。
检测分两类，因为代价差很多：

- **本机项**（Node / npm / DSH / 数据目录 / 数据目录可写 / 后台服务）：
  不联网，打开页面就自动跑。
- **联网项**（官方三条版本通道）：单独一个按钮，不跟着自动检测跑——
  `fetch_dist_tags` 的超时是 90 秒级，把它塞进"体检"会让用户以为界面卡死。

自测里**像素级**的几条（属性断言看不出这类问题，只能采样）：

| 断言 | 防的是什么 |
|---|---|
| 窗口四角透明、正中不透明 | 忘了开半透明底 / paintEvent 没画圆角 / 子控件把角盖成直角 |
| 切主题后四角仍透明、中央变浅 | 自绘底色不随主题重绘（它不在样式表里，必须显式 `update()`） |
| 标题栏按钮底色是深色 | 样式表只写 hover 规则 → 平时退回系统默认浅色（曾经渲染成白块） |
| 快速连点导航后当前页可见 | 淡入动画的 effect 被别的动画抢走 → 页面永远透明 |

### 12.8 图标

选 **Lucide**（https://lucide.dev ，ISC 许可），由 `tools/fetch_icons.py` 抓取并
生成 `dsh_icons.py`（内联 SVG 源码，当前 17 个图标约 10KB）。

- **内联而不是运行时读文件**：打包成单文件后按路径读资源不会自动带上资源目录
  （本项目为此踩过一次，图标在源码里正常、打包后静默失效）。
- **`currentColor` 必须替换**：QtSvg 没有 CSS 上下文、不解析 `currentColor`，
  不换就一律渲染成黑色。替换动作本身就是"按状态色改色"的实现手段。
- **名字打错要响亮地失败**：`pixmap()` / `qicon()` 对不存在的名字返回**真正的空**
  对象，而不是"尺寸对但全透明"的图——后者会让笔误变成看不见的图标。
- **上色比例判据是两头**（≈0 没渲染 / ≈1 退化成实心块），正常区间 2%~60%。
  `minus` 只有 6%、`layout-dashboard` 有 41%，**别用"低于 10% 即异常"这种阈值**。
- **打包风险**：这是本项目第一次在产物里用 `PySide6.QtSvg`。`release.yml` 里已加
  `--include-module=dsh_panel/dsh_icons`，并且**产物自检会真的渲染一个图标**
  来验证 QtSvg 可用（`resource_report()`）。

### 12.9 引导而不代劳（本机部署页）

从"帮你装 Node / 装 DSH"改成"告诉你分几步、每步给你能粘的命令和能点的链接"。
关键区分：

- **网址与命令**是"操作"，会随上游变 → 放**适配表**（`compat.BUILTIN_DEFAULTS["guide"]`），
  可外部 `compat.json` 覆盖，**改配置不用重新打包**。
- **"跑 `node --version` 看有没有输出"**是"判定"，是我们自己的契约 → 写在代码里。

把这两类混在一起才叫硬编码。剥离之后，上游换下载页/换包名不会波及我们。

### 12.10 远控的分工（写在"连接"页里，避免后来者走错路）

- **组网（Tailscale/ZeroTier）或一条穿透**：解决"到得了那台机器"。
  多设备场景下组网比逐台穿透省。
- **SSH**：解决"能在它上面执行 + 能借它的 loopback 端口"。
- **DSH 永远不需要知道这些**（仍只听 127.0.0.1，不碰官方的安全边界）。

底线写在页面里：**不让 DSH 监听外网、不改它的绑定设置。** 官方的启动器里明写着
拒绝 `--host 0.0.0.0` 的理由是"会把远程代码执行暴露到网络"，绕过它等于替官方做
它明确拒绝的安全决定，且上游一加校验我们就崩。

## 13. 自更新：从 bat 局外进程改为应用内就地替换（2026-10-01）

### 13.1 为什么改

老大的反馈：**"点了重启之后到新窗口出现之间是个黑箱，失败也看不见。"**

旧方案（bat 局外进程）必须先让应用退出，替换才能开始 —— 于是那几秒/几十秒里
屏幕上什么都没有，失败也无从得知，只能事后翻日志。而当初留一个控制台窗当反馈，又带来了"弹窗烦人、Ctrl+C 打断、`.old` 残留"一串问题（见 §13.5）。

### 13.2 关键事实：Windows 允许重命名正在运行的 exe

| 操作 | 运行中的 exe |
|---|---|
| **覆盖写**（copy 回原路径） | ❌ 失败（映像被映射） |
| **重命名**（同目录改名） | ✅ **成功**（只改目录项，不动内容） |
| 改名后在原路径**新建**文件 | ✅ **成功** |

实测输出：

```
[1] 重命名正在运行的 exe : 成功 -> pinger.exe.old
[2] 在原路径写入新文件   : 成功
[3] 旧版仍在（可回滚）   : 成功
```

所以应用**可以在自己运行期间**完成替换 —— 不需要局外进程，也就没有黑箱期。

### 13.3 新流程

```
下载（有进度）→ 预检（见 §13.4）→ rename 旧版为 .old → 新文件就位
    ↑ 全程应用还活着，进度与失败都看得见                ↓
用户点「立即重启」→ 释放单实例锁 → 拉起新实例（传 --attach-port）→ 自己退出
```

- rename / replace 都是同盘元数据操作，**实测毫秒级**，所以"重启"这一步是瞬时的。
- **不停后台服务**：把当前端口随 `--attach-port` 传给新实例去接管
  （`plan_service` 已有 attach 能力），省掉"停服务 + 等就绪"的七八秒。
  代价是不能走 `_quit()`（它会连带停服务），改用 `os._exit(0)`。
- **释放单实例锁必须在 spawn 之前**：实测 `QLocalServer.close()` 之后新进程就
  连不上了；判定依据是"能否连上那根管道"，不是"有没有同名进程"。
  不释放的话，新实例会把自己当重复实例直接退出，用户看到"点了重启没反应"。

### 13.4 预检：让方案不依赖打包器

**问题**：应用内替换要求新旧实例**能同时运行**。而 Nuitka onefile 会把程序解包到
一个目录再跑；若新旧共用该目录，旧实例锁着里面同名的 exe，**新实例根本起不来**：

```
Error, failed to open '...\su-probe-same\probe.exe' for writing.   退出码 2（0.2 秒）
```

（实测：同解包目录 ✗ 冲突；每版本独立解包目录 ✓ 可同跑。）

**第一层修法**：`--onefile-tempdir-spec={CACHE_DIR}/DSH-Web-runtime-${{ github.ref_name }}`
—— 每个版本一个解包目录。旧目录由 `selfupdate.cleanup_stale_runtimes()` 在启动时清理
（正在运行的旧实例锁着，删不掉属正常，下次再清）。

**但那是构建期约定，忘了配就线上翻车。** 所以加**第二层：运行时自证** ——

```python
ok, why = preflight(candidate_exe)     # 替换之前，先让候选版本自己跑一次自检
```

它不关心"你是什么打包器、解包到哪"，只问**"这个候选 exe 现在能不能启动"**：

- 能跑 → 替换后也能跑（同一条路径、同一个解包目录）
- 跑不了 → **当场中止**，用户那边一个字节都没变，报错也说得清

这样更新逻辑就**只依赖"候选 exe 能不能启动"这一件事**，换 PyInstaller、
换 standalone 目录形态、换别的打包器，这条判据都成立。
附带好处：onefile 会在预检时把**新版本的解包目录**建好，真正拉起来时少一次解包。

**一个必须注意的顺序**：产物自检的入口（`DSH_HOST_RESOURCE_CHECK` 分支）
**必须排在单实例检查之前**。否则预检会连上旧实例、把它的窗口弹出来、
然后返回 0 —— 这是个**假的"通过"**，坏包就这么放过去了。

### 13.5 顺带修掉的两件事

**a) 更新时冒出的 `find.exe` 控制台。** 根因是启动标志叠加：MSDN 明写
`CREATE_NO_WINDOW` 与 `DETACHED_PROCESS` 同用时**会被忽略**，而后者让 cmd
完全没有控制台 —— bat 里跑的 `tasklist` / `find.exe` / `ping` 都是控制台程序，
父进程没有控制台可继承，**Windows 就给每一个新分配一个控制台窗口**。
改成只用 `CREATE_NO_WINDOW`。标志位提成 `BAT_CREATION_FLAGS` 并有断言
（必须有 NO_WINDOW、**必须没有 DETACHED**）。

**b) 留下的 `.old`** 现在会在**新版成功启动之后**自动删掉。
不放在"替换完就删"：`.old` 是替换失败时唯一的退路，删早了用户就没有后路。
能跑到主窗口 = 新版真的起来了 = 退路不再需要。

### 13.6 bat 那条路还留着吗

`apply()` / `build_apply_script()` **暂时保留**（`tools/selfupdate_e2e.py` 仍在覆盖）。
理由：应用内替换还没在真机上走通过一次，留着它作为可快速回退的备选。
**等真机验证通过后再删** —— 留死代码是有代价的，这里只是把它当保险绳用一次。

## 14. 外链出口与开发者模式（2026-10-19）

### 14.1 现象：点超链接没有反应

学生查看账号信息时点那个链接，窗口毫无变化。不是"跳错页"，是**什么都没发生**。

拆开看是两条完全不同的路径，恰好都表现为"没反应"：

| 触发方式 | Qt 的行为 | 结果 |
|---|---|---|
| `<a target="_blank">` / `window.open()` | 发 `newWindowRequested`；没人处理时回落到 `createWindow()`，而 `QWebEngineView` 默认返回 `None` | 请求被**静默丢弃** |
| 同窗口内的异源 `<a href>` | 内核自己导航过去 | DSH 界面被顶掉，用户以为程序坏了 |

第一条是主因。Qt 6 的正确接法是监听 **`QWebEnginePage.newWindowRequested`**，
但**这个请求对象没有 `accept()` / `reject()`**（见 14.1.1）。

### 14.1.1 第二次翻车：`QWebEngineNewWindowRequest` 没有 reject()

第一版处理器写成"先 `request.reject()` 再决定去哪"，结果终端里刷出：

```
AttributeError: 'PySide6.QtWebEngineCore.QWebEngineNewWindowRequest'
                object has no attribute 'reject'
```

这个类只有 **`openIn(WebWindowType)`** 一个出口（交给 Qt 自己开窗），
**不调用任何方法就等于拒绝**。而异常发生在"交给系统浏览器"之前，
所以外链**永远打不开** —— 症状和修之前一模一样，只是原因换了。

教训：`dir()` 里没有的方法不能凭 Qt5/直觉假设；这类"信号参数对象"的 API
在 Qt6 被重写过（`accept/reject` → `openIn`）。现在的写法是**只读 URL，不碰请求对象**，
并在自测里用字节码检查 `_on_new_window` 没有引用 `accept`/`reject`。

> **Qt 6 的坑**：`QWebEnginePage` 已经没有 `view()`（那是 Qt 5 的 API）。
> 想在新窗口处理里拿视图，必须由调用方把 `QWebEngineView` 传进来，
> 否则运行时才炸 `AttributeError: 'ShellPage' object has no attribute 'view'`。

### 14.2 策略：同源留内，异源出圈

判据收在一个纯函数里（`dsh_devtools.nav_disposition`），因为它要被自测直接覆盖：

```
http(s) + (host, port) 与当前服务一致  → internal（内核内加载）
http(s) + 不同 host 或不同 port        → external（系统默认浏览器）
mailto: / tel:                          → external
javascript: / data: / blob: / about:    → internal（页面内部行为，外抛必失效）
空地址                                  → ignore
```

几条刻意的取舍：

- **只拦 `NavigationTypeLinkClicked`。** 重定向、表单提交、刷新、前进后退一律放行。
  全拦会把登录跳转这类流程一起打掉，而那种"功能莫名其妙坏掉"极难排查。
- **同主机不同端口也算外部。** DSH 的端口是随机的，不能靠"反正是本机"猜。
  `localhost` 与 `127.0.0.1` 同理，不视为同源。
- **基址未知时按内部处理。** 服务就绪前宁可不开外链，也不要把自家页面甩进浏览器。
- **同源新窗口用当前视图打开**，不为它再起一个 WebEngine 实例（那是 100MB 起）。
- **外链一律走系统浏览器**（老大明确要求）：省下渲染进程，还带用户自己的登录态。
  日志里的 URL 过一遍 `redact()`，`token=` 打码 —— 日志会长期留在磁盘上。

### 14.3 开发者模式：直接用 Chromium 自带的开发者工具

开关在 **控制面板 → 概览 → 开发者**，默认关闭，落在 `settings.json` 的 `dev_mode`。

| | 关闭（默认） | 开启 |
|---|---|---|
| 控制台采集 | 常开 | 常开 |
| 网络拦截 | **不挂** | 挂上 `QWebEngineUrlRequestInterceptor` |
| 开发者工具 | 按钮禁用 | 开关一开就打开 |

**主入口是 `InspectorWindow`：Chromium 自带的 DevTools**（`devtools://devtools/bundled/inspector.html`）。
第一版自己画了一个"布局表"，被老大当场否掉 —— 盒模型、计算样式、强制状态、
Sources 断点、Network 状态码与瀑布图、Application 存储，这些现成能力不可能自绘对齐。
接法是 `devtools_page.setInspectedPage(page)`（Qt 6.3+）；2.5 秒后前端还没起来就退回
`page.setDevToolsPage(devtools_page)`。代价是第二个渲染实例（约 100~200MB），
所以窗口 `WA_DeleteOnClose`：**关掉即释放**（已用 `shiboken6.isValid()` 验证对象真的销毁）。

`DevWindow` 降级为**轻量日志窗口**（第二个按钮），保留它是为了补 DevTools 的一个盲区：
DevTools 只能看到它自己打开之后的控制台，而我们的控制台采集是常开的 ——
"错误发生在你决定要看之前"时，这里还有记录。四页：控制台 / 网络 / 布局快照 / 环境，
布局页只给坐标尺寸快照，页内明写"要看盒模型请用完整开发者工具"。

控制台采集常开的理由：一句一条，代价可以忽略。
网络拦截按需的理由：`interceptRequest` 是**每个请求一次 Python 回调**（图片、字体、轮询都算），
不该让普通用户为观测层付钱。

- **控制台** —— `javaScriptConsoleMessage` 采集的 log/info/warning/error，带来源与行号，
  可按"只看错误"过滤；页面加载起止、渲染进程退出也写成说明行进这里。
- **网络** —— 拦截器记录的 时间/类型/方法/地址。拦截器只看得到"开启之后"的请求，
  所以另给一个「读取已加载资源」：从 `performance.getEntriesByType('resource')`
  回填开启之前的资源与大小/耗时，按 URL 合并到同一行，不重复记。
- **布局快照** —— 注入 JS 枚举**可见**元素（上限 1200），列出选择器、尺寸、坐标、display、overflow。
  选中任意一行会在页面里描红并滚到可视区（`outline: 2px solid #ff3b30`）。
  它回答的是"这个控件被挤到哪去了"，**不替代** Elements 的盒模型与实时编辑。
- **环境** —— URL / 标题 / 视口 / DPR / DOM 节点数 / UA，外加
  「重新加载」「清缓存并重载」「复制诊断信息」「打开完整开发者工具」。

数据通道：环形缓冲（各 2000 条）+ 自增序号，主线程 400ms 增量拉取。
**不用跨线程信号** —— 每个请求发一次信号会把事件循环塞满高频小事件，
而"看日志"本来就是秒级的活。

### 14.4 必须记住的坑：`runJavaScript` 的返回值

PySide6 6.11 实测：**返回 array / object 一律得到空字符串**。

```python
page.runJavaScript("(function(){return [1,2];})()", cb)   # cb 收到 ''
page.runJavaScript("JSON.stringify([1,2])", cb)           # cb 收到 '[1,2]'
```

所以三支注入脚本（布局 / 性能条目 / 环境）统一 `JSON.stringify`，
Python 侧走 `_as_json()`（新老行为都能吃）。**先怀疑返回值通道，再怀疑脚本本身** ——
这类故障的表现是"没报错、也没数据"，最容易误判成 JS 写错了。

### 14.5 验证

- `dsh_devtools.selftest_checks()`，挂在 GUI 自测的**两条分支**上：
  8 条外链判据 + 令牌打码 + 记录器并发写入 / 序号递增 / 增量读取 +
  **`QWebEngineNewWindowRequest` 没有 accept/reject 的 API 事实** +
  **`_on_new_window` 字节码里不出现 accept/reject**（防 14.1.1 回退）。
- 真机冒烟（`tools/gui_selftest.py`，起真实 DSH）：异源 `acceptNavigationRequest` 返回 `False`
  且外部回调收到 URL；同源返回 `True`；页面类型是 `ShellPage` 且拦截器已挂；
  再拿一个**只有 `requestedUrl()` 的假请求对象**喂给 `_on_new_window`，
  必须把 `platform.deepseek.com` 交出去且不抛异常（这条直接对应那 24 次 AttributeError）。
- 无头（离屏 WebEngine）：布局扫描 → 选中 → 高亮（`outline: rgb(255, 59, 48) solid 2px`）；
  网络页补出 document + resource 两条；`InspectorWindow` 的页面 URL 变为
  `devtools://devtools/bundled/inspector.html`、`ready=True`，关闭后 `shiboken6.isValid()` 为 False。

### 14.6 语言与置顶（2026-10-19 下午）

**语言。** QtWebEngine **不会**把系统 UI 语言传给 Chromium：没设 `--lang` 时内核按 en-US 起，
DevTools 也就永远是英文（截图里那条 `DevTools is now available in Chinese!` 正是这么来的）。

修法：在**任何 PySide6 导入之前**读 Windows 的 `GetUserDefaultLocaleName`，拼进
`QTWEBENGINE_CHROMIUM_FLAGS=--lang=zh-CN`。Chromium 只在这组 flags 初始化时读一次，
放到 `QApplication` 之后再设就无效——这条顺序是硬约束。

实测：`navigator.language` 与 `navigator.languages` 都变成 `zh-CN`。

但 **DevTools 自己的 UI 文案还有一层**：它按"浏览器 UI 语言"决定资源包，当前 PySide6
6.11 里仍显示英文。它自己的「Switch DevTools to Chinese」会把这个偏好写进 **profile**，
而原来的 DevTools 页用的是临时 profile —— 关窗即丢。现在改成持久 profile：

```
%LOCALAPPDATA%\DSH-Web\devtools-profile\
```

用户在 DevTools 里切一次语言（或设置里选语言）就会记住，下次不用再点。

**置顶。** DevTools 窗口顶部加了一条 32px 的工具条（我们的 QWidget，不碰它的内部布局），
右侧是「置顶」。`setWindowFlag(WindowStaysOnTopHint)` 之后**必须再 `show()`** 才生效
（Qt 会先隐藏窗口）；DevTools 页面不会重载，断点与选中的元素都还在。

## 15. 控制台里那些 404 与账号读取失败，是不是我们的问题

老大在 DevTools 里看到：

```
:3080/api/changes.subscribe...&seq=3634  Failed to load resource: 404
client.js:4502 [deepseek-account] account read failed  {field: "profile"}
```

**结论：不是桌面壳的。** 三条证据：

1. **壳不碰 API 流量。** 它只做两件事：拦导航（`LinkClicked`）、记录请求（只读）。
   没有改写、注入、代理；拦截器里连 header 都不动。
2. **同一个 404 用裸 HTTP 客户端也能复现。** 直接
   `GET http://127.0.0.1:<port>/api/changes.subscribe?seq=0` → `404 not found`，
   与浏览器里那条一模一样。响应由 DSH 自己给出，与谁在请求无关。
3. **账号读取失败是服务端"正常返回"的一种结果。** `getProfile` 的结果 schema
   本身就包含 `{status:"failed"}`，客户端只是把它记成 error。同一次请求里
   `balance` 成功、`profile` 失败 —— 若是壳坏了 cookie/网络，**两个都会失败**。

两条报错的性质也不同：

- `changes.subscribe` 是"重连安全的变更流"，`404` 表示这个订阅序号已经无效
  （服务重启、日志代次变化），客户端会带着新 seq 重连。DevTools 把它标红属于正常现象。
- `account read failed` 是 DSH 服务端访问 DeepSeek 平台侧的接口失败（网络或账号资料），
  壳这一侧没有可修的东西；真要排查，看 DSH 服务日志而不是壳。

**留一个可复现手法**：以后遇到"是不是壳的问题"，先看这个报错在**裸 HTTP**下是否同样出现。
出现 → 服务端；不出现 → 才轮到壳、cookie、缓存。

### 15.1 DevTools 自己的 `Autofill.*` 报错

打开开发者工具后终端会刷：

```
js: Request Autofill.enable failed. {"code":-32601,"message":"'Autofill.enable' wasn't found"}
js: Request Autofill.setAddresses failed. {"code":-32601,"message":"'Autofill.setAddresses' wasn't found"}
[ERROR:CONSOLE(1)] "Request Autofill.enable failed...", source: devtools://devtools/bundled/core/protocol_client.js
```

**不是错误，是 DevTools 在探测可选能力。** DevTools 前端启动时会尝试启用若干 CDP 域，
`Autofill` 是浏览器自动填充用的；**QtWebEngine 没有自动填充服务，也就没实现这个域**，
于是 CDP 返回 `-32601 Method not found`。

判据很简单：`source:` 指向 `devtools://devtools/bundled/...`，而不是被检查的页面。
它不影响 Elements / Console / Network / 断点，也无法通过我们这侧关掉。按噪音处理。

## 16. 把"打包后看不见的终端"收进开发者面板（v2.3.2）

### 16.1 问题

打包是 `--windows-console-mode=disable`：进程没有控制台。

- Python 的 `sys.stdout` 往往是 `None`，`print` 直接丢；
- QtWebEngine（Chromium）的 C++ 日志写向一个无效的 fd 2，
  控制台里那些 `js: ...`、`[ERROR:CONSOLE] ...`、崩溃前的栈全部消失。

而这几类输出恰恰是定位问题的第一手证据。用户装着 exe 出问题时，
我们手上什么都没有。

### 16.2 做法：接管 fd 1/2，而不是包 `sys.stdout`

只包 Python 的 `sys.stdout` 在**打包后没有意义**（它是 None），
更关键是**抓不到 Chromium 的 C++ 输出**。所以直接在进程最早期做 fd 级重定向：

```
os.pipe()  →  os.dup(1)/os.dup(2) 保存原句柄  →  os.dup2(w, 1) / os.dup2(w, 2)
                                                    ↓
                         读线程：read → 解码 → 入环形缓冲 → 回显原句柄 → 落 console.log
```

要点：

- **必须在 `QApplication` 之前安装**（`dsh_console.install()` 是 main 的第一行），
  Qt 自己初始化时的输出也要能收；
- 读线程用**增量 UTF-8 解码器**：`os.read` 会在多字节字符中间切断，
  直接 `decode(..., "replace")` 会把中文切坏；
- **回显只写一个句柄**：fd 1/2 已经合并进同一根管道，两个都写会让每行在终端出现两次
  （第一版就是这么翻的）；
- 读线程是 daemon，进程退出时管道里最后几 KB 会丢——注册 `atexit` 睡 50ms 放它收尾。
  崩溃前最后一段往往最值钱；
- 缓冲是**按行 + 自增序号**的环形队列（8000 行），面板按序号增量取；
  行内 `token=...` 在入缓冲前就打码——这份文本是要粘给 agent 的。

### 16.3 面板：一个窗口两页

开发者工具窗口顶部加分段按钮 **「开发者工具 / 终端」**，下面是 `QStackedWidget`：

- DevTools 页：原来的 `QWebEngineView`，切换时不销毁、不重载，断点与选中元素都保留；
- 终端页：`TerminalView`
  - **复制全部**：从缓冲取全文（不是只看得到的那屏），粘贴给 agent 是连续的；
  - **复制选中** / Ctrl+C：常规选择复制；
  - **着色**：`QSyntaxHighlighter` 只改颜色不改文本（ERROR/FATAL/Traceback→红，
    WARN→黄，`js:`/`[ERROR:CONSOLE]`→蓝），复制出来的内容保持原样；
  - **跟随 / 暂停**：新输出到达自动滚底；用户用滚轮往上翻会**自动**暂停跟随，
    状态栏提示"已暂停（新 N 条）"；
  - **回到底部**：跳回最新一行并恢复跟随；
  - **搜索**：回车下一个、Shift+回车上一个，绕回另一端继续；
  - **另存为**：把缓冲导出成 txt；
  - **清空**：只清缓冲，不影响 `logs\console.log`。

### 16.4 自测

- `dsh_console.selftest_checks()`：跨块拼行、半行不提前入库、环形上限、
  序号单调、级别判定、令牌打码、flush 尾巴；
- `tools/gui_selftest.py::terminal_checks()`：面板能读到缓冲、错误计数、
  复制全部（含换行）、暂停提示、归位恢复跟随、搜索选中、主题切换；
- 真机验证：`os.write(2, b"PROBE-ERROR-42 ...")` 能进缓冲且级别为 error，
  同时终端里照常看到（回显没有重复）。

现场导出：设置 `DSH_CONSOLE_DUMP=<文件>`（可配 `DSH_CONSOLE_DUMP_WAIT`，默认 6 秒）
会在若干秒后把缓冲落盘。打包后的 exe 没有控制台，这条让"用户机器上的现场"
能一次性导出来，不用教用户截图。

## 17. 资源纪律：没启用就不该占资源（2026-10-19 审计）

老大的要求很明确：**不希望桌面壳背后有看不见的功能在偷偷跑**。
这一节是审计结论，也是以后加功能的硬约束。

### 17.1 审计方法

1. 列出所有 `QTimer(...).start()` / `QThread` / `threading.Thread` / `dup2`
   / `setUrlRequestInterceptor` 的出现点；
2. 对每一处问三个问题：**谁创建它、什么时候启动、销毁/关闭时会不会停**；
3. 能写成断言的写进自测（"关闭时不安装 / 不挂 / 不记录"），而不是靠读代码。

### 17.2 审计发现并修掉的三处

v2.3.2 之前，下面三项**无论开发者模式开不开都在跑**：

| 项 | 原状 | 现在 |
|---|---|---|
| 进程输出采集 | `main()` 第一行无条件 `install()`：重定向 fd 1/2、起读线程、写 `console.log` | 只有 `dev_mode` 开才装；关闭时 `shutdown()` 恢复 fd、读线程 EOF 退出 |
| 网络拦截器 | 无条件挂在 profile 上，每个请求都回调进 Python（即使只读一个布尔值） | 关闭时不挂；打开时才 `setUrlRequestInterceptor` |
| 页面控制台采集 | `javaScriptConsoleMessage` 无条件入库 | 默认关；`ShellPage.capture_console` 打开后才记录 |

三处都由 `MainWindow._apply_dev_mode(on)` 统一接线（与开窗动作分离，便于自测）。

### 17.3 现在的资源占用表

| 功能 | 开启时 | 不用/关闭时 |
|---|---|---|
| 进程输出采集（终端页） | fd 重定向 + 1 个读线程 | **不装**（关掉后线程退出、fd 还原） |
| 网络记录 | 每请求一次 Python 回调 | 拦截器**不挂载** |
| 页面 console 采集 | 每条消息一次回调 | 直接 return，不入库 |
| Chromium DevTools 窗口 | 第二个渲染实例（约 100~200MB） | 关窗即销毁（`WA_DeleteOnClose`） |
| 终端页轮询 | 300ms 一次（仅窗口存在时） | 窗口销毁 → 定时器随对象消失 |
| 轻量日志窗口 | 400ms 轮询 | 隐藏即停；窗口对象常驻但只有几个控件 |
| 标题栏取色跟踪 | 8s 一次「读计算样式」（**默认开启**，`theme_watch_ms` 可关） | 设 0 即停；最小化/不可见时跳过 |
| 启动检查更新 | 启动后 3s 一次网络请求（**默认开启**，`check_update_on_start` 可关） | 关掉即不发请求 |
| 版本复验 | 启动时一个短线程 | 跑完即结束 |
| 页面心跳（v2.4.1） | 15s 一次 JS 读 `body.childElementCount` | 窗口不可见/最小化时**不发** |
| 内存采样（v2.4.1） | 60s 一次进程快照 + 一次 JS 读堆 | 不随开关变化（这是排查用的账本） |

两处「默认开启」的后台项都是**用户可感知的功能**（标题栏跟随配色、开箱即用检查更新），
不是隐形采集；配置项都在 `settings.json` 里，想彻底安静可以关掉。

### 17.4 回归断言

`tools/gui_selftest.py` 在真实服务就绪后逐项验证（不再只看标志位）：

- 关闭时：`dsh_console.capture() is None`、`page.capture_console is False`、
  手工发一条 console 消息**不入库**；
- 打开后：采集与页面记录同时就位、消息能入库；
- 再关闭：采集被真正停掉（线程不在、缓冲不再增长）。

另外给 `on_ready` 加了「检查跑完」标记：中途抛异常不再被当成通过
（这轮就靠它发现了一次 `e.text` 写错导致的静默跳过）。

## 18. 页面存活与内存取证（v2.4.1）

两件用户报上来的事放在一起写，因为它们的现场是同一个：**渲染进程**
（`QtWebEngineProcess.exe`）。一件是它死了页面就永久空白，一件是它长期
占着 1 GB 以上。

### 18.1 为什么空白不会自己好

Chromium 在浏览器里崩了会给一个"页面崩溃了"的提示页；而 QtWebEngine 里
页面进程没了，表现就是**一片空白**：不发信号给谁、不重试、也不提示。
Qt 只提供了 `renderProcessTerminated(status, code)` 这个信号，用不用在你。

所以空白有三种成因，缺一条路径就会以另一种形式复发：

| 成因 | 有没有信号 | 只能怎么发现 |
|---|---|---|
| 渲染进程崩溃 / 被系统杀掉 | 有（`renderProcessTerminated`） | — |
| 进程活着但页面根节点被卸载/清空（前端异常） | **没有** | 主动探 DOM |
| 进程活着但主循环卡死 | **没有** | 探测超时 |

### 18.2 监护的两条路径与四个阈值

- **心跳**：`WATCHDOG_INTERVAL_MS = 15s`，JS 只读
  `document.body.childElementCount`（不读布局，微秒级）。
- **判空**：连续 `WATCHDOG_BLANK_STRIKES = 3` 次为空（≈45 s）才算真空白。
  取 3 而不是 1，是为了吸收首屏渲染、路由切换那些短暂空窗。
- **判卡死**：一次心跳超过 `RENDER_BUSY_MS = 25s` 没回来。长任务期间渲染
  进程只是忙（JS 往返会慢），不会连续三轮都慢。
- **防循环**：`RELOAD_BURST = 3` 次 / 120 秒。超过就停手并提示手动刷新——
  否则"恢复 → 又崩 → 再恢复"会把 CPU 吃满，比空白更糟。

**恢复动作必须走 `ShellPage._recover_page()`**，不能直接 `reload()`：
如果当前地址已经跑偏成 `about:blank`（登录流程的 `window.open` 产物），
`reload()` 只会把空白页再载一遍——用户看到的还是白。这个坑 2026-10-20
踩过一次，现在由函数名统一收口：只有 http/https 才 reload，否则回到
`base_url`（带令牌的入口地址）。

通知走托盘气泡（一次一句话），因为自动恢复本身已经完成了恢复，用户只需要
知道"刚才为什么闪了一下"。

> 2026-10-24 补充：`_recover_page()` 只能治"页面跑偏/渲染进程退出"这类失效；
> 如果恢复次数用尽仍不行，会升级为**重建 Web 视图**（`_escalate_to_host`）。
> 背景与"合成表面丢失"那个更隐蔽的失效见 §20。

### 18.3 内存：先分清"占了多少"和"是不是泄露"

任务管理器里那一个数字会把三块混在一起，而且 **WorkingSet 会被系统裁剪**。
实测（同一时刻，DSH 跑了 4 小时）：

| 进程 | WS | PrivateBytes |
|---|---|---|
| 网页渲染进程 | 16 ~ 1281 MB（最小化后被裁到 16） | **1307 MB** |
| node（DSH 服务） | 300 MB | 435 MB |
| 桌面壳本体 | 298 MB | 525 MB |

判读规则（写在 `dsh_host/procmem.py` 模块注释里）：

- **看 PrivateBytes 是否单调上涨**判断泄露；**看 WS** 判断"现在真的在用"。
- `WS << Private` 说明那批内存是**冷页**：曾经分配过、现在没人访问。
  这是 Chromium 的高水位不归还，不是 JS 里的活对象。
- 空转 6 分钟 Private 只涨 0.1 MB → 没有"持续增长"的证据，不能叫泄露。

产物是 `logs/mem.log`，每分钟一行：

```
2026-10-21 15:30:31  内存 WS/Private MB — 合计 448/2336 ｜ 壳 254/538(1)
  ｜ 网页 123/1307(1) ｜ node 71/435(1) ｜ 其他 0/0(0)
  ｜ JS 堆 700/858 MB ｜ DOM 142331 节点 ｜ 网页进程已超过 1200 MB，可「重新加载页面」释放
```

- 网页进程超过 `MEM_WEB_WARN_MB = 1200` 时附一句提示，**只提示不自动重载**
  （自动重载会打断正在跑的对话，代价大于省内存）。
- 渲染进程退出时，把当时的整棵树内存一起写进日志——这是区分
  「自己崩」与「被系统杀掉（内存不足）」的唯一现场证据。
- 采样走 `ctypes` 的 `CreateToolhelp32Snapshot` + `GetProcessMemoryInfo`，
  **不引入 psutil**（onefile 包里几 MB 不值得）。

### 18.4 数据目录的重活一律不许在界面线程

同一条纪律（§17 的资源观）延伸到 IO：`copytree` / `rmtree` 在 727 MB、
6.6 万个文件上是几十秒。v2.4.1 起统一走
`DataTaskWorker(QThread)` + `DataTaskDialog`（真进度条），四个入口：
迁移数据、清缓存、清空全部、启用私有安装。

三个非显然的细节：

1. **进度回调必须节流**（`PROGRESS_MIN_INTERVAL_S = 80ms`）。6.6 万个文件
   逐个发跨线程信号，等于把 6.6 万个事件灌进界面线程——那和没搬走是一样的病。
2. **进度文案不能在跑的过程中写 `host.log`**：它就在 `data_root()/logs` 里，
   而"清缓存"正要删这个目录；一边删一边 open 新文件，Windows 上会撞
   "文件被占用"。现在攒到收尾一次写。
3. **迁移时"删旧目录"也要在后台**，否则"迁移完成"之后还要再卡十几秒。

回归分两层：`gui_selftest.health_checks()` 做源码级检查（拦住"改回同步实现"），
`tools/datatask_smoke.py` 真起线程、真删真复制（拦住"后台任务其实是死的"），
两条都挂在 CI 上。

## 19. "点了没反应"的第三种形态：下载被静默取消（v2.4.1）

### 19.1 现场

DSH 的「下载 session」按钮点下去毫无反应：没有文件、没有报错、没有提示。
前端实现原文（`dsh-session-log-export/lib/client.js`）：

```js
function downloadUrl(url, filename) {
    const anchor = document.createElement("a");
    anchor.href = url;          // 同源 Host 下载地址
    anchor.download = filename; // 关键：这个属性让它变成"下载"而不是"导航"
    anchor.click();
}
```

`anchor.click()` 是**同步**返回的，前端拿不到任何"下载是否被接受"的信息。
而 QtWebEngine 对 `QWebEngineProfile.downloadRequested` 的默认处理是
**取消**：没人接这个信号，请求就消失，连 warning 都没有。

### 19.2 这是一类问题，不是孤例

同一个模式的三个已知实例（都属于「Qt 默认拒绝，且拒绝得一声不响」）：

| 能力 | 不处理的后果 | 现状 |
|---|---|---|
| `navigator.clipboard.writeText()` | Promise 以 `NotAllowedError` 结束，前端 catch 后静默 return | 已修（同源放行 + `JavascriptCanAccessClipboard`） |
| `window.open()` / `target=_blank` | `createWindow` 返回 null，弹窗永远空白 | 已修（`openIn` 交给 Chromium / 外链进系统浏览器） |
| `a[download]` 下载 | 请求被取消，不落盘、不提示 | **本节修的就是它** |

### 19.3 实现要点（`dsh_devtools.DownloadManager`）

- **挂接点**：`QWebEngineProfile.downloadRequested`。profile 在切来源/迁移数据时
  会重建，所以挂在 `_ensure_webview` 里、父对象给 profile，一起回收。
- **顺序**：先 `setDownloadDirectory` + `setDownloadFileName`，**再** `accept()`。
  accept 之后再设无效（Qt 会忽略并打 warning）。
- **信号先接再 accept**：小文件可能瞬间完成，先 accept 会漏掉 `stateChanged`。
- **用户取消要显式 `cancel()`**：请求悬着不处理，Qt 侧会算作失败。
- **文件名不可信**：网页能给任意名字（含路径分隔符、控制字符、Windows 设备名），
  统一过 `browser_safe_filename()`；同名文件走 `unique_download_path()` 加 `(1)`。
- **反馈**：保存对话框本身是"有反应"的第一步；开始 / 完成 / 中断各发一条托盘气泡，
  并在 `host.log` 留痕（否则下次又是"点了没反应，也不知道为什么"）。

### 19.4 顺手核实过的其它静默能力

对着 `%LOCALAPPDATA%\DSH-Web\node-global\node_modules\@deepseek-ai\*\lib\client.js`
逐个查了前端实际用到的浏览器能力：

| 能力 | 前端是否使用 | 处理 |
|---|---|---|
| `showSaveFilePicker`（File System Access） | **不用** | 无需处理 |
| `requestFullscreen` | **不用** | 无需处理（将来要用得接 `fullScreenRequested`，否则同样没反应） |
| `getUserMedia({audio:true})` | 官方语音输入插件（2026-12-19 起） | **已接**：仅对已知同源的我方页面放行 `MediaAudioCapture`；视频、屏幕采集等其它媒体权限继续拒绝并**写日志** |
| `getUserMedia({video:true})` / `getDisplayMedia` | **不用** | 无需处理（权限处理器会明确拒绝并**写日志**） |
| `window.print()` | **不用** | 无需处理（将来要用得接 `printRequested`，还要多打一份 QtPrintSupport） |
| `a[download]` | 会话导出用 | **已接** |

`_on_feature_permission` 现在把每次拒绝都写进 `host.log`（`权限被拒绝：Feature @ origin`）——
这类"没反应"事后唯一能查的就是日志。

2026-12-19 官方语音输入插件上线后的补充：前端调用 `getUserMedia({audio:true})` 录音，
请求的是 `MediaAudioCapture`。QtWebEngine 默认拒绝它；被拒绝时 Chromium 给页面的不是
`NotAllowedError`，而是 `AbortError: Invalid state`（code=20），界面显示
「语音识别失败：Invalid state」——从文案完全看不出是权限问题（真窗口探针复现）。
现在 `microphone_origin_allowed` 只对**已确认同源**（scheme + host + port 相同，且基址已知）
的我方页面放行 `MediaAudioCapture`；`MediaVideoCapture` / `MediaAudioVideoCapture` /
地理位置 / 通知等不在白名单，继续拒绝并写入 `host.log`。与剪贴板不同，基址未知时
麦克风**不放行**：剪贴板在启动早期只信任 loopback 是为了不挡住加载页，麦克风没有
这个早期场景。
## 20. Qt 6.11.2 的两个渲染缺陷（2026-10-24）

用户报了两个现象：① 在插件配置弹窗里点开一个下拉框后页面"刷新"，只剩展开的
下拉框，其余全没了；② 选中文本时闪退。查下来是**两个独立的 QtWebEngine 6.11.2
缺陷**，都跟我们的业务代码无关，但都必须在桌面壳里处置。

### 20.1 现场一：打开原生 `<select>` 弹层后网页"消失"

用户截图（关键证据）：整窗是加载页的样式——白底、顶部一条 indeterminate 进度条、
居中一行灰字；左下角还挂着原生 `<select>` 展开项。也就是说 Web 视图**一个像素
都不再呈现**，把 StackAll 里垫在下面的加载页露了出来；弹层是独立的原生窗口，所以
它还在。reload 无效，只有把窗口关到托盘再打开（= 合成表面重建）才恢复。

探针（`build/probe_popup_*.py`，与产品同款 StackAll + 加载页层级）结论：

| 条件 | 是否复现 |
|---|---|
| 页面经 **http** 加载（产品就是这样） | 复现（点开弹层后 ~0.6 s 内停帧） |
| 页面用 `setHtml()`（data: URL） | **不复现** |
| 加载页在 StackAll 里可见、且 indeterminate 进度条**在动画** | 复现 |
| 加载页换成静止版 / 不放加载页 / 隐藏加载页 | 不复现 |
| 打开弹层后 JS 心跳 | **正常**（DOM 活着，只是不画） |
| `raise()` / `setCurrentIndex(1)` 重新叠放 | 无效 |
| `view.update()`（或 `repaint()`） | **一次即恢复** |
| 销毁并重建 `QWebEngineView` | 恢复（等价于关到托盘再开） |

⇒ 触发条件是「**原生弹层 + 同窗口里有持续重绘的兄弟控件**」；停帧发生在弹层
出现时，关闭弹层不会自己好。

补充约束（第二组探针，build/probe-results/SUMMARY-task1.md）：

- 触发概率约 **8–9/10**，不是每次必现——所以单次"没复现"不能当修复证据；
- 触发面很窄：只有 **<select>** 的弹层窗口（顶层枚举里是 **QQuickWidget**，
  win32 class 为 Qt6112QWindowPopupDropShadowSaveBits）；<datalist> 的
  AutofillPopupWidget、纯 Qt QMenu 弹层都**不触发**；
- 布局：single / StackOne 都正常，只有 **StackAll** 会把加载页透出来
  （这正是用户看到"加载页还在"的原因）；
- 修复不是一次性的：**每打开一次弹层都要补一帧**（第二次仍会坏），所以做成
  事件驱动的 guard，而不是启动时补一次；
- 恢复动作里 view.update() 单独就够；view.repaint() 也可以；
  loading_page.hide() 也能"恢复"（但页面还是没在画，只是不再露出加载页，
  属于掩耳盗铃）；raise() / 重新叠放 / 关闭弹层全部无效。

**修法分三层**（每一层都有探针 A/B 证据）：

1. **根因侧：视图露出来后停掉加载页动画**（`MainWindow._loading_busy(False)`）。
   加载页在 StackAll 里永远 `show()` 着，`QProgressBar(range 0,0)` 的动画定时器
   也就永远在跑——既白烧资源，又是这个缺陷的触发条件。视图盖上去之后把 range 定成
   `0..1`、值 0；需要重新显示加载页（换来源 / 重启服务 / 重新准备环境）再开回来。
2. **第一道防线：`dsh_devtools.PopupRepaintGuard`**。应用级事件过滤器盯住所有
   `Qt::Popup` 顶层窗口的 Show / Hide / Close，出现时立刻、+60 ms、+260 ms 各给
   主视图一次 `update()`。实测 delay=0 那一拍补一帧就能让停帧**根本不发生**。
3. **兜底：重建视图**。自动恢复（`_may_recover`）用尽 → `_escalate_to_host()` →
   `MainWindow._reset_webview()` 换掉整个 QWebEngineView（保留 profile/登录态，
   限流 120 s/2 次）；手动「重新加载页面」也做成**连按第二次直接重建**——软重载
   治不了合成表面丢失，重建一定治得了。

两个 Qt 陷阱（都写进了回归断言）：

- **`Qt::WindowType` 不是位标志**：`Popup` 的值本身含 `Window` 位（0x9），所以
  `windowType() & Popup` 对**所有顶层窗口**都为真。必须
  `(windowType() & WindowType_Mask) == Popup`。
- **不能用 PrintWindow 测"网页还在不在画"**：`PrintWindow(PW_RENDERFULLCONTENT)`
  会触发控件重绘（WM_PRINT），等于替我们补了一帧——用它测量会永远"正常"；更不能用
  它做像素监护（实测正常页面也被读成整片同色）。要看用户看到的像素只能用**屏幕
  BitBlt**。这也是最终没有上"像素级自动判白"的原因：判据不可靠时，误判比漏判更糟。

### 20.2 现场二：选中文本闪退（`0xc0000005` @ Qt6WebEngineCore+0xd224d3）

两次崩溃 dump（10-20 与 10-24）**逐帧相同、同一份 Qt DLL**：

- 异常：`0xc0000005`，`ExceptionInformation=[0,0]` → **READ @ 0x0**；
- 线程：`Chrome_InProcGpuThread`（dump 的 ThreadNamesStream 直读）；
- 位置：`Qt6WebEngineCore.dll+0xd224d3`，`mov rax,[rdi+8]` 取到 NULL 后 `mov rdx,[rax]`；
- 归属：崩溃函数调用者内嵌 `angle::TrimCache` / `input layout` / `TEXCOORD` 字符串；
- 真栈（自研 `.pdata` unwind，38 帧）：`Skia Ganesh flush → GrOp 执行 →
  gl::ProgramPipeline::resolveLink → ANGLE input-layout LRU 缓存 → NULL`。

**上游已定位根因并修复，但修复还没进任何一个能装到手的版本。**
（2026-10-25 更新；此前"上游没有修复"的判断作废）

- **根因**（QTBUG-142165，Qt WebEngine 维护者 Vladimir Belyavsky 的分析）：
  ANGLE D3D11 的 `rx::PackedAttributeLayout` 带**未初始化的填充字节**，而它既是
  `InputLayoutCache` 的 key、又整块参与哈希计算 → 同一个布局算出不同 hash →
  缓存渐进损坏 → 查表命中一个**已被析构**的 `d3d11::InputLayout` → 在
  `Resource11Base::getSerial()` 读 NULL。这与本报告用自研 `.pdata` unwind 得到的
  "ANGLE input-layout LRU 缓存 → NULL" 描述的是同一件事，两份取证互相印证。
  注意它是**累积型**缺陷：缓存要坏到一定程度才命中，所以总在长会话里发作。
- **上游修复**：ANGLE `bbf320aa3` "Ensure PackedAttributeLayout is a packed struct"
  （chromium:565740567）+ `48a16bd63`（InputLayoutCache key）。Qt 侧三个 backport
  （`6f1bf838` / `a740890d` / `6d308e34`）于 **2026-10-08 17:56 UTC** 合入
  `qtwebengine-chromium` 的 `140-based` 分支。
- **当前所有可安装版本都不含它**：PySide6 6.12.0 → WebEngine `6.12.0.140`，
  其 `Qt6WebEngineCore.dll` 的 PE 构建时间是 **2026-09-27 12:38 UTC**，比修复
  合入早 11 天；崩溃点周围 96 字节机器码与 6.11.2 **逐字节相同**（SHA1 `392a2ad8…`）。
  ⇒ 现在升 6.12.0 是白升：拿不到修复，还要吃 WebEngine 拆包（`PySide6_WebEngine`
  独立 wheel）带来的打包风险。**别升。**
- **时间表**（Qt 官方渠道）：6.11.3 是 6.11 收尾版，原定 10-20、至 10-25 仍未发布；
  PySide6 `6.12.0.1` "下周"（10-22 开发笔记）、`6.12.1` 定 11-17。
  判断某个版本值不值得升，**只看两件事**：DLL 构建时间晚于 2026-10-08，
  且崩溃点机器码变了。版本号本身不说明任何问题。

**处置：不做任何自动降级，硬件加速完全由用户设置决定。**（2026-10-25 定案）

2026-10-24 曾上线"崩溃哨兵 + 一次性兼容模式"（启动写 marker、正常退出删、
下次读到就加 `--disable-gpu` 并弹托盘提示）。一天后撤掉。撤掉的理由不是它有
缺陷，而是它方向就错了：

1. **降级是概率缓解，不是修复。** 而且并不彻底——10-24 14:58 那次崩溃就发生在
   `--disable-gpu` 状态下（走的是另一条 `Qt6Core+0x2623cc` 路径）。拿一个不确定
   有效的降级去换"看起来已经处理过了"，是用动作冒充结论。
2. **一致性优先于"体贴"。** 用户勾了硬件加速，程序就不该背着他改配置。自动降级
   和用户自己手动关掉，面对的是同一个"关掉之后仍可能崩"的事实，区别只在于把
   这个落差藏起来。自动拉起、自动降级这类补救动作，改变不了问题已经发生过。

保留的只有用户自己的开关：`webengine_hw_accel`（settings.json / 面板「常规」页），
以及排障用的环境变量 `DSH_WEBENGINE_HW_ACCEL`。旧版残留的
`webengine-state.json` 由 `config.purge_legacy_webengine_state()` 启动时清掉，
免得一个再没人读的文件以后误导排查。

**flags 必须在任何 PySide6 导入之前设置**（Chromium 只读一次），启动时把实际
flags 与硬件加速状态写一行到 `host.log`，方便下回排障不用猜。

> 注意：`--disable-gpu` 不是"弹层停帧"的修复——第二组探针里几个 flag 都没能让它
> 不复现（flag 是否真正生效存疑）。那个问题由 §20.1 的"停动画 + 补帧"解决。

### 20.3 回归与留档

- `tools/gui_selftest.py`：弹层补帧、加载页动画停/恢复、默认硬件加速、
  **无自动降级**（哨兵符号必须不存在、旧 marker 会被清理、文案不再承诺降级）、
  flags 在 PySide6 之前、面板开关、
  恢复用尽升级重建、手动连按重建；
  以及 AST 断言"不再调用不存在的 `QWebEnginePage.reload()`"。
- `dsh_devtools.selftest_checks()`：watchdog 限流 + 用尽后升级重建。
- 探针与截图留在 `build/probe_popup_*.py` / `build/probe-results/`（不随产品发布），
  崩溃分析在 `build/probe-results/crash/report.md`。

## 21. 释放网页内存之后，主进程那 300 MB 是什么（2026-12-09）

### 21.1 现象与判读

托盘点「释放网页内存」后，主进程仍占 300 MB 上下。同一分钟的 `mem.log`：

    壳 390/304 MB ｜ 网页 34/9 MB（1 个进程）｜ node 738/731 MB

「网页」那块只剩一个 9 MB 的进程（GPU），渲染进程已经退出——**这 300 MB 不是网页，
也不在渲染进程里**，它在主进程 `DSH-Web.exe` 自己身上。

### 21.2 构成（本机实测，v2.6.5 运行时）

对运行中的主进程逐段统计（`VirtualQueryEx` 判提交类型、`QueryWorkingSetEx` 判常驻，
见 `build/probe_mem_breakdown.py` / `build/probe_mem_ws.py`）：

| 项目 | 内容 | 提交 | 常驻 |
|---|---|---|---|
| 私有匿名提交 | Python 堆、Qt 控件树、Chromium 宿主进程（profile、网络栈、缓存索引、IPC 缓冲） | 291 MB | 236 MB |
| 镜像页 | DLL/EXE 的代码与数据页；其中 `Qt6WebEngineCore.dll` 196 MB | 529 MB | 146 MB（该 DLL 44 MB） |
| 映射文件 | 缓存等文件映射 | 1359 MB | 10 MB |
| 口径合计 | 任务管理器看到的两个数 | Private 310 MB | WS 386 MB |

分段对照（三个探针，同一台机器）：

| 阶段 | 私有内存 | 探针 |
|---|---|---|
| 裸解释器 | 9 MB | `probe_mem_stages.py` |
| 导入壳模块（含 WebEngine DLL） | 39~41 MB | `probe_shell_mem.py` |
| + 真窗口（完全不建 WebEngine 对象） | 44 MB | `probe_shell_only.py` |
| + 打开控制面板 | 88 MB（面板本身 +44 MB） | `probe_shell_only.py` |
| + `QWebEngineProfile` | 95~112 MB | `probe_mem_stages.py` |
| + 视图与页面 | 99~120 MB | 同上 |
| 销毁视图 / 再销毁 profile | **一分不还** | 同上（stage 6/7） |

结论：

1. 「释放网页内存」回收的是**渲染进程**（那一刻整块 337 MB 私有）。主进程里的
   Chromium 宿主是高水位，`deleteLater()` 之后操作系统不会拿回去——探针里销毁视图、
   再销毁 profile，私有内存一个字节都没动，就是这个结论的直接证据。
2. 300 MB 里能点名的：壳自身约 44 MB、WebEngine profile 与浏览器宿主 60~95 MB、
   面板打开时 +44 MB、镜像脏页约 19 MB。剩下几十 MB 来自真实 profile（缓存索引、
   Cookie、Service Worker）和跑过重页面之后宿主的高水位**无法逐项点名**，
   只能靠"退出壳"归还。
3. 想压到 100 MB 以下只有两条路：**不在窗口里建网页**（§21.3），或退出壳。

### 21.3 仅后台启动（`start_mode=background`）

启动途径多一个选项：服务照起，就绪后把带令牌的地址交给系统浏览器，窗口里
**不建 profile、不建视图**（省掉的正是 §21.2 里那 60~95 MB 与整块渲染进程）。

- 入口：面板「运行方式 → 启动时」；也可直接改 settings.json。
- 启动时那条 80 ms 的 WebEngine 预热也会跳过（`_wants_inapp_webview()`），否则
  "不建视图"名不副实。
- **WebEngine 的库本身也不导入**（§21.5）：实测私有 44→39 MB、WS 76→69 MB，
  另外不再映射 `Qt6WebEngineCore.dll`（196 MB 镜像提交 / 约 44 MB 常驻）。
- 窗口留着：托盘、面板、状态都在；托盘「重新载入网页」随时把页面收回窗口内，
  点过之后 `_webview_forced` 置真，本次运行不再被配置推回浏览器。
- 远程会话不受影响：一律留在窗口里（那条地址是本机隧道端口，别把页面推到别处）。
- 浏览器只开一次：服务重启也会走 `_on_ready`，不能每次都弹新标签页。

### 21.4 释放仍是立即执行（2026-12-09 回退）

曾按"点完等 5 分钟再拆"改过一版，起因是老大以为点了「释放网页内存」并没有
真的释放，于是想用延迟换回后悔的余地。实测：**点了就是立刻销毁视图**，
壳的私有内存当场 548 → 304 MB，`mem.log` 前后两行能直接对上。
误会解除后维持原设计：点了即释放，不给倒计时；要恢复就点「重新载入网页」
（重建视图并载回带令牌的地址）。

释放之后的入口（2026-12-11 老大反馈）：

- **页面不写解释性文案**。"网页视图已释放，内存已交还系统 / 托盘菜单「重新载入
  网页」可以随时恢复"两句已删——界面不教用户点哪儿（规范见 ui-guidelines.md）。
  入场屏只留图标与名字。
- **窗口顺手收回托盘**。释放之后窗口里没有任何内容，留在屏幕上是块空板。
- **托盘「显示主窗口」与双击图标在无视图时改去浏览器**（同一个带令牌地址），
  菜单文字随之变成「在浏览器打开」；「重新载入网页」会把窗口叫回来。
- 一个必须讲清的限制：**外部进程没法让浏览器聚焦到已经打开的那个标签页**
  （没有这种接口），只能再开一个。所以这里不做"已有标签页就切过去"的承诺。

### 21.5 WebEngine 改为按需导入（2026-12-09）

以前每个 `dsh_ui/shell/*.py` 与 `dsh_gui_qt.py` 都在文件头 `import QWebEngineView`，
其中 7 处根本没用到；`dsh_ui/devtools/__init__.py` 又用 `from dsh_ui.web.* import *`
把 `ShellPage`（`QWebEnginePage` 子类）与 `RequestRecorder` 拉了进来。于是**任何**
启动路径都会映射 `Qt6WebEngineCore.dll`，连"仅后台启动"也不例外。

现在的结构：

| 位置 | 变化 |
|---|---|
| 7 个 mixin / 入口 | 删掉用不到的 WebEngine 导入 |
| `shell/view.py` | `QWebEngineProfile`/`QWebEngineView` 在 `_ensure_webview` 里导入 |
| `web/compat.py` | `QWebEngineScript` 在 `install()` 里导入 |
| `web/popup.py`（新） | `PopupRepaintGuard`：只用 QtCore/QtWidgets，主窗口构造时要它 |
| `web/interceptor.py`（新） | `RequestRecorder`：唯一需要 WebEngine 的观测件 |
| `web/recorder.py` | 只剩纯 Python 的事件缓冲，不再 import 引擎 |
| `devtools/__init__.py` | 星号导入改成模块级 `__getattr__`（PEP 562）按需解析，对外名字不变 |
| `dsh_gui_qt.main()` | 显式 `AA_ShareOpenGLContexts`（以前是 `import QtWebEngineWidgets` 顺带设的） |

两点必须记住：

1. **`AA_ShareOpenGLContexts` 必须在 `QApplication` 之前设**。以前靠导入顺序隐式满足，
   现在导入推迟了，就得显式设；漏了的话页面会白屏或直接 abort。
2. `dsh_devtools.xxx` 的兼容层不能删：主窗口与四个自测脚本都按属性取名字
   （`ShellPage`/`DownloadManager`/`Recorder`/`InspectorWindow`…）。

**顺带修掉一个静默 bug**：`RequestRecorder.interceptRequest` 里的 `_resource_type()`
定义在 `downloads.py`，recorder 模块里根本没有这个名字；调用被外层
`except Exception: pass` 吞掉，所以开发者模式下的**网络请求一直一条都没记上**。
搬到 `interceptor.py` 时显式导入，网络记录才真的工作。

### 21.6 红线没有变

自动丢弃视图仍然是**禁止**的（会断掉正在流式输出的回复）。释放只在用户点
「释放网页内存」时发生，`dsh_devtools.selftest_checks()` 用 AST 钉住了这一点：
`release_webview` 的调用者只允许是 `_toggle_webview_memory`。


## 22. 任务完成提示（2026-12-11）

### 22.1 为什么是"读磁盘"而不是接口

DSH 没有对外的"当前任务"查询接口：Web UI 走内部 Typert Remote + `/api/remote.mux`，
从壳里逆向它等于把某个 rc 版本的不变量焊死。但 DSH 自己会把会话事件追加写进
`<DSH_HOME>/sessions/<workspace>/session-<id>/session.v4.jsonl.zstd`，其中的
`turn/start`、`turn/end`、`job/settled` 足以判断"一轮结束"。

于是做法是**只读旁观**：不写 DSH_HOME、不改 DSH、不需要插件。代价是一次 stat +
几百字节增量解压；**零写入，所以对 SSD 寿命没有增量**。

### 22.2 模块划分

| 层 | 文件 | 职责 |
|---|---|---|
| 宿主层 | `dsh_host/sessionwatch.py` | 定位会话目录、逐帧解压、seq 去重、产出 `turn_end` 事件 |
| 界面层 | `dsh_ui/shell/activity.py` | 自适应轮询（2.5s / 8s）、开关与文案、任务栏闪烁 |
| 界面层 | `dsh_ui/shell/toast.py` | 右下角轻提示：堆叠、悬停暂停、点击聚焦、多屏重排 |
| 设置 | `dsh_ui/panel/pages.py`「常规 → 提示」 | 4 个开关 + 停留时长 |

界面层只拿到 `{"kind": "turn_end", "reason": ..., "seconds": ...}`，
不接触任何 DSH 路径/文件名/事件名（硬约束）。

### 22.3 可靠性（每条都有断言）

- **历史不重放**：首次见到会话只读文件头判断 `delegationDepth`，随即把偏移拉到末尾。
- **半帧不消费**：帧没写完（`eof` 为假）就不前进偏移，下一轮重试。
- **坏数据不致命**：坏 JSON 行跳过；解压异常收敛成"这轮没读到"，从不外抛。
- **不重复通知**：事件 `seq` 单调递增，用水位线去重，任何重读都安全。
- **不扫历史库**：只跟最近 30 分钟内修改的 ≤4 个会话；子代理会话（depth>0）跳过
  （本机有 487 个历史会话 / 156 MB，全扫是不可接受的）。
- **缺依赖降级**：没有 `zstandard` 或定位不到 DSH_HOME 时功能静默关闭，不影响启动。
- **远程会话暂停**：远程在另一台机器上；切回本地时重置基线，不补发暂停期间的旧事件。

实测：空闲 poll 0.41 ms（含强制重扫目录），单次增量解压 0.442 ms，全程零写入。

### 22.4 设置项（settings.json）

`notify_task_done`、`notify_only_unfocused`、`notify_flash_taskbar`、
`notify_task_jobs`、`notify_show_duration`、`toast_duration_ms`。
全部即时生效，不需要重启。

### 22.5 已知边界

- 只对**本机** DSH 生效（远程会话不读对方磁盘）。
- 会话文件是 DSH 的内部格式（当前 `v4`）。升级改格式时表现为"不再提示"，
  不会崩、不会刷日志——这是刻意的降级方向。
- 打包必须带 `zstandard`：CI 已显式安装并 `--include-package=zstandard`，
  同时 `tools/sessionwatch_selftest.py` 会在 CI 里断言它真的在。
- **提示音（`notify_sound`，默认关）**：`assets/task-end.wav` 取自本机 whale 插件
  （`dsh-whale-widget/assets/task-end-a.wav`，PCM 16-bit 48kHz，319 KB）。
  换音色只换这个文件，或把 `notify_sound_file` 指向任意 wav。
  播放用标准库 `winsound`（异步），不引 QtMultimedia——后者会把 Qt6Multimedia
  及其后端 DLL 带进 onefile，为了"叮"一声不值得。音色最终选型待定（老大）。



## 23. 更新后另起服务导致会话被占用（2026-12-19）

**症状**：v2.6.8 自更新时（旧会话仍在运行），新窗口加载后无法发送消息/粘贴图片，弹
「当前会话已被占用，可能是其他正在运行的 DSH 导致的……」；右侧环境面板同时显示
「状态已停止更新：Git 与变更请求信息可能已过时」。用户误以为图片上传被拦截。

**证据**：更新前服务 pid 4216 监听 3080（v2.6.7 启动，16:42）；v2.6.8 新实例重启后
日志写「端口被占用，改用系统分配的端口启动…」，在 10237 另起 pid 29264；之后用户退出
（停掉 29264），重新打开又在 7593 起了 pid 34620。netstat 显示 3080 与 7593 同时
LISTENING；`service.json` 只记录后起的 34620/7593，旧 4216 成了作业对象之外的孤儿。

**根因**：§3.2 的 `probe_http()` 只读 4096 字节。DSH 0.3 的登录页在 4.9 KB 处才有
`<dsh-device-pairing>`，因此带令牌地址被 303 重定向到登录页（无 cookie → 401）后，
`looks_like_dsh()` 返回 False。`lifecycle.plan_service()` 于是把自家旧服务当成
"其它程序占用端口"，`allow_fallback=True` 时回退到随机端口另起一个 DSH。

**为什么两个界面症状同源**：

- 旧服务 4216 仍持有该会话的跨进程写锁（Windows 命名信号量）；新服务 34620 打开会话时
  拿到 `session/writer-held`。前端 InputBar 对这个错误码显示「当前会话已被占用……」。
- 环境面板的 forge Session 流（`forgePanel.follow`）要先 `sessions.retain` 打开 Session
  并 `await reference.ready`；Session 没能打开时流立即结束，`ConnectionRow` 就显示
  「状态已停止更新：Git 与变更请求信息可能已过时」。点「重试」只重开流，解除不了跨进程写锁。
- **不是图片上传被拦截**：`dsh_ui/web/interceptor.py` 的 `RequestRecorder` 只把请求抄进
  环形缓冲，从不取消/改写请求；启动参数里也没有上传大小限制。旧 DSH 服务上的网页端
  （3080）能正常发图，正是因为它是持有写锁的那个实例。
- 更新前有会话在运行本来没问题（旧服务就是交给新实例接管的）；真正的条件是**新实例必须
  能识别并 attach 到旧服务**。

**修复与回归**：

- `probe_http()` 的读取上限提高到 `PROBE_BODY_BYTES = 64 KB`（覆盖登录页 CSS 和标记）。
- `contract_selftest.py::service_fingerprint_checks()` 起本地 HTTP 桩复现 303→401 登录页
  （`<dsh-device-pairing>` 放在 5682 字节处，旧上限 4096 必然读不到），断言：
  `looks_like_dsh()` 对带令牌地址/裸登录页为 True，对普通 401/200 为 False；
  `lifecycle.plan_service()` 对自家服务返回 `("attach", port)`，对非 DSH 占用且允许回退时
  返回 `("launch", 0)`，不允许回退时抛 `DshError`。
- 修复后自更新重启的新实例会直接接管 3080 上的旧服务（包括正在跑会话的实例），不会再起第二个 DSH。

**同源发现并顺手修复的两个兜底缺陷**：

- `contract.pids_listening_on()` 原来把 `netstat -ano -p TCP` 行的第 4 列
  `parts[3]`（状态词 LISTENING 等）当成 PID，`isdigit()` 永远不成立，所以
  "按端口反查 PID"这个兜底一直返回空列表。现在取最后一列 PID，并要求对端端口为 0
  （监听态）以排除同端口的 ESTABLISHED / TIME_WAIT 行。
- `lifecycle.attach_handle()` 以前只从 `service.json` 取 PID；事故里 `service.json`
  已被后起的随机端口服务覆盖，接管 3080 得到的 pid=0，退出时按端口反查又因上一条
  失效。现在优先取实际监听该端口的 PID，取不到唯一值才退回 state 里端口一致的记录；
  并显式标记 `attached=True`。`StartupWorker` 接管成功后将真实 handle 写回
  `service.json`。回归断言在 `service_fingerprint_checks()` 里（伪 netstat 样本
  + 失配 state 下 attach_handle 补 PID）。

**已遇到双实例的现场处置**：先退出当前桌面鲸坞（它只停自己拉起的那个服务），结束残留的
旧 DSH 服务进程后重新打开新版鲸坞；会话记录都在磁盘上，不会丢。如果旧服务正好承载着
当前对话，这一步会断开网页端连接，需等重启完成后再回到会话。
