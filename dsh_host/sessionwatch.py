# -*- coding: utf-8 -*-
"""任务完成旁路：只读跟随 DSH 会话日志，报告"一轮结束"。

为什么要读磁盘（2026-12-11）
---------------------------
DSH 没有对外的"当前任务"查询接口：Web UI 走内部 Typert Remote + /api/remote.mux
协议，从壳里逆向它等于把某个 rc 版本的不变量焊死在自己的代码里。但"一轮开始/结束"
DSH 自己会作为会话事件追加写进：

    <DSH_HOME>/sessions/<workspace>/session-<id>/session.v4.jsonl.zstd

所以这里**只读**它，等价于"看日志"，代价是一次 stat + 几百字节增量解压。

安全与可靠性（硬要求）
----------------------
1. **不写**任何东西：不写 DSH_HOME、不落游标文件；偏移量只在内存里。
2. **不重放历史**：首次见到某个会话时只读文件头（判断是不是子代理会话），
   然后把偏移直接拉到文件末尾——历史里的 turn/end 不会补发通知。
3. **坏数据不致命**：zstd 是多帧追加，逐帧解压；半帧/坏帧就停在帧边界等下一轮，
   用事件的 seq 单调递增做去重，所以任何重读都不会重复通知。
4. **异常不外抛**：解析、解压、文件被删/被截断，一律收敛成"这轮没读到"。
5. **只盯活跃会话**：跳过子代理会话（delegationDepth > 0），只保留最近修改的
   少量文件，避免去扫 487 个历史会话。

为什么放在 dsh_host：DSH 的私有路径与事件格式只允许出现在这一层，
界面层不得出现 DSH 私有路径/文件名/日志格式（见项目硬约束）。
"""
from __future__ import annotations

import json
import os
import time

try:                                     # 打包时缺了它也要能启动，只是功能关闭
    import zstandard as _zstd
except Exception:                                                # noqa: BLE001
    _zstd = None

#: 只跟最近 N 分钟内修改过的会话。更早的会话不会再变，跟它没有意义。
ACTIVE_WINDOW_S = 30 * 60
#: 重新扫目录的间隔（秒）。扫一次要遍历 workspace 目录，不必每轮都做。
RESCAN_INTERVAL_S = 20.0
#: 同时跟踪的会话上限。正常只有一个在写。
MAX_TRACKED = 4
#: 单次读取上限。超过就整文件重读（靠 seq 去重，不会重复通知）。
MAX_READ = 8 * 1024 * 1024
#: 读文件头用的字节数：只为了判断 delegationDepth。
HEAD_BYTES = 64 * 1024

SESSION_FILE = "session.v4.jsonl.zstd"
SESSIONS_DIR = "sessions"


class _FileState:
    """一个会话文件的跟随状态。"""

    __slots__ = ("path", "offset", "max_seq", "depth", "primed", "ignored",
                 "turn_starts", "running_turn", "turn_started_at")

    def __init__(self, path: str):
        self.path = path
        self.offset = 0
        self.max_seq = 0
        self.depth = 0
        self.primed = False
        self.ignored = False
        self.turn_starts: dict[int, float] = {}
        self.running_turn = 0
        self.turn_started_at = 0.0


class SessionWatcher:
    """只读跟着会话日志，产出"一轮结束"事件。

    用法：界面层按自己的节奏调 :meth:`poll`（建议 2~8 秒自适应），
    返回空列表表示"这段时间没有变化"。
    """

    def __init__(self, root: str | None = None):
        self._root = root
        self._state: dict[str, _FileState] = {}
        self._last_scan = 0.0
        self._candidates: list[str] = []
        self._resolving_failed = False

    # ------------------------------------------------------------ 公共接口
    @property
    def available(self) -> bool:
        """能不能工作（有 zstandard、能定位 DSH_HOME）。"""
        if _zstd is None:
            return False
        return self._sessions_root() is not None

    def is_running(self) -> bool:
        """当前是否有一轮正在跑（用于"正在执行"提示）。"""
        return any(s.running_turn for s in self._state.values()
                   if not s.ignored)

    def running_seconds(self) -> float:
        """正在跑的那一轮已经跑了多久（秒）；没有则 0。"""
        now = time.time()
        return max((now - s.turn_started_at for s in self._state.values()
                    if s.running_turn and not s.ignored), default=0.0)

    def poll(self, now: float | None = None) -> list[dict]:
        """返回自上次调用以来新发生的 turn 结束事件。

        事件形如::

            {"kind": "turn_end", "reason": "completed",
             "seconds": 132.4, "turn": 3}

        绝不抛异常；任何问题都表现为"这次没结果"。
        """
        now = time.time() if now is None else now
        if _zstd is None:
            return []
        try:
            self._refresh_candidates(now)
        except Exception:                                        # noqa: BLE001
            return []

        events: list[dict] = []
        for path in self._candidates:
            try:
                state = self._state.get(path)
                if state is None:
                    state = self._state[path] = _FileState(path)
                    self._trim()
                if not state.primed:
                    self._prime(state)
                if state.ignored:
                    continue
                self._drain(state, events)
            except Exception:                                    # noqa: BLE001
                # 单个文件出问题不该拖垮其余会话
                continue
        return events

    def reset(self) -> None:
        """忘掉所有跟随状态（换服务、切远程时调用）。"""
        self._state.clear()
        self._candidates = []
        self._last_scan = 0.0

    # ------------------------------------------------------------ 内部
    def _sessions_root(self) -> str | None:
        if self._root is not None:
            return self._root if os.path.isdir(self._root) else None
        try:
            from dsh_host import contract
            home = contract.resolve_home()
        except Exception:                                        # noqa: BLE001
            home = None
        if not home:
            return None
        root = os.path.join(home, SESSIONS_DIR)
        return root if os.path.isdir(root) else None

    def _refresh_candidates(self, now: float) -> None:
        """重扫目录，挑出最近活跃的会话文件。"""
        if (self._candidates and now - self._last_scan < RESCAN_INTERVAL_S
                and all(os.path.exists(p) for p in self._candidates)):
            return
        root = self._sessions_root()
        if root is None:
            self._candidates = []
            return
        found: list[tuple[float, str]] = []
        with os.scandir(root) as it:
            for ws in it:
                if not ws.is_dir():
                    continue
                try:
                    with os.scandir(ws.path) as sessions:
                        for sess in sessions:
                            if not sess.is_dir():
                                continue
                            path = os.path.join(sess.path, SESSION_FILE)
                            try:
                                mtime = os.stat(path).st_mtime
                            except OSError:
                                continue
                            if now - mtime <= ACTIVE_WINDOW_S:
                                found.append((mtime, path))
                except OSError:
                    continue
        found.sort(reverse=True)
        self._candidates = [p for _m, p in found[:MAX_TRACKED]]
        self._last_scan = now
        # 丢掉不再活跃的跟踪状态，避免字典无限长
        alive = set(self._candidates)
        for path in list(self._state):
            if path not in alive:
                self._state.pop(path, None)

    def _trim(self) -> None:
        if len(self._state) <= MAX_TRACKED:
            return
        for path in list(self._state)[:-MAX_TRACKED]:
            self._state.pop(path, None)

    def _read(self, path: str, offset: int, size: int) -> bytes:
        with open(path, "rb") as fh:
            fh.seek(offset)
            return fh.read(max(0, size - offset))

    def _prime(self, state: _FileState) -> None:
        """建立基线：读文件头判断会话类型，然后把偏移拉到末尾。"""
        state.primed = True
        try:
            head = self._read(state.path, 0, HEAD_BYTES)
            text, _used = self._decode(head)
        except OSError:
            return
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict) and rec.get("type") == "session":
                depth = rec.get("delegationDepth")
                state.depth = int(depth) if isinstance(depth, int) else 0
                break
        # 子代理会话（子任务）不单独通知：它的结果最终体现在主会话那一轮里
        state.ignored = state.depth > 0
        try:
            state.offset = os.stat(state.path).st_size
        except OSError:
            state.offset = len(head)
        state.max_seq = 0

    def _drain(self, state: _FileState, events: list[dict]) -> None:
        try:
            size = os.stat(state.path).st_size
        except OSError:
            return
        if size < state.offset:              # 被截断/重写：从头重读，靠 seq 去重
            state.offset = 0
        if size == state.offset:
            return
        if size - state.offset > MAX_READ:   # 一口气涨太多：整文件重读
            state.offset = 0
        chunk = self._read(state.path, state.offset, size)
        text, used = self._decode(chunk)
        if used <= 0:
            return
        state.offset += used
        if text:
            self._consume(state, text, events)

    @staticmethod
    def _decode(buf: bytes) -> tuple[str, int]:
        """逐帧解压，返回(文本, 已消费字节)。

        半帧就停在帧边界，把字节留给下一轮——这是"可靠"的关键：
        文件是边写边读的，任何时刻都可能只读到半个帧。
        """
        dctx = _zstd.ZstdDecompressor()
        out: list[bytes] = []
        pos = 0
        while pos < len(buf):
            obj = dctx.decompressobj()
            try:
                piece = obj.decompress(buf[pos:])
            except _zstd.ZstdError:
                break
            if not getattr(obj, "eof", True):
                break                        # 帧还没写完
            unused = getattr(obj, "unused_data", b"") or b""
            used = len(buf) - pos - len(unused)
            if used <= 0:
                break
            out.append(piece)
            pos += used
        return b"".join(out).decode("utf-8", "replace"), pos

    def _consume(self, state: _FileState, text: str, events: list[dict]) -> None:
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            seq = rec.get("seq")
            if isinstance(seq, int):
                if seq <= state.max_seq:
                    continue                 # 重读也不会重复通知
                state.max_seq = seq
            kind = rec.get("type")
            data = rec.get("data")
            data = data if isinstance(data, dict) else {}
            if kind == "turn/start":
                turn = data.get("turn")
                at = rec.get("time")
                if isinstance(turn, int):
                    state.running_turn = turn
                    state.turn_started_at = (at / 1000.0) if isinstance(at, (int, float)) else time.time()
                    state.turn_starts[turn] = state.turn_started_at
            elif kind == "turn/end":
                turn = data.get("turn")
                turn = turn if isinstance(turn, int) else state.running_turn
                started = state.turn_starts.pop(turn, 0.0)
                end_ms = rec.get("time")
                end_at = (end_ms / 1000.0) if isinstance(end_ms, (int, float)) else time.time()
                state.running_turn = 0
                state.turn_started_at = 0.0
                events.append({
                    "kind": "turn_end",
                    "turn": turn,
                    "reason": _reason_of(data),
                    "seconds": max(0.0, end_at - started) if started else 0.0,
                })
            elif kind == "job/settled":
                events.append({"kind": "job_settled", "turn": state.running_turn})


def _reason_of(data: dict) -> str:
    """把 turn/end 的 reason 收敛成三档，界面只用这三档说话。"""
    raw = data.get("reason")
    if isinstance(raw, dict):
        raw = raw.get("kind") or raw.get("type") or ""
    raw = str(raw or "").lower()
    if "cancel" in raw or "abort" in raw or "interrupt" in raw:
        return "cancelled"
    if "fail" in raw or "error" in raw or "reject" in raw:
        return "failed"
    return "completed"
