# -*- coding: utf-8 -*-
"""任务提示：只读旁路 + 右下角轻提示。

DSH 没有对外任务接口，但"一轮结束"会作为会话事件落到磁盘（见
`dsh_host.sessionwatch` 的模块说明）。这里把它接成两条用户可见的东西：

  1. 右下角的轻提示（`dsh_ui.shell.toast`）；
  2. 可选的任务栏闪烁。

节奏是**自适应**的：有一轮在跑就 2.5 秒看一次，空闲 8 秒看一次。
每次只做一次 stat + 少量增量解压（实测空闲 0.41 ms，见 docs）。

红线：
  · 远程会话不读盘（那是另一台机器的磁盘），直接暂停；
  · 只在用户点了开关、且确实发生事件时提示，不做任何"猜你要什么"的打扰；
  · 文案只说发生了什么（"任务完成 / 用时 2 分"），不带 DSH 的路径、文件名、
    事件名——界面层不得出现 DSH 私有信息（项目硬约束）。
"""
from __future__ import annotations

import os

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from dsh_host import config, sessionwatch
from dsh_host.logutil import host_log
from dsh_ui.prelude import ASSET_DIR
from dsh_ui.shell import toast as dsh_toast

#: 有一轮在跑时的采样间隔（毫秒）。2.5 秒足够"看起来是实时的"。
POLL_ACTIVE_MS = 2500
#: 空闲时的采样间隔（毫秒）。只剩一次 stat 的成本。
POLL_IDLE_MS = 8000

#: 一轮结束的原因 → (标题, 图标色调)。界面只说这三档。
_REASON_UI = {
    "completed": ("任务完成", "ok"),
    "failed": ("任务中断", "bad"),
    "cancelled": ("任务已取消", "warn"),
}


def _duration_text(seconds: float) -> str:
    """把秒数说成人话。超过一小时才带小时。"""
    total = int(max(0.0, seconds))
    if total >= 3600:
        return "用时 %d 小时 %d 分" % (total // 3600, (total % 3600) // 60)
    if total >= 60:
        return "用时 %d 分 %d 秒" % (total // 60, total % 60)
    return "用时 %d 秒" % total


class ActivityMixin:

    def _start_activity(self) -> None:
        """起一个只读的会话跟随器（幂等）。"""
        if getattr(self, "_activity", None) is not None:
            return
        self._activity = sessionwatch.SessionWatcher()
        self._toasts = dsh_toast.ToastHost(anchor_widget=self,
                                           on_click=self._show_main_or_browser)
        #: 是否因为远程会话而暂停。切回本地时要重置基线，
        #: 免得把暂停期间积累的旧事件一次补成一堆提示。
        self._activity_paused_at = False
        timer = QTimer(self)
        timer.setInterval(POLL_IDLE_MS)
        timer.timeout.connect(self._activity_tick)
        timer.start()
        self._activity_timer = timer
        if not self._activity.available:
            host_log("任务提示：本地会话目录不可读或缺少 zstandard，功能降级为不提示")

    def _stop_activity(self) -> None:
        timer = getattr(self, "_activity_timer", None)
        if timer is not None:
            timer.stop()
            timer.deleteLater()
            self._activity_timer = None
        toasts = getattr(self, "_toasts", None)
        if toasts is not None:
            toasts.dismiss_all()
            self._toasts = None
        activity = getattr(self, "_activity", None)
        if activity is not None:
            activity.reset()
            self._activity = None

    def _activity_paused(self) -> bool:
        """远程会话不读盘：那是另一台机器的磁盘，壳只跟得住本机这份。"""
        handle = getattr(self, "handle", None)
        return bool(handle is not None and getattr(handle, "remote", ""))

    def _activity_tick(self) -> None:
        activity = getattr(self, "_activity", None)
        if activity is None:
            return
        if self._activity_paused():
            self._activity_paused_at = True
            return
        if getattr(self, "_activity_paused_at", False):
            # 从远程切回本地：重新建基线，不补发暂停期间的旧事件
            activity.reset()
            self._activity_paused_at = False
        events = activity.poll()
        for event in events:
            try:
                self._on_activity_event(event)
            except Exception as e:                           # noqa: BLE001
                host_log("任务提示：处理事件失败 %s: %s" % (type(e).__name__, e))
        # 自适应节奏：在跑就勤快一点，空闲就慢下来
        want = POLL_ACTIVE_MS if (events or activity.is_running()) else POLL_IDLE_MS
        timer = getattr(self, "_activity_timer", None)
        if timer is not None and timer.interval() != want:
            timer.setInterval(want)

    def _on_activity_event(self, event: dict) -> None:
        kind = event.get("kind")
        if kind == "job_settled":
            if not bool(config.get("notify_task_jobs")):
                return
            self._notify("后台作业结束", "", "info")
            return
        if kind != "turn_end":
            return
        if not bool(config.get("notify_task_done", True)):
            return
        # 人就在鲸坞里看着，再弹一张卡是噪音
        if bool(config.get("notify_only_unfocused", True)) and self.isActiveWindow():
            return
        title, tone = _REASON_UI.get(event.get("reason", ""),
                                      _REASON_UI["completed"])
        detail = ""
        if bool(config.get("notify_show_duration", True)):
            detail = _duration_text(float(event.get("seconds") or 0.0))
        self._notify(title, detail, tone)
        host_log("任务提示：%s %s" % (title, detail))

    def _play_sound(self) -> None:
        """提示音通道（默认关闭）。

        音色**尚未确定**（老大 2026-12-11：音频后续定，或改用 whale 插件的音效），
        所以这里只把"能响"的路修通：声音文件放 `assets/sound/done.wav`，
        想换音色就换这一个文件，代码不动。

        用标准库 `winsound` 而不是 QtMultimedia：后者会把 Qt6Multimedia 及其
        后端 DLL 带进 onefile（几十 MB），为了"叮"一声不值当。
        """
        if not bool(config.get("notify_sound", False)):
            return
        try:
            import winsound
        except Exception:                                    # noqa: BLE001
            return                              # 非 Windows 或环境异常：静默跳过
        path = str(config.get("notify_sound_file") or "").strip()
        if not path:
            # 默认音色取自本机 whale 插件的 task-end 音效（PCM 16-bit 48kHz，
            # winsound 直接可播）。换音色只需换这一个文件或改 notify_sound_file。
            path = os.path.join(ASSET_DIR, "task-end.wav")
        if not os.path.isfile(path):
            return                              # 还没配音色：不出声，也不报错
        try:
            winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)
        except Exception as e:                               # noqa: BLE001
            host_log("任务提示：播放提示音失败 %s: %s" % (type(e).__name__, e))

    def _notify(self, title: str, detail: str, tone: str) -> None:
        toasts = getattr(self, "_toasts", None)
        if toasts is None:
            return
        try:
            toasts.set_duration(int(config.get("toast_duration_ms", 6000)))
        except (TypeError, ValueError):
            toasts.set_duration(dsh_toast.DEFAULT_DURATION_MS)
        toasts.show_toast(title, detail, tone)
        self._play_sound()
        if bool(config.get("notify_flash_taskbar", True)):
            # 只在窗口非前台时闪；窗口本来就在前面时 Qt 自己会忽略
            QApplication.alert(self, 0)
