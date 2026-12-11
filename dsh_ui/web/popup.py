# -*- coding: utf-8 -*-
"""原生弹层的补帧守卫。

为什么单独成文件（2026-12-09）
------------------------------
这个守卫只用到 QtCore/QtWidgets，却和 `ShellPage`（QWebEnginePage 子类）写在
同一个模块里。主窗口在 `__init__` 里就要 `dsh_devtools.PopupRepaintGuard(...)`，
于是"顺带"把整个 WebEngine 拉进进程——而仅后台启动根本不需要它。
拆出来之后，主窗口这条依赖不再触发引擎加载。
"""
from __future__ import annotations

import time

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

#: 需要补帧的事件类型（整数形式，见 eventFilter 里的说明）。
_valid = isValid

_POPUP_WATCH = {
    int(QEvent.Type.Show), int(QEvent.Type.Hide), int(QEvent.Type.Close),
    int(QEvent.Type.WindowActivate), int(QEvent.Type.WindowDeactivate),
}


class PopupRepaintGuard(QObject):
    """原生弹层出现/消失时，给 Web 视图补一帧。

    2026-10-24 实测（tools/probe_popup_*.py，PySide6 6.11.2 / Windows）：
    点开一个原生 <select> 弹层后，QWebEngineView **停止呈现**——StackAll
    布局里能看到垫在下面的加载页透出来，而 JS/DOM 全部正常、reload 无效；
    对视图调用一次 update()（+repaint()）立刻恢复。

    所以这里监听**应用内所有顶层 Popup 窗口**的 Show/Hide/Close：弹层一出现
    就补一帧，关闭后再补一帧。对非 WebEngine 的弹层（托盘菜单等）调用
    view.update() 只是一次廉价重绘，没有副作用。

    只做这件事、不承担恢复职责：真正的兜底是 ShellPage 的像素级监护。
    """

    def __init__(self, view_getter, parent=None):
        super().__init__(parent)
        self._view_getter = view_getter
        self._last = 0.0
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def eventFilter(self, obj, ev):                       # noqa: N802
        # 这个过滤器装在 **QApplication** 上，会收到全进程的事件——包括解释器
        # 退出阶段（atexit 里 Qt 对象已半销毁、事件还在投递）的那些。
        # 那种时候 `ev.type()` 会在失效对象上炸掉，而异常发生在 C++ 回调里，
        # PySide6 只能打一条 "EnumType.__call__ returned a result with an
        # exception set" + "lost sys.stderr"，还带 14 层递归（打印本身又触发
        # 事件）——2026-11-13 老大真机反复看到的就是它。
        # 两道防线：先判对象有效，再整体兜住任何异常，一律当作"不处理"。
        if not _valid(self) or not _valid(obj):
            return False
        try:
            if int(ev.type()) not in _POPUP_WATCH:
                return False
            if not obj.isWindow():
                return False
            # 同样按整数算：`windowType()` 与枚举做 & / != 都会走 PySide6 的
            # 转换路径，没有必要去冒那个险。
            kind = int(obj.windowType()) & int(Qt.WindowType.WindowType_Mask)
            if kind != int(Qt.WindowType.Popup):
                return False
        except (RuntimeError, AttributeError, TypeError, SystemError):
            return False
        # 实测（delay=0，probe_popup_run.py --scenario popup-hook）：
        # 在 Show 的同一拍补一帧就足以让「停帧」根本不发生；再补两拍
        # 吸收弹层尺寸确定、关闭后的重排。
        self._schedule(0)
        self._schedule(60)
        self._schedule(260)
        return False

    def _schedule(self, delay_ms: int) -> None:
        QTimer.singleShot(delay_ms, self, self.nudge)

    def nudge(self) -> None:
        """让主视图重画一帧。调用方也可以直接调（自测 / 像素监护）。"""
        now = time.monotonic()
        if now - self._last < 0.04:          # 合并同一轮里的多次事件
            return
        self._last = now
        view = None
        try:
            view = self._view_getter()
        except Exception:                                  # noqa: BLE001
            view = None
        if view is None:
            return
        try:
            view.update()
        except RuntimeError:
            pass
