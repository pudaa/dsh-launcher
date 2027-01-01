# -*- coding: utf-8 -*-
"""DSH 输入性能本地补丁（版本锁定、哈希校验、可逆、幂等）。

为什么放在鲸坞里：
  这些问题的根因在 DSH 上游的输入触发规则、补全菜单布局测量和逐键检索里，
  在官方修复前，鲸坞只能在本地安装的 DSH 包上做最小补丁。补丁只针对
  0.3.0-rc.5 的官方 npm 布局；版本不符或文件哈希不符一律拒绝写入并继续启动，
  不修改用户数据、不触碰 DSH_HOME。

当前补丁：
  1. input-trigger：斜杠 / 前一个字符是 < 时不再触发命令菜单（HTML 关闭标签 </u>）；
     MenuView 的溢出提示不再每次状态更新同步读 scrollHeight，只在候选组/数量或
     最大高度变化后下一帧测量。
  2. primitives：useAnchoredMaxHeight 只在打开/尺寸变化时测量，并用 rAF 合批，
     不再随每次菜单候选更新强制 getBoundingClientRect。
  3. ui-reference：非空 @ 查询延迟 120ms 再发 RPC，空查询仍立即请求。
  4. session-reference：会话候选索引缓存 3s（从构建完成后计时），避免每个按键重扫全部会话。

DSH 升级后若源码已变，哈希守卫会拒绝写入，鲸坞仍可正常启动。
"""
from __future__ import annotations

import hashlib
import os
import tempfile
from dataclasses import dataclass, field

SUPPORTED_VERSION = "0.3.0-rc.5"


@dataclass(frozen=True)
class PatchSpec:
    name: str
    package: str
    relpath: str
    orig_sha256: str
    patched_sha256: str
    edits: tuple[tuple[str, str], ...]


@dataclass
class PatchReport:
    applied: list[str] = field(default_factory=list)
    already: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    skipped: str | None = None

    @property
    def ok(self) -> bool:
        return not self.failed and self.skipped is None


class PatchError(RuntimeError):
    """补丁前置校验失败；调用方应记录并继续启动。"""


PATCHES: tuple[PatchSpec, ...] = (
    PatchSpec(
        name='斜杠边界 + 溢出提示布局读取去抖',
        package='dsh-client-ui-input-trigger',
        relpath='lib/client.js',
        orig_sha256='afb3114bd869aaae46f1f4e2e17b1d69218211ec683972968339b559f39ba42b',
        patched_sha256='e37b515a60473ba3e391e852149838652c50277174111ba795f4a8de31a6f10b',
        edits=(('if(char===`/`){if(prev===`/`)return false;if(prev===`:`&&index>=2&&!WHITESPACE.test(draft.charAt(index-2)))return false}', 'if(char===`/`){if(prev===`<`||prev===`/`)return false;if(prev===`:`&&index>=2&&!WHITESPACE.test(draft.charAt(index-2)))return false}'), ('const updateOverflowHint=(0,react.useCallback)(()=>{const viewport=viewportRef.current;setHasOverflowBelow(viewport!==null&&viewport.scrollTop+viewport.clientHeight<viewport.scrollHeight-1)},[]);(0,react.useLayoutEffect)(()=>{updateOverflowHint()},[state,maxHeight,updateOverflowHint]);', 'const updateOverflowHint=(0,react.useCallback)(()=>{const viewport=viewportRef.current;if(viewport===null)return;setHasOverflowBelow(viewport.scrollTop+viewport.clientHeight<viewport.scrollHeight-1)},[]);const overflowKey=state.open?state.groups.map(g=>`${g.source}:${g.status}:${g.items.length}`).join(`|`)+`::${maxHeight}`:``;(0,react.useEffect)(()=>{if(overflowKey===``)return;const frame=requestAnimationFrame(updateOverflowHint);return()=>cancelAnimationFrame(frame)},[overflowKey,updateOverflowHint]);')),
    ),
    PatchSpec(
        name='补全菜单高度测量去抖（rAF + ResizeObserver）',
        package='dsh-client-ui-primitives',
        relpath='lib/client.js',
        orig_sha256='61ee51dd5af12681961a3c2f7ad7d98596b721c663afb6682c0c3cb281213d2b',
        patched_sha256='d996bc11afb6361b969e07eed4a85a7920a93a83f519dcb3aa23237b3596ed40',
        edits=(('function useAnchoredMaxHeight(ref,cap,signal,margin=MARGIN){const[maxHeight,setMaxHeight]=(0,react.useState)(cap);(0,react.useLayoutEffect)(()=>{const el=ref.current;if(el===null)return;const fit=()=>{setMaxHeight(Math.min(cap,Math.max(0,el.getBoundingClientRect().bottom-overlayTopMargin(margin))))};fit();window.addEventListener(`resize`,fit);window.addEventListener(`scroll`,fit,true);return()=>{window.removeEventListener(`resize`,fit);window.removeEventListener(`scroll`,fit,true)}},[ref,cap,signal,margin]);return maxHeight}', 'function useAnchoredMaxHeight(ref,cap,signal,margin=MARGIN){const[maxHeight,setMaxHeight]=(0,react.useState)(cap);const open=signal!==null&&typeof signal===`object`&&`open` in signal?signal.open:signal;(0,react.useLayoutEffect)(()=>{const el=ref.current;if(el===null)return;let frame=0;let last=-1;const measure=()=>{frame=0;const next=Math.min(cap,Math.max(0,el.getBoundingClientRect().bottom-overlayTopMargin(margin)));if(next!==last){last=next;setMaxHeight(next)}};const schedule=()=>{if(frame===0)frame=requestAnimationFrame(measure)};measure();window.addEventListener(`resize`,schedule);window.addEventListener(`scroll`,schedule,true);let observer=null;if(typeof ResizeObserver!==`undefined`){const anchor=el.closest(`[data-composer-card]`);if(anchor!==null){observer=new ResizeObserver(schedule);observer.observe(anchor)}}return()=>{if(frame!==0)cancelAnimationFrame(frame);window.removeEventListener(`resize`,schedule);window.removeEventListener(`scroll`,schedule,true);if(observer!==null)observer.disconnect()}},[ref,cap,open,margin]);return maxHeight}'),),
    ),
    PatchSpec(
        name='@ 引用非空查询防抖 120ms',
        package='dsh-client-ui-reference',
        relpath='lib/client.js',
        orig_sha256='f708a14cb6fb5b6d857fe6a8012e385b36d25f186ac221a92f7892565b3563b9',
        patched_sha256='febaeec57662e4a36a484a466aee6034ffabfc643ebb86513125aaa78f61625c',
        edits=(('async candidates(session,{query,quoted,drilled,signal}){if(sessions.binding(session.sessionId)===void 0)', 'async candidates(session,{query,quoted,drilled,signal}){if(query!==``){await new Promise(resolve=>{if(signal.aborted)return resolve();const timer=setTimeout(resolve,120);signal.addEventListener(`abort`,()=>{clearTimeout(timer);resolve()},{once:true})});if(signal.aborted)return[]}if(sessions.binding(session.sessionId)===void 0)'),),
    ),
    PatchSpec(
        name='会话候选 3s 短缓存',
        package='dsh-session-reference',
        relpath='lib/index.js',
        orig_sha256='111160feaccd86c0d68b2b3db87818194830e74a99e14065aaffba78aa29d51b',
        patched_sha256='0dbc20ce6e40da9c3648b7f687ad178de9fbceb3e448ba0c462c4d5def275107',
        edits=(('\t\t\tconst records = (await settleWithCancellation(this.ctx.sessionQuery.listSessions(signal), signal)).filter((record) => record.header.id !== agent.id).map((record) => ({ record }));\n\t\t\tconst labelled = this.projectedLabels(records);\n\t\t\tconst index = this.candidateIndex?.update(labelled, candidateKeys) ?? new TextSearchIndex(labelled, candidateKeys);\n\t\t\tthis.candidateIndex = index;', '\t\t\tconst cache = this._candidateCache;\n\t\t\tconst now = Date.now();\n\t\t\tlet index;\n\t\t\tif (cache !== void 0 && cache.agentId === agent.id && cache.at + 3000 > now) {\n\t\t\t\tindex = cache.index;\n\t\t\t} else {\n\t\t\t\tconst records = (await settleWithCancellation(this.ctx.sessionQuery.listSessions(signal), signal)).filter((record) => record.header.id !== agent.id).map((record) => ({ record }));\n\t\t\t\tconst labelled = this.projectedLabels(records);\n\t\t\t\tindex = this.candidateIndex?.update(labelled, candidateKeys) ?? new TextSearchIndex(labelled, candidateKeys);\n\t\t\t\tthis.candidateIndex = index;\n\t\t\t\tthis._candidateCache = { agentId: agent.id, at: Date.now(), index };\n\t\t\t}'),),
    ),
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _package_dir(pkg_root: str, package: str) -> str | None:
    """定位官方 npm 布局里的子包：优先嵌套 node_modules，其次同 scope 兄弟目录。"""
    candidates = [
        os.path.join(pkg_root, "node_modules", "@deepseek-ai", package),
        os.path.join(os.path.dirname(pkg_root), package),
    ]
    for candidate in candidates:
        if os.path.isdir(candidate):
            return candidate
    return None


def _atomic_write(path: str, text: str) -> None:
    folder = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(prefix=".dsh-input-patch-", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(text.encode("utf-8"))
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _apply_one(path: str, spec: PatchSpec) -> str:
    raw = open(path, "rb").read()
    current = _sha256(raw)
    if current == spec.patched_sha256:
        return "already"
    if current != spec.orig_sha256:
        raise PatchError("文件哈希与 0.3.0-rc.5 基线不一致（可能已被其他补丁修改或 DSH 已升级），拒绝写入")
    text = raw.decode("utf-8")
    for original, replacement in spec.edits:
        if text.count(original) != 1:
            raise PatchError("原始锚点不唯一，拒绝写入")
        text = text.replace(original, replacement, 1)
    if _sha256(text.encode("utf-8")) != spec.patched_sha256:
        raise PatchError("替换结果哈希校验失败，拒绝写入")
    _atomic_write(path, text)
    return "applied"


def _rollback_one(path: str, spec: PatchSpec) -> str:
    raw = open(path, "rb").read()
    current = _sha256(raw)
    if current == spec.orig_sha256:
        return "already"
    if current != spec.patched_sha256:
        raise PatchError("当前文件不是本版本补丁产物，拒绝回滚")
    text = raw.decode("utf-8")
    for original, replacement in reversed(spec.edits):
        if text.count(replacement) != 1:
            raise PatchError("补丁锚点不唯一，拒绝回滚")
        text = text.replace(replacement, original, 1)
    if _sha256(text.encode("utf-8")) != spec.orig_sha256:
        raise PatchError("回滚结果哈希校验失败，拒绝写入")
    _atomic_write(path, text)
    return "restored"


def _apply_specs(pkg_root: str, specs: tuple[PatchSpec, ...] | list[PatchSpec]) -> PatchReport:
    report = PatchReport()
    for spec in specs:
        folder = _package_dir(pkg_root, spec.package)
        if folder is None:
            report.failed.append(f"{spec.name}：找不到包 {spec.package}")
            continue
        path = os.path.join(folder, spec.relpath)
        if not os.path.isfile(path):
            report.failed.append(f"{spec.name}：找不到文件 {spec.relpath}")
            continue
        try:
            status = _apply_one(path, spec)
        except Exception as exc:  # noqa: BLE001 - 单个补丁失败不影响其余补丁与启动
            report.failed.append(f"{spec.name}：{exc}")
            continue
        (report.applied if status == "applied" else report.already).append(spec.name)
    return report


def _rollback_specs(pkg_root: str, specs: tuple[PatchSpec, ...] | list[PatchSpec]) -> PatchReport:
    report = PatchReport()
    for spec in specs:
        folder = _package_dir(pkg_root, spec.package)
        if folder is None:
            report.failed.append(f"{spec.name}：找不到包 {spec.package}")
            continue
        path = os.path.join(folder, spec.relpath)
        if not os.path.isfile(path):
            report.failed.append(f"{spec.name}：找不到文件 {spec.relpath}")
            continue
        try:
            status = _rollback_one(path, spec)
        except Exception as exc:  # noqa: BLE001
            report.failed.append(f"{spec.name}：{exc}")
            continue
        (report.applied if status == "restored" else report.already).append(spec.name)
    return report


def apply_launcher_patches(pkg_root: str, version: str) -> PatchReport:
    """对已安装的 DSH 应用本地输入性能补丁；不支持的版本直接跳过。"""
    if version != SUPPORTED_VERSION:
        return PatchReport(skipped=f"版本 {version} 未适配（仅 {SUPPORTED_VERSION}）")
    return _apply_specs(pkg_root, PATCHES)


def rollback_launcher_patches(pkg_root: str, version: str) -> PatchReport:
    """回滚本版本的本地补丁；未打补丁或版本不符时不写入。"""
    if version != SUPPORTED_VERSION:
        return PatchReport(skipped=f"版本 {version} 未适配（仅 {SUPPORTED_VERSION}）")
    return _rollback_specs(pkg_root, PATCHES)


# ------------------------------------------------------------------ 自测

def selftest_checks() -> list[str]:
    """合成文件验证补丁机制（不需要安装 DSH，CI 精简模式也跑）。"""
    failures: list[str] = []

    def check(name: str, ok: bool, extra: str = "") -> None:
        print(f"    [{'OK  ' if ok else 'FAIL'}] {name}{('  ' + extra) if extra else ''}")
        if not ok:
            failures.append(name)

    original = "const answer = 40 + 2; // 原版\n"
    replacement = "const answer = 6 * 7; // 补丁后\n"
    fake = PatchSpec(
        name="合成补丁", package="dsh-client-ui-fake", relpath="lib/client.js",
        orig_sha256=_sha256(original.encode("utf-8")),
        patched_sha256=_sha256(replacement.encode("utf-8")),
        edits=((original, replacement),),
    )
    import shutil
    root = tempfile.mkdtemp(prefix="dsh-input-patch-selftest-")
    try:
        pkg_root = os.path.join(root, "node_modules", "@deepseek-ai", "dsh")
        target_dir = os.path.join(pkg_root, "node_modules", "@deepseek-ai", "dsh-client-ui-fake", "lib")
        os.makedirs(target_dir, exist_ok=True)
        target = os.path.join(target_dir, "client.js")
        with open(target, "wb") as fh:
            fh.write(original.encode("utf-8"))

        r1 = _apply_specs(pkg_root, [fake])
        check("合成补丁首次应用成功", r1.ok and len(r1.applied) == 1, str(r1))
        check("应用后内容为补丁版", open(target, "rb").read() == replacement.encode("utf-8"))
        r2 = _apply_specs(pkg_root, [fake])
        check("重复应用幂等（already）", r2.ok and len(r2.already) == 1, str(r2))
        r3 = _rollback_specs(pkg_root, [fake])
        check("回滚成功", r3.ok and len(r3.applied) == 1, str(r3))
        check("回滚后逐字节还原", open(target, "rb").read() == original.encode("utf-8"))
        r4 = _rollback_specs(pkg_root, [fake])
        check("重复回滚幂等", r4.ok and len(r4.already) == 1, str(r4))

        with open(target, "wb") as fh:
            fh.write(b"tampered by another patch\n")
        r5 = _apply_specs(pkg_root, [fake])
        check("哈希不符时拒绝写入", not r5.ok and r5.failed and not r5.applied, str(r5))
        check("拒绝后文件不被改动", open(target, "rb").read() == b"tampered by another patch\n")

        unsupported = apply_launcher_patches(pkg_root, "9.9.9")
        check("未适配版本直接跳过", unsupported.skipped is not None and not unsupported.applied and not unsupported.failed)
        check("真实补丁表非空且哈希格式有效", len(PATCHES) >= 4 and all(
            len(s.orig_sha256) == 64 and len(s.patched_sha256) == 64 for s in PATCHES
        ))
        check("input-trigger 含两处编辑", any(len(s.edits) == 2 for s in PATCHES))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return failures


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="DSH 输入性能本地补丁")
    parser.add_argument("action", choices=["apply", "rollback", "status", "selftest"])
    parser.add_argument("--pkg-root", default="")
    parser.add_argument("--version", default=SUPPORTED_VERSION)
    args = parser.parse_args()
    if args.action == "selftest":
        raise SystemExit(1 if selftest_checks() else 0)
    if not args.pkg_root:
        raise SystemExit("--pkg-root 必填（DSH 的 node_modules/@deepseek-ai/dsh 目录）")
    if args.action == "apply" or args.action == "status":
        report = apply_launcher_patches(args.pkg_root, args.version)
    else:
        report = rollback_launcher_patches(args.pkg_root, args.version)
    print("skipped:", report.skipped)
    print("applied/restored:", report.applied)
    print("already:", report.already)
    print("failed:", report.failed)
    raise SystemExit(0 if report.ok else 2)
