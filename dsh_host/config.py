# -*- coding: utf-8 -*-
"""桌面壳自有配置与路径规划。

目录规划（**唯一权威定义处**）
------------------------------
    %LOCALAPPDATA%\\DSH-Web\\             桌面壳数据根——只归我们，DSH 与打包工具都不碰
        settings.json                     宿主配置
        compat.json                       适配表外部覆盖（可手改，改完即生效）
        install.json                      安装定位缓存
        service.json                      服务运行时状态
        logs\\                             日志
            dsh-web.log                   DSH 服务 stdout/stderr
            host.log                      桌面壳自身日志
        profile\\                          QtWebEngine 持久 profile（登录态）
        node-global\\                     首次运行引导安装的 DSH（私有 npm prefix）

    %LOCALAPPDATA%\\DSH-Web-runtime\\      Nuitka onefile 解包目录——纯缓存，可随时删

两者必须严格分家：解包目录按设计就是"排障时可随手清掉"的缓存，
一旦和登录态、配置混放，清缓存就会连带丢数据。
打包参数里的 `--onefile-tempdir-spec` 必须指向 RUNTIME_DIR_NAME。

其余边界
--------
- 桌面壳数据**永不写进 DSH_HOME**（那是 DSH 的地盘）
- 所有路径只在本模块定义，其余模块一律 import，不得自行拼 LOCALAPPDATA
"""
from __future__ import annotations

import json
import os
import threading

APP_NAME = "DSH-Web"
RUNTIME_DIR_NAME = "DSH-Web-runtime"


# ------------------------------------------------------------------ 路径定义

def _local_appdata() -> str:
    return os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")


def default_root() -> str:
    """出厂的数据根（不读指针、不建目录）。"""
    return os.path.join(_local_appdata(), APP_NAME)


def pointer_path() -> str:
    """位置指针。**永远固定在默认根下**——数据根可以搬，它不能搬。

    只有几十字节，留着它才能知道"数据搬去哪了"。
    """
    return os.path.join(default_root(), "location.json")


_root_cache: str | None = None


def data_root() -> str:
    """桌面壳数据根。目录不存在则创建。

    2026-10-20：根目录可以搬到别的磁盘（C 盘紧张时），由 `location.json`
    指向。指针读不到或指向的位置不存在，就退回默认根——**不静默新建空目录**，
    否则用户会以为数据丢了（这里 makedirs 的是已经确定的位置）。
    """
    global _root_cache
    if _root_cache:
        return _root_cache
    root = default_root()
    try:
        with open(pointer_path(), encoding="utf-8") as f:
            configured = (json.load(f) or {}).get("root")
        if isinstance(configured, str) and configured.strip():
            root = configured.strip()
    except (OSError, ValueError):
        pass
    os.makedirs(root, exist_ok=True)
    _root_cache = root
    return root


def set_data_root(target: str) -> None:
    """把指针改到 `target`（目标目录不会被创建——调用方已经复制完数据）。

    指向默认根时**删除指针文件**，回到出厂状态，少一个概念。
    """
    global _root_cache
    target = (target or "").strip()
    if not target:
        raise ValueError("目标目录为空")
    if os.path.normcase(os.path.abspath(target)) == \
            os.path.normcase(os.path.abspath(default_root())):
        try:
            os.remove(pointer_path())
        except OSError:
            pass
    else:
        os.makedirs(default_root(), exist_ok=True)
        with open(pointer_path(), "w", encoding="utf-8") as f:
            json.dump({"root": os.path.abspath(target)}, f, ensure_ascii=False, indent=2)
    _root_cache = None


def runtime_dir() -> str:
    """Nuitka onefile 解包目录。不创建——由打包产物在运行时自行建立。

    这里定义出来是为了让诊断信息有据可依，也让"清缓存"有明确边界：
    删这个目录永远安全；删 data_root() 会丢配置和登录态。
    """
    return os.path.join(_local_appdata(), RUNTIME_DIR_NAME)


def settings_path() -> str:
    return os.path.join(data_root(), "settings.json")


def compat_path() -> str:
    return os.path.join(data_root(), "compat.json")


def install_cache_path() -> str:
    return os.path.join(data_root(), "install.json")


def service_state_path() -> str:
    return os.path.join(data_root(), "service.json")


def log_dir() -> str:
    d = os.path.join(data_root(), "logs")
    os.makedirs(d, exist_ok=True)
    return d


def service_log() -> str:
    """DSH 服务的 stdout/stderr 落这里——是我们自己的文件，不是 DSH 的私有日志。"""
    return os.path.join(log_dir(), "dsh-web.log")


def host_log() -> str:
    """桌面壳自身的运行日志（启动、探测命中路径、更新事务）。"""
    return os.path.join(log_dir(), "host.log")


def profile_dir() -> str:
    """QtWebEngine 持久 profile。登录态靠它跨次保留。"""
    d = os.path.join(data_root(), "profile")
    os.makedirs(d, exist_ok=True)
    return d


def webview_cache_dir(tag: str = "") -> str:
    """QtWebEngine 的磁盘缓存目录（与 profile 分开，按 Qt 版本隔离）。

    为什么不能让它走默认路径（2026-11-13 真机）：QtWebEngine 的默认缓存
    路径只按应用名/组织名推导，**与 Qt 版本无关**。同一份源码用
    Python312（Qt 6.10.1）和 .venv-6113（Qt 6.11.3）启动时，两个版本会
    共用同一个 `Cache`；后启动的那个想迁移前一个写的缓存，直接
    `Unable to move the cache: 拒绝访问 (0x5)`，控制台一屏 Chromium 红字。
    缓存不含登录态（Cookie 在 profile 里），按版本分目录没有副作用。
    """
    d = os.path.join(data_root(), "webview-cache")
    if tag:
        d = os.path.join(d, tag)
    os.makedirs(d, exist_ok=True)
    return d


def remote_hosts_path() -> str:
    """远程主机列表（2026-11-12）。**不含任何凭据**。

    密码/私钥一律走用户自己的 SSH 配置与 agent，我们不落盘。
    这个文件只存"要连哪台机器、用什么命令启动远程 DSH、断开后留不留服务"。
    """
    return os.path.join(data_root(), "remote-hosts.json")


def webengine_state_path() -> str:
    """**旧版**崩溃哨兵的路径（2026-10-24 引入，2026-10-25 撤掉）。
    哨兵机制已移除——理由见 dsh_gui_qt.py 里 `_HW_ACCEL` 上方的说明：
    自动降级是概率缓解而非修复，且与"用户自己选了硬件加速"这个前提冲突。
    保留这个路径定义只为一件事：清理用户机器上残留的旧文件。一个再没人读的
    json 留在数据目录里，下次排查时会被当成有效状态，误导人。
    新增代码不应再读写它。
    """
    return os.path.join(data_root(), "webengine-state.json")


def purge_legacy_webengine_state() -> None:
    """删掉旧版崩溃哨兵。静默失败：它是垃圾，清不掉不影响启动。"""
    try:
        os.remove(webengine_state_path())
    except OSError:
        pass


def node_global_dir() -> str:
    """我们私有管理的 DSH 安装位置（首次运行引导装到这里）。

    为什么是私有 prefix 而不是 npm 默认全局位置：
      Windows 上 npm 的 globalPrefix = dirname(node.exe)（见 @npmcli/config 源码），
      而官方 MSI 装的 Node 位于 C:\\Program Files\\nodejs —— 往那里装需要管理员权限。
      引导流程必须免管理员才能对普通用户可用，所以由我们自己指定一个用户可写的 prefix。

    副作用：这里的 dsh 不会出现在用户 PATH 上（终端里直接敲 dsh 用不了）。
    这是刻意的取舍——桌面壳不需要 PATH，而免权限才是分发的前提。
    """
    d = os.path.join(data_root(), "node-global")
    os.makedirs(d, exist_ok=True)
    return d


# ------------------------------------------------------------------ 配置读写

# 默认值即"出厂设置"。用户改动写入 settings.json，缺省键在这里兜底。
DEFAULTS: dict = {
    # DSH 来源偏好（2026-10-20）：auto = 私有优先、没有就回退系统；
    # private = 只认数据目录里那份（与系统完全隔离，不会有半升级）；
    # system = 用 PATH / npm 全局那份（与命令行共用，会被 CLI 的升级影响）。
    "dsh_source": "auto",
    # 服务端口：3080 优先，被占用且允许降级时改用 --port 0 由系统分配
    "port": 3080,
    "port_auto_fallback": True,
    # 「加入预览计划」：开启后才跟 alpha 通道
    "prerelease_opt_in": False,
    # 开发者模式：开启后才采集网络请求，并允许打开开发者窗口。
    # 默认关——普通用户不该为观测层付任何开销。
    "dev_mode": False,
    # 启动时静默检查更新（只检查与提示，安装永远需要手动确认）
    "check_update_on_start": True,
    # 只读 GitHub Token（可选，默认空 = 匿名）。用于 GitHub API 更新检查，
    # 避免匿名 60 次/小时/IP 的限额；只在 api.github.com 上携带，不写日志。
    "github_token": "",
    # ---- 任务提示（2026-12-11）----
    #
    # DSH 没有对外任务接口，但一轮结束会作为会话事件落到磁盘，壳只读跟随它
    # （见 dsh_host/sessionwatch.py）。默认开：用户切到别的窗口干活时，跑完这轮
    # 应该有个交代。
    "notify_task_done": True,
    #: 只要窗口在前台就不提示——人正看着屏幕，再弹卡是噪音。
    "notify_only_unfocused": True,
    #: 同时闪任务栏按钮（窗口被别的程序挡住时更容易注意到）。
    "notify_flash_taskbar": True,
    #: 后台作业（run_code 里的 job）结束也提示。默认关：一轮里可能有很多个。
    "notify_task_jobs": False,
    #: 提示里是否带"用时 X 分 Y 秒"。
    "notify_show_duration": True,
    #: 任务完成时播放提示音。**默认关**：音色还没定（2026-12-11），而且声音
    #: 属于"用户不主动要就别打扰"的一类。打开后读 assets/sound/done.wav，
    #: 也可以把 notify_sound_file 指到任意 wav。
    "notify_sound": False,
    "notify_sound_file": "",
    #: 右下角提示的停留时长（毫秒）。用户悬停时会暂停消失。
    "toast_duration_ms": 6000,
    # 版本库（2026-11-16）：指向 `versions/<版本>` 的绝对路径。
    #
    # 有值且目录里确实有 DSH 时，`candidate_bin_js()` 会优先用它，
    # 于是启动、版本复验、更新全都自动指向这个版本——不需要各处判断。
    # 留空 = 不用版本库，行为与以前完全一致。
    "dsh_version_prefix": "",
    # ---- 启动途径（2026-11-16）----
    #
    # 老大提的场景：有人打开鲸坞只是为了连另一台机器上的 DSH，这时再自动起一份
    # 本地服务就是纯浪费（600 MB 上下）。所以启动时"先起谁"要能选。
    #
    #   local      —— 起本机（默认，和以前行为一致）
    #   background —— 起本机，但**不在窗口里建网页**：服务就绪后直接用系统
    #                 浏览器打开同一个 DSH（2026-12-09 老大要求）。WebEngine 的
    #                 profile 与视图一概不建，省下它们那部分常驻；
    #                 托盘「重新载入网页」可以随时把页面收回窗口内。
    #   remote     —— 直接连指定的远程主机，本地服务不起
    #   ask        —— 每次启动弹一次选择面板（使用场景复杂、不固定的人用这个）
    "start_mode": "local",
    # `start_mode=remote` 时用哪台主机（存 SshHost.id）。没配主机时这个值无效。
    "start_remote_host": "",
    # 连远程时**保留本地服务**。
    #
    # 默认 False = 停掉本地，省 600 MB；代价是切回本地要重新拉起服务（实测约 20 秒）。
    # 打开后两边常驻，切换是瞬时的，但内存翻倍。2026-11-16 老大明确说"每次等 20 秒
    # 是很大的开支"，所以给个开关让人自己权衡，而不是我们替他定死。
    "keep_local_service": False,
    # 手工覆盖项（留空表示自动探测）
    "dsh_node": None,
    "dsh_bin": None,
    "dsh_home": None,
    # 更新器写入的状态：用于一键回滚
    "last_good_version": None,
    "previous_version": None,
    # 标题栏：读界面主色调后自动上色，让标题栏与界面衔接自然
    "adaptive_titlebar": True,
    # 降低取到的主色饱和度（0=原色，1=全灰）。太饱和会抢视线。
    # 注意是"降饱和"不是"往深灰拉"——后者会把纯白拉成灰色。
    "titlebar_mute": 0.35,
    # 硬件加速渲染（QtWebEngine 的 GPU 路径）。**默认 True（跟随惯例）**。
    # 2026-10-25 定案：这个布尔是硬加速的**唯一来源**，不做任何自动降级。
    # 背景：Qt 6.11.2 的 WebEngine 在 in-process GPU 线程有一个确定性空指针崩溃
    # （Qt6WebEngineCore+0xd224d3）。根因已于 QTBUG-142165 定位为 ANGLE D3D11 的
    # PackedAttributeLayout 填充字节未初始化（污染 InputLayoutCache，查到已析构的
    # InputLayout），上游已修、Qt 尚待发布含修复的构建。
    # 在修复到达之前：既不默认关 GPU（拿全体性能兜罕见崩溃），也不在崩溃后
    # 偷偷降级（掩盖而非解决，且降级期间照样崩过）。用户开就是开、关就是关。
    # 改动**重启生效**（Chromium 只读一次 flags）。
    "webengine_hw_accel": True,
    # 主题跟踪间隔（毫秒）。0 = 关闭跟踪（只在启动时取一次色）。
    # 跟踪只做"读计算样式"这一轻量动作，不做截图，且**只在颜色真的变了**
    # 才动 DWM；窗口最小化时直接跳过。默认 8 秒是一次性设计权衡。
    "theme_watch_ms": 8000,
}

_lock = threading.RLock()
_cache: dict | None = None


def load(force: bool = False) -> dict:
    global _cache
    with _lock:
        if _cache is not None and not force:
            return _cache
        cfg = dict(DEFAULTS)
        try:
            with open(settings_path(), "r", encoding="utf-8") as f:
                disk = json.load(f)
            if isinstance(disk, dict):
                for k, v in disk.items():
                    cfg[k] = v
        except (OSError, ValueError):
            # 配置损坏时退回默认值，不阻断启动
            pass
        _cache = cfg
        return _cache


def save() -> None:
    with _lock:
        cfg = load()
        tmp = settings_path() + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
            os.replace(tmp, settings_path())
        except OSError:
            try:
                os.remove(tmp)
            except OSError:
                pass


def get(key: str, default=None):
    return load().get(key, DEFAULTS.get(key, default))


def set(**kw) -> None:
    """批量写入并落盘。set(prerelease_opt_in=True)"""
    with _lock:
        cfg = load()
        cfg.update(kw)
        save()
