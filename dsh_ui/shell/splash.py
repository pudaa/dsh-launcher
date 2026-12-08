# -*- coding: utf-8 -*-
"""启动加载页：背景网格波浪 + 点按涟漪。

为什么重写（2026-12-08）
--------------------
以前这里是「顶端一条 3px 的不定进度条 + 屏幕正中一行文字」，三个毛病：

1. **没有入场**。窗口一出现就是一整屏成品，随后文字硬切几次。
2. **计时会跳数**。StartupWorker 在后台线程里按 0.5 秒 emit 一次
   "等待服务就绪… Ns"，而启动期间界面线程正忙着建 WebEngine（约 2 秒）
   和取色，排队的信号晚到时会被**一口气倒进界面** —— 于是 2 秒直接跳到
   5 秒。这不是"显示精度"问题，是"在后台线程里数数、再把数搬过线程"
   这条路本身就会丢时间。
3. **横条会被读成进度条**（2026-12-08 老大实测反馈）。移动中的扫描线在
   38 秒冷启动里只走到左半区，与实际进度毫无关系 —— 用户以为它"卡在
   20%"。**形状决定了它必然被这样读**，调速度治不好，只能去掉。
   现在"它还在跑"由背景波浪与计时承担，页面里没有任何东西假装是进度。

页面结构（一个 QWidget、一次 paintEvent 画完）
--------------------------------------------
1. **背景网格**：一格格暗格，一道斜向波峰扫过时逐格点亮。
2. **点按涟漪**：点击任意位置，从落点向外扩散一圈涟漪；涟漪与背景波、
   涟漪与涟漪**按亮度叠加**（相交处封顶到最高档），于是能看到两圈波相遇
   时那一小块突然亮起来 —— 这就是"碰撞"。
3. **内容锚在图标 + 鲸坞**：这两样永远不变，竖向居中；计时与状态行挂在
   下面，出现/消失不会把锚点推走（版面不跳）。

文字克制
--------
常规启动**不说话**：只有图标、鲸坞，和等待超过 4 秒后的"已等待 N.N 秒"。
"正在启动 DSH 服务…"这类句子是废话 —— 画面本身就是启动中。状态行只留给
用户真正需要知道、且会持续一阵的情况：连远程、启动失败、环境未就绪、
网页视图已释放。

红线：动效必须能被停掉
--------------------
加载页在 StackAll 里**始终可见**，任何持续动画都会一直跑，哪怕 Web 视图
早就盖在它上面。2026-10-24 实测这不只是白烧 CPU —— 它还是「打开原生
<select> 弹层后 Web 视图停止呈现」的触发条件（把加载页换成静止版就复现
不出来）。因此 set_busy(False) 必须停掉定时器、清掉涟漪、并扔掉缓存位图。

性能：为什么不是每帧画一遍几千个圆角矩形
--------------------------------------
1350x860 下网格三千多格。逐帧重画它们在 30fps 下会把界面线程吃满，所以：

- **底图缓存**：底色 + 暗角 + 暗格在尺寸/主题变化时画一次，之后每帧一次贴图；
- **分级贴图**：亮度量化成 8 档，每档预渲染一张小位图；每帧只贴够亮的格子，
  不重新描边；
- **30fps + 局部重绘**：波浪两拍一动（要整窗重绘），计时文本只脏自己那一条。
"""
from __future__ import annotations

import ctypes
import math
import sys
import time

from PySide6.QtCore import Property, QPropertyAnimation, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QIcon, QImage,
                           QPainter, QPixmap, QRadialGradient)
from PySide6.QtWidgets import QWidget

from dsh_host.version import HOST_NAME
from dsh_ui import theme as dsh_theme
from dsh_ui.prelude import icon_for

#: 入场时长。取 theme.MS["base"]（200ms）：比面板页面淡入（140ms）长一点，
#: 因为这里还带一段位移，同样的时长下行程需要更久才不显突兀。
MS_ENTRY = dsh_theme.MS["base"]

#: 计时节拍。16ms 只为跟住波浪；计时文本只在值真的变了才重画。
MS_TICK = 16

#: 波浪几拍一动。它要重绘整窗：21fps（3 拍）对一道周期 2.6 秒的慢波完全
#: 够看，而 30fps（2 拍）留给涟漪 —— 只在有涟漪时才用。
GRID_EVERY = 3
RIPPLE_EVERY = 2

#: 等待超过这么久才显示"已等待 N.N 秒"。
#: 短等待里那个数字只是噪音；等久了它才变成"到底卡没卡"的答案。
ELAPSED_AFTER_MS = 4000

#: 图标边长、入场位移量。
#: 尺寸按"启动页是一整屏"来定，不是按面板里的控件来定：面板控件高度是
#: 28/32/36/40，把这些数字放进 1360x860 的正中央，看上去只是一枚图钉
#: （2026-12-08 按真实窗口尺寸渲染后印证）。
MARK_PX = 96
RISE_PX = 12
MARK_SCALE_FROM = 0.94

#: 状态行预留的行数。预留是为了"换行不改变版面"，不是允许它写两行。
STAGE_LINES = 2

#: 左右留白：状态行在这个宽度内自动换行。
SIDE_MARGIN = 64

#: 竖向节奏（4px 网格）。
GAP_MARK = 30
GAP_CAPTION = 20
GAP_STAGE = 16

# ---------------------------------------------------------------- 网格波浪

#: 格子边长、间距、圆角。间距略小于格子，看上去才像"一片格子"而不是散点。
CELL = 10
PITCH = 18
CELL_R = 2.5

#: 分级贴图的档数。档数越多过渡越细，但每帧要多贴几种位图；8 档在
#: 0.20 的不透明度区间里已经看不出台阶。
GRID_LEVELS = 8

#: 波峰处的不透明度上限。**这是整页最需要克制的一个数**：它是动效，不是
#: 内容，压过文字就成了噪声。0.30 时波峰是一整块蓝砖，压住图标；0.20 才是
#: "一层光扫过"。
WAVE_PEAK = 0.20

#: 浅色主题再收一点：同一个不透明度，深底上是"光"，白底上是"脏"。
WAVE_PEAK_LIGHT = 0.85

#: 暗格的不透明度。**默认 0 = 不画暗格**。
#: 2026-12-08 老大反馈："背景看上去还是有些灰色偏杂，或者说先去掉暗格，
#: 保留格子涟漪特效。" 三千多个灰点铺满整屏，到底是杂；格子只在波与涟漪
#: 经过时才需要有形状。想要一点底色纹理时调成 0.01~0.02 即可。
WAVE_BASE = 0.0

#: 波峰的高斯宽度（以斜向周期为 1）与走完一轮的时长。
#: 0.11 时波带宽到占掉半屏，看起来像配色没铺匀，而不是一道波。
WAVE_SIGMA = 0.055
WAVE_PERIOD = 2600.0

#: 斜向坐标两端的淡出宽度。
#: 斜向坐标 diag ∈ [0,1]，**0 和 1 是同一处**（左上角与右下角都在两端上）。
#: 不压掉边缘的话，波峰越界那一刻会同时出现在两个对角上 —— 画面上就是两团
#: 密集的点阵，看着像噪点（2026-12-08 实测确认）。压掉之后波从一角扫到另一角
#: 会淡出淡入，接着从对角重新进来。
#: 宽度要盖住整条波带（±3σ ≈ 0.165），否则越界那一瞬两端各留半条亮带 ——
#: 0.10 时仍然看得见两团，0.20 才真正干净。
WAVE_EDGE_FADE = 0.20

#: 点按涟漪：扩散速度（px/ms）、环宽（高斯 σ，px）、振幅、衰减时间常数（ms）、
#: 存活时长（ms）、同时最多几条。
#: 速度 0.85：1360 宽的窗口约 1.6 秒扫过一遍。原来 1.2 跑得太急，一圈涟漪
#: 还没看清就出画了（2026-12-08 老大反馈"移动速度太快，略微降低"）。
#: 环带要**窄**：58px、振幅 0.75、tau 620 时，360ms 处只剩 42%（3/8 档），
#: 和背景波糊在一起，看不出这是一圈涟漪。40px + 0.95 + tau 800 才成"薄环"，
#: 也才让两圈相交处真正封顶到最高档（那就是碰撞）。
#: 振幅 1.0、tau 1100：单圈峰位到 6/8 档，两圈相交才封顶到 8 档 —— 差出来
#: 的那两档就是"碰撞"看得见的原因。衰减太快的话，涟漪比背景波还淡。
RIPPLE_SPEED = 0.85
RIPPLE_WIDTH = 40.0
RIPPLE_AMP = 1.0
RIPPLE_TAU = 1100.0
RIPPLE_LIFE = 1800.0
RIPPLE_MAX = 3

#: 暗角：四角压暗一点，避免整片底色死平。深色主题要重些才有感觉。
VIGNETTE_DARK = 22
VIGNETTE_LIGHT = 8

SPI_GETCLIENTAREAANIMATION = 0x1042


def _system_animations_on() -> bool:
    """系统是否允许界面动效（Windows：辅助功能 → 视觉效果 → 动画效果）。

    关掉时入场与状态行淡入直接到位；但**波浪与涟漪照跑**，只是降为 15fps
    （见 _tick）。它们是"它还在跑"的功能反馈，不是装饰 —— 转圈指示器同理，
    少动一点而不是不动。读不到设置就按"开"处理：静默失效的动画比多动一下
    更糟。
    """
    if sys.platform != "win32":
        return True
    try:
        on = ctypes.c_int(1)
        ok = ctypes.windll.user32.SystemParametersInfoW(
            SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(on), 0)
        return bool(on.value) if ok else True
    except Exception:                                          # noqa: BLE001
        return True


def _font(px: int, weight: int) -> QFont:
    """按设计系统的字号阶梯造一个字体。

    QFont 不吃 CSS 的逗号家族列表，这里照 theme.FONT 的顺序手动填；字号
    一律用**像素**（docs/ui-guidelines.md §3：不写 pt，pt 会跟 DPI 换算，
    和 Web 的视觉尺寸对不上）。
    """
    f = QFont()
    f.setPixelSize(px)
    f.setWeight(QFont.Weight(weight))
    f.setFamilies(["Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI"])
    return f


def _is_dark(color: str) -> bool:
    """按底色深浅判断主题。深色的唯一依据是画出来的那个颜色，不是配置。"""
    c = QColor(color)
    return (c.red() * 299 + c.green() * 587 + c.blue() * 114) // 1000 < 128


#: 图标"白色底子"的不透明度。黑色图形不跟着变 —— 磨砂玻璃片是白的，鲸鱼是实心的。
GLASS_ALPHA = 0.50


def _glass(pm: QPixmap, white_alpha: float = GLASS_ALPHA) -> QPixmap:
    """把图标做成一块磨砂玻璃片：白色的底子半透明，让下面的涟漪透上来。

    做法是按**亮度反推 alpha**：越亮越透（白色 → white_alpha），越暗越实
    （黑色 → 1.0）。原图的 alpha 作为上限相乘，所以圆角外面本来就是 0 的像素
    仍然是 0，不会多出一圈方角。

    为什么不做真模糊：Qt 里做真模糊要么 QGraphicsBlurEffect（要额外一层合成，
    每帧都跟着涟漪重算），要么抓背景再模糊（每帧一次整窗回读）。而这里透上来
    的只有稀疏的光点，肉眼分辨不出模糊与否 —— 半透明白已经很"磨砂"了。

    只在图标位图重建时跑一次（96×96 级），不是每帧。
    """
    img = pm.toImage().convertToFormat(QImage.Format.Format_ARGB32)
    stride = img.bytesPerLine()
    width, height = img.width(), img.height()
    buf = img.bits()
    keep = 1.0 - white_alpha      # 亮度 0→255 时，alpha 从 1 递减到 white_alpha
    for y in range(height):
        row = y * stride
        for x in range(width):
            i = row + x * 4       # ARGB32 在小端机器上的字节序是 B,G,R,A
            alpha = buf[i + 3]
            if not alpha:
                continue
            lum = (buf[i + 2] * 299 + buf[i + 1] * 587 + buf[i] * 114) // 1000
            buf[i + 3] = int(alpha * (1.0 - (lum / 255.0) * keep))
    out = QPixmap.fromImage(img)
    out.setDevicePixelRatio(pm.devicePixelRatio())
    return out


class SplashView(QWidget):
    """启动加载页。

    对外只有三个动作：enter()（入场）、set_stage()（换一行状态）、
    set_busy()（开始/停止等待动效）。其余全是自绘；点击时会落一圈涟漪。
    """

    #: drawText 的 flags 拼装。PySide6 里 AlignmentFlag 与 TextFlag 是两类
    #: 枚举，直接相或会抛 TypeError，所以统一取 .value 再或。
    H_CENTER = Qt.AlignmentFlag.AlignHCenter.value
    V_CENTER = Qt.AlignmentFlag.AlignVCenter.value
    WRAP_TOP = (Qt.AlignmentFlag.AlignHCenter.value
                | Qt.AlignmentFlag.AlignTop.value
                | Qt.TextFlag.TextWordWrap.value)

    def __init__(self, parent=None, stage: str = ""):
        super().__init__(parent)
        self._anim = _system_animations_on()
        self._pal = dsh_theme.palette_now()
        self._icon = QIcon()
        self._mark = QPixmap()
        self._mark_key = None

        # 字号：26px 是这套排版里唯一一个不在 theme.TYPE 阶梯上的值。阶梯
        # 最大档是 display 20px（空状态大标题），而启动页是整屏的门面：20px
        # 压不住 96px 的图标，两个字的"鲸坞"会读成一个普通标签。
        self._font_word = _font(26, 600)
        self._font_stage = _font(14, 400)      # theme.TYPE["h2"]
        self._font_cap = _font(12, 400)        # theme.TYPE["small"]

        self._stage = stage
        self._stage_alpha = 1.0
        self._caption = ""

        # 默认 1.0：没人调 enter() 时画面就是完整的（预览/自检脚本走这条路）。
        self._reveal = 1.0
        self._entered = False
        self._busy = False
        self._t0 = None
        self._flow = 0.0
        self._tick_count = 0
        self._geo = None
        self._ripples: list = []       # [(cx, cy, 出生时刻 monotonic)]

        # 背景网格的三份缓存：底图 / 分级贴图 / 每格坐标与斜向相位
        self._backdrop = QPixmap()
        self._tiles = []
        self._cells = []
        self._scene_key = None

        # 时钟可注入：录制演示与自检要把时间"快进"，不能真等六秒。
        self._clock = time.monotonic

        self._motion = QTimer(self)
        self._motion.setTimerType(Qt.TimerType.PreciseTimer)
        self._motion.timeout.connect(self._tick)
        self._apply_theme()

    # ------------------------------------------------------------ 对外接口

    def enter(self) -> None:
        """播一次入场。只在窗口第一次显示时调用（重复调用无副作用）。"""
        if self._entered:
            return
        self._entered = True
        if not self._anim:
            self._reveal = 1.0
            self.update()
            return
        self._reveal = 0.0
        anim = QPropertyAnimation(self, b"reveal", self)
        anim.setDuration(MS_ENTRY)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(dsh_theme.EASE)
        anim.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)

    def set_stage(self, text: str) -> None:
        """换状态行。文本没变就什么都不做（后台会重复 emit 同一句）。

        启动页默认**不说话**；只有"用户需要知道、且会持续一阵"的情况才调它。
        """
        text = (text or "").strip()
        if text == self._stage:
            return
        self._stage = text
        if not self._anim:
            self._stage_alpha = 1.0
            self._dirty(self._rect("stage"))
            return
        # 只淡入新的那句，不做淡出+淡入：100ms 里"闪一下"就够了，
        # 两段式会留下一个明显没有文字的空档。
        self._stage_alpha = 0.0
        anim = QPropertyAnimation(self, b"stageAlpha", self)
        anim.setDuration(dsh_theme.MS["fast"])
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(dsh_theme.EASE)
        anim.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)

    def set_busy(self, busy: bool) -> None:
        """开始/停止"正在等待"的动效与计时。

        busy=False 必须停掉定时器**并扔掉缓存位图**：加载页在 StackAll 里
        一直可见，持续重绘既白烧 CPU，也是原生弹层停帧的触发条件（见模块
        docstring）。缓存不解脱掉的话，一张 1360x860 的底图会跟窗口一样长命。
        """
        busy = bool(busy)
        if busy == self._busy:
            return                       # 重复通知不该把秒表拨回 0
        self._busy = busy
        if busy:
            self._apply_theme()          # 回到加载页时主题可能已经变了
            self._t0 = self._clock()
            self._flow = 0.0
            self._tick_count = 0
            self._caption = ""
            self._ripples = []
            # 定时器恒为 16ms：即使系统关了动效，波浪也还按 15fps 在跑
            # （见 _tick 里的 every），节拍不能跟着一起降 —— 那样波浪会一秒一跳。
            self._motion.start(MS_TICK)
        else:
            self._t0 = None
            self._flow = 0.0
            self._caption = ""
            self._ripples = []
            self._motion.stop()
            self._drop_scene()
        self.update()

    def add_ripple(self, x: float, y: float) -> None:
        """从 (x, y) 落一圈涟漪。超过上限就丢最早的一条。"""
        if not self._busy:
            return
        self._ripples.append((float(x), float(y), self._clock()))
        if len(self._ripples) > RIPPLE_MAX:
            del self._ripples[0]
        self.update()

    def mousePressEvent(self, event) -> None:                    # noqa: N802
        """点一下就在落点激起一圈涟漪。

        启动页盖在 Web 视图上面时，这里的点击本来也没有别的含义 —— 不会抢走
        任何操作。Web 视图露出来之后（busy=False）不再响应。
        """
        if self._busy and event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            self.add_ripple(pos.x(), pos.y())
        super().mousePressEvent(event)

    # ------------------------------------------------------------ 动画属性

    def _get_reveal(self) -> float:
        return self._reveal

    def _set_reveal(self, value: float) -> None:
        self._reveal = float(value)
        # 整窗重绘：入场只有 200ms，而且这一下本来就要把整块画一遍。
        self.update()

    reveal = Property(float, _get_reveal, _set_reveal)

    def _get_stage_alpha(self) -> float:
        return self._stage_alpha

    def _set_stage_alpha(self, value: float) -> None:
        self._stage_alpha = float(value)
        self._dirty(self._rect("stage"))

    stageAlpha = Property(float, _get_stage_alpha, _set_stage_alpha)

    # ------------------------------------------------------------ 内部

    def _apply_theme(self) -> None:
        """跟随当前主题取色与图标。回到加载页时会再调一次。"""
        self._pal = dsh_theme.palette_now()
        self._icon = icon_for(_is_dark(self._pal["bg"]))
        self._mark_key = None            # 图标可能换了，缓存的位图作废
        self._scene_key = None           # 底图与贴图都按主题上色，一并作废

    def _tick(self) -> None:
        if self._t0 is None:
            return
        now = self._clock()
        elapsed = now - self._t0
        elapsed_ms = elapsed * 1000.0
        # 到期的涟漪要摘掉，否则它们会一直要求重绘。
        if self._ripples:
            self._ripples = [r for r in self._ripples
                             if (now - r[2]) * 1000.0 < RIPPLE_LIFE]
        self._tick_count += 1
        # 平时 21fps 就够（波浪周期 2.6 秒，慢得很）；一旦有涟漪就把节奏提到
        # 30fps —— 涟漪扩得快，21fps 会看出台阶。这样"贵"只在用户点下去
        # 的那一秒多里付。
        every = RIPPLE_EVERY if self._ripples else GRID_EVERY
        if not self._anim:
            every *= 2
        if self._tick_count % every == 0:
            # 波浪要动整张网，只能整窗重绘 —— 所以它跑 30fps（关动效时 15fps）。
            self._flow = (elapsed_ms / WAVE_PERIOD) % 1.0
            self.update()
        caption = ""
        if elapsed_ms >= ELAPSED_AFTER_MS:
            caption = "已等待 %.1f 秒" % elapsed
        if caption != self._caption:
            self._caption = caption
            self._dirty(self._rect("cap"))

    def _dirty(self, rect: QRectF) -> None:
        """只脏一块区域。计时文本没必要为它重绘整窗。"""
        if rect.isNull() or rect.isEmpty():
            return
        self.update(rect.toAlignedRect().adjusted(-2, -2, 2, 2))

    def _rect(self, name: str) -> QRectF:
        return self._layout().get(name, QRectF())

    def resizeEvent(self, event) -> None:                        # noqa: N802
        self._geo = None
        self._scene_key = None       # 网格要按新尺寸重排
        super().resizeEvent(event)

    def showEvent(self, event) -> None:                          # noqa: N802
        super().showEvent(event)
        # 窗口第一次真正显示时才播：在此之前没有帧，动画会白跑完。
        self.enter()

    # ------------------------------------------------------------ 版面

    def _layout(self) -> dict:
        """算出版面。

        **锚点是"图标 + 鲸坞"**：这两样永远不变，竖向居中。计时与状态行挂在
        它下面 —— 它们出现/消失时锚点不动，版面就不会跳。
        """
        size = self.size()
        if self._geo is not None and self._geo.get("size") == size:
            return self._geo
        fm_word = QFontMetricsF(self._font_word)
        fm_stage = QFontMetricsF(self._font_stage)
        fm_cap = QFontMetricsF(self._font_cap)
        word_h = fm_word.height()
        cap_h = fm_cap.height()
        stage_h = fm_stage.height() * STAGE_LINES
        width = float(size.width())
        text_w = max(80.0, width - 2.0 * SIDE_MARGIN)

        core = MARK_PX + GAP_MARK + word_h
        top = (size.height() - core) / 2.0
        mark = QRectF((width - MARK_PX) / 2.0, top, MARK_PX, MARK_PX)
        word_top = top + MARK_PX + GAP_MARK
        word = QRectF((width - text_w) / 2.0, word_top, text_w, word_h)
        y = word_top + word_h + GAP_CAPTION
        cap = QRectF((width - text_w) / 2.0, y, text_w, cap_h)
        y += cap_h + GAP_STAGE
        stage = QRectF((width - text_w) / 2.0, y, text_w, stage_h)

        self._geo = {"size": size, "mark": mark, "word": word,
                     "stage": stage, "cap": cap}
        return self._geo

    # ------------------------------------------------------------ 背景网格

    def _drop_scene(self) -> None:
        """扔掉背景缓存。等会儿真的要用时 _ensure_scene 会重建。"""
        self._backdrop = QPixmap()
        self._tiles = []
        self._cells = []
        self._scene_key = None

    def _ensure_scene(self) -> None:
        """按需重建背景缓存。尺寸/主题/DPR 任一变化都要重来。"""
        if not self._busy:
            return                   # 不在等待就不建：静止页只是一块底色
        key = (self.width(), self.height(), round(self.devicePixelRatioF() * 100),
               self._pal["bg"], self._pal["accent"])
        if key == self._scene_key and not self._backdrop.isNull():
            return
        self._scene_key = key
        self._build_scene()

    def _build_scene(self) -> None:
        """画一次底图（底色 + 暗角 + 暗格），再预渲染分级贴图与格子坐标。"""
        dpr = max(1.0, self.devicePixelRatioF())
        w, h = max(1, self.width()), max(1, self.height())
        pal = self._pal
        dark = _is_dark(pal["bg"])

        pm = QPixmap(round(w * dpr), round(h * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(QColor(pal["bg"]))
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # 暗角：四角压暗，整片底色才不是一块死平。深色主题要重些才有感觉。
        grad = QRadialGradient(w / 2.0, h / 2.0, max(w, h) * 0.72)
        shade = VIGNETTE_DARK if dark else VIGNETTE_LIGHT
        grad.setColorAt(0.0, QColor(0, 0, 0, 0))
        grad.setColorAt(0.55, QColor(0, 0, 0, 0))
        grad.setColorAt(1.0, QColor(0, 0, 0, shade))
        p.fillRect(QRectF(0, 0, w, h), grad)

        # 暗格 + 每格的斜向相位。相位一维：同一斜线上的格子同时亮，
        # 波就是"一道斜线扫过去"，而不是一盘散沙。
        cols = max(1, int((w - CELL) // PITCH) + 1)
        rows = max(1, int((h - CELL) // PITCH) + 1)
        off_x = (w - (cols - 1) * PITCH - CELL) / 2.0
        off_y = (h - (rows - 1) * PITCH - CELL) / 2.0
        span = float(max(1, cols + rows - 2))
        # 暗格用中性墨色，不是强调色：三千多个格子全是蓝的，整片底色就被染
        # 成蓝调了（渲染出来像"配色没铺匀"）。强调色只留给波峰与涟漪。
        draw_base = WAVE_BASE > 0.0
        if draw_base:
            base = QColor(pal["text"])
            base.setAlphaF(WAVE_BASE)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(base)
        cells = []
        for row in range(rows):
            y = off_y + row * PITCH
            for col in range(cols):
                x = off_x + col * PITCH
                if draw_base:
                    p.drawRoundedRect(QRectF(x, y, CELL, CELL), CELL_R, CELL_R)
                cells.append((round(x), round(y), (col + row) / span))
        p.end()
        self._backdrop = pm
        self._cells = cells

        # 分级贴图：亮度量化成 8 档，每档一张小位图。逐帧只做贴图，
        # 不重新描边 —— 这是这套背景能跑 30fps 的关键。
        # 四周留 1px 余量：圆角的抗锯齿像素不能贴着位图边缘被裁掉。
        pad = 1
        side = CELL + pad * 2
        tiles = []
        for level in range(1, GRID_LEVELS + 1):
            tile = QPixmap(round(side * dpr), round(side * dpr))
            tile.setDevicePixelRatio(dpr)
            tile.fill(Qt.GlobalColor.transparent)
            tp = QPainter(tile)
            tp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            tp.setPen(Qt.PenStyle.NoPen)
            color = QColor(pal["accent"])
            peak = WAVE_PEAK * (1.0 if dark else WAVE_PEAK_LIGHT)
            color.setAlphaF(peak * level / float(GRID_LEVELS))
            tp.setBrush(color)
            tp.drawRoundedRect(QRectF(pad, pad, CELL, CELL), CELL_R, CELL_R)
            tp.end()
            tiles.append(tile)
        self._tiles = tiles

    def _paint_wave(self, p: QPainter, now: float) -> None:
        """把足够亮的格子贴上去。

        亮度是两个场**相加**：背景斜向波 + 各圈涟漪。相加超过 1 就封顶到
        最高档 —— 所以两圈波相遇的地方会亮成一块，这就是"碰撞"。
        """
        if not self._tiles:
            return
        tiles = self._tiles
        exact = float(len(tiles))
        flow = self._flow
        # 只留还在世的涟漪，并预先算好它的半径与振幅。
        # 预先把每条涟漪换算成"平方距离"坐标下的一条带：
        #   q = (d² - r²) / w² ，|q| < 1 才算落在环里，亮度按 1 - q² 衰减。
        # 这样每格只剩乘加与比较，不需要 sqrt 与 exp —— 后者是每格两次的
        # 昂贵调用，两圈涟漪同时在时把单帧从 7.1ms 拉到 4ms 出头。
        # 近似说明：环宽折成 2·r·σ（r 很小时退化成 σ²），在平方坐标里环的
        # 外侧比内侧略厚一点；对这种柔和的光环看不出来。
        live = []
        for cx, cy, born in self._ripples:
            age = (now - born) * 1000.0
            if age >= RIPPLE_LIFE:
                continue
            radius = RIPPLE_SPEED * age
            band2 = (2.0 * radius * RIPPLE_WIDTH
                     if radius > 1.0 else RIPPLE_WIDTH ** 2)
            live.append((cx, cy, radius * radius, max(1.0, band2),
                         RIPPLE_AMP * math.exp(-age / RIPPLE_TAU)))
        for x, y, diag in self._cells:
            phase = (flow + diag) % 1.0
            offset = (phase - 0.5) / WAVE_SIGMA
            level = 0.0
            if -3.0 <= offset <= 3.0:
                # 两端淡出：见 WAVE_EDGE_FADE 的说明。
                edge = diag if diag < 1.0 - diag else 1.0 - diag
                level = (math.exp(-0.5 * offset * offset)
                         * min(1.0, edge / WAVE_EDGE_FADE))
            for cx, cy, radius2, band2, amp in live:
                dx = x - cx
                dy = y - cy
                q = ((dx * dx + dy * dy) - radius2) / band2
                if -1.0 <= q <= 1.0:
                    level += amp * (1.0 - q * q)
            if level <= 0.02:
                continue
            index = int(round(min(1.0, level) * exact))
            if index < 1:
                continue
            p.drawPixmap(x - 1, y - 1, tiles[min(index, len(tiles)) - 1])

    # ------------------------------------------------------------ 绘制

    def _mark_pixmap(self) -> QPixmap:
        """按当前 DPR 取一次图标位图并缓存（顺带做成磨砂玻璃片，见 _glass）。"""
        dpr = self.devicePixelRatioF()
        key = (round(MARK_PX * dpr), round(dpr * 100))
        if self._mark_key == key:
            return self._mark
        pm = self._icon.pixmap(QSize(MARK_PX, MARK_PX), dpr)
        self._mark = (_glass(pm) if isinstance(pm, QPixmap) and not pm.isNull()
                      else QPixmap())
        self._mark_key = key
        return self._mark

    def paintEvent(self, _event) -> None:                        # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        pal = self._pal
        p.fillRect(self.rect(), QColor(pal["bg"]))

        r = self._reveal
        self._ensure_scene()
        if not self._backdrop.isNull():
            # 整张底图按 reveal 叠上去：底图的底色与上面 fillRect 的底色是同一
            # 个颜色，叠上去看不出来；淡入的只有暗格与暗角。不这么做的话，
            # busy 在窗口显示之后才置位，入场中途暗格会"啪"地出现一次。
            if r < 1.0:
                p.setOpacity(r)
            p.drawPixmap(0, 0, self._backdrop)
            if r < 1.0:
                p.setOpacity(1.0)
            if r > 0.0 and self._tiles:
                p.setOpacity(r)          # 波浪跟着入场一起显出来
                self._paint_wave(p, self._clock())
                p.setOpacity(1.0)

        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        g = self._layout()
        rise = (1.0 - r) * RISE_PX          # 入场时整块从下方 12px 处浮上来
        p.setOpacity(r)

        pm = self._mark_pixmap()
        if not pm.isNull():
            # 图标再单独缩一点：0.94 → 1.0。收得住的"落定"感来自这一段。
            scale = MARK_SCALE_FROM + (1.0 - MARK_SCALE_FROM) * r
            center = g["mark"].center()
            p.save()
            p.translate(center.x(), center.y() + rise)
            p.scale(scale, scale)
            # 用整型重载：PySide6 没有 drawPixmap(QRectF, QPixmap) 这一对，
            # 传 QRectF 会在 paintEvent 里抛 TypeError，Qt 无法穿过 C++ 抛异常，
            # 进程直接 0xc0000409 崩掉（2026-12-08 实测）。
            p.drawPixmap(-MARK_PX // 2, -MARK_PX // 2, MARK_PX, MARK_PX, pm)
            p.restore()

        p.setFont(self._font_word)
        p.setPen(QColor(pal["text"]))
        p.drawText(g["word"].translated(0.0, rise),
                   int(self.H_CENTER | self.V_CENTER), HOST_NAME)

        # 计时：只在等久了才出现，挂在锚点下面（出现时锚点不动）。
        if self._caption:
            p.setFont(self._font_cap)
            p.setPen(QColor(pal["caption"]))
            p.drawText(g["cap"].translated(0.0, rise),
                       int(self.H_CENTER | self.V_CENTER), self._caption)

        # 状态行：默认空。只有失败/远程连接这类"需要知道且会持续"的才写。
        if self._stage:
            p.setFont(self._font_stage)
            p.setPen(QColor(pal["dim"]))
            p.setOpacity(r * self._stage_alpha)
            p.drawText(g["stage"].translated(0.0, rise), int(self.WRAP_TOP),
                       self._stage)
            p.setOpacity(r)
        p.end()
