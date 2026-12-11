# DSH 官方美术规范（Qt 转译版）

> 这份文档解决一个问题：**DSH 的美术是 Web 的，我们的壳是 Qt 的。**
> 颜色可以照抄，但层次、焦点、动效、控件的尺寸语义必须逐条翻译，
> 否则会出现"颜色对了但气质不对"的界面。
>
> 规范来源：DSH 0.2.1-rc.2 安装目录下的
> `@deepseek-ai/dsh-client-ui-theme/lib/client.js`（`--dsw-*` / `--dsh-*` 令牌）
> 与各 `dsh-client-ui-*` 组件的 CSS。**不要凭观感调色。**
> 代码侧唯一实现是 `dsh_theme.py` + `dsh_panel.py`。

## 1. 令牌从哪来（可复现）

```bash
# 官方令牌（字体、圆角、动效、静态色阶）
grep -o -- '--dsw-[a-z0-9-]*:[^;]*' \
  "$DSH_INSTALL/node_modules/@deepseek-ai/dsh-client-ui-theme/lib/client.js" | sort -u

# 组件里出现频率最高的字号 / 行高 / 控件高度
# （对 dsh-client-ui-*/lib/client.js 统计 font-size / line-height / height）
```

设计令牌是**单一事实来源**：面板色表在 `dsh_panel.PALETTE_*`，转译层
（字号/圆角/间距/动效）在 `dsh_theme.py`。任何地方再写一份色值都算缺陷。

## 2. 颜色

语义令牌 → 我们面板里的键名（浅色 / 深色）：

| 令牌 | 键 | 浅色 | 深色 | 用途 |
|---|---|---|---|---|
| `--dsw-alias-bg-base` | `bg` | `#ffffff` | `#151517` | 窗口底 |
| `--dsw-alias-bg-layer-1` | `card` | `#ffffff` | `#232324` | 卡片 / 弹层 |
| `--dsw-specific-sidebar-fill` | `side` | `#f9fafb` | `#1b1b1c` | 侧栏 / 标题条 |
| `--dsw-alias-label-primary` | `text` | `#0f1115` | `#f9fafb` | 主文字 |
| `--dsw-alias-label-secondary` | `dim` | `#61666b` | `#cfd3d6` | 正文 |
| `--dsw-alias-label-tertiary` | `muted` | `#81858c` | `#adb2b8` | 说明 |
| `--dsw-alias-label-caption` | `caption` | `#adb2b8` | `#81858c` | 角标 |
| `--dsw-alias-border-l2` | `line` | `#0000001a` | `#ffffff1f` | 描边 |
| `--dsw-alias-interactive-bg-hover` | `hover` | `#2631480f` | `#ffffff14` | 悬停底 |
| `--dsw-specific-sidebar-nav-item-active` | `nav_active` | `#ebeef2` | `#43454a` | 选中底 |
| `--dsw-alias-link` | `accent` | `#4176e6` | `#679efe` | 链接 / 焦点 |
| `--dsw-alias-button-primary-fill` | `primary_fill` | `#0f1115` | `#f9fafb` | 主按钮底 |
| `--dsw-alias-state-success-primary` | `ok` | `#22c55e` | `#22c55e` | 成功 |
| `--dsw-alias-state-error-primary` | `bad` | `#ec1313` | `#f25a5a` | 失败 |
| `--dsw-alias-state-warn-primary` | `warn` | `#f59e0b` | `#f59e0b` | 警告 |
| `--dsw-alias-scrollbar-hover-l1` | `scroll` | `#d4d4d4` | `#545557` | 滚动条 |

**分层原则（最容易翻车的一条）**

- **浅色主题靠描边分层**：`bg-layer-1/2/3` 在浅色下**全是纯白**，
  靠 `1px` 描边区分层次；不要给浅色卡片加深色底。
- **深色主题靠底色浮起**：卡片 `#232324` 压在 `#151517` 上，描边更淡。

## 3. 字体

官方字体栈（`--dsh-font-family-text-default`）：

```
-apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC",
"Hiragino Sans GB", "Microsoft YaHei", "Helvetica Neue", Helvetica, Arial, sans-serif
```

代码字体（`--dsh-font-family-code-default`）：

```
"SF Mono", "JetBrains Mono", "Fira Code", Consolas,
"Liberation Mono", Menlo, Courier, "PingFang SC", "Microsoft YaHei"
```

Qt 侧统一写法：`FONT = '"Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", sans-serif'`；
等宽用 `"Cascadia Mono", "Consolas", monospace`。

**字号阶梯**（统计自组件 CSS，出现频率最高的几档）：

| 档位 | px / 行高 / 字重 | 用途 |
|---|---|---|
| display | 20 / 28 / 600 | 空状态大标题 |
| h1 | 17 / 24 / 600 | 面板页标题（我们取 19；官方 Web 主面板为 20） |
| h2 | 14 / 22 / 600 | 卡片标题、设置项标题 |
| body | 13 / 20 / 400 | 常规正文 |
| small | 12 / 18 / 400 | 说明、辅助信息 |
| caption | 11 / 16 / 400 | 角标、时间戳 |

**规则：QSS 一律写 px，不写 pt。** pt 会随系统 DPI 换算，和 Web 的视觉尺寸对不上。

## 4. 圆角

| 令牌 | 值 | 用途 |
|---|---|---|
| `--dsw-radius-xs` | 4px | 小角标、内嵌块 |
| `--dsw-radius-sm` | 8px | 按钮、输入框、菜单项 |
| `--dsw-radius-md` | 12px | 卡片 |
| `--dsw-radius-lg` | 16px | 窗口（面板实际取 16） |
| `--dsw-radius-xl` | 20px | 大容器 |
| `--dsw-radius-panel` | 28px | Web 主面板容器 |

官方还有 `--dsw-corner-shape: superellipse(1.5)`（超椭圆圆角）。
**Qt 无法表达超椭圆**，我们用标准圆角近似；这是已知差异，不要试图用路径拟合。

## 5. 间距与控件高度

- 间距节奏是 **4 的倍数**：4 / 8 / 12 / 16 / 20 / 24 / 28。
- 控件高度（官方出现频率最高的几档）：
  - `28px` 紧凑行（设置项行高、标签）
  - `32px` 次按钮 / 小输入框
  - `36px` 标准输入框、设置项控件
  - `40px` 主按钮、搜索框
  - `44px` 触控档
- 面板的页面留白：左右 28、上下 22（比官方 Web 略宽，因为原生窗口没有外层容器）。

## 6. 动效

| 令牌 | 值 |
|---|---|
| `--ds-transition-duration-fast` | 100ms |
| `--ds-transition-duration` | 200ms |
| `--ds-transition-duration-slow` | 300ms |
| `--ds-ease-in-out` | `cubic-bezier(.4, 0, .2, 1)` |

Qt 对应：`QPropertyAnimation` + `QEasingCurve.OutCubic`（`dsh_theme.EASE`）。
**不做逐条错开淡入**（观感像文字在浮动）；整页一次性短淡入，时长 140ms。

## 7. 状态与交互

| Web | Qt 转译 | 备注 |
|---|---|---|
| `:hover` | `:hover` | 底色用 `hover` 令牌 |
| `:active` | `:pressed` | 底色再压 4~6% |
| `:disabled` | `:disabled` | 文字降为 `muted`，不改透明度 |
| `:focus-visible` | **不画焦点环** | 官方在指针模态下 outline 透明；Qt 的系统虚线框必须去掉 |
| `::-webkit-scrollbar` 5px 圆角 | `QScrollBar` 8px 圆角 | 面板改用浮动指示条，见 §9 |
| `box-shadow` 浮层 | `1px` 描边 + 底色层次 | 面板/菜单走平面；QWindows11Style 给 QMenu 加的投影见 §11.2。**下拉弹层例外**：细描边 + 温和底影，见 §11.3 |

**焦点环的处理要特别说明**：官方用 `:focus-visible` 区分"键盘操作"和"鼠标点击"，
Qt 的 `:focus` 没有这个区分。我们的选择是**一律不画环**，用底色/描边表达选中；
代价是键盘用户的可见焦点变弱，但面板里没有表单流，这个代价可以接受。

## 8. Qt 转译差异（不能硬凑的地方）

| 官方实现 | Qt 的现实 | 我们的处理 |
|---|---|---|
| `superellipse` 圆角 | 只支持圆弧 | 标准圆角近似 |
| 多层 `box-shadow` | 需 custom paint | 描边 + 底色 |
| CSS `var()` 链式 | 无 | 一次性在 Python 里解析成实值 |
| CSS `#RRGGBBAA` | Qt 是 `#AARRGGBB` | `dsh_panel._css()` 统一转换 |
| `:focus-visible` | 无指针/键盘区分 | 一律不画 |
| 半透明 vs 不透明 | 只要文字底下是不透明像素，ClearType 照常 | 详见 §11（早期结论有误，已更正） |
| `transition` | 需 `QPropertyAnimation` | 见 §6 |
| Web 字体回退链 | QSS 支持 `font-family` 列表 | 直接照抄 |

## 9. 落地清单（改界面时对表）

| 位置 | 实现 | 关键点 |
|---|---|---|
| 控制面板 | `dsh_panel.py` | 自绘圆角 + 固定 880×600；三块色带画在裁剪路径内；**贴角的关闭键要自带同半径圆角**，子控件不会被父级裁剪 |
| 托盘菜单 | `dsh_theme.Menu` + `apply_menu` | 圆角前提是半透明底；**每次显示都必须清掉 QWindows11Style 装的 QGraphicsDropShadowEffect**，否则它按矩形裁切，在右下露出黑边（见 §11.2） |
| 提示窗 | `dsh_theme.MessageDialog` | 替代 `QMessageBox`；图标取 Lucide |
| 右下角轻提示 | `dsh_ui/shell/toast.py`（`ToastHost`） | 无边框 + 透明底 + 自绘圆角卡；右下角堆叠、最多 3 张；悬停暂停消失、点击聚焦主窗口；跟随深浅主题与多屏变化。只在"任务完成/中断"这类**结果**上用，不做操作指引 |
| 更新说明 | `dsh_theme.NotesView` | QTextBrowser 渲染 markdown / HTML；标题、列表、代码块、链接、表格都按 DSH 令牌；不要退回 QPlainTextEdit |
| 更新/引导对话框 | `dsh_theme.style_dialog` + `dlgTitle/dlgBody/dlgHint` | 统一字号与按钮形态 |
| 启动加载页 | `dsh_ui/shell/splash.py` + `dsh_theme.style_loading_page` | 自绘入场屏；动效必须能被 `_loading_busy(False)` 停掉，见 §13 |
| 开发者工具窗口 | `dsh_devtools.InspectorWindow` | 顶部 32px 工具条 + 置顶 |

## 10. 禁止事项

- **不用 Emoji 当图标**（Lucide 内联 SVG，见 `dsh_icons.py`）。
- **不写 pt 字号**、不写系统默认控件的原色。
- **不自己调"看起来差不多"的颜色**：一律取令牌。
- **不在深色主题里用 `#ffffff` 纯白文字**（用 `#f9fafb`）。
- **不给按钮加系统焦点框**。
- **不用 `QMessageBox` / 裸 `QMenu`** 直接上界面；菜单统一走 `dsh_theme.Menu`。
- **不用 QPlainTextEdit 显示更新说明**（会把 `##` / `<p>` 原样打出来）；统一走 `dsh_theme.NotesView`。

## 11. 半透明只用来做圆角，不是"淡淡透一层"

面板与托盘菜单用了 `WA_TranslucentBackground`，但**只为了让四个角能透出桌面**：
窗口 99.9% 的面积都画着不透明的底色，肉眼看不到任何"半透明"效果。
所以系统里关掉"透明效果"（`HKCU\...\Themes\Personalize\EnableTransparency = 0`）
对观感没有影响 —— 这是预期的，不是失效。

官方文档没有要求半透明；这是 Qt 给无边框窗口做圆角的唯一可行手段
（不透明窗口要么方角，要么用 `setMask` 得到锯齿边）。

### 11.1 文字抗锯齿：半透明**不会**关掉 ClearType

早期曾误判"半透明窗口会让文字变成灰度抗锯齿"。**这个结论是错的**，
当时的实验里文字底下是真正的透明像素。补测（同一段 19px/600 中文、DPR 1.5）：

| 场景 | 彩色边缘像素（次像素特征） |
|---|---|
| 不透明窗口 + 实底 | 5827 |
| 半透明窗口 + 实底 | 5831 |
| 半透明窗口 + 透明底 | 5259 |

只要文字**底下是不透明像素**，Qt 就按 ClearType 渲染。控制面板实测：
整窗采样 295777 个像素里有 1104 个彩色边缘像素 —— **ClearType 是开着的**。

真正影响"加粗文字观感"的是字重：

- 微软雅黑 UI 只有 Light / Regular / Bold，没有 Semibold。
  `font-weight: 600` 会就近匹配到 **Bold(700)**，`QFontInfo.exactMatch()` 为 False。
- 150% 缩放下 13px 文字的 device 尺寸是 24.75px（非整数），
  Qt 按分数尺寸栅格化，笔画宽窄会有 1px 级的不均匀 —— 这是 Qt 与 Chromium
  排版引擎的差异，不是 DPI 适配算错。

要更"细"的观感，只能降字重（600→400 会丢掉层级）或换有 Semibold 的字体族
（如 Inter），代价是中文回退到雅黑时字重又变回 Bold。当前取舍：保持 600。

### 11.2 托盘菜单右边那条"被切割的阴影"：Qt 的 QGraphicsDropShadowEffect，不是 DWM

**现象**：半透明圆角菜单的右/下边缘有一条 3~6px 的灰色硬边，外侧没有渐变，
像是阴影被窗口矩形裁掉了；左/上没有。老大截图里的"被容器切割的阴影"就是它。

**根因**（Qt 6.10/6.11 + Windows 11，实测）：默认样式 `QWindows11Style` 在
`polish()` 里给**每个 QMenu** 装一个 `QGraphicsDropShadowEffect`
（`blurRadius=3`、`offset=(3,3)`、`#3f3f3f` alpha 180），并把菜单设成
半透明无边框。效果画在**窗口内部**，而 QMenu 窗口只和菜单一样大 →
offset 到右下的阴影被窗口边缘硬裁，正好露出 3px。

**为什么之前没修掉**：`NoDropShadowWindowHint` 关的是窗口类/系统阴影，
`DWMWA_NCRENDERING_POLICY` 关的是 DWM 的非客户区渲染，两者都管不到
**控件级 QGraphicsEffect**。实测菜单窗口外侧根本没有 DWM 阴影
（屏幕截图逐像素与背景一致），之前那层 DWM 是误判。

**修法**：
- `dsh_theme.strip_shadow(widget)`：`graphicsEffect()` 是
  `QGraphicsDropShadowEffect` 就 `setGraphicsEffect(None)`；
- `apply_menu()` 在 `setStyleSheet()` **之后**清一次 —— setStyleSheet 会
  repolish，阴影会当场装回来；
- `aboutToShow` 再清一次 —— 第一次 show 的 polish 发生在 apply_menu 之后；
- `dsh_theme.Menu` 子类在 `showEvent` 兜底（覆盖 `show()` 不经过
  aboutToShow 的路径）。

**验证**：离屏 `theme_checks()` 查 `graphicsEffect() is None`，并扫菜单
右/下**直边中段** 3px（避开圆角抗锯齿）不应有半透明暗像素；真机截图确认
右/下与桌面背景一致，无渐变、无硬边。

### 11.3 下拉列表的右下硬阴影：这回真的是 DWM 窗口阴影

**现象**（2026-11-13 老大审验）：「添加远程主机」的下拉展开后右下有一条实色
灰边；白卡片叠在白对话框上，边界也几乎看不出来。对照 DSH 官方下拉，那边是
细灰描边 + 温和的底部投影。

**与 §11.2 的区别**（容易混淆，探针实测）：
- QMenu 那次 `graphicsEffect()` 是 `QGraphicsDropShadowEffect`，窗口外侧没有
  DWM 阴影，`NoDropShadowWindowHint` 管不到它。
- `QComboBoxPrivateContainer` 这次 `graphicsEffect() == None`、
  `NoDropShadowWindowHint` 未设、`WA_TranslucentBackground` 未开 —— 硬边来自
  **DWM 的窗口级阴影**。两条路径不同，处理原则一致：关掉系统那层，自己按令牌画。

**修法**（`dsh_theme._ComboPopupGuard`）：
- 整组 OR 写入 `FramelessWindowHint | NoDropShadowWindowHint`（单独
  `setWindowFlag` 对私有容器无效，与 `apply_menu` 同款坑）；
- 容器 `WA_TranslucentBackground` + `autoFillBackground=False` + QSS 透明，
  view 自绘 `card` 底、`1px` 细边框、`8px` 圆角。边框色 `popup_edge()` 用
  `dim` 以 18% 压到 `card` 上：全局 `line` 只有 10% 黑，在白底上分不出边界，
  之前又被不透明的 view 盖住；
- 底部投影是低 alpha 的 `QGraphicsDropShadowEffect`（blur 10、offset (0,2)、
  浅色 alpha 26 / 暗色 70），装在**容器**上；layout 的 (10,6,10,12) 留白就是
  它的绘制空间，不会再被窗口边缘裁出硬边；
- `showPopup()` 会重设容器 palette（实测 #efefef）和几何，所以 Show 事件里
  重设调色板，并把容器加高留白那 18px —— 否则最后一项被截半行。

**真机上为什么曾经完全不一样（2026-11-13 第二次审验）**：
`apply()` 里的 `setWindowFlags()` 会重建本机窗口并触发 Resize/Polish，
回调可能早于 `__init__` 返回。1x 缩放下 `_popup` 还没赋值就进了
`eventFilter`，`AttributeError` 被 Qt 吞掉（打包版没有控制台），守卫初始化
中断 —— 留白、投影、加高原封不动，表现就是系统滚动条 + 最后一项截断。
2x 出图恰好躲过这个时序，所以我当时的截图和老大实机完全对不上。修法：
字段给类级默认值、先 `installEventFilter` 再 `apply`，`_pad()` 只在容器
**可见**时记录基准高度，并在 Show 后下一拍补一次加高。

**出图倍率也要对齐实机**：`build/shoot_tooltip_combo.py` 默认 1x，需要高清
图时才加 `--hires`。用 2x 判断圆角/阴影/留白会失真，还会掩盖上面这类时序
问题。

**PySide6 6.10.1 与 6.11 的差异（2026-11-13，老大双击用的系统 Python312）**：
同一个源码，6.11.2/6.11.3 下正常，6.10.1 下必现滚动条 + 最后一项截断。
两个独立原因：
1. 6.10.1 下弹层容器的 Show/Polish **不会到达**守卫的 eventFilter，`_pad()`
   一次都不执行；
2. `setWindowFlags` 重建本机窗口时 Qt 会删掉挂在上面的
   `QGraphicsDropShadowEffect`，Python 引用变成"已删除对象"，下一次
   `apply()` 抛 `RuntimeError`，被 Qt 吞掉后整条加高/描边链路静默失效。

修法：
- 点击/按键后 `QTimer.singleShot(0, _ensure_popup)` 主动补一次，不依赖 Show；
- effect 用前探活（`eff.blurRadius()` 抛 RuntimeError 即重建），不缓存死；
- `_pad()` 只在容器可见、高度 ≥ 60 时记录基准；
- 加高后再隔 30 ms 补一次，防 Qt 收尾按 sizeHint 重摆。

**验证口径**：真实入口探针 `build/probe_real_path.py`（控制面板 → 运行方式 →
添加主机 → `exec()`），并在脚本里打印解释器与 PySide6 版本。Python312/6.10.1、
3.13/6.11.2、`.venv-6113`/6.11.3 三个环境都必须输出
`结论: OK（无系统滚动条）`。发布态用 6.11.3，源码双击可能是 6.10.1，两边都要过。

**验证**：`theme_checks()` 查窗口标志、effect 参数、边框/圆角 QSS、留白与
最后一项完整；`build/shoot_tooltip_combo.py` 出 `combo-*.png`（控件渲染）与
`combo-screen-*.png`（真实屏幕，专门核对窗口外的阴影性质），明暗两套。
暗色下官方怎么配阴影没有实证，此处按同一套令牌派生：边框稍亮、投影用稍浓的
低 alpha 黑。



## 12. 更新说明的富文本渲染（2026-10-19）

`NotesView(QTextBrowser)` 统一渲染 DSH 更新说明与桌面壳 release notes：

- API 的 `body` 是 markdown → `QTextDocument.setMarkdown`；
- Atom fallback 的 `content` 是 HTML → `setHtml`；
- 纯文本（错误/占位）→ `setPlainText`。

四个 Qt 坑（都已加回归断言）：

1. **QTextDocument 的 HTML CSS 认标准 `#RRGGBB`，不认 QSS 的 `#AARRGGBB`**。
   令牌里的 alpha 色要先 `_solid()` 合成到底色，否则 `#1a000000` 会被当成近黑色。
2. `setMarkdown` 生成的 HTML 带内联 style，优先级高于 `defaultStyleSheet`：
   块级 style 要剥掉；代码字体 `Courier New` 要替换成 Cascadia Mono。
3. `headingLevel` 会再按 1.5x/1.17x 放大；且从旧 `QTextCharFormat` 复制会保留字号
   resolve，`setFont()` 不生效。必须先 `setHeadingLevel(0)`，再用**全新**
   `QTextCharFormat` + `setFont`，并用 `setCharFormat`（`mergeCharFormat` 不可靠）。
4. `pre` 的 CSS background 不画；用 `QTextBlockFormat.setBackground()`。
   Qt 会把代码块每行拆成独立 block，上下 margin 置 0 才连续。

验证：`tools/gui_selftest.py::theme_checks()` 检查 markdown 无 `##`/代码围栏、
代码字体替换、HTML 去掉 script/img、只读；真机截图按明/暗两套检查。

## 13. 启动加载页（2026-12-08）

等待 DSH 起来的那几秒，是用户对这个应用建立"它靠谱吗"判断的唯一窗口。
实现只有一个文件：`dsh_ui/shell/splash.py`，整页一次 `paintEvent` 画完。

### 13.1 三层结构

| 层 | 内容 | 动效 |
|---|---|---|
| 背景 | 网格（`CELL=10` / `PITCH=18` / 圆角 2.5）**只在点亮时显形** + 暗角 | 一道斜向波峰扫过，逐格点亮；周期 2600ms |
| 内容 | 图标 96 / 鲸坞 26px / 计时 12px / 状态行 14px | 状态行更换时 100ms 淡入；**没有进度条**，见下 |
| 入场 | 整块淡入 + 上浮 12px + 图标 0.94→1.0 | 一条 `reveal` 动画，200ms，`theme.EASE` |

**不做逐条错开淡入**（同 §6）：一个动画、一条曲线、整块一起动。

**版面锚在"图标 + 鲸坞"**：这两样永远不变、竖向居中；计时与状态行挂在下面。
它们出现/消失时锚点不动，版面就不会跳（否则 4 秒后计时一出现，整块内容会往上挪一截）。

**页面里没有任何东西假装是进度。** 2026-12-08 老大实测：一条横向扫描线在 38 秒
冷启动里只走到左半区，看着像"卡在 20%" —— 形状决定了它必然被读成进度条，
调速度治不好，所以整条去掉。"它还在跑"由背景波浪、点按涟漪与计时文本承担。

**常规启动不说话。** 默认只有图标、鲸坞，和等待超过 4 秒后的"已等待 N.N 秒"。
"正在启动 DSH 服务…"这类句子是废话 —— 画面本身就是启动中。状态行只留给
"用户需要知道、且会持续一阵"的情况：连远程、启动失败、环境未就绪、网页视图已释放。
（启动阶段的常规进度改为写日志，排查仍然有据。）

### 13.2 尺寸从哪里来

图标 96、鲸坞 26 是按"这是整屏门面"定的，不是按控件高度定的。面板控件高度
是 28/32/36/40，把这些数字放进 1360×860 的正中央，看上去只是一枚图钉。
26px 是唯一不在 `theme.TYPE` 阶梯上的字号：阶梯最大档 display 20px 压不住
96px 的图标，两个字的"鲸坞"会读成一个普通标签。其余全部取令牌
（14=`h2`、12=`small`）。

### 13.2.1 图标是一块磨砂玻璃

图标不是原样贴上去的：**白色的底子半透明，黑色的鲸鱼保持不透明**
（`_glass()`，`GLASS_ALPHA=0.50`）。做法是按亮度反推 alpha —— 越亮越透
（白色 → 0.5），越暗越实（黑色 → 1.0），再乘上原图 alpha，所以圆角外面
本来透明的地方不会多出一圈方角。

效果是涟漪扫过时能从图标底下透上来（实测贴片亮度 137.7 → 139.8）。这在数学上
必然很弱：`0.5` 的白膜会把下面 20% 不透明度的光点再压一半。要更明显只能降
`GLASS_ALPHA`，代价是贴片在深色底上更暗 —— 现在就正好是"浅灰玻璃片"。

**不做真模糊**（"磨砂"只取半透明）：Qt 里做真模糊要么 `QGraphicsBlurEffect`
（多一层合成，每帧跟着涟漪重算），要么回读背景再模糊（每帧一次整窗）。而透过
来的只有稀疏光点，肉眼分不出模糊与否。

**不再铺暗格**（`WAVE_BASE=0`）。三千多个灰点铺满整屏到底是"杂"，而格子本来
只在波与涟漪经过时才需要有形状。想要一点底色纹理，把这个常量调成 0.01~0.02。

### 13.3 计时：为什么不再"跳数"

旧实现让后台线程每 0.5 秒 emit 一次 `等待服务就绪… Ns`。启动期间界面线程
正忙着建 WebEngine（约 2 秒）、取色、建面板，**排队的信号晚到会被一口气
倒进界面** —— 于是 2 秒直接跳到 5 秒。这不是显示精度问题，是"在后台线程
里数数、再把数搬过线程"这条路本身会丢时间。

现在：`time.monotonic()` 记起点，界面线程每 16ms **现算**当前值；数字带一位
小数，读起来是连续变化。**跨线程只传状态，不传时间。**
另外，等待超过 4 秒才显示"已等待 N.N 秒"——短等待里那个数字只是噪音，
等久了它才变成"到底卡没卡"的答案。

### 13.4 红线：动效必须能被停掉

加载页在 `StackAll` 里**始终可见**，任何持续动画都会一直跑，哪怕 Web 视图
早就盖在它上面。2026-10-24 实测这不只是白烧 CPU —— 它还是「打开原生
`<select>` 弹层后 Web 视图停止呈现」的触发条件（把加载页换成静止版就复现
不出来）。所以 `_loading_busy(False)` 要停掉定时器**并释放缓存位图**。

### 13.5 性能：2.4 ms/帧，有涟漪时 4.1 ms（1360×860）

三千多个格子逐帧重画在 30fps 下会把界面线程吃满，所以：

- **底图缓存**：底色 + 暗角 + 暗格画一次，之后每帧一次贴图；
- **分级贴图**：亮度量化成 8 档、每档预渲染一张小位图，逐帧只贴够亮的格子，
  而不是重新描边；
- **自适应节拍**：平时 21fps（3 拍），波浪周期 2.6 秒，慢波完全够看；一旦有
  涟漪就提到 30fps（2 拍）—— 涟漪扩得快，21fps 会看出台阶。这样"贵"只在
  用户点下去的那一秒多里付；
- **局部重绘**：计时文本只脏自己那一条。

量下来的账：只有背景波 2.4ms；两圈涟漪同时在 4.1ms。21fps 约占单核 5%，
只在启动这几秒里付。**注意 `QWidget.grab()` 不能用来量这个**：它每次都新建
一张整窗 QImage，固定开销约 20ms，会把 2.4ms 的量算成 22ms。

### 13.6 系统"动画效果"开关

Windows 关掉动画（`SPI_GETCLIENTAREAANIMATION`）时：入场与状态行淡入直接
到位；但**波浪与涟漪照跑**，只是节拍再减半。理由：它们是"它还在跑"的功能
反馈，不是装饰 —— 转圈指示器同理，少动一点而不是不动。

### 13.7 验证

`tools/splash_preview.py`：出深/浅两套关键帧对照图（预览用，不入库产物），
`--check` 跑行为与耗时断言（定时器开关、缓存释放、计时阈值、涟漪上限、
单帧 < 6ms）。离屏平台字体库是空的，脚本会手动挂 `msyh.ttc`，否则中文全画成方框。

### 13.8 点按涟漪与"碰撞"

点击加载页任意位置，从落点向外扩一圈环。环与背景波、环与环之间的亮度**相加**，
超过 1 就封顶到最高档 —— 两圈相交的那一小块会亮成最亮，这就是"碰撞"。

- **环带要窄**：`RIPPLE_WIDTH=40` / `AMP=1.0` / `TAU=1100`。宽到 58px、0.75、
  tau 620 时，360ms 处只剩 3/8 档，和背景波糊在一起 —— 看不出是涟漪，更看不出相交。
- **单圈峰位停在 6/8 档，两圈相交才到 8/8**。差出来的那两档就是"碰撞"可见的原因。
- 同时最多 3 圈（`RIPPLE_MAX`）；`busy=False` 时清空，也不再响应点击
  （那时 Web 视图已经盖在上面了）。
- **不用 `sqrt`/`exp`**：环在**平方距离**坐标里是一条带 —— `q=(d²-r²)/w²`，
  `|q|<1` 才落在环里、亮度按 `1-q²` 衰减。两圈同时存在时单帧从 7.1ms 降到 4.1ms。
  代价是环在平方坐标里外侧略厚；对这种柔光看不出来。
- **扩散速度 0.85 px/ms**（原来 1.2）：1360 宽的窗口约 1.6 秒扫过一遍。1.2 时
  一圈还没看清就出画了（老大反馈"移动速度太快"）。

### 13.9 斜向坐标在两端的"分裂"（2026-12-08 实测）

波峰位置走的是 `phase = (flow + diag) % 1`。问题在于 `diag ∈ [0,1]` 的
**0 和 1 是同一个地方**：左上角的 diag=0，右下角的 diag=1。于是波峰越界的那一刻，
它会**同时出现在两个对角上** —— 画面上就是两团密集的点阵，看着像噪点，而且
双色主题下都容易被读成"背景脏"。

修法：`WAVE_EDGE_FADE` 在两端把波峰压掉，宽度必须**盖住整条波带**
（±3σ ≈ 0.165）—— 试过 0.10，两端各留半条亮带，仍然看得见；0.20 才干净。
压掉之后波从一角扫到另一角会淡出，再从对角淡入。

定位这个问题的办法：把**未压缩的 PNG** 和视频抽帧并排看。一开始以为是
H.264 在极暗画面上的块效应（-`b:v 4M` + yuv420p 的深色渐变确实会压出
16×16 的块），但原始 PNG 里同样有那两团 —— 说明是渲染本身的问题。
顺带把码率提到 14M。
