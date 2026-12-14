"""
phm_crawler.http —— HTTP 会话层：限速 / 退避 / UA 轮换 / 代理 / 自动降速

这是整个包最关键的模块。抗封杀的核心不是 IP 池，而是：
  1. 指数退避 + 抖动（避免重试惊群）
  2. 令牌桶限速（可配 rate）
  3. AutoThrottle：连续限流时自动降并发（学 Scrapy/Scrapling）
  4. UA 轮换（Phira 实测必须带 UA，否则 403）
  5. 代理池健康检测（可选，Phira 用不上但留接口给别的站）
"""
from __future__ import annotations

import random
import ssl
import threading
import time
import urllib.request

from .config import Config
from .errors import THROTTLE, classify, should_retry


class TokenBucket:
    """简单令牌桶；rate<=0 时不限速。"""

    def __init__(self, rate: float):
        self.rate = float(rate)
        self.tokens = self.rate
        self.last = time.monotonic()
        self.lock = threading.Lock()

    def take(self):
        if self.rate <= 0:
            return
        while True:
            with self.lock:
                now = time.monotonic()
                self.tokens = min(self.rate,
                                  self.tokens + (now - self.last) * self.rate)
                self.last = now
                if self.tokens >= 1:
                    self.tokens -= 1
                    return
                wait = (1 - self.tokens) / self.rate
            time.sleep(wait)


class ProxyPool:
    """可选代理池：连续失败 N 次淘汰。Phira 不需要，留作通用能力。"""

    def __init__(self, path: str, fail_threshold: int = 3):
        self.items = []
        self.fails = {}
        self.lock = threading.Lock()
        if path:
            try:
                with open(path, encoding="utf-8") as f:
                    self.items = [ln.strip() for ln in f
                                  if ln.strip() and not ln.startswith("#")]
            except OSError:
                pass
        self.threshold = fail_threshold

    def get(self):
        with self.lock:
            if not self.items:
                return None
            return random.choice(self.items)

    def report(self, proxy, ok: bool):
        if not proxy:
            return
        with self.lock:
            if ok:
                self.fails.pop(proxy, None)
            else:
                n = self.fails.get(proxy, 0) + 1
                self.fails[proxy] = n
                if n >= self.threshold and proxy in self.items:
                    self.items.remove(proxy)


class Session:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.bucket = TokenBucket(cfg.rate_per_sec)
        self.proxies = ProxyPool(cfg.proxy_file, cfg.proxy_fail_threshold)
        self.ctx = ssl.create_default_context()
        if not cfg.verify_ssl:
            self.ctx.check_hostname = False
            self.ctx.verify_mode = ssl.CERT_NONE
        self._ua_i = 0
        self._ua_lock = threading.Lock()
        self._fail_streak = 0
        self._throttle_lock = threading.Lock()
        self.current_workers = cfg.workers
        self.stop = False

    def _ua(self):
        if not self.cfg.rotate_ua or len(self.cfg.user_agents) == 1:
            return self.cfg.user_agents[0]
        with self._ua_lock:
            ua = self.cfg.user_agents[self._ua_i % len(self.cfg.user_agents)]
            self._ua_i += 1
            return ua

    def _note_result(self, err):
        if not self.cfg.auto_throttle:
            return
        with self._throttle_lock:
            if err in THROTTLE:
                self._fail_streak += 1
                if self._fail_streak >= 3 and self.current_workers > self.cfg.throttle_min:
                    new = max(self.cfg.throttle_min,
                              int(self.current_workers * self.cfg.throttle_factor))
                    print("[autothrottle] 连续限流 %d 次：%d → %d 并发"
                          % (self._fail_streak, self.current_workers, new), flush=True)
                    self.current_workers = new
                    self._fail_streak = 0
            elif err is None:
                self._fail_streak = max(0, self._fail_streak - 1)

    def get(self, url: str, timeout: int = 30, retries: int | None = None):
        """返回 (bytes, err)。err=None 表示成功。永不抛异常。"""
        tries = self.cfg.retries if retries is None else retries
        last = "unknown"
        for attempt in range(tries):
            if self.stop:
                return None, "stopped"
            self.bucket.take()
            proxy = self.proxies.get()
            headers = {
                "User-Agent": self._ua(),
                "Accept": "application/json, application/octet-stream, */*",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Connection": "keep-alive",
            }
            if proxy:
                handler = urllib.request.ProxyHandler({"http": proxy, "https": proxy})
            else:
                handler = urllib.request.ProxyHandler({})
            opener = urllib.request.build_opener(
                handler, urllib.request.HTTPSHandler(context=self.ctx))
            try:
                req = urllib.request.Request(url, headers=headers)
                with opener.open(req, timeout=timeout) as r:
                    data = r.read()
                self.proxies.report(proxy, True)
                self._note_result(None)
                return data, None
            except Exception as e:  # noqa: BLE001
                last = classify(e)
                self.proxies.report(proxy, False)
                if not should_retry(last):
                    break
                if attempt < tries - 1:
                    delay = min(self.cfg.backoff_base * (2 ** attempt),
                                self.cfg.backoff_max)
                    delay += random.uniform(0, self.cfg.jitter)
                    time.sleep(delay)
        self._note_result(last)
        return None, last
