# -*- coding: utf-8 -*-
"""任务提示旁路的自测：合成会话文件 → 验证只读解析的每条边界。

CI 里跑（不需要 DSH、不联网、不碰用户数据）：它同时守住两件事——
1. `dsh_host/sessionwatch.py` 的行为没坏（历史不重放、半帧不消费、seq 去重、
   子代理会话跳过、坏数据不崩）；
2. 打包/CI 环境里 **zstandard 真的装上了**——缺了它功能会静默关闭，
   这条断言会让问题在发版前暴露，而不是等用户"怎么没提示"。

    python tools/sessionwatch_selftest.py
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

try:
    import zstandard as zstd
except Exception:                                                # noqa: BLE001
    print("  [FAIL] 依赖缺失：zstandard 未安装，任务提示会静默关闭")
    raise SystemExit(1)

from dsh_host import sessionwatch                                # noqa: E402


def main() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool, extra: str = "") -> None:
        print("  [%s] %s%s" % ("OK  " if ok else "FAIL", name,
                               ("  " + str(extra)) if extra else ""))
        if not ok:
            failures.append(name)

    def frame(text: str) -> bytes:
        return zstd.ZstdCompressor().compress(text.encode("utf-8"))

    def rec(rtype: str, seq: int | None = None, data=None, t_ms: int | None = None) -> str:
        item = {"type": rtype}
        if seq is not None:
            item["seq"] = seq
        if t_ms is not None:
            item["time"] = t_ms
        if data is not None:
            item["data"] = data
        return json.dumps(item, ensure_ascii=False) + "\n"

    root = tempfile.mkdtemp(prefix="sw-selftest-")
    try:
        ws = os.path.join(root, "--ws--")
        os.makedirs(ws)
        main_dir = os.path.join(ws, "session-main")
        os.makedirs(main_dir)
        main_file = os.path.join(main_dir, "session.v4.jsonl.zstd")

        def append(*chunks: bytes) -> None:
            with open(main_file, "ab") as fh:
                for chunk in chunks:
                    fh.write(chunk)

        with open(main_file, "wb") as fh:
            fh.write(frame(rec("session", data={"delegationDepth": 0})))

        watcher = sessionwatch.SessionWatcher(root=root)
        check("可定位会话目录", watcher.available is True)
        check("首次建立基线时不重放历史", watcher.poll() == [])

        append(frame(rec("turn/start", 10, {"turn": 1}, 1_000_000)),
               frame(rec("turn/end", 11, {"turn": 1, "reason": {"kind": "completed"}},
                         1_133_000)))
        events = watcher.poll()
        ok = (len(events) == 1 and events[0]["kind"] == "turn_end"
              and events[0]["reason"] == "completed"
              and abs(events[0]["seconds"] - 133.0) < 0.01)
        check("识别一轮结束并算出用时", ok, events)
        check("重复读取不重复通知", watcher.poll() == [])

        blob = (frame(rec("turn/start", 20, {"turn": 2}, 2_000_000))
                + frame(rec("turn/end", 21, {"turn": 2, "reason": {"kind": "failed"}},
                            2_010_000)))
        half = len(blob) // 2
        append(blob[:half])
        check("半帧不消费、不崩溃", watcher.poll() == [])
        append(blob[half:])
        events = watcher.poll()
        check("补齐后按失败处理", len(events) == 1 and events[0]["reason"] == "failed",
              events)

        append(frame("这不是 JSON\n"))
        check("坏行不崩溃", watcher.poll() == [])

        sub_dir = os.path.join(ws, "session-sub")
        os.makedirs(sub_dir)
        sub_file = os.path.join(sub_dir, "session.v4.jsonl.zstd")
        with open(sub_file, "wb") as fh:
            fh.write(frame(rec("session", data={"delegationDepth": 1})))
            fh.write(frame(rec("turn/start", 1, {"turn": 1}, 4_000_000)))
            fh.write(frame(rec("turn/end", 2, {"turn": 1, "reason": {"kind": "completed"}},
                               4_002_000)))
        check("子代理会话不单独提示", sessionwatch.SessionWatcher(root=root).poll() == [])

        missing = sessionwatch.SessionWatcher(root=os.path.join(root, "missing"))
        check("目录不存在时安全", missing.poll() == [] and missing.available is False)

        saved = sessionwatch._zstd
        sessionwatch._zstd = None
        try:
            degraded = sessionwatch.SessionWatcher(root=root)
            check("缺 zstandard 时自动关闭", degraded.available is False
                  and degraded.poll() == [])
        finally:
            sessionwatch._zstd = saved
    finally:
        shutil.rmtree(root, ignore_errors=True)

    if failures:
        print("\n用例失败：" + "、".join(failures))
        return 1
    print("\n任务提示自测通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
