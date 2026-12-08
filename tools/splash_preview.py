# -*- coding: utf-8 -*-
"""把启动加载页渲染成一张对照图，并跑一遍行为/耗时自检。

    python tools/splash_preview.py            # 出对照图
    python tools/splash_preview.py --check    # 只跑自检

为什么要有它：入场、波浪、涟漪这类东西没法在无头测试里"断言"，只能真的
画出来看。这个脚本按**真实窗口尺寸**渲染几个关键帧，再缩一半拼成一张图：
既能看观感，也能看比例对不对。

2026-12-08：offscreen 平台的字体库是空的（QFontDatabase.families() 返回 0），
不手动挂中文字体，所有文字都会画成方框。
"""
from __future__ import annotations

import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPoint, QRectF, Qt                # noqa: E402
from PySide6.QtGui import (QColor, QFont, QFontDatabase,      # noqa: E402
                           QImage, QPainter)
from PySide6.QtWidgets import QApplication                   # noqa: E402

from dsh_ui import theme as dsh_theme                        # noqa: E402
from dsh_ui.shell.splash import SplashView                   # noqa: E402

#: 主窗口的初始尺寸（dsh_gui_qt.py 里 resize(1360, 860)）。按它渲染才看得出比例。
REAL_W, REAL_H = 1360, 860
PANEL_W, PANEL_H = REAL_W // 2, REAL_H // 2
GAP = 16
LABEL_H = 26

#: 每个面板：(说明, reveal, 已等待秒数, 是否在等待, 波浪相位, 涟漪列表)
#: 涟漪 = [(x, y, 已存在毫秒)]。相位 0.0 时波峰正好压在画面中央的内容上。
FRAMES = [
    ("入场 0.0", 0.0, 0.0, True, 0.00, []),
    ("入场 0.45", 0.45, 0.0, True, 0.00, []),
    ("等待 7.4s", 1.0, 7.4, True, 0.20, []),
    ("单击涟漪（一圈）", 1.0, 7.4, True, 0.20, [(680.0, 430.0, 300.0)]),
    ("点击涟漪 ×2（相交=碰撞）", 1.0, 7.4, True, 0.20,
     [(380.0, 430.0, 360.0), (980.0, 430.0, 360.0)]),
]

_CJK_CANDIDATES = (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc",
                   r"C:\Windows\Fonts\simhei.ttf")


def install_cjk_font(app: QApplication) -> str:
    for path in _CJK_CANDIDATES:
        if not os.path.isfile(path):
            continue
        fid = QFontDatabase.addApplicationFont(path)
        if fid < 0:
            continue
        families = QFontDatabase.applicationFontFamilies(fid)
        if families:
            app.setFont(QFont(families[0], 13))
            return families[0]
    print("警告：没找到可用的中文字体，文字会显示成方框")
    return ""


def render(theme: str, reveal: float, elapsed: float, busy: bool,
           flow: float = 0.0, ripples=()) -> QImage:
    import time as _time
    view = SplashView()
    view.resize(REAL_W, REAL_H)
    view._pal = dsh_theme.palette(theme)
    view._mark_key = None              # 主题换了，图标缓存作废
    view._reveal = reveal
    if busy:
        view._busy = True              # 直接摆状态：不启动定时器，抓一帧就够
        view._flow = flow
        if elapsed * 1000.0 >= 4000.0:
            view._caption = "已等待 %.1f 秒" % elapsed
        now = _time.monotonic()
        view._ripples = [(x, y, now - age / 1000.0) for x, y, age in ripples]
    return view.grab().toImage().scaled(
        PANEL_W, PANEL_H, Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation)


def check() -> int:
    """运行时自检：行为 + 单帧耗时。

    波浪要重绘整窗，所以"一帧多少钱"是这个设计能不能成立的前提。这里量
    60 帧取最小平均值，超过 6ms 就说明这套背景在这个尺寸上不划算。
    """
    import time as _time
    from dsh_ui.shell import splash as dsh_splash

    app = QApplication.instance() or QApplication(sys.argv[:1])
    install_cjk_font(app)
    view = dsh_splash.SplashView()
    view.resize(REAL_W, REAL_H)
    fails = []

    def expect(cond: bool, what: str) -> None:
        print(("  OK   " if cond else "  FAIL ") + what)
        if not cond:
            fails.append(what)

    expect(dsh_splash.SplashView()._stage == "", "加载页默认不说话（不再写「正在启动」）")
    expect(not hasattr(dsh_splash, "TRACK_W"), "没有横向进度条组件了")

    view.set_busy(True)
    t0 = view._t0
    expect(view._motion.isActive(), "busy=True 启动定时器")
    view.set_busy(True)
    expect(view._t0 == t0, "重复 busy=True 不重置秒表")
    expect(view._motion.interval() == dsh_splash.MS_TICK,
           "定时器恒为 16ms（关动效时也不降，否则波浪会一秒一跳）")

    view._t0 = _time.monotonic() - 1.2
    view._tick()
    expect(view._caption == "", "1.2 秒时不显示计时（< 4 秒）")
    view._t0 = _time.monotonic() - 7.4
    view._tick()
    expect(view._caption.startswith("已等待 7.4"), "7.4 秒时显示一位小数的计时")

    view.set_stage("启动失败")
    expect(view._stage == "启动失败", "有意义的状态行仍能显示")

    view.add_ripple(400.0, 400.0)
    expect(len(view._ripples) == 1, "点击落下涟漪")
    for i in range(dsh_splash.RIPPLE_MAX + 2):
        view.add_ripple(100.0 + i, 100.0)
    expect(len(view._ripples) == dsh_splash.RIPPLE_MAX, "涟漪数量有上限")

    view.set_busy(False)
    expect(not view._motion.isActive(), "busy=False 停定时器")
    expect(not view._ripples, "busy=False 清掉涟漪")
    expect(view._backdrop.isNull() and not view._tiles, "busy=False 释放背景缓存")
    view.add_ripple(10.0, 10.0)
    expect(not view._ripples, "不在等待时点击不落涟漪")

    view._anim = True
    view.set_busy(True)
    view._flow = 0.35
    image = QImage(REAL_W, REAL_H, QImage.Format.Format_ARGB32_Premultiplied)
    offset = QPoint(0, 0)

    def paint_into(index: int = 0, ripples=()) -> None:
        import time as _time
        view._flow = (index / 60.0) % 1.0
        now = _time.monotonic()
        view._ripples = [(x, y, now - age / 1000.0) for x, y, age in ripples]
        painter = QPainter(image)
        view.render(painter, offset)
        painter.end()

    paint_into(0)
    still = bytes(image.constBits())
    paint_into(30)
    expect(bytes(image.constBits()) != still, "波浪确实在动（不同相位画面不同）")
    paint_into(0)
    wave_only = bytes(image.constBits())
    paint_into(0, [(300.0, 300.0, 400.0)])
    expect(bytes(image.constBits()) != wave_only, "涟漪确实画出来了")

    best = 1e9
    for _ in range(3):
        begin = _time.perf_counter()
        for i in range(60):
            paint_into(i, [(300.0, 300.0, 400.0), (900.0, 600.0, 300.0)])
        best = min(best, (_time.perf_counter() - begin) / 60.0 * 1000.0)
    print("  单帧 %.2f ms（%dx%d，波浪 + 两圈涟漪）" % (best, REAL_W, REAL_H))
    expect(best < 6.0, "单帧耗时 < 6ms（30fps 时约占单核 18%）")

    print("结论：", "通过" if not fails else "失败 %d 项" % len(fails))
    return 0 if not fails else 1


def main() -> int:
    if "--check" in sys.argv:
        return check()

    # 默认写到系统临时目录：仓库里不留产物（build/ 还可能被打包进程占着）。
    out = (sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-")
           else os.path.join(tempfile.gettempdir(), "dsh-splash-preview.png"))
    app = QApplication.instance() or QApplication(sys.argv[:1])
    family = install_cjk_font(app)
    print("中文字体：", family or "(无)")

    cols = len(FRAMES)
    width = cols * PANEL_W + (cols + 1) * GAP
    height = 2 * (PANEL_H + LABEL_H + GAP) + GAP
    canvas = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    canvas.fill(QColor("#3a3a3e"))

    p = QPainter(canvas)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    label_font = QFont()
    label_font.setPixelSize(13)
    theme_names = {"dark": "深色", "light": "浅色"}
    for row, theme in enumerate(("dark", "light")):
        for col, frame in enumerate(FRAMES):
            title, reveal, elapsed, busy, flow, ripples = frame
            x = GAP + col * (PANEL_W + GAP)
            y = GAP + row * (PANEL_H + LABEL_H + GAP)
            p.drawImage(x, y, render(theme, reveal, elapsed, busy, flow, ripples))
            p.setFont(label_font)
            p.setPen(QColor("#e8e8ea"))
            p.drawText(QRectF(x, y + PANEL_H, PANEL_W, LABEL_H),
                       int(Qt.AlignmentFlag.AlignHCenter.value
                           | Qt.AlignmentFlag.AlignVCenter.value),
                       "%s · %s" % (theme_names[theme], title))
    p.end()

    folder = os.path.dirname(out)
    if folder:
        os.makedirs(folder, exist_ok=True)
    ok = canvas.save(out)
    print("保存", out, "成功" if ok else "失败")
    del app
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
