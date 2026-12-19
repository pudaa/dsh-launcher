# -*- coding: utf-8 -*-
"""GitHub API 请求的可选举证头：只读 Token 只发给 api.github.com。

为什么单独成模块
----------------
鲸坞有两处会读 GitHub API：桌面壳自己的 Release 更新（selfupdate）与
DSH 更新说明（updater.fetch_release_notes）。未登录时 GitHub 按 IP 只给
60 次/小时，连续检查更新或多人共用出口时会撞 403；用户在控制面板填一个
只读 Token 后，请求按该账号配额（通常 5000 次/小时）计，且不改变仓库权限
——公开仓库读操作不需要任何 scope。

安全边界
--------
- Token 只放进 `Authorization: Bearer ...`，且只在 URL 主机恰为
  `api.github.com` 时添加；github.com 网页、Release 资产、其它域名一律
  不带，避免把凭据带到重定向后的下载域名或第三方。
- Token 不写日志、不写异常消息、不拼进 URL。
- 每次请求现读 config，保存后下一次检查立即生效，无需重启。
"""
from __future__ import annotations

from . import config

#: 接受只读 Token 的唯一主机。
GITHUB_API_HOST = "api.github.com"


def normalize_token(value: object) -> str:
    """清理用户输入并做最小合法性检查。

    GitHub 令牌是可见 ASCII 字符（无空白）；空串表示不使用 Token（匿名）。
    直接粘贴带换行/首尾空格时先 strip；内部出现空白或非 ASCII 视为无效，
    返回空串（界面负责提示，调用方不会把非法值塞进 HTTP 头）。
    """
    if not isinstance(value, str):
        return ""
    token = value.strip()
    if not token:
        return ""
    if any(ch.isspace() or not ch.isascii() or not ch.isprintable()
           for ch in token):
        return ""
    return token


def current_token() -> str:
    """读取当前保存的 Token；未设置或损坏时返回空串（匿名）。"""
    try:
        return normalize_token(config.get("github_token", ""))
    except Exception:                                        # noqa: BLE001
        return ""


def is_github_api_url(url: str) -> bool:
    """是否指向 GitHub API（仅此主机的请求才允许携带 Token）。"""
    try:
        from urllib.parse import urlsplit
        u = urlsplit(str(url or ""))
        return (u.scheme.lower() == "https"
                and (u.hostname or "").lower() == GITHUB_API_HOST)
    except ValueError:
        return False


def auth_headers(url: str, base: dict | None = None,
                 token_value: str | None = None) -> dict:
    """为一次请求构造头：仅 api.github.com 且有有效 Token 时加 Authorization。

    @param url - 目标地址。
    @param base - 调用方已有头（保留，不覆盖其显式 Authorization）。
    @param token_value - 仅测试/内部显式传值；None 表示现读配置。
    @returns 新的头字典。
    """
    headers = dict(base or {})
    token = current_token() if token_value is None else normalize_token(token_value)
    if not token or not is_github_api_url(url):
        return headers
    if any(str(k).lower() == "authorization" for k in headers):
        return headers
    headers["Authorization"] = "Bearer " + token
    return headers
