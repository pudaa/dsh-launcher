"""Chromium 引擎侧的 JS 兼容垫片。

为什么需要它：DSH 前端随版本升级会用到**较新的 JS 内置方法**，而鲸坞内嵌的是
QtWebEngine 自带的 Chromium（6.11.3 = Chromium 140），版本跟着 PySide6 走、
不跟系统浏览器走。于是同一个页面上：系统浏览器正常，鲸坞里直接报
`TypeError: ... is not a function`。

具体案例（2026-11-29）：DSH 0.2.2-rc.5 的文档预览用 pdfjs-dist 6.3.289，
其 `WorkerTransport` 用 `Map.prototype.getOrInsertComputed` 缓存方法 Promise；
Chromium 140 没有这个方法，打开 PDF/Word 预览就显示
"无法显示 PDF：this[#methodPromises].getOrInsertComputed is not a function"。

为什么在壳里补、而不是等 DSH 或升级 Qt：
1. DSH 是 developer preview，前端随时可能再加新方法——壳必须有兜底，否则
   每次 DSH 更新都可能重演"浏览器能用、鲸坞不能用"；
2. 6.11.3 是 6.11 线终版且含 QTBUG-142165 修复，6.12 线**不含**该修复
   （见 docs/webengine-angle-crash.md），为补一个 JS 方法去换引擎得不偿失；
3. 垫片只做特性探测，方法已存在就原样不动，不改变任何已有语义。

注入时机是 `DocumentCreation` + `MainWorld` + 子框架：必须早于页面自己的脚本，
否则 pdf.js 模块一执行就已经拿到未定义的函数。
"""
from __future__ import annotations


SCRIPT_NAME = "dsh-chromium-compat"

#: 垫片本体。**不要**把方法写成箭头函数或简写：Worker 侧靠
#: `Function.prototype.toString` 取同一份源码再执行一遍，源码必须自包含。
SHIM_JS = r"""
(function () {
  'use strict';

  // 同一个源既跑在页面里，也跑在 Worker 里（见下面的 createObjectURL 补丁），
  // 所以一切以 globalThis 为准，不引用 window/document。
  var g = typeof globalThis !== 'undefined' ? globalThis : self;

  function __dshChromiumCompat() {
    var scope = typeof globalThis !== 'undefined' ? globalThis : self;

    // 只在缺失时定义；已存在（未来的 Chromium 原生实现）时一动不动。
    function define(proto, name, fn) {
      if (!proto || typeof proto[name] === 'function') return false;
      try {
        Object.defineProperty(proto, name, {
          value: fn, writable: true, enumerable: false, configurable: true
        });
        return true;
      } catch (e) {
        return false;
      }
    }

    // TC39 upsert 提案：键不存在才插入，返回最终的值。
    function getOrInsert(key, value) {
      if (this.has(key)) return this.get(key);
      this.set(key, value);
      return value;
    }

    // 计算版：键不存在才调用回调（回调收到 key），插入并返回结果。
    // 回调抛异常时不写入任何东西。
    function getOrInsertComputed(key, callback) {
      if (this.has(key)) return this.get(key);
      if (typeof callback !== 'function') {
        throw new TypeError('getOrInsertComputed: callback is not a function');
      }
      var value = callback(key);
      this.set(key, value);
      return value;
    }

    define(scope.Map && scope.Map.prototype, 'getOrInsert', getOrInsert);
    define(scope.Map && scope.Map.prototype, 'getOrInsertComputed', getOrInsertComputed);
    define(scope.WeakMap && scope.WeakMap.prototype, 'getOrInsert', getOrInsert);
    define(scope.WeakMap && scope.WeakMap.prototype, 'getOrInsertComputed', getOrInsertComputed);
  }

  if (!g.__dshChromiumCompat) {
    try {
      Object.defineProperty(g, '__dshChromiumCompat', {
        value: __dshChromiumCompat, writable: true, configurable: true
      });
    } catch (e) { /* 极端情况下退化成直接执行 */ }
    __dshChromiumCompat();
  }

  // Worker 是独立全局，页面注入到不了那里；DSH 的 PDF worker 恰好是用
  // Blob(text/javascript) + createObjectURL 起的。这里给"脚本类 Blob"前置
  // 同一份垫片源码——只补缺失方法，对 Worker 自身代码无副作用。
  try {
    if (typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function'
        && typeof Blob !== 'undefined' && !URL.createObjectURL.__dshCompatPatched) {
      var original = URL.createObjectURL;
      var patched = function (object) {
        try {
          if (object instanceof Blob
              && /^(?:text|application)\/(?:x-)?(?:java|ecma)script$/i.test(object.type || '')) {
            object = new Blob(['(' + __dshChromiumCompat.toString() + ')();\n', object],
                              { type: object.type });
          }
        } catch (e) { /* 补丁失败就按原样创建，别影响页面 */ }
        return original.call(URL, object);
      };
      patched.__dshCompatPatched = true;
      URL.createObjectURL = patched;
    }
  } catch (e) { /* 没有 URL/Blob 的极端环境忽略 */ }
})();
"""


def install(profile) -> bool:
    """把垫片挂到 profile 上：本 profile 的每个页面（含子框架）都会执行。

    幂等：重复调用不会叠加脚本。返回是否新装（自测用）。
    """
    if profile is None:
        return False
    scripts = profile.scripts()
    try:
        # PySide6 的 find() 未命中时返回**空对象**而不是 None，只能看 name()。
        found = scripts.find(SCRIPT_NAME)
        if found is not None and found.name() == SCRIPT_NAME:
            return False
    except Exception:                                          # noqa: BLE001
        pass

    # 延迟导入：本模块会被主窗口在启动时导入，而 WebEngine 的库要到建视图时
    # 才该出现（2026-12-09，见 dsh_ui/devtools 的 _LAZY_MODULES）。
    from PySide6.QtWebEngineCore import QWebEngineScript
    script = QWebEngineScript()
    script.setName(SCRIPT_NAME)
    script.setSourceCode(SHIM_JS)
    script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
    script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
    # 预览面板里的 HTML 文档跑在 iframe 里；子框架也必须有，成本几乎为零。
    script.setRunsOnSubFrames(True)
    scripts.insert(script)
    return True
