# -*- coding: utf-8 -*-
"""右下角轻提示（toast）。

为什么不用现成通道（2026-12-11 定）
----------------------------------
· Windows 原生 toast 要 winrt 依赖、会在系统里留应用注册项，样式完全不受控；
· `QSystemTrayIcon.showMessage` 是托盘气泡，Win11 上会被折叠进通知中心，
  样式同样不可控，也压不住"和鲸坞长得一样"这条要求。

所以自己画：无边框 + 透明底 + 圆角卡片 + 右下角堆叠。它只做三件事——
滑入、悬停时暂停自动消失、点一下把主窗口叫出来。**不写任何操作说明**，
文案只说发生了什么（见 ui-guidelines「界面不做说明书」）。

视觉令牌全部取自 dsh_theme / panel.styles，不在这里定义第二份颜色。
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QPropertyAnimation, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QVBoxLayout,
                               QWidget)

from dsh_ui import icons
from dsh_ui import theme as dsh_theme
from dsh_ui.panel.styles import FONT, palette as palette_of

#: 卡片宽度、外边距、堆叠间距（px，跟随 RADIUS/SPACE 节奏）
WIDTH = 344
MARGIN = 24
GAP = 10
#: 最多同时显示几张。再多就顶掉最旧的一张。
MAX_VISIBLE = 3
#: 默认停留时长（毫秒）。控制面板可改。
DEFAULT_DURATION_MS = 6000

_KIND = {
    # kind -> (图标名, 取哪个色)"
    "ok": ("circle-check", "ok"),
    "warn": ("triangle-alert", "warn"),
    "bad": ("circle-x", "bad"),
    "info": ("info", "accent"),
}


class _ToastCard(QWidget):
    """一张提示卡片。自己画圆角底，所以窗口必须是透明的。"""

    def __init__(self, host: "ToastHost", title: str, detail: str,
                 kind: str, duration_ms: int):
        super().__init__(None)
        self._host = host
        self._duration = max(1200, int(duration_ms))
        self._closing = False
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowFlags(Qt.WindowType.Tool
                            | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint)
        self.setFixedWidth(WIDTH)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        pal = host.palette
        icon_name, color_key = _KIND.get(kind, _KIND["info"])
        self._card = QColor(pal["card"])
        # 卡片浮在**任意壁纸**上，令牌里的描边（浅色只有 10% 黑）不够分开层次，
        # 这里保底抬到 18% —— 颜色仍来自令牌，只是补足"浮起来"所需的对比。
        self._line = QColor(pal["line"])
        if self._line.alpha() < 46:
            self._line.setAlpha(46)

        root = QHBoxLayout(self)
        # 左图标、右文字；上下 14、左右 16
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        self.icon_lbl = QLabel(self)
        # icons.render 给的是 QImage（dpr=2 的 36x36）：先转 QPixmap 再标 dpr，
        # 否则 setPixmap 类型不对、或者在高 DPI 上被放大成 36 逻辑像素。
        img = icons.render(icon_name, 18, pal[color_key], dpr=2.0)
        img.setDevicePixelRatio(2.0)
        self.icon_lbl.setPixmap(QPixmap.fromImage(img))
        self.icon_lbl.setFixedSize(18, 18)
        root.addWidget(self.icon_lbl, 0, Qt.AlignmentFlag.AlignTop)

        box = QVBoxLayout()
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(2)
        self.title_lbl = QLabel(title, self)
        self.title_lbl.setStyleSheet(
            "color: %s; font-family: %s; font-size: 13px; font-weight: 600;"
            % (pal["text"], FONT))
        box.addWidget(self.title_lbl)
        self.detail_lbl = QLabel(detail, self)
        self.detail_lbl.setWordWrap(True)
        self.detail_lbl.setStyleSheet(
            "color: %s; font-family: %s; font-size: 12px;" % (pal["muted"], FONT))
        if not detail:
            self.detail_lbl.hide()
        box.addWidget(self.detail_lbl)
        root.addLayout(box, 1)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade_out)
        self.adjustSize()

    # ---------------------------------------------------------- 绘制
    def paintEvent(self, _ev) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        radius = float(dsh_theme.RADIUS["lg"])
        path.addRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5),
                            radius, radius)
        painter.fillPath(path, self._card)
        painter.setPen(QPen(self._line, 1.0))
        painter.drawPath(path)

    # ---------------------------------------------------------- 生命周期
    def start(self, delay_ms: int = 0) -> None:
        """入场：淡入 + 从右侧滑入。"""
        self.setWindowOpacity(0.0)
        self.show()
        target = self.pos()
        self.move(target.x() + 18, target.y())
        anim = QPropertyAnimation(self, b"pos", self)
        anim.setDuration(dsh_theme.MS["base"])
        anim.setStartValue(self.pos())
        anim.setEndValue(target)
        anim.setEasingCurve(dsh_theme.EASE)
        anim.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)
        fade = QPropertyAnimation(self, b"windowOpacity", self)
        fade.setDuration(dsh_theme.MS["base"])
        fade.setStartValue(0.0)
        fade.setEndValue(1.0)
        fade.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)
        self._timer.start(delay_ms + self._duration)

    def _fade_out(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._timer.stop()
        anim = QPropertyAnimation(self, b"windowOpacity", self)
        anim.setDuration(dsh_theme.MS["fast"])
        anim.setStartValue(self.windowOpacity())
        anim.setEndValue(0.0)
        anim.finished.connect(self.close)
        anim.finished.connect(self.deleteLater)
        anim.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)

    def close_now(self) -> None:
        self._closing = True
        self._timer.stop()
        self.close()
        self.deleteLater()

    # ---------------------------------------------------------- 交互
    def enterEvent(self, ev) -> None:                     # noqa: N802
        # 鼠标停在上面时不自动消失——人正看着，别把它抢走
        self._timer.stop()
        super().enterEvent(ev)

    def leaveEvent(self, ev) -> None:                     # noqa: N802
        if not self._closing:
            self._timer.start(self._duration)
        super().leaveEvent(ev)

    def mouseReleaseEvent(self, ev) -> None:              # noqa: N802
        if ev.button() == Qt.MouseButton.LeftButton:
            self._host.activate()
            self._fade_out()
        super().mouseReleaseEvent(ev)


class ToastHost(QObject):
    """右下角提示的管理者：排队、定位、跟随主题。"""

    def __init__(self, anchor_widget=None, on_click=None, parent=None):
        super().__init__(parent)
        self._anchor = anchor_widget
        self._on_click = on_click
        self._cards: list[_ToastCard] = []
        self._duration = DEFAULT_DURATION_MS
        # 多屏 / 改缩放 / 插拔显示器之后，浮窗必须跟着重排，否则会停在旧坐标上
        app = QApplication.instance()
        if app is not None:
            app.primaryScreenChanged.connect(lambda *_: self._relayout())
            app.screenAdded.connect(lambda *_: self._relayout())
            app.screenRemoved.connect(lambda *_: self._relayout())
        for screen in QGuiApplication.screens():
            screen.geometryChanged.connect(lambda *_: self._relayout())

    # ---------------------------------------------------------- 对外
    @property
    def palette(self) -> dict:
        return palette_of("dark" if bool(_theme_dark()) else "light")

    def set_duration(self, ms: int) -> None:
        self._duration = max(1200, int(ms))

    def set_anchor(self, widget) -> None:
        self._anchor = widget

    def show_toast(self, title: str, detail: str = "", kind: str = "ok",
                   duration_ms: int | None = None) -> None:
        if not title:
            return
        # 卡片是"扫一眼"用的，不是正文：过长就截断，避免一张卡占掉半个屏
        title = str(title)[:40]
        detail = str(detail or "")[:120]
        card = _ToastCard(self, title, detail, kind,
                          self._duration if duration_ms is None else duration_ms)
        self._cards.append(card)
        # 超出上限：最旧的那张先走（不打断最新的）
        while len(self._cards) > MAX_VISIBLE:
            old = self._cards.pop(0)
            try:
                old.close_now()
            except RuntimeError:
                pass
        self._relayout(animate_new=card)
        card.start()

    def dismiss_all(self) -> None:
        for card in self._cards:
            try:
                card.close_now()
            except RuntimeError:
                pass
        self._cards = []

    def count(self) -> int:
        return len(self._cards)

    def activate(self) -> None:
        """点击提示：把主窗口叫回来（或按主窗口的规则去浏览器）。"""
        if self._on_click is not None:
            try:
                self._on_click()
            except Exception:                                # noqa: BLE001
                pass

    # ---------------------------------------------------------- 内部
    def _screen(self):
        widget = self._anchor
        if widget is not None:
            try:
                if widget.isVisible():
                    scr = widget.screen()
                    if scr is not None:
                        return scr
            except (RuntimeError, AttributeError):
                pass
        return QApplication.primaryScreen()

    def _relayout(self, animate_new=None) -> None:
        screen = self._screen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        # 已经关掉的卡片先剔掉，免得占位
        self._cards = [c for c in self._cards if _alive(c) and not c._closing]
        bottom = geo.bottom() - MARGIN
        for card in reversed(self._cards):
            # 明细可能换行：高度必须按固定宽度算，否则长文案会把卡片压扁
            card.layout().activate()
            h = card.layout().heightForWidth(WIDTH)
            if h <= 0:
                h = card.sizeHint().height()
            h = max(h, 44)
            card.resize(WIDTH, h)
            y = bottom - h
            card.move(geo.right() - MARGIN - WIDTH, y)
            bottom = y - GAP


def _alive(widget) -> bool:
    try:
        widget.isVisible()
        return True
    except RuntimeError:
        return False


def _theme_dark() -> bool:
    try:
        from dsh_host import config
        return bool(config.get("last_theme_dark", True))
    except Exception:                                        # noqa: BLE001
        return True
