# -*- coding: utf-8 -*-
"""把启动加载页录成一段 mp4，用来验收动效。

    python tools/splash_demo.py [输出路径]

为什么要有它：加载页的入场、波浪、点击涟漪都是"动起来才看得准"的东西。
真机验收要先退出正在跑的鲸坞（它会挡住同一个单实例），每次改完都这么折腾
一遍很不划算 —— 所以把时间轴**快进渲染**成视频，看视频就行。

时钟是注入进 SplashView 的（see splash.py 的 _clock），所以这里不用真等
六秒：整段渲染通常一两秒跑完，再交给 ffmpeg 合成。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from PySide6.QtCore import QPoint                                  # noqa: E402
from PySide6.QtGui import QImage, QPainter                         # noqa: E402
from PySide6.QtWidgets import QApplication                         # noqa: E402

from dsh_ui import theme as dsh_theme                              # noqa: E402
from dsh_ui.shell.splash import SplashView                         # noqa: E402
from splash_preview import install_cjk_font                        # noqa: E402

#: 主窗口初始尺寸。录成同尺寸，观感与真机一致。
W, H = 1360, 860

#: 视频帧率与真实定时器节拍。真机定时器 16ms 一拍，30fps 一帧约两拍。
FPS = 30
TICK = 1.0 / 60.0

#: 整段时长（秒）。4 秒时会自动出现"已等待 N.N 秒"。
DURATION = 6.0

#: 入场时长，与 MS_ENTRY 一致。
ENTRY = 0.2

#: 点击安排：(时刻秒, x 比例, y 比例)。两次落点错开，等两圈涟漪相交看"碰撞"。
CLICKS = [(1.10, 0.66, 0.40), (2.50, 0.34, 0.58)]


class FakeClock:
    """可拨动的 monotonic。"""

    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def ease_out_cubic(p: float) -> float:
    return 1.0 - (1.0 - p) ** 3


def render(theme: str, out_path: str, fps: int = FPS) -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    install_cjk_font(app)

    clock = FakeClock()
    view = SplashView()
    view.resize(W, H)
    view._anim = True
    view._clock = clock
    view._pal = dsh_theme.palette(theme)
    view._mark_key = None
    view._scene_key = None
    view.set_busy(True)                # 秒表从 clock.t 起算
    view._pal = dsh_theme.palette(theme)

    image = QImage(W, H, QImage.Format.Format_RGB32)
    offset = QPoint(0, 0)
    frames_dir = tempfile.mkdtemp(prefix="splash-frames-")
    total = int(round(DURATION * fps))
    pending = list(CLICKS)

    try:
        for index in range(total):
            now = index / float(fps)
            clock.t = now
            for _ in range(2):         # 一帧两拍，跟真机 16ms 定时器一致
                view._tick()
                clock.t += TICK
            clock.t = now
            view._reveal = (1.0 if now >= ENTRY
                            else ease_out_cubic(now / ENTRY))
            while pending and pending[0][0] <= now:
                _, rx, ry = pending.pop(0)
                view.add_ripple(W * rx, H * ry)
            painter = QPainter(image)
            view.render(painter, offset)
            painter.end()
            image.save(os.path.join(frames_dir, "f%04d.png" % index), "PNG")

        # 编码器按可用性回退：不是每个 ffmpeg 都编进了 libx264（这台机器就没有，
        # 但有 libopenh264）。依次试，用第一个成功的。
        pattern = os.path.join(frames_dir, "f%04d.png")
        for encoder, extra in (("libx264", ["-preset", "medium", "-crf", "20"]),
                               # 深色渐变 + 稀疏光点最容易压出块效应（banding），
                               # 而这种画面本来就没多少细节可换码率 —— 直接给足。
                               ("libopenh264", ["-b:v", "14M"]),
                               ("h264_mf", ["-b:v", "4M"]),
                               ("mpeg4", ["-q:v", "2"])):
            cmd = (["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(fps),
                    "-i", pattern, "-c:v", encoder] + extra +
                   ["-pix_fmt", "yuv420p", "-movflags", "+faststart", out_path])
            done = subprocess.run(cmd, capture_output=True, text=True)
            if done.returncode == 0:
                print("编码器：", encoder)
                break
            # 打一行 ffmpeg 自己的错误：不打印的话"全都不可用"这种结论无法排查
            # （2026-12-08 就栽过一次 —— 实际是输出路径写不进去）。
            last = (done.stderr or "").strip().splitlines()
            print("  %s 不可用：%s" % (encoder, last[-1] if last else "(无输出)"))
        else:
            print("没有可用的 H.264 编码器")
            return 1
        size = os.path.getsize(out_path) / 1024.0 / 1024.0
        print("已生成 %s（%.1f 秒，%.1f MB，%d 帧）" % (out_path, DURATION, size, total))
        return 0
    finally:
        shutil.rmtree(frames_dir, ignore_errors=True)


def main() -> int:
    argv = [a for a in sys.argv[1:] if not a.startswith("-")]
    theme = "dark"
    if "--light" in sys.argv:
        theme = "light"
    out = argv[0] if argv else os.path.join(ROOT, "dsh-splash-demo.mp4")
    return render(theme, out)


if __name__ == "__main__":
    sys.exit(main())
