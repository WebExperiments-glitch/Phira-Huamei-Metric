"""
phm_crawler.errors —— 错误分类与重试策略

设计原则（参考 Scrapy / Scrapfly 的实践）：
  - 永久错误（404 / 403 / parse）不重试，直接落盘为 fail
  - 临时错误（timeout / network / 429 / 5xx）指数退避重试
  - 每一类都有明确计数，便于判断是否被封
"""
from __future__ import annotations

import urllib.error

# 永久失败：重试无意义
PERMANENT = frozenset({"not_found", "forbidden", "parse", "no_file", "no_chart"})
# 限流相关：触发自动降速
THROTTLE = frozenset({"rate_limit", "http_429", "http_503"})
# 明确可重试的临时错误。用白名单而不是黑名单：
# 未知错误（unknown / 新的异常类名）宁可不重试落入 fail，也不能无限重试卡死。
# 这是审计抓到的漏网之鱼：classify 已归 unknown，但旧版 should_retry 放行。
RETRYABLE = frozenset({
    "timeout", "network", "ssl", "http_429", "http_503",
    "http_5xx", "rate_limit", "exhausted",
})


def classify(exc: BaseException) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        code = exc.code
        if code == 404:
            return "not_found"
        if code == 403:
            return "forbidden"
        if code == 429:
            return "http_429"
        if code == 503:
            return "http_503"
        if 500 <= code < 600:
            return "http_5xx"
        return "http_%d" % code
    name = type(exc).__name__
    if name in ("TimeoutError", "socket.timeout"):
        return "timeout"
    if "SSL" in name or "Certificate" in name:
        return "ssl"
    if "URLError" in name or "Connection" in name:
        return "network"
    if "JSONDecode" in name:
        return "parse"
    if isinstance(exc, ValueError):
        return "parse"
    # 未知异常统一归入 unknown，而不是把类名当错误码。
    # 原因：类名（如 Exception / KeyboardInterrupt）进入 should_retry 会被
    # 当成临时错误无限重试，开源用户会卡死。
    return "unknown"


def should_retry(err: str) -> bool:
    # 白名单：只有明确已知的临时错误才重试。
    # unknown 及任何新出现的错误码一律不重试，避免开源用户卡死在无限循环里。
    return err in RETRYABLE
