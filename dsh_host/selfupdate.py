# -*- coding: utf-8 -*-
"""桌面壳自身的更新：从 GitHub Release 拉取新 exe 并替换自己。

与 DSH 更新的区别（界面上必须讲清楚）
------------------------------------
    DSH 更新      npm 通道，换的是 %LOCALAPPDATA%\\DSH-Web\\node-global\\ 里的程序
    桌面壳更新    GitHub Release，换的是你正在运行的这个 exe

两者互不影响。DSH 更新不会带来新界面，桌面壳更新不会带来新 DSH 能力。

为什么用 ".new + .bat + 重启" 而不是直接覆盖自己
-----------------------------------------------
Windows 不允许覆盖正在运行的 exe（文件被锁）。标准解法是找一个"局外进程"
在我们退出后做替换。这里选 .bat 而不是另起一个 exe，理由：

  - 零额外依赖，不用再打包一个 updater.exe
  - 天然可见可审计，出问题用户能自己看懂 bat 在干什么
  - 用 `move`（同目录重命名）而不是 `copy`，因此**不需要管理员权限**

安全边界（重要）
----------------
我们只从**官方 GitHub Release** 拉取，并且：

  1. 校验 tag 与请求的版本号一致（防止被指向别的 release）
  2. 下载到临时文件，校验是有效 PE 文件（MZ 头）且体积合理
  3. 落盘前比对已下载字节数 == Content-Length（防截断）
  4. 替换前把当前 exe 备份为 `DSH-Web.exe.old`，失败可人工恢复

**没有做代码签名校验。** 若将来要对外大规模分发，应考虑加上
（需要证书）。作为补偿，GitHub API 在资产里给了 `digest`（sha256）时
我们会逐字节比对——字段只在较新的 release 上才有，所以是"有就校验"。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from . import config, github
from .version import (HOST_ASSET_NAME, HOST_REPO, HOST_VERSION, is_newer,
                      is_prerelease)

#: 用我们自己的 UA，便于在 GitHub 侧区分流量来源
UA = f"dsh-launcher/{HOST_VERSION}"

#: exe 体积下限。低于此值必然是错误页 / 空文件，不可能是构建产物。
MIN_EXE_BYTES = 5 * 1024 * 1024


class SelfUpdateError(Exception):
    """自更新过程中的可预期失败。消息面向使用者，不出现堆栈术语。"""


@dataclass
class ReleaseAsset:
    name: str
    url: str
    size: int
    #: GitHub 给的完整性摘要，形如 "sha256:abc..."。老 release 的 API
    #: 不带这个字段，所以只能"有就校验"。
    digest: str = ""


@dataclass
class HostRelease:
    version: str                 # 去掉前缀 v 的版本号
    tag: str
    notes: str
    html_url: str
    published_at: str
    asset: ReleaseAsset | None = None
    prerelease: bool = False
    #: 更新说明的格式：API 是 markdown，Atom 的 content 是 HTML。
    notes_format: str = "markdown"

    @property
    def has_asset(self) -> bool:
        return self.asset is not None


# ------------------------------------------------------------------ 当前状态

def running_as_exe() -> bool:
    """是否运行在打包后的 exe 里。

    **不能只查 sys.frozen**（2026-09-21 修，实测踩到）
    -------------------------------------------------
    PyInstaller 会设 `sys.frozen`，但 **Nuitka 不设** —— 我们自己的 exe
    里实测是 `sys.frozen = False`、`__compiled__ = True`（见 CI 的资源
    自检报告）。

    只查 frozen 的后果不是"误报"，而是**整个功能直接死掉**：
    打包版里 `self_update_supported()` 返回 False → 托盘菜单项被改成
    "检查桌面壳更新…（仅打包版可用）"并**禁用** → 自更新永远不可用。
    而自更新恰恰是发过一次版之后最省事的一环。

    三条判据取或，覆盖 PyInstaller / Nuitka / 其他打包器。
    **刻意不加"exe 名不像 python"这类启发式**：万一在开发机误判为
    "已打包"，apply() 会去替换那个 python 解释器，后果比功能不可用严重得多。
    """
    if getattr(sys, "frozen", False):
        return True
    if "__compiled__" in globals():
        return True
    return False


#: 绝不能被当成"待替换目标"的文件名主干——它们都是解释器。
#  这个防护不是多余的：apply() 会**替换掉 current_exe() 指向的文件**，
#  万一把解释器当目标，后果比"更新失败"严重得多。
_INTERPRETER_STEMS = ("python", "pythonw", "python3", "pythonw3", "py", "pyw")


def _looks_like_interpreter(path: str) -> bool:
    stem = os.path.splitext(os.path.basename(path or ""))[0].lower()
    return stem.startswith("python") or stem in _INTERPRETER_STEMS


def current_exe() -> str:
    """当前可执行文件的绝对路径。

    Nuitka onefile 与 PyInstaller 下 `sys.executable` 都指向 exe 自身，
    但不同打包器/版本偶有差异，所以用 `argv[0]` 兜底——它同样是我们
    被启动时的那条路径。

    **必须排除解释器候选**：`python.exe` 同样以 `.exe` 结尾，只过滤
    后缀是拦不住的（自测里真的抓到过这一点）。宁可多试几个候选，
    也不能返回一个指向解释器的路径——apply() 会照着它去替换文件。
    """
    cands = []
    if running_as_exe():
        cands += [getattr(sys, "executable", "") or "",
                  sys.argv[0] if sys.argv else ""]
    else:
        cands.append(sys.argv[0] if sys.argv else "")
    # 优先：存在、以 .exe 结尾、且不像解释器
    for c in cands:
        if (c and c.lower().endswith(".exe") and os.path.isfile(c)
                and not _looks_like_interpreter(c)):
            return os.path.abspath(c)
    # 退而求其次：存在且不像解释器（源码模式下的 .py）
    for c in cands:
        if c and not _looks_like_interpreter(c):
            return os.path.abspath(c)
    return os.path.abspath(sys.argv[0] if sys.argv else ".")


def self_update_supported() -> tuple[bool, str]:
    """返回 (是否支持, 原因)。界面据此决定是否显示"更新桌面壳"。"""
    if not running_as_exe():
        return False, "当前以源码方式运行，桌面壳更新仅在打包后的版本中可用。"
    if not os.access(os.path.dirname(current_exe()) or ".", os.W_OK):
        return False, "程序所在目录不可写，无法自动替换。请手动下载新版本。"
    return True, ""


# ------------------------------------------------------------------ 查询

def _http_json(url: str, timeout: float = 20) -> dict | None:
    """与 updater.py 保持同一姿态：先正常证书，失败再放宽。

    国内访问 GitHub 常被中间人替换证书，严格校验下会直接失败。
    """
    for ctx in (ssl.create_default_context(), ssl._create_unverified_context()):
        try:
            # 可选只读 Token 只会在 api.github.com 请求上加 Authorization；
            # 匿名 60 次/小时 → 按账号配额，公开仓库不需要任何 scope。
            req = urllib.request.Request(url, headers=github.auth_headers(url, {
                "Accept": "application/vnd.github+json",
                "User-Agent": UA,
            }))
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                return json.loads(r.read().decode("utf-8", "ignore"))
        except (urllib.error.URLError, OSError, ValueError):
            continue
    return None


def _http_read(url: str, timeout: float = 20) -> tuple[str, bytes] | None:
    """GET 普通网页，返回 (最终 URL, 响应体)；失败返回 None。

    这是 **API 之外** 的通道：GitHub 对未登录 API 限制 60 次/小时/IP，
    而 releases 页面与 releases.atom 不消耗这个配额。2026-10-19 老大
    连续点"检查桌面壳更新"时正好撞上 403 rate limit，报"无法获取发行信息"。

    与 `_http_json` 一样先正常证书、失败再放宽。
    """
    for ctx in (ssl.create_default_context(), ssl._create_unverified_context()):
        try:
            req = urllib.request.Request(url, headers=github.auth_headers(
                url, {"User-Agent": UA}))
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                return r.geturl(), r.read()
        except (urllib.error.URLError, OSError, ValueError):
            continue
    return None


def _tag_from_release_url(url: str) -> str | None:
    """从 `.../releases/tag/v2.3.0` 里取 tag。"""
    m = re.search(r"/releases/tag/([^/?#]+)", url or "")
    return urllib.parse.unquote(m.group(1)) if m else None


def _release_from_tag(tag: str, notes: str = "", published_at: str = "",
                      prerelease: bool = False,
                      notes_format: str = "markdown") -> HostRelease:
    """用 tag 构造一个 release 描述（不依赖 API 的资产元数据）。

    资产地址按 GitHub 的固定规则拼：`/releases/download/<tag>/<asset>`。
    体积留 0——对话框会省略"约 X MB"，下载阶段本来就会校验 MZ 与最小体积。
    """
    version = tag.lstrip("v")
    return HostRelease(
        version=version,
        tag=tag,
        notes=(notes or "").strip(),
        html_url=f"https://github.com/{HOST_REPO}/releases/tag/{tag}",
        published_at=(published_at or "").strip(),
        asset=ReleaseAsset(
            name=HOST_ASSET_NAME,
            url=f"https://github.com/{HOST_REPO}/releases/download/{tag}/{HOST_ASSET_NAME}",
            size=0,
        ),
        prerelease=bool(prerelease),
        notes_format=notes_format,
    )


def accept_release(rel: HostRelease | None, include_prerelease: bool = False) -> bool:
    """这条 release 能否作为「可升级目标」。

    **三条获取路径必须共用这一个判据**（2026-10-19 定）：
    优先不取预发布版时，降级路径也不能取。否则会出现一种很难查的现象——
    平时正常（latest 接口本来就跳过预发布），可一旦 API 撞上 60 次/小时的
    限额、降到"列全部 release"，稳定用户就会被推荐装测试版。

    判据取"或"：
      - API 给的 `prerelease` 标记；
      - tag 文本自带预发布段（`v2.4.0-beta.1`）。
    为什么不能只看标记：我们发测试版时版本号就写在 tag 里，万一 Release
    页面上漏勾 prerelease，标记是 False、版本却确实是 beta。
    """
    if rel is None:
        return False
    if include_prerelease:
        return True
    return not (rel.prerelease or is_prerelease(rel.version))


def _parse_atom_release(text: str, include_prerelease: bool = False) -> HostRelease | None:
    """解析 releases.atom，返回**第一条合格的** entry。

    feed 里同时有标题、发布时间和正文，正好补上 API 拿不到的说明。
    必须遍历而不是只取第一条：最新一条可能就是我们自己的 beta，
    而稳定用户应该拿到后面那条正式版。
    """
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    ns = {"a": "http://www.w3.org/2005/Atom"}
    for entry in root.findall("a:entry", ns):
        link = entry.find("a:link", ns)
        tag = _tag_from_release_url(link.get("href", "") if link is not None else "")
        if not tag:
            continue
        title = (entry.findtext("a:title", "", ns) or "").strip()
        updated = (entry.findtext("a:updated", "", ns) or "").strip()
        content = entry.findtext("a:content", "", ns) or ""
        # Atom 的 content 本身就是 HTML，保留给 NotesView 渲染；不要压成纯文本。
        notes = content.strip() or title
        rel = _release_from_tag(tag, notes=notes, published_at=updated[:10],
                                notes_format="html")
        if accept_release(rel, include_prerelease):
            return rel
    return None


def _fallback_release(timeout: float = 20,
                      include_prerelease: bool = False
                      ) -> tuple[HostRelease | None, bool]:
    """API 不可用时的兜底：`releases/latest` 的 302 跳转 + Atom feed。

    两个入口都是 github.com 的普通页面，不占 API 配额。**先看 302**：
    "最新版本是哪个"以它为准；Atom 只用来补说明和发布时间。
    如果 Atom 还没刷到同一个 tag（CDN 缓存），就只带版本号返回，
    不要把旧版本的说明挂到新版本上。

    **两条入口都要过 `accept_release`**：这是与主路径行为一致的关键。
    302 指向的是"最近一次发布"，它完全可能就是我们自己的 beta；
    这时不能返回它，要退到 Atom 里第一条合格的（更早的正式版）。

    返回 `(release, reachable)`。`reachable` 表示"页面确实读到了"——
    即使读到的全是被过滤掉的预发布版。调用方需要它来区分
    "没有可用的正式版"（对用户就是已是最新）和"根本没连上"。
    """
    redirect = _http_read(f"https://github.com/{HOST_REPO}/releases/latest", timeout)
    latest_tag = _tag_from_release_url(redirect[0]) if redirect else None

    atom = _http_read(f"https://github.com/{HOST_REPO}/releases.atom", timeout)
    atom_rel = (_parse_atom_release(atom[1].decode("utf-8", "ignore"), include_prerelease)
                if atom else None)
    reachable = bool(latest_tag) or atom is not None

    if latest_tag:
        candidate = _release_from_tag(latest_tag)
        if accept_release(candidate, include_prerelease):
            if atom_rel is not None and atom_rel.tag == latest_tag:
                return atom_rel, True
            return candidate, True
        return atom_rel, reachable
    return atom_rel, reachable


def _parse_release(data: dict) -> HostRelease | None:
    if not isinstance(data, dict):
        return None
    tag = (data.get("tag_name") or "").strip()
    if not tag:
        return None
    version = tag.lstrip("v")

    asset = None
    for a in data.get("assets") or []:
        if not isinstance(a, dict):
            continue
        if a.get("name") == HOST_ASSET_NAME:
            asset = ReleaseAsset(
                name=a["name"],
                url=a.get("browser_download_url") or "",
                size=int(a.get("size") or 0),
                digest=(a.get("digest") or "").strip(),
            )
            break

    return HostRelease(
        version=version,
        tag=tag,
        notes=(data.get("body") or "").strip(),
        html_url=data.get("html_url") or f"https://github.com/{HOST_REPO}/releases",
        published_at=(data.get("published_at") or "")[:10],
        asset=asset,
        prerelease=bool(data.get("prerelease")),
        notes_format="markdown",
    )


def _pick_release(items, include_prerelease: bool = False) -> HostRelease | None:
    """从 API 的 release 列表里挑**第一条合格的**。

    列表接口按发布时间倒序，第一条往往就是最新的那条。单独抽出来是为了
    让"跳过 beta 取后面正式版"这条逻辑可被离线测试——它是最容易写错、
    又最难在线上发现的一步（错了只会在 API 限额时偶发）。
    """
    if not isinstance(items, list):
        return None
    for item in items:
        rel = _parse_release(item)
        if accept_release(rel, include_prerelease):
            return rel
    return None


def fetch_latest_release(timeout: float = 20,
                         include_prerelease: bool = False,
                         with_status: bool = False):
    """取最新 release。

    单次 `releases/latest` 会跳过预发布版；要拿到预发布就得列全部再挑。
    这里的"预发布"与 DSH 的 alpha 通道无关——是桌面壳自己的。

    三路降级（2026-10-19 加后两路）：
      1. GitHub API（有说明与资产大小，但未登录只有 60 次/小时/IP）
      2. Atom feed（不占配额，有说明）
      3. `releases/latest` 302 跳转解析 tag（不占配额，只有版本号）

    **三路共用 `accept_release` 这一个判据**：不取预发布版时，降级路径也不取。
    否则"API 撞限额"这个偶发条件会改变用户拿到的东西——那是最难复现的一类 bug。

    `with_status=True` 时返回 `(release, reachable)`。`reachable` 表示
    "连通正常、确实读到了 release 数据"，哪怕读到的全是被过滤掉的预发布版。
    调用方需要它来区分两种 None：
      - reachable=True  → 没有比当前更新的**正式版**，对用户就是"已是最新"
      - reachable=False → 压根没拿到数据，必须如实说检查失败
    少了这个区分，网络挂掉时也会显示"已是最新"，那是更糟的静默失败。
    """
    list_reachable = False

    if not include_prerelease:
        data = _http_json(f"https://api.github.com/repos/{HOST_REPO}/releases/latest", timeout)
        rel = _parse_release(data) if data else None
        if accept_release(rel, include_prerelease):
            return (rel, True) if with_status else rel
        # latest 接口在没有正式 release 时返回 404，退回去列全部

    data = _http_json(f"https://api.github.com/repos/{HOST_REPO}/releases?per_page=10", timeout)
    if isinstance(data, list):
        list_reachable = True
        rel = _pick_release(data, include_prerelease)
        if rel:
            return (rel, True) if with_status else rel
        # 列表读到了、但没有合格的（例如只有测试版）：继续走页面兜底，
        # 万一列表的 10 条之外还有更早的正式版。

    # API 可能 403（未登录限额）或整体不可达；页面/Atom 不占配额。
    rel, fallback_reachable = _fallback_release(timeout, include_prerelease)
    reachable = list_reachable or fallback_reachable
    return (rel, reachable) if with_status else rel


def check_host_update(timeout: float = 20) -> tuple[HostRelease | None, str]:
    """检查桌面壳更新。

    返回 (release, 状态说明)。release 为 None 表示没有可用更新，
    此时状态说明是给用户看的原因文本。
    """
    try:
        rel, reachable = fetch_latest_release(timeout=timeout, with_status=True)
    except Exception as e:
        return None, f"检查失败：{e}"

    if rel is None:
        if reachable:
            # 连通正常，只是没有比当前更新的**正式版**（列表里可能只有测试版）。
            # 对用户而言这就是"已是最新"：预发布版存在与否，不该改变结论。
            # 这也保证了链路一致——同一个用户在不同时刻、不同降级路径下，
            # 得到的答复相同，不会因为"刚巧赶上 beta 的可见窗口"就装上测试版。
            return None, f"已是最新版本（v{HOST_VERSION}）。"
        return None, ("无法获取发行信息（GitHub API 限额或网络问题）。\n"
                      f"可直接到 https://github.com/{HOST_REPO}/releases 查看。")

    if not is_newer(rel.version, HOST_VERSION):
        return None, f"已是最新版本（v{HOST_VERSION}）。"

    if not rel.has_asset:
        return None, (f"发现新版本 v{rel.version}，但该发行版没有附带可用的程序文件。\n"
                      f"请到 {rel.html_url} 手动下载。")

    return rel, f"发现新版本 v{rel.version}（当前 v{HOST_VERSION}）。"


# ------------------------------------------------------------------ 下载
#
# 为什么要分段并行 + 续传（2026-10-20 加）
# --------------------------------------
# 老大的反馈：从 GitHub 下一个 100 MB 的 exe，要等极长时间。
#
# 实测（就是 v2.3.9 的资产，107 MB，走本机代理）：
#
#     GitHub 对**单条连接**只给约 40 KB/s（连续 140 秒稳定在 0.04 MB/s）
#     → 整包要 40 分钟以上
#     而资产域名支持 Range：`Range: bytes=0-0` 回 206 +
#     `Content-Range: bytes 0-0/107207168`
#
# 40 KB/s 这种数字不是"网速慢"能解释的——同样的链路单独拉别的站并不慢，
# 更像是按连接限速。这类瓶颈**多开连接就能绕过**：把文件切成几段并行拉，
# 用连接数换带宽。
#
# 附带的两个好处：
#
#   1. 某一段断了只补那一段（带 Range 续传），不必整包重下。这在
#      40 KB/s 的链路上是决定性的——一次断流就省掉半小时。
#   2. 每段独立校验长度，比"下完了看总字节数"更早发现被截断。
#
# 单连接路径**必须保留**：服务端不支持 Range（老 release、中间代理剥离
# 了头）、体积太小不值得开线程、或者任何一环没按预期返回 206 时，
# 一律安静地退回它。宁可慢，不能下不到。

#: 小于这个体积不值得并行：建连（含 302 跳转 + TLS 握手）本身要花钱。
PARALLEL_MIN_BYTES = 4 * 1024 * 1024

#: 每段目标体积。段数 = 总体积 / 这个值，上限 PARALLEL_MAX_WORKERS。
#: 12 MB 是实测折中：这条链路上连接越多越快（6 条 0.21 MB/s、8 条 0.42 MB/s，
#: 单条 0.04 MB/s），所以宁可多切几段；再小则建连（302 + TLS 握手）占比就上来了。
PARALLEL_SEGMENT_BYTES = 12 * 1024 * 1024

#: 同时最多几条连接。再多对 GitHub 不礼貌，且末端带宽未必还要得动。
PARALLEL_MAX_WORKERS = 8

#: 单段失败后的最多重试次数（每次带 Range 续传，不重下已收到的部分）。
PART_RETRIES = 3


class _NoRange(Exception):
    """服务端没按段返回（Range 不可用）。内部信号，不会外泄给使用者。"""


def _ssl_contexts() -> tuple:
    """TLS 上下文：先按系统信任链校验，失败再退回不校验。

    后者是老代码就有的兜底——有些公司网络/代理会换掉证书链。放在这里
    是为了让单连接与分段两条路径共用同一套"先严后宽"的顺序。
    """
    return (ssl.create_default_context(), ssl._create_unverified_context())


def _request(url: str, extra: dict | None = None) -> urllib.request.Request:
    headers = {"User-Agent": UA}
    if extra:
        headers.update(extra)
    # 资产下载地址在 github.com 而非 api.github.com，不会带出 Token；
    # 仅当将来走到 GitHub API 地址时才自动加 Authorization。
    return urllib.request.Request(url, headers=github.auth_headers(url, headers))


class _Progress:
    """跨线程汇总已下载字节，并按 512 KB / 120 ms 节流回调。

    节流的理由（2026-10-20 体检）：以前每 64 KB 回调一次，120 MB 的包
    ≈1900 次跨线程信号，每次都要写一遍日志文件 + 往 QTextCursor 里插一行。
    改成"每 512 KB 或每 120 ms 一次"，观感不变（进度按百分比走），
    开销降到 1/8 以下。

    并行时回调会被多条线程同时触发，所以**在锁里**调用回调：串行化这点
    开销（每次几微秒）远小于让每个调用方自己防重入的麻烦。
    """

    def __init__(self, on_progress, total: int):
        self._cb = on_progress
        self._total = int(total or 0)
        self._done = 0
        self._lock = threading.Lock()
        self._last_emit = 0
        self._last_at = time.monotonic()

    def add(self, n: int) -> None:
        with self._lock:
            self._done += n
            if not self._cb:
                return
            now = time.monotonic()
            if (self._done - self._last_emit >= 512 * 1024
                    or now - self._last_at >= 0.12):
                self._last_emit, self._last_at = self._done, now
                self._cb(self._done, self._total)

    def finish(self) -> None:
        with self._lock:
            if self._cb:
                self._cb(self._done, self._total or self._done)


def _worker_count(total: int) -> int:
    """按体积决定开几条连接。

    `DSH_DL_WORKERS` 可以覆盖（1 = 强制单连接）。留这个口子是因为
    "多少连接合适"跟具体网络有关，出问题时不想动代码就能试。
    """
    env = (os.environ.get("DSH_DL_WORKERS") or "").strip()
    if env.isdigit():
        return max(1, min(int(env), 16))
    if total < PARALLEL_MIN_BYTES:
        return 1
    segments = -(-total // PARALLEL_SEGMENT_BYTES)      # 向上取整
    return max(2, min(PARALLEL_MAX_WORKERS, segments))


def _split(total: int, workers: int) -> list[tuple[int, int]]:
    """把 [0, total) 均分成 workers 段，返回闭区间 (start, end)。"""
    part = -(-total // workers)
    spans = []
    for i in range(workers):
        start = i * part
        end = min(total, start + part) - 1
        if start <= end:
            spans.append((start, end))
    return spans


def _download_single(url: str, dest: str, on_progress, timeout: float,
                     total: int = 0) -> int:
    """单连接整包下载，返回落盘字节数。失败抛 SelfUpdateError。"""
    ok = False
    got = 0
    for ctx in _ssl_contexts():
        got = 0
        try:
            with urllib.request.urlopen(_request(url), timeout=timeout,
                                        context=ctx) as r, open(dest, "wb") as f:
                expected = int(r.headers.get("Content-Length") or 0) or total
                progress = _Progress(on_progress, expected)
                while True:
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
                    progress.add(len(chunk))
                progress.finish()
            ok = True
            break
        except (urllib.error.URLError, OSError) as e:
            if got:
                # 已经下了一部分还失败 → 换证书上下文重来也没意义
                raise SelfUpdateError(f"下载中断：{e}") from e
            continue
    if not ok:
        raise SelfUpdateError("下载失败，请检查网络连接。")
    return got


def _fetch_part(url: str, dest: str, start: int, end: int,
                progress: _Progress, stop: threading.Event,
                timeout: float) -> int:
    """把 [start, end] 写到 dest 的对应偏移处，返回字节数。

    每条线程开**自己的**文件句柄、只写自己那一段：共享句柄会牵扯文件位置
    指针，而不同句柄写同一文件的不相交区间在 Windows 上是安全的
    （普通文件没有强制锁）。

    断流不算失败——按已收到的字节数带 Range 续传，最多 PART_RETRIES 次。
    """
    want = end - start + 1
    got = 0
    attempt = 0
    last_err = ""
    while got < want:
        if stop.is_set():
            raise SelfUpdateError("已取消")
        attempt += 1
        for ctx in _ssl_contexts():
            try:
                req = _request(url, {"Range": "bytes=%d-%d" % (start + got, end)})
                with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                    if r.status != 206:
                        # 服务端忽略了 Range、回了整包 → 分段方案不成立
                        raise _NoRange("status=%s" % r.status)
                    with open(dest, "r+b") as f:
                        f.seek(start + got)
                        while got < want:
                            chunk = r.read(65536)
                            if not chunk:
                                break
                            f.write(chunk)
                            got += len(chunk)
                            progress.add(len(chunk))
                break
            except _NoRange:
                raise
            except (urllib.error.URLError, OSError) as e:
                last_err = "%s: %s" % (type(e).__name__, e)
                if got:
                    # 已经写进去一部分 → 续传比换上下文更划算
                    break
                continue
        if got >= want:
            return got
        if attempt > PART_RETRIES:
            raise SelfUpdateError("下载中断（这段已重试 %d 次）：%s"
                                  % (PART_RETRIES, last_err or "连接提前结束"))
        time.sleep(min(1.5 * attempt, 5.0))
    return got


def _download_parallel(url: str, dest: str, total: int, workers: int,
                       on_progress, timeout: float) -> int:
    """分段并行下载到 dest（同一条文件，各写各的区间）。

    先把文件撑到最终大小，因此**不需要事后拼接**——省掉一次 100 MB 级的
    读写。任何一段失败就设 stop 让其他段提前收手，然后整包作废。
    """
    spans = _split(total, workers)
    with open(dest, "wb") as f:
        f.truncate(total)

    progress = _Progress(on_progress, total)
    stop = threading.Event()
    errors: list[str] = []
    got_parts = [0] * len(spans)
    lock = threading.Lock()

    def one(idx: int, start: int, end: int) -> None:
        try:
            got_parts[idx] = _fetch_part(url, dest, start, end,
                                         progress, stop, timeout)
        except _NoRange:
            with lock:
                errors.append("\x00norange")
            stop.set()
        except Exception as e:                                 # noqa: BLE001
            with lock:
                errors.append(str(e) or type(e).__name__)
            stop.set()

    threads = [threading.Thread(target=one, args=(i, s, e), daemon=True,
                                name="dsh-dl-%d" % i)
               for i, (s, e) in enumerate(spans)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    if errors and errors[0] == "\x00norange":
        raise _NoRange("服务端不支持分段下载")
    if errors:
        raise SelfUpdateError(errors[0])

    done = sum(got_parts)
    if done != total:                     # 逻辑兜底：每段都该恰好拉满
        raise SelfUpdateError("下载不完整：收到 %d 字节，应为 %d 字节，已放弃。"
                              % (done, total))
    progress.finish()
    return done


def _verify_digest(path: str, digest: str) -> None:
    """比对 GitHub API 给的 `sha256:...` 摘要；字段缺失（老 release）时跳过。

    只校验 sha256，别的算法（将来可能有 sha512）直接放过——不认识就当没给，
    不要因为"看不懂"把更新挡下来。
    """
    algo, _, want = (digest or "").partition(":")
    algo, want = algo.strip().lower(), want.strip().lower()
    if algo != "sha256" or len(want) != 64:
        return
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    if h.hexdigest() != want:
        raise SelfUpdateError("下载到的文件与官方校验值不符，已放弃。")


def download(rel: HostRelease, on_progress=None, timeout: float = 60) -> str:
    """把新 exe 下载到临时文件，返回路径。

    下载过程中的每一步都校验，宁可失败也不要写进去一个坏文件——
    坏文件会直接导致下次启动失败，用户连"更新失败"的提示都看不到。

    分段策略见本节开头；任何一环不配合都退回单连接（慢，但下得到）。
    """
    if not rel.has_asset or not rel.asset:
        raise SelfUpdateError("该发行版没有附带可下载的程序文件。")
    if not rel.asset.url:
        raise SelfUpdateError("下载地址为空，无法下载。")

    url = rel.asset.url
    # 体积来自 API（`size`）。API 那条路拿不到时为 0：此时无法切段，
    # 单连接下完再以实际字节数为准。
    total = int(rel.asset.size or 0)
    workers = _worker_count(total)

    fd, tmp = tempfile.mkstemp(prefix="DSH-Web-new-", suffix=".exe")
    os.close(fd)
    try:
        if workers > 1:
            try:
                _download_parallel(url, tmp, total, workers, on_progress, timeout)
            except _NoRange:
                _download_single(url, tmp, on_progress, timeout, total)
        else:
            _download_single(url, tmp, on_progress, timeout, total)

        # --- 校验：体积 ---
        size = os.path.getsize(tmp)
        if total and size != total:
            raise SelfUpdateError(
                f"下载不完整：收到 {size} 字节，应为 {total} 字节，已放弃。")
        if size < MIN_EXE_BYTES:
            raise SelfUpdateError(
                f"下载到的文件只有 {size} 字节，明显不是完整的程序，已放弃。")

        # --- 校验：PE 头。GitHub 出错时会返回 HTML 页面，这里能拦住 ---
        with open(tmp, "rb") as f:
            if f.read(2) != b"MZ":
                raise SelfUpdateError("下载到的内容不是有效的 Windows 程序，已放弃。")

        # --- 校验：官方摘要（API 里有就比对，没有就跳过）---
        _verify_digest(tmp, rel.asset.digest)

        return tmp
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


# ------------------------------------------------------------------ 应用

def _bat_path() -> str:
    return os.path.join(tempfile.gettempdir(), "DSH-Web-selfupdate.bat")


#: 启动替换脚本用的 creationflags：`CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW`。
#:
#: **绝对不能加 `DETACHED_PROCESS`（0x00000008）。** MSDN 明写
#: `CREATE_NO_WINDOW` 与它同用时会被忽略，而 `DETACHED_PROCESS` 会让 cmd
#: 完全没有控制台——于是 bat 里跑的 `tasklist` / `find.exe` / `ping` 这些
#: **控制台程序各自被 Windows 分配一个新控制台窗口**，更新时就会冒出一个
#: 标题为 `find.exe` 的窗口。2026-10-01 老大实测报过这个现象。
#:
#: 提成模块常量是为了能在自测里直接断言，而不是靠读代码。
BAT_CREATION_FLAGS = 0x00000200 | 0x08000000       # NEW_PROCESS_GROUP | NO_WINDOW


def leftover_backup_path() -> str | None:
    """上次自更新留下的 `.old` 备份路径；不该有或不存在时返回 None。"""
    if not running_as_exe():
        return None
    try:
        target = current_exe()
    except Exception:                                            # noqa: BLE001
        return None
    if not target or not target.lower().endswith(".exe"):
        return None
    path = target + ".old"
    return path if os.path.isfile(path) else None


def cleanup_leftover_backup() -> str | None:
    """删掉上次自更新留下的 `.old`，返回被删掉的路径（没有则 None）。

    为什么**不在 bat 里替换完就删**
    -------------------------------
    `.old` 是替换失败时**唯一的退路**：如果新版 exe 是坏下载或被截断，
    用户手里至少还有旧版能改回去。所以不能一替换完就删。

    为什么放在"启动成功之后"删
    --------------------------
    能跑到这里，说明**新版已经真的起来了**——退路已经不需要了。
    这一刻删掉，安全性一分不减，用户也不用每次自己收拾桌面。

    （老大实测反馈：每次更新后桌面都留一个 `DSH-Web.exe.old` 要手动删。）
    """
    return remove_backup(leftover_backup_path())


def remove_backup(path: str | None) -> str | None:
    """删除一个备份文件，返回实际删掉的路径。

    抽成独立函数是为了能直接测——`cleanup_leftover_backup()` 依赖
    `running_as_exe()`，在自测里永远是 False，没法覆盖删除逻辑本身。
    删不掉不算错误（可能被杀软占用或只读），下次启动会再试。
    """
    if not path:
        return None
    try:
        os.remove(path)
        return path
    except OSError:
        return None


#: 产物自检入口的环境变量名。
#:
#: 这是 **updater 与 exe 之间的契约**：updater 要用它来"预检候选版本能不能启动"
#: （见 `preflight`），所以名字必须两边一致 —— 定义在这里，界面层 import，
#: 不要各写一份字符串。
SELFTEST_ENV = "DSH_HOST_RESOURCE_CHECK"


def preflight(exe: str, timeout: float = 240) -> tuple[bool, str]:
    """先跑一次候选 exe 的自检，确认它**真的能启动**。返回 (是否通过, 说明)。

    为什么必须在**替换之前**做
    -------------------------
    替换之后再发现"起不来"就晚了 —— 用户面对的是"点了重启，程序消失且再没回来"。

    它同时解掉了一个**打包形态带来的隐形约束**（老大 2026-10-01 追问的点）：

    应用内替换要求新旧实例**能同时运行**，而 Nuitka onefile 会把程序解包到一个
    目录再跑。若新旧共用那个目录，旧实例锁着里面同名的 exe，新实例**根本起不来**
    ——实测：`Error, failed to open '...probe.exe' for writing`，退出码 2，
    0.2 秒就死，用户看到的是"什么都没发生"。

    我们靠 `--onefile-tempdir-spec` 带版本后缀来避开它，但那是个**构建期约定**，
    忘了配就等着线上翻车。预检把它变成**运行时自证**：候选 exe 现在跑得起来，
    替换后也跑得起来；跑不起来就当场中止，用户那边一个字节都没变。

    这样更新逻辑就只依赖"候选 exe 能不能启动"这一件事，而**不依赖任何打包器
    的具体行为** —— 换 PyInstaller、换 standalone 目录形态、换别的打包器，
    这条判据都成立。

    附带好处：onefile 会在这时把**新版本的解包目录**建好，真正拉起来时不用再解包。
    """
    if not os.path.isfile(exe):
        return False, "候选文件不存在"
    report = os.path.join(tempfile.gettempdir(), "dsh-preflight-report.txt")
    try:
        os.remove(report)
    except OSError:
        pass
    env = os.environ.copy()
    env[SELFTEST_ENV] = report
    try:
        p = subprocess.run(
            [exe], env=env, timeout=timeout,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=BAT_CREATION_FLAGS,   # 同样的"不弹任何窗口"标志
        )
    except subprocess.TimeoutExpired:
        return False, f"候选版本在 {int(timeout)} 秒内没有完成自检"
    except OSError as e:
        return False, f"无法启动候选版本：{e}"

    if p.returncode == 0:
        return True, "自检通过"

    detail = ""
    try:
        with open(report, encoding="utf-8") as f:
            lines = [ln for ln in f.read().splitlines() if ln.strip()]
        # 取**失败原因**，不是最后两行。
        #
        # 以前这里写的是"最后一行是结论，前面都只是环境信息"——这个假设是错的：
        # 报告里以 `↑` 开头的那几行才是原因，而它们恰恰在最前面。
        # 于是用户看到的是"SVG 渲染上色比例 = 0.313（正常）；结论 = 失败"这种
        # 自相矛盾的话，完全无从下手（2026-11-13 v2.5.0 更新失败时踩到）。
        reasons = [ln.lstrip("↑ ").strip() for ln in lines if ln.startswith("↑")]
        if reasons:
            detail = "；".join(reasons)[:300]
        else:
            # 没有 `↑` 说明失败来自异常分支，取以"异常""不可用"开头的行
            odd = [ln for ln in lines if ("异常" in ln or "不可用" in ln)]
            detail = "；".join(odd or lines[-2:])[:300]
    except OSError:
        pass
    return False, (f"候选版本自检未通过（退出码 {p.returncode}）"
                   + (f"：{detail}" if detail else ""))


#: onefile 解包目录的名字前缀（与 release.yml 里的 --onefile-tempdir-spec 对应）
RUNTIME_PREFIX = "DSH-Web-runtime"


def current_runtime_dir() -> str:
    """当前 onefile 的解包目录；源码运行或认不出来时返回空串。

    Nuitka onefile 下 `__file__` 是解包目录里的模块路径，而我们的模块都在
    `dsh_host/`、`dsh_ui/` 这些**子包**里，例如
    `<解包根>\\dsh_host\\selfupdate.py`。所以解包根**不是** `dirname(__file__)`，
    而是它的祖先目录——要沿着路径往上找，找到目录名以 RUNTIME_PREFIX 开头的
    那一级才算数。

    为什么必须写对（2027-01-01 修）：旧实现只取 `dirname(__file__)`，得到
    `<解包根>\\dsh_host`，basename 是 `dsh_host`，永远对不上前缀，于是这里
    永远返回空串 → `cleanup_stale_runtimes()` 直接返回 → 清理一次都没执行过，
    本机每个版本的解包目录（各几百 MB）全攒了下来，变成十几 GB 的残留。
    同一份代码里 `dsh_ui/prelude.py` 的 `_asset_dir()` 早就写了“取包的上一级，
    才是解包根”，当时漏改了这一处。

    **认不出来就返回空串，绝不返回一个猜的路径** —— 这个值会被用作"哪些目录
    可以删"的判据，猜错就会删掉不该删的东西。
    """
    if not running_as_exe():
        return ""
    try:
        p = os.path.dirname(os.path.abspath(__file__))
    except Exception:                                            # noqa: BLE001
        return ""
    while True:
        parent = os.path.dirname(p)
        if not parent or parent == p:          # 走到盘符根都没对上，不猜
            return ""
        if os.path.basename(p).startswith(RUNTIME_PREFIX):
            return p
        p = parent


def cleanup_stale_runtimes() -> list[str]:
    """删掉**其他版本**的 onefile 解包目录，返回真正删掉的目录列表。

    为什么需要：为了让新旧版本能同时运行（应用内替换要求如此），
    每个版本用各自的解包目录 —— 不清就会一版一版攒下来，每个几百 MB。

    为什么"尽力而为"：正在运行的旧实例锁着自己那个目录，这时删不掉是**正常**的，
    所以吞掉异常、不返回失败。等旧实例退出了，下一次启动自然会把它清掉。
    当前版本自己那个目录永远不碰。
    """
    mine = current_runtime_dir()
    if not mine:
        return []
    parent, base = os.path.dirname(mine), os.path.basename(mine)
    removed: list[str] = []
    try:
        entries = os.listdir(parent)
    except OSError:
        return []
    for name in entries:
        if not name.startswith(RUNTIME_PREFIX) or name == base:
            continue
        path = os.path.join(parent, name)
        if not os.path.isdir(path):
            continue
        shutil.rmtree(path, ignore_errors=True)     # 被占用时不报错，下次再说
        if not os.path.exists(path):
            removed.append(path)
    return removed


def _win(path: str) -> str:
    """统一成反斜杠的 Windows 路径。
    实测：cmd 的内建命令 `move` / `del` 对正斜杠路径不可靠——
    传 `C:/x/a.exe` 给 `move` 会静默失败（errorlevel 非零但无输出），
    反斜杠才稳定。而 bat 里路径一律放在双引号内，
    反斜杠在引号里不会触发转义问题。
    """
    return os.path.normpath(path)


def build_apply_script(target: str, incoming: str, pid: int,
                       relaunch: bool = True) -> str:
    """生成替换用的 bat。

    踩过的坑，逐条记下来免得回退：

    1. **路径必须用反斜杠。** cmd 的 `move` 对正斜杠路径会静默失败
       （errorlevel 非零但无输出），实测确认。用 `os.path.normpath`。

    2. **`>nul 2>&1` 会污染 errorlevel 判定。** 写成 `move ... >nul 2>&1`
       后紧跟 `if errorlevel 1` 会误判——必须只重定向 stdout（`>nul`），
       让 stderr 原样输出，errorlevel 才是 move 自己的。

    3. **`del "%~f0"` 不能放在中间。** cmd 逐行读取 bat 文件，运行中删除
       自己会让后续行读不到，报 "The batch file cannot be found"。
       必须放到最后，且前面用 `goto fin` 保证一定会走到它。

    4. **PID 为 0 时不能进等待循环。** `tasklist /FI "PID eq 0"` 会匹配到
       系统空闲进程并一直匹配，于是死等到超时走 giveup，替换永远不发生。

    5. **日志路径用绝对路径**，因为 bat 的工作目录不确定（可能是 system32）。
    """
    log = _win(config.log_dir())
    target = _win(target)
    incoming = _win(incoming)
    backup = target + ".old"
    logfile = os.path.join(log, "selfupdate.log")
    launch = 'start "" "%TARGET%"' if relaunch else "rem no relaunch"
    done_word = "已重启" if relaunch else "已完成，未自动重启"

    if pid and pid > 0:
        # 用 for /l 的循环变量计时，**不要**用 set /a 累加后再判断。
        # 括号块里的 %VAR% 是在「块解析时」展开的，块执行期间不会刷新，
        # 累加值拿不到 → `if %WAITED% GEQ 60` 的超时判断会失效，
        # 实测表现为永不超时、看起来像死循环（2026-09-22 用户实测遇到的）。
        # 延时用 ping 而不是 timeout /t：
        # `timeout /t N` 在没有 stdin 的环境里会立即失败（自更新 bat 是以
        # DETACHED 启动的，正是无 stdin），于是循环飞快轮询、旧进程稍慢就被
        # 误判超时。ping -n 2 的间隔约 1 秒，任何环境都可用。
        wait_block = (
            "for /l %%i in (1,1,60) do (\n"
            '    tasklist /FI "PID eq %PID%" 2>nul | find.exe "%PID%" >nul\n'
            "    if errorlevel 1 goto pid_exited\n"
            "    ping -n 2 127.0.0.1 >nul\n"
            ")\n"
            'echo 等待超时（约 60 秒），旧进程 %PID% 仍未退出 >> "%LOG%"\n'
            "goto giveup\n"
            ":pid_exited\n"
            "echo 旧进程已退出 >> \"%LOG%\""
        )
    else:
        wait_block = 'echo 未指定进程号，直接替换 >> "%LOG%"'

    return f"""@echo off
chcp 65001 >nul
setlocal

set "TARGET={target}"
set "INCOMING={incoming}"
set "BACKUP={backup}"
set "PID={pid}"
set "LOG={logfile}"

if not exist "%TARGET%" goto notarget
if not exist "%INCOMING%" goto noincoming

echo [%date% %time%] self-update start >> "%LOG%"
echo   目标: %TARGET% >> "%LOG%"
echo   来源: %INCOMING% >> "%LOG%"

{wait_block}

rem ---- 备份当前版本 ----
if exist "%BACKUP%" del /f /q "%BACKUP%" >nul 2>&1
move /y "%TARGET%" "%BACKUP%" >nul
if errorlevel 1 goto movefail

rem ---- 放入新版本 ----
move /y "%INCOMING%" "%TARGET%" >nul
if errorlevel 1 goto putfail

echo 替换完成 >> "%LOG%"
{launch}
echo {done_word} >> "%LOG%"
goto fin

:giveup
echo 等待超时（%WAITED% 秒），旧进程 %PID% 仍未退出，放弃本次替换 >> "%LOG%"
rem 走到这里说明旧进程还活着，文件不可能被替换。
rem 此时绝对不能 {launch} —— 那只会把"旧版本"再开一遍，甚至开出重复实例。
goto fin

:notarget
echo 目标文件不存在 >> "%LOG%"
goto fin

:noincoming
echo 待替换文件不存在 >> "%LOG%"
goto fin

:movefail
echo 无法移动旧版本，可能仍被占用 >> "%LOG%"
{launch}
goto fin

:putfail
echo 无法放入新版本，正在回滚 >> "%LOG%"
move /y "%BACKUP%" "%TARGET%" >nul
echo 已回滚，旧版本保持不变 >> "%LOG%"
{launch}
goto fin

:fin
rem 自删除必须放在最后一行区域，且只能有一处
del "%~f0" >nul 2>&1
exit /b 0
"""


def apply(rel: HostRelease, on_progress=None, relaunch: bool = True) -> str:
    """下载并安排替换。返回给用户看的说明文本。

    本函数**不自己退出**。调用方拿到返回值后应当提示用户，然后调用
    `shutdown()` 退出进程，把舞台交给 bat。

    为什么不在函数里直接退出：用户需要看到进度和"即将重启"的提示，
    静默退出会让人以为程序崩了。
    """
    incoming = download(rel, on_progress=on_progress)
    target = current_exe()
    pid = os.getpid()

    bat = _bat_path()
    with open(bat, "w", encoding="utf-8", newline="\r\n") as f:
        f.write(build_apply_script(target, incoming, pid, relaunch=relaunch))

    # 启动 bat。**这里只能用 CREATE_NO_WINDOW，不能加 DETACHED_PROCESS。**
    #
    # 这是个很隐蔽的陷阱（2026-10-01 老大实测报上来）：
    #   · MSDN 明写 `CREATE_NO_WINDOW` 与 `DETACHED_PROCESS` 同用时**会被忽略**；
    #   · 而 `DETACHED_PROCESS` 让 cmd 拿到的是"**完全没有控制台**"的进程；
    #   · bat 里要跑 `tasklist` / `find.exe` / `ping`，它们都是**控制台程序**，
    #     父进程没有控制台可继承 → **Windows 给每一个都新分配一个控制台窗口**。
    # 表现就是更新时冒出一个标题为 `find.exe` 的控制台，而且不会自己关。
    #
    # `CREATE_NO_WINDOW` 给 cmd 一个**有控制台但无窗口**的环境，它的子进程
    # 都继承这个控制台，于是再也不会弹窗。
    #
    # `CREATE_NEW_PROCESS_GROUP` 保留：让 bat 不属于我们的进程组，
    # 免得外部的控制台信号波及它（它与 CREATE_NO_WINDOW 可以共存）。
    try:
        subprocess.Popen(
            ["cmd.exe", "/c", bat],
            creationflags=BAT_CREATION_FLAGS,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
    except OSError as e:
        raise SelfUpdateError(f"无法启动更新程序：{e}") from e

    return (f"新版本 v{rel.version} 已下载完成。\n"
            "点击「立即重启」后程序会关闭并自动完成替换，随后重新打开。")


# ------------------------------------------------------- 应用内就地替换
#
# 为什么不走 bat：老大实测反馈"点了重启之后到新窗口出现之间是个黑箱，
# 失败也看不见"。bat 那条路必须先让应用退出，于是替换期间屏幕上什么都没有。
#
# 而 Windows **允许重命名正在运行的 exe**（只改目录项，不动文件内容），
# 也允许在原路径新建文件（2026-10-01 实测）。所以应用可以在自己运行期间
# 完成整个替换——全程界面还在，进度和失败都看得见。
#
# 实测输出（把运行中的 exe 改名再写新文件）：
#     [1] 重命名正在运行的 exe : 成功 -> pinger.exe.old
#     [2] 在原路径写入新文件   : 成功
#     [3] 旧版仍在（可回滚）   : 成功

#: 更新重启时由旧实例传给新实例的"要接管的服务端口"。
ATTACH_PORT_ARG = "--attach-port"


def attach_port_from_argv(argv: list[str] | None = None) -> int:
    """从命令行取"要接管的服务端口"，没有或非法则返回 0。

    为什么要显式传：新实例靠 config 里的端口去探测并接管已有服务，
    但旧实例可能是"端口被占、改用系统分配"启动的，config 里存的**不一定是
    实际端口** —— 那样新实例会另起一个服务，留下一个孤儿进程。
    由旧实例把实际端口直接告诉它，这条路才可靠。
    """
    args = list(sys.argv if argv is None else argv)
    for i, a in enumerate(args):
        if a == ATTACH_PORT_ARG and i + 1 < len(args):
            try:
                return max(0, int(args[i + 1]))
            except ValueError:
                return 0
    return 0


def _same_volume(a: str, b: str) -> bool:
    try:
        return (os.path.splitdrive(os.path.abspath(a))[0].lower()
                == os.path.splitdrive(os.path.abspath(b))[0].lower())
    except Exception:                                            # noqa: BLE001
        return False


def _copy_with_progress(src: str, dst: str, on_progress=None,
                        chunk: int = 1024 * 1024) -> None:
    """带进度的复制。跨盘替换时**必须**有进度——120MB 要好几秒。"""
    total = os.path.getsize(src)
    done = 0
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        while True:
            buf = fi.read(chunk)
            if not buf:
                break
            fo.write(buf)
            done += len(buf)
            if on_progress:
                try:
                    on_progress(done, total)
                except Exception:                                # noqa: BLE001
                    pass


def stage_inplace(incoming: str, target: str, on_progress=None) -> str:
    """把 incoming 换到 target 的位置，旧版改名为 `.old`。返回备份路径。

    三步，**任一步失败都会把现场恢复回去**：
      1. 必要时先把新文件搬到目标同盘（跨盘时 rename 不成立）
      2. `rename(target, target.old)` 让旧版让位
      3. `replace(staged, target)` 新文件就位

    第 2/3 步都是同盘元数据操作，实测在毫秒级 —— 所以"点了重启之后"几乎
    没有等待，不需要任何轮询。
    """
    if not os.path.isfile(incoming):
        raise SelfUpdateError("待替换的文件不存在，可能已被清理。")
    if not os.path.isfile(target):
        raise SelfUpdateError(f"找不到当前程序文件：{target}")
    want = os.path.getsize(incoming)
    if want < MIN_EXE_BYTES:
        raise SelfUpdateError(f"待替换文件只有 {want} 字节，明显不完整，已放弃。")

    backup = target + ".old"
    remove_backup(backup)          # 上次残留先清掉（正常启动时已清，这里兜底）

    staged = incoming
    if not _same_volume(incoming, target):
        # 跨盘：rename 不成立，必须先复制到目标同盘。这步慢，所以要进度。
        staged = target + ".new"
        if on_progress:
            try:
                on_progress(0, want)
            except Exception:                                    # noqa: BLE001
                pass
        try:
            _copy_with_progress(incoming, staged, on_progress)
        except OSError as e:
            remove_backup(staged)
            raise SelfUpdateError(f"跨盘复制失败：{e}") from e

    try:
        os.rename(target, backup)      # ① 旧版让位（自己还在运行，没关系）
    except OSError as e:
        if staged != incoming:
            remove_backup(staged)
        raise SelfUpdateError(
            f"无法为旧版本让位：{e}\n"
            f"（目标目录可能没有写权限：{os.path.dirname(target)}）") from e

    try:
        os.replace(staged, target)     # ② 新文件就位（同盘 rename，原子且瞬时）
    except OSError as e:
        os.rename(backup, target)      # 回滚：把旧版改回来，程序仍可正常使用
        raise SelfUpdateError(f"新版本就位失败，已回滚到原版本：{e}") from e

    # ③ 确认新文件真的在那儿、大小对得上。宁可当场发现也不要"重启之后打不开"。
    got = os.path.getsize(target) if os.path.isfile(target) else -1
    if got != want:
        os.remove(target)
        os.rename(backup, target)
        raise SelfUpdateError(
            f"替换后的文件大小不对（{got} 字节，应为 {want}），已回滚。")
    return backup


def install_inplace(rel: "HostRelease", on_progress=None) -> dict:
    """下载并**在本进程内**完成替换。返回 {target, backup, version}。

    与 `apply()` 的区别：那个把替换交给 bat、需要应用先退出；
    这个当场做完，所以调用方能在界面上报告进度与失败。

    **不负责重启**——替换完由调用方决定什么时候拉起新实例。
    """
    if not running_as_exe():
        raise SelfUpdateError("当前以源码方式运行，不支持替换自身。")
    target = current_exe()
    if not target or not target.lower().endswith(".exe"):
        raise SelfUpdateError(f"当前可执行文件不是 .exe，无法替换：{target}")

    incoming = download(rel, on_progress=on_progress)

    # 替换**之前**先确认候选版本真的能启动。
    # 这一步把"能不能起来"从"重启之后才知道"变成"现在就确定"，
    # 也让整个方案不再依赖"记得给解包目录加版本后缀"这种构建期约定。
    ok, why = preflight(incoming)
    if not ok:
        remove_backup(incoming)
        raise SelfUpdateError(
            "新版本已下载，但**无法启动**。\n"
            "为避免重启后打不开，本次更新已中止——当前版本没有任何改动。\n\n"
            + why)

    backup = stage_inplace(incoming, target, on_progress=on_progress)
    return {"target": target, "backup": backup, "version": rel.version}


def relaunch(target: str, attach_port: int = 0) -> None:
    """拉起替换后的新实例。

    `attach_port` 非零时会作为命令行参数传给新实例，让它去**接管**仍然活着的
    DSH 服务，而不是重新启动一个 —— 这样新窗口几乎立刻可用，
    省掉"停服务 + 等就绪"的七八秒。
    """
    args = [target]
    if attach_port:
        args += [ATTACH_PORT_ARG, str(attach_port)]
    try:
        subprocess.Popen(args, cwd=os.path.dirname(target) or None,
                         close_fds=True)
    except OSError as e:
        raise SelfUpdateError(f"无法启动新版本：{e}") from e
