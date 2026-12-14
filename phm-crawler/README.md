# phm-crawler

P.H.M. 的 **Phira 数字档案库采集平台**。

> **数据不开源，爬虫开源。**

Phira 的谱面随时会下架；谱面一下架，它的玩家成绩也一起消失。
这套工具做的事只有一件：**抢在消失之前，把谱面、音频、元数据、成绩完整存下来**，并且持续盯着。

---

## 三层架构（为什么混用语言）

不是因为"高科技"，是三种负载特性不同，实测数据支撑：

| 层 | 语言 | 职责 | 实测依据 |
|---|---|---|---|
| 主控 / 巡检 / 增量 | Python | CLI、diff、生命周期、自愈 | 改一行就生效，零第三方依赖 |
| 高并发下载 | Go | 300 协程抓谱面（可升 600） | 300 并发健康失败率 0%；goroutine 扛得住 |
| 归档 / 压缩 | Rust | 流式过滤、zstd 分卷 | 解压 2,772 MB/s（Python 777），快 3.6× |

**关键认知**：解压是 CPU 密集 → Rust 占优；下载是网络 I/O → Go 占优；
逻辑复杂且常改 → Python 占优。**不是单一语言能全赢的。**

详见 `docs/ARCHITECTURE.md`。

## 核心能力

- **全天候守护**：登录自启、崩溃自愈、单实例锁，关掉会话窗口照跑
- **抢新谱**：每轮抓全量在线清单 diff，新增 10 分钟内下载
- **失败自动爬**：`network`/`timeout` 自动重试，`not_found`（下架）永久跳过
- **成绩增量**：count 涨了才爬新增页；分层巡检（hot 每轮 / warm 每 6 轮 / cold 每 48 轮）
- **完整存档**：`source.pez` 原样保存，含 mp3/flac/ogg 音频与曲绘
- **生命周期**：记录每张谱 first_seen / last_seen / retired_at
- **归档加速**：分卷 tar.zst，HDD 上 498 MB/s（散文件写只有 21 MB/s，24× 差距）

## 可靠性闸门（开源前跑过）

```bash
python tests/audit.py
```

9 项全部通过：Python selftest、Go build、Rust 往返校验、PEC/多音频格式回归、
错误分类回归、断点续传、单实例锁与自愈调用链、零依赖检查、API 小样本。

**每一项都对应一个实战踩过的坑**，详见 `docs/ARCHIVE-OPS.md`。

## 快速开始

```bash
# 审计（先跑这个）
python tests/audit.py

# 单轮巡检 + 抢谱面 + 抢成绩
python tools/phmarchive.py once --out G:/PHM-DATA --workers 300

# 常驻（无时无刻）
python tools/phmarchive.py daemon --out G:/PHM-DATA --interval 600 --workers 300

# 看档案库状态
python tools/phmarchive.py status --out G:/PHM-DATA

# Windows 计划任务（开机自启，不依赖会话）
powershell -File phm-crawler/install-task.ps1
```

纯 Python 包也可独立使用：

```bash
cd phm-crawler
python -m phm_crawler selftest
python -m phm_crawler charts --ids ../data/missing-chart-ids.txt --workers 48 --resume
python -m phm_crawler charts --retry-all-failed
python -m phm_crawler status
```

配置支持环境变量（前缀 `PHM_CRAWLER_`）：

```bash
PHM_CRAWLER_WORKERS=48
PHM_CRAWLER_OUT_DIR=G:\PHM-DATA
PHM_CRAWLER_RATE=10          # 0 = 不限速
PHM_CRAWLER_RETRIES=4
PHM_CRAWLER_VERIFY_SSL=false # 默认 true 校验证书；仅证书链异常时显式关闭
PHM_CRAWLER_PROXY_FILE=proxies.txt
```

## 目录

```
phm-crawler/
  phm_crawler/          Python 主控包（CLI / 断点 / HTTP / 错误分类 / 任务）
  go/phmfetch/          Go 高并发下载器（单二进制）
  rust/phmzip/          Rust 归档器（filter / pack / extract / list / bench）
  tests/audit.py        可靠性审计闸门
  docs/
    DESIGN.md           为什么选 Python（早期设计）
    ARCHITECTURE.md     三层混合架构与实测数据
    ARCHIVE-OPS.md      运维手册：4 个实战坑、性能基线、失败码表
  install-task.ps1      Windows 计划任务注册
  run-archive-daemon.cmd
```

档案库工具 `tools/phmarchive.py`、`tools/phmwatch.py`、`tools/verify_archive.py`
位于主仓库 `tools/` 下——它们是 P.H.M. 的一部分，不单独成仓。

## 设计取舍

- **不做分块下载**：Surge / aria2 的分块适合几个大文件；这里是 11,771 个 7 MB 小文件，分块无收益
- **不做代理池**：Phira 实测只查 UA，无 IP 封禁；留了接口，默认关
- **不做 TLS 指纹伪装**：纯 JSON API，无 Cloudflare / JA3 检查
- **分层增量而非每轮全查**：9,824 张每轮查 count 要 5 分钟，分层后降到 40 秒

参考过 GitHub 上的 Surge / wsshow/dl / rock-rabbit/rain，借鉴了 WorkerPool 与
错误分类，没有照搬分块逻辑。

## 许可

GPL-3.0，与主仓一致（见仓库根目录 `LICENSE`）。数据（谱面、成绩）不在此仓库。
