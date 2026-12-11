# -*- coding: utf-8 -*-
"""请求拦截器：把页面发出的请求抄一份给 Recorder。

单独成文件的理由同 `popup.py`（2026-12-09）：`RequestRecorder` 是
`QWebEngineUrlRequestInterceptor` 的子类，而 `Recorder` 只是纯 Python 的
事件环形缓冲。两者写在同一个模块里，任何 `import Recorder` 的地方都会把
整个 WebEngine 拉进进程。

顺带修一个静默 bug：原来的实现直接调 `_resource_type(info)`，而这个函数定义在
`downloads.py`、recorder 模块里根本没有——它被外层 `except Exception: pass`
吞掉了，所以开发者模式里的**网络请求一条都没记上**。这里显式导入。
"""
from __future__ import annotations

from PySide6.QtWebEngineCore import QWebEngineUrlRequestInterceptor

from dsh_ui.web.downloads import _resource_type
from dsh_ui.web.recorder import Recorder, redact


class RequestRecorder(QWebEngineUrlRequestInterceptor):
    """把页面发出的请求抄一份给 Recorder。

    注意 `interceptRequest` 每次请求都会被调用一次（含图片、字体、XHR），
    所以首行就是廉价的开关判断，关闭状态下 Python 侧只做一次属性读取。
    """

    def __init__(self, recorder: Recorder, parent=None):
        super().__init__(parent)
        self._rec = recorder

    def interceptRequest(self, info) -> None:                   # noqa: N802
        if not self._rec.net_enabled:
            return
        try:
            u = info.requestUrl()
            if u.scheme().lower() in ("data", "blob", "devtools", "chrome",
                                      "chrome-error"):
                return
            method = bytes(info.requestMethod()).decode("utf-8", "replace")
            self._rec.add_net(method, _resource_type(info), redact(u.toString()))
        except Exception:                                      # noqa: BLE001
            # 观测层出任何问题都不能影响页面本身
            pass
