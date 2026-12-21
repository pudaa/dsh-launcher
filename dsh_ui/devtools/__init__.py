# -*- coding: utf-8 -*-
"""开发者模式。

2026-11-13 起这里是唯一入口。根目录的 `dsh_devtools.py` 已并入本文件。

实现分在 `dsh_ui/web/` 与 `dsh_ui/devtools/window.py`：
    web/recorder.py     控制台与网络事件缓冲
    web/page.py         页面子类、弹层补帧、外链与剪贴板/麦克风权限策略
    web/downloads.py    下载拦截与落盘
    devtools/window.py  日志台与 DevTools 宿主
"""
from __future__ import annotations

# 实现模块**按需导入**（2026-12-09）。
#
# 这里原本是 `from dsh_ui.web.* import *`：只要有人 import 本模块，整个进程就
# 会把 Qt6WebEngineCore.dll 映射进来（实测 196 MB 镜像提交、44 MB 常驻）。
# 而"仅后台启动"（start_mode=background）根本不建网页，这笔钱不该付。
#
# 对外名字一个不少：`dsh_devtools.ShellPage` / `DownloadManager` / `Recorder`
# / `InspectorWindow` / `_as_json` …… 照旧能取到，只是第一次取用时才导入。
# `dsh_gui_qt.py` 与四个自测脚本都以 `dsh_devtools.xxx` 的形式取名字，所以
# 这条兼容层必须留着。
# 轻量件（不碰 WebEngine）随模块导入：主窗口构造时就要 Recorder 与
# PopupRepaintGuard，它们只依赖 QtCore/QtWidgets，没有引擎开销。
from dsh_ui.web.popup import *            # noqa: F401,F403
from dsh_ui.web.recorder import *         # noqa: F401,F403
from dsh_ui.web.recorder import _as_json  # noqa: F401  (import * 不带下划线名)

_LAZY_MODULES = (
    "dsh_ui.web.page",
    "dsh_ui.web.downloads",
    "dsh_ui.web.interceptor",
    "dsh_ui.devtools.window",
)


def __getattr__(name):
    """按模块顺序解析名字（PEP 562），命中后缓存，后续取用不再走这里。"""
    if name.startswith("__"):
        raise AttributeError(name)
    import importlib
    for mod_name in _LAZY_MODULES:
        mod = importlib.import_module(mod_name)
        if hasattr(mod, name):
            value = getattr(mod, name)
            globals()[name] = value
            return value
    raise AttributeError("module %r has no attribute %r" % (__name__, name))

import ast as _ast                  # noqa: F401  自测里要用
import os as _os                    # noqa: F401

def selftest_checks() -> list:
    """纯逻辑断言（不构造 WebEngine）。挂在 GUI 自测的两条分支上。"""
    # 实现模块按需导入（见文件头的 _LAZY_MODULES）。这里搬的正是原来模块级
    # 星号导入带来的那一批名字——不仅有 ShellPage/DownloadManager，也包括
    # os/deque/QUrl 这类顺带进来的；少搬一个，下面的断言就会 NameError。
    # 只有自测（CI 与手工体检）会走到这里，正常启动不碰。
    import dsh_ui.devtools.window as _win_mod
    import dsh_ui.web.downloads as _dl_mod
    import dsh_ui.web.interceptor as _itc_mod
    import dsh_ui.web.page as _page_mod
    import dsh_ui.web.recorder as _rec_mod
    for _m in (_rec_mod, _page_mod, _dl_mod, _itc_mod, _win_mod):
        for _n, _v in vars(_m).items():
            if not _n.startswith("_"):
                globals()[_n] = _v
    globals()["_as_json"] = _rec_mod._as_json

    failures: list[str] = []

    def check(name: str, ok: bool, extra: str = "") -> None:
        print("  [%s] %s%s" % ("OK  " if ok else "FAIL", name,
                               ("  " + extra) if extra else ""))
        if not ok:
            failures.append(name)

    base = "http://127.0.0.1:3080/?token=abc"
    cases = [
        ("同源根路径留在内核", "http://127.0.0.1:3080/?token=abc", "internal"),
        ("同源子路径留在内核", "http://127.0.0.1:3080/chat/1", "internal"),
        ("异源交给系统浏览器", "https://platform.deepseek.com/usage", "external"),
        ("同主机不同端口的链接也不留在内核", "http://127.0.0.1:3081/x", "external"),
        ("localhost 与 127.0.0.1 不是同源", "http://localhost:3080/x", "external"),
        ("mailto 交系统处理", "mailto:a@b.c", "external"),
        ("javascript: 不能在外部处理", "javascript:void(0)", "internal"),
        ("空地址忽略", "", "ignore"),
    ]
    bad = []
    for name, url, expect in cases:
        got = nav_disposition(url, base)
        if got != expect:
            bad.append("%s→%s(应 %s)" % (name, got, expect))
    check("外链出口策略（同源留内 / 异源外跳）", not bad, "、".join(bad))

    check("基址未知时不擅自外跳",
          nav_disposition("http://127.0.0.1:3080/x", "") == "internal")

    # --- 页面权限只给我方同源页面（2026-10-20 剪贴板 / 2026-12-19 麦克风）---
    # 不授权时 writeText 会以 NotAllowedError 结束，而 DSH 的复制助手
    # 拿到异常直接 return false（不回退 execCommand），表现就是"点了没反应"。
    clip_cases = [
        ("同源放行", "http://127.0.0.1:3080/", "http://127.0.0.1:3080/?token=t", True),
        ("换端口不放行", "http://127.0.0.1:3081/", "http://127.0.0.1:3080/", False),
        ("换协议不放行", "https://127.0.0.1:3080/", "http://127.0.0.1:3080/", False),
        ("异源不放行", "https://platform.deepseek.com/", "http://127.0.0.1:3080/", False),
        ("localhost 与 127.0.0.1 不同源", "http://localhost:3080/",
         "http://127.0.0.1:3080/", False),
        ("基址未知时只给 loopback", "http://127.0.0.1:3080/", "", True),
        ("基址未知时不信任异源", "https://evil.example/", "", False),
    ]
    bad = []
    for name, origin, b, expect in clip_cases:
        got = clipboard_origin_allowed(origin, b)
        if got != expect:
            bad.append("%s→%s(应 %s)" % (name, got, expect))
    check("剪贴板权限只给同源页面", not bad, "、".join(bad))
    check("剪贴板权限覆盖 writeText 对应的 Feature",
          QWebEnginePage.Feature.ClipboardReadWrite in CLIPBOARD_FEATURES)

    # 官方语音输入插件的 getUserMedia 走 MediaAudioCapture（2026-12-19）：
    # 被拒绝时 Chromium 抛的是 AbortError: Invalid state，界面只显示
    # 「语音识别失败：Invalid state」。放行判据必须比剪贴板更严：基址未知也不给。
    mic_cases = [
        ("同源放行", "http://127.0.0.1:3080/", "http://127.0.0.1:3080/?token=t", True),
        ("换端口不放行", "http://127.0.0.1:3081/", "http://127.0.0.1:3080/", False),
        ("换协议不放行", "https://127.0.0.1:3080/", "http://127.0.0.1:3080/", False),
        ("异源不放行", "https://evil.example/", "http://127.0.0.1:3080/", False),
        ("localhost 与 127.0.0.1 不同源", "http://localhost:3080/",
         "http://127.0.0.1:3080/", False),
        ("基址未知不放行", "http://127.0.0.1:3080/", "", False),
        ("空来源不放行", "", "http://127.0.0.1:3080/", False),
    ]
    bad = []
    for name, origin, b, expect in mic_cases:
        got = microphone_origin_allowed(origin, b)
        if got != expect:
            bad.append("%s→%s(应 %s)" % (name, got, expect))
    check("麦克风权限只给已知同源页面（基址未知也不放行）", not bad, "、".join(bad))
    check("麦克风权限覆盖 MediaAudioCapture",
          QWebEnginePage.Feature.MediaAudioCapture in MICROPHONE_FEATURES)
    check("麦克风白名单不含视频采集",
          QWebEnginePage.Feature.MediaVideoCapture not in MICROPHONE_FEATURES
          and QWebEnginePage.Feature.MediaAudioVideoCapture not in MICROPHONE_FEATURES)

    # 真调一遍权限处理器（用桩替掉 QWebEnginePage 的部分，不建 WebEngine）
    captured = []
    denied_logs = []

    class _StubPage:
        def __init__(self, base_url):
            self._b = base_url

        def _base(self):
            return self._b

        def setFeaturePermission(self, origin, feature, policy):  # noqa: N802
            captured.append((origin.toString(), feature, policy))

        def _shell_log(self, msg):
            denied_logs.append(msg)

    grant = QWebEnginePage.PermissionPolicy.PermissionGrantedByUser
    deny = QWebEnginePage.PermissionPolicy.PermissionDeniedByUser
    Feature = QWebEnginePage.Feature

    def _perm(base_url, origin, feature):
        stub = _StubPage(base_url)
        captured.clear()
        ShellPage._on_feature_permission(stub, QUrl(origin), feature)
        return captured[-1][2] if captured else None

    got = [
        _perm(base, "http://127.0.0.1:3080/", Feature.ClipboardReadWrite),
        _perm(base, "https://evil.example/", Feature.ClipboardReadWrite),
        _perm(base, "http://127.0.0.1:3080/", Feature.Geolocation),
        _perm(base, "http://127.0.0.1:3080/", Feature.MediaAudioCapture),
        _perm(base, "http://127.0.0.1:3081/", Feature.MediaAudioCapture),
        _perm("", "http://127.0.0.1:3080/", Feature.MediaAudioCapture),
        _perm(base, "http://127.0.0.1:3080/", Feature.MediaVideoCapture),
    ]
    check("权限处理器：同源剪贴板与麦克风放行；异源、未知基址、端口不同与其它权限拒绝",
          got == [grant, deny, deny, grant, deny, deny, deny],
          "、".join(str(p).rsplit(".", 1)[-1] for p in got))
    check("权限被拒时留痕，授权麦克风不写拒绝日志",
          len(denied_logs) == 5 and all("权限被拒绝" in m for m in denied_logs),
          "拒绝日志 %d 条" % len(denied_logs))

    # 令牌打码：日志里不能出现明文 token
    r = redact(base)
    check("日志里令牌被打码", "abc" not in r and "token=***" in r, r)
    check("打码不影响其它参数",
          redact("http://h/p?token=x&a=1") == "http://h/p?token=***&a=1")

    # 记录器是跨线程的，必须能安全并发写
    rec = Recorder()
    def worker(n: int) -> None:
        for i in range(50):
            rec.add_console("log", "t%d-%d" % (n, i), i, "x.js")
            rec.add_net("GET", "xhr", "http://h/%d/%d" % (n, i))
    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    c, n = rec.counts()
    check("记录器并发写入不丢条目", c == 200 and n == 200, "%d / %d" % (c, n))
    seqs = [e.seq for e in rec.since_console(0)]
    check("序号严格递增且不重复", all(b > a for a, b in zip(seqs, seqs[1:])),
          "%d 条" % len(seqs))
    # 序号在两类记录间共享（都从同一个计数器取），所以"新条目"要按实际
    # 序号切，不能按条数推。
    check("增量读取只返回新条目",
          len(rec.since_console(seqs[149])) == 50,
          str(len(rec.since_console(seqs[149]))))

    # --- 2026-10-19 线上故障的回归断言 ---
    # 当时误以为 QWebEngineNewWindowRequest 有 accept()/reject()，调用直接抛
    # AttributeError，而它发生在"交给系统浏览器"之前 —— 表现就是点了没反应。
    from PySide6.QtWebEngineCore import QWebEngineNewWindowRequest
    check("新窗口请求只有 openIn，没有 accept/reject",
          hasattr(QWebEngineNewWindowRequest, "openIn")
          and not hasattr(QWebEngineNewWindowRequest, "reject")
          and not hasattr(QWebEngineNewWindowRequest, "accept"))
    # 直接看字节码里有没有把 reject/accept 当成属性去取——比 grep 源码可靠
    # （源码里出现这几个字可能只是注释在讲这段历史）。
    import dis as _dis
    touched = {ins.argval for ins in _dis.get_instructions(ShellPage._on_new_window)
               if ins.opname in ("LOAD_ATTR", "LOAD_METHOD", "LOAD_GLOBAL")}
    check("_on_new_window 不调用 accept/reject",
          "reject" not in touched and "accept" not in touched,
          "、".join(sorted(map(str, touched & {"reject", "accept"}))))

    # --- 2026-10-21「长任务后页面变空白」的页面监护 ---
    # 阈值与限流是这段逻辑仅有的可错点：太灵敏会在渲染进程忙时误重载
    # （打断用户正在跑的对话），太迟钝等于没有。
    class _WatchdogStub:
        def __init__(self):
            self._reload_requests = deque()
            self._hb_blank = 0
            self._loaded_ok = True
            self.recoveries = 0
            self.escalations = 0
            self.logs = []

        def _may_recover(self, why):
            return ShellPage._may_recover(self, why)

        def _shell_log(self, msg):
            self.logs.append(msg)

        def _notify(self, msg):
            pass

        def _recover_page(self, force_base=False):
            self.recoveries += 1

        def _escalate_to_host(self, why):
            self.escalations += 1
            self.logs.append("escalate:" + why)

    wd = _WatchdogStub()
    ShellPage._hb_done(wd, 0)
    ShellPage._hb_done(wd, 0)
    early = wd.recoveries
    ShellPage._hb_done(wd, 0)
    one = wd.recoveries
    ShellPage._hb_done(wd, 9)          # 页面有内容 → 计数归零
    reset = wd._hb_blank == 0
    for _ in range(3):                 # 再连续 3 次空 → 第 2 次恢复
        ShellPage._hb_done(wd, 0)
    two = wd.recoveries
    for _ in range(3):                 # 第 3 次
        ShellPage._hb_done(wd, 0)
    three = wd.recoveries
    for _ in range(9):                 # 继续崩：120s 内已到 3 次，此后必须停手
        ShellPage._hb_done(wd, 0)
    check("白屏要连续 3 次才判（两次空不动）", early == 0, str(early))
    check("第三次连续为空触发恢复", one == 1, str(one))
    check("页面正常后计数归零", reset)
    check("120 秒内最多恢复 3 次",
          two == 2 and three == 3 and wd.recoveries == 3,
          "%d / %d / %d" % (two, three, wd.recoveries))
    check("超出上限时写清原因", any("次数过多" in m for m in wd.logs))
    # 2026-10-24：自动恢复用尽不能就此停手——升级为「重建 Web 视图」，
    # 那是唯一能治"合成表面丢失"的手段（宿主自己会限流）。
    check("恢复次数用尽后升级为重建视图", wd.escalations >= 1,
          "%d 次" % wd.escalations)

    # --- 2026-10-21「点下载 session 没反应」---
    # QtWebEngine 对没人接的 `downloadRequested` **静默取消**，而前端
    # `a.download` 的 click 早已同步返回 —— "没反应"是唯一症状。
    # 这里钉三件事：名字要洗、取消要显式 cancel、完成后要告诉用户存哪。
    check("下载文件名清洗（非法字符 / 设备名 / 空名）",
          browser_safe_filename("a/b:c*?.zip") == "a_b_c__.zip"
          and browser_safe_filename("CON.txt").startswith("_")
          and browser_safe_filename("") == "download.bin")

    import tempfile as _tf
    _dl_dir = _tf.mkdtemp(prefix="dl-selftest-")
    open(os.path.join(_dl_dir, "x.zip"), "w", encoding="utf-8").close()
    check("同名下载不静默覆盖",
          unique_download_path(_dl_dir, "x.zip").endswith("x (1).zip"),
          os.path.basename(unique_download_path(_dl_dir, "x.zip")))

    class _Sig:
        def __init__(self):
            self.fn = None

        def connect(self, fn):
            self.fn = fn

        def emit(self, *a):
            if self.fn is not None:
                self.fn(*a)

    class _FakeProfile:
        def __init__(self):
            self.downloadRequested = _Sig()

    class _FakeReq:
        def __init__(self, name="dsh-session-abc.zip"):
            self.name = name
            self.dir = ""
            self.fname = ""
            self.accepted = False
            self.cancelled = False
            self.stateChanged = _Sig()

        def downloadFileName(self):
            return self.name

        def suggestedFileName(self):
            return self.name

        def setDownloadDirectory(self, d):
            self.dir = d

        def setDownloadFileName(self, n):
            self.fname = n

        def accept(self):
            self.accepted = True

        def cancel(self):
            self.cancelled = True

        def interruptReason(self):
            return (QWebEngineDownloadRequest.DownloadInterruptReason
                    .FileAccessDenied)

    S = QWebEngineDownloadRequest.DownloadState
    target = os.path.join(_dl_dir, "saved.zip")
    prof = _FakeProfile()
    notes: list[str] = []
    DownloadManager(prof, choose_path=lambda _n: target,
                    notify=notes.append, log=lambda _s: None)
    r1 = _FakeReq()
    prof.downloadRequested.emit(r1)
    check("下载请求被接受并落到所选目录",
          r1.accepted and not r1.cancelled
          and os.path.normcase(r1.dir) == os.path.normcase(_dl_dir)
          and r1.fname == "saved.zip",
          "%s / %s" % (r1.dir, r1.fname))
    check("开始下载时有反馈", any("正在下载" in n for n in notes))
    r1.stateChanged.emit(S.DownloadCompleted)
    check("下载完成后告知保存位置", any("已保存到" in n for n in notes),
          notes[-1] if notes else "")

    prof2 = _FakeProfile()
    r2 = _FakeReq()
    DownloadManager(prof2, choose_path=lambda _n: "", notify=notes.append,
                    log=lambda _s: None)
    prof2.downloadRequested.emit(r2)
    check("用户取消时显式 cancel（不留悬空请求）",
          r2.cancelled and not r2.accepted)

    prof3 = _FakeProfile()
    r3 = _FakeReq()
    notes3: list[str] = []
    DownloadManager(prof3, choose_path=lambda _n: os.path.join(_dl_dir, "f3.zip"),
                    notify=notes3.append, log=lambda _s: None)
    prof3.downloadRequested.emit(r3)
    r3.stateChanged.emit(S.DownloadInterrupted)
    check("下载中断会告知原因", any("未完成" in n for n in notes3),
          notes3[-1] if notes3 else "")

    # --- 2026-11-29 PDF/Word 预览：内嵌 Chromium 140 缺 Map 的 upsert 方法 ---
    # DSH 的 pdfjs-dist 6 用 `Map.prototype.getOrInsertComputed` 缓存方法
    # Promise；缺了它，预览只剩"无法显示 PDF：... is not a function"。
    # 这里钉两件事：垫片自己的注入配置，以及主窗口真的把它挂上了 profile。
    from dsh_ui.web import compat as _compat
    from PySide6.QtWebEngineCore import QWebEngineScript as _Script

    class _ShimScripts:
        def __init__(self):
            self.items = []

        def find(self, name):
            for item in self.items:
                if item.name() == name:
                    return item
            return None

        def insert(self, script):
            self.items.append(script)

    class _ShimProfile:
        def __init__(self):
            self._scripts = _ShimScripts()

        def scripts(self):
            return self._scripts

    shim_profile = _ShimProfile()
    shim_first = _compat.install(shim_profile)
    shim_second = _compat.install(shim_profile)
    shim_scripts = shim_profile._scripts.items
    check('兼容垫片幂等（同 profile 只装一次）',
          shim_first and not shim_second and len(shim_scripts) == 1)
    if shim_scripts:
        script = shim_scripts[0]
        check('垫片在文档创建时、主世界、含子框架注入',
              script.injectionPoint() == _Script.InjectionPoint.DocumentCreation
              and script.worldId() == _Script.ScriptWorldId.MainWorld
              and script.runsOnSubFrames())
        check('垫片补齐 Map/WeakMap 的 upsert 方法',
              'getOrInsertComputed' in script.sourceCode()
              and 'getOrInsert' in script.sourceCode())
        # 2026-12-21：pdf.js 6 还依赖 Math.sumPrecise 构造 TrueType 字体表，
        # 缺了它中文预览会回退字体、半对半乱。见 dsh_ui/web/compat.py 模块说明。
        check('垫片补齐 Math.sumPrecise（pdf.js 字体表构建）',
              'sumPrecise' in script.sourceCode())
    # 垫片写得再好，没挂到 profile 上也是零：直接看 `_ensure_webview` 的语法树。
    view_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        'shell', 'view.py')
    wired = False
    try:
        with open(view_path, encoding='utf-8') as fh:
            view_tree = _ast.parse(fh.read())
        for node in _ast.walk(view_tree):
            if not (isinstance(node, _ast.FunctionDef)
                    and node.name == '_ensure_webview'):
                continue
            for call in _ast.walk(node):
                if (isinstance(call, _ast.Call)
                        and isinstance(call.func, _ast.Attribute)
                        and call.func.attr == 'install'
                        and isinstance(call.func.value, _ast.Name)
                        and call.func.value.id == 'dsh_web_compat'):
                    wired = True
    except OSError as exc:
        check('主窗口 profile 真的安装了垫片', False, str(exc))
    else:
        check('主窗口 profile 真的安装了垫片', wired)

    # --- 2026-12-07 托盘：只重启后台服务 / 释放网页内存 ---
    # 两个动作都是"壳不该跟着重启"的场景：插件更新只要 node 重启，
    # 而改用系统浏览器时本机 WebEngine 是纯重复占用。
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    def _src(name):
        with open(os.path.join(here, 'shell', name), encoding='utf-8') as fh:
            return fh.read()
    tray_src = _src('tray.py')
    view_src = _src('view.py')
    svc_src = _src('service.py')
    try:
        with open(os.path.join(here, 'panel', 'pages.py'), encoding='utf-8') as fh:
            pages_src = fh.read()
    except OSError:
        pages_src = ''
    check('托盘提供「重启后台服务」', 'act_restart_service' in tray_src
          and '_restart_service' in tray_src)
    check('托盘提供「释放/重新载入网页」', 'act_webview_mem' in tray_src
          and '_toggle_webview_memory' in tray_src)
    check('重启服务只在本地会话可用', 'remote' in svc_src
          and 'def _restart_service' in svc_src)
    check('释放视图后可重新载入（走 _ensure_webview）',
          'def release_webview' in view_src
          and 'def restore_webview' in view_src
          and 'def _toggle_webview_memory' in view_src)
    # 2026-12-09：启动途径多一个「仅后台启动」——服务照起，网页交给系统浏览器，
    # 窗口里连 profile 都不建（那正是要省的那部分）。
    check('提供「仅后台启动」启动途径',
          '("仅后台启动", "background")' in pages_src
          and 'def _wants_inapp_webview' in view_src
          and '_wants_inapp_webview' in svc_src)
    check('仅后台启动不在窗口里建网页视图',
          '_wants_inapp_webview' in view_src
          and 'def _open_in_browser' in view_src
          and 'self._open_in_browser(handle.url)' in svc_src)

    # 2026-12-11：界面不写解释性文案（"内存已交还系统"/"托盘菜单可以恢复"都删了）。
    check('释放后的界面不写解释性文案',
          '内存已交还系统' not in view_src
          and '可以随时恢复' not in view_src)
    # 释放之后窗口是块空板，托盘入口要改去浏览器。
    check('释放后「显示主窗口」改去浏览器',
          'def _show_main_or_browser' in view_src
          and '_show_main_or_browser' in tray_src
          and 'act_show' in tray_src)
    # 自动丢弃视图是**产品红线**（会断掉流式输出）：释放只能由用户点。
    # 用 AST 找调用点而不是查字符串——文档里提到这个名字不该算违规。
    callers = set()
    try:
        view_tree = _ast.parse(view_src)
        for fn in [n for n in _ast.walk(view_tree) if isinstance(n, _ast.FunctionDef)]:
            for node in _ast.walk(fn):
                if (isinstance(node, _ast.Call)
                        and isinstance(node.func, _ast.Attribute)
                        and node.func.attr == 'release_webview'):
                    callers.add(fn.name)
    except SyntaxError as exc:
        check('释放视图没有挂到自动路径上', False, str(exc))
    else:
        check('释放视图没有挂到自动路径上',
              callers <= {'_toggle_webview_memory'}, '、'.join(sorted(callers)))

    # --- 2026-12-11 任务提示：只读会话旁路 + 右下角提示 ---
    # 这里只做**源码契约**断言；真正的解析行为由 tools/sessionwatch_selftest.py
    # （CI 里跑合成会话）兜住，两者分工不同。
    def _read(rel):
        try:
            with open(os.path.join(here, rel), encoding='utf-8') as fh:
                return fh.read()
        except OSError:
            return ''
    watch_src = _read(os.path.join('..', 'dsh_host', 'sessionwatch.py'))
    toast_src = _read(os.path.join('shell', 'toast.py'))
    activity_src = _read(os.path.join('shell', 'activity.py'))
    entry_src = _read(os.path.join('..', 'dsh_gui_qt.py'))
    check('任务提示：旁路只读且缺依赖可降级',
          'def poll' in watch_src and '_zstd is None' in watch_src
          and 'delegationDepth' in watch_src and 'MAX_READ' in watch_src)
    # 界面层不得出现 DSH 私有路径/文件名/事件名（硬约束）：文本与代码都不许带。
    check('任务提示：界面层不出现 DSH 私有信息',
          'session.v4' not in toast_src and 'session.v4' not in activity_src
          and 'sessions' not in toast_src and 'DSH_HOME' not in activity_src
          and 'DSH_HOME' not in toast_src)
    check('任务提示：提示卡走项目令牌',
          'dsh_theme.RADIUS' in toast_src and 'pal["card"]' in toast_src
          and 'dsh_theme.MS' in toast_src)
    check('任务提示：主窗口真的启动了它',
          'ActivityMixin' in entry_src and '_start_activity()' in entry_src)
    check('任务提示：开关接进了控制面板',
          'notify_task_done' in pages_src and 'toast_duration_ms' in pages_src)

    return failures
