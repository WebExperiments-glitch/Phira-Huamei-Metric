"""
phm_crawler.config —— 配置与默认值

全部可通过环境变量覆盖，便于 CI / Docker / 命令行使用。
环境变量前缀 PHM_，避免和其它项目冲突。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

PREFIX = "PHM_CRAWLER_"


def _env(name: str, default, cast=None):
    v = os.environ.get(PREFIX + name)
    if v is None:
        return default
    if cast is bool:
        return v.strip().lower() in ("1", "true", "yes", "on")
    if cast is None:
        return v
    return cast(v)


@dataclass
class Config:
    # API
    base_url: str = "https://api.phira.cn"
    chart_endpoint: str = "/chart/"
    record_endpoint: str = "/record/query/"
    page_size_max: int = 30            # 实测：>30 返回 403

    # 并发与限速
    workers: int = 48                  # 实测 48 线程无封禁
    rate_per_sec: float = 0.0          # 0 = 不限速；>0 时令牌桶限速
    auto_throttle: bool = True         # 连续 429/503 自动降速
    throttle_factor: float = 0.5       # 触发后并发乘数
    throttle_min: int = 4              # 并发下限

    # 重试与退避
    retries: int = 4
    backoff_base: float = 1.2          # 指数退避基数（秒）
    backoff_max: float = 30.0
    jitter: float = 0.6                # 随机抖动上限（秒）
    timeout_meta: int = 20
    timeout_file: int = 180

    # 断点与输出
    out_dir: str = r"G:\PHM-DATA"
    checkpoint_every: int = 50
    resume: bool = True

    # 指纹
    user_agents: tuple = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(compatible; phm-crawler/2.0; +research)",
    )
    rotate_ua: bool = True
    verify_ssl: bool = True            # 默认校验证书；关掉需显式环境变量 PHM_CRAWLER_VERIFY_SSL=false

    # 代理（可选；Phira 实测不需要，留接口）
    proxy_file: str = ""               # 每行 http://host:port
    proxy_fail_threshold: int = 3      # 连续失败 N 次淘汰

    @classmethod
    def from_env(cls) -> "Config":
        c = cls()
        c.base_url = _env("BASE_URL", c.base_url)
        c.workers = _env("WORKERS", c.workers, int)
        c.rate_per_sec = _env("RATE", c.rate_per_sec, float)
        c.auto_throttle = _env("AUTO_THROTTLE", c.auto_throttle, bool)
        c.retries = _env("RETRIES", c.retries, int)
        c.out_dir = _env("OUT_DIR", c.out_dir)
        c.verify_ssl = _env("VERIFY_SSL", c.verify_ssl, bool)
        c.proxy_file = _env("PROXY_FILE", c.proxy_file)
        return c
