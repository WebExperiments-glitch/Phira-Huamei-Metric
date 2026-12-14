# 档案库运维手册

> 2026-12-14 建立。这份文档记录**实战中踩过的坑**，不是设计愿景。

## 当前状态（2026-12-14 21:00）

```
G:\PHM-DATA\
  charts\{id}\source.pez     完整存档（含音频+曲绘+谱面）
  charts\{id}\meta.json      元数据快照
  scores\{id}.jsonl          玩家成绩（增量）
  meta\snapshots\            在线清单快照（可回溯任意时刻）
  meta\lifecycle.jsonl       生命周期：first_seen / last_seen / retired_at
  meta\score-progress.jsonl  成绩抓取进度（count / crawled）
  meta\rounds.jsonl          每轮巡检日志
  logs\checkpoint-go.jsonl   Go 下载器断点
```

## 一条命令跑一轮

```bash
python tools/phmarchive.py once --out G:/PHM-DATA --workers 300 --score-workers 48
```

常驻：

```bash
python tools/phmarchive.py daemon --interval 600 --workers 300
```

## ⚠ 四个实战踩过的坑（都是自检抓出来的）

### 1. 格式误判：PEC 不是 JSON

**现象**：校验器报 116 张 `no_chart`。
**真因**：这些是 PEC 格式（`.pec`），不是 RPE 的 `.json`。

```
10052/source.pez → ['Essence.mp3', 'Essence.pec', 'Essence.png', 'info.yml']
```

**历史血案**：项目早期就因把 PEC 误判成空谱，丢了 1.4 万音符。
**规则**：谱面文件认 `.json` / `.pec` / `.yml`；音频认 `.mp3/.ogg/.oga/.wav/.flac/.m4a/.aac`。

### 2. 熔断误判：下架谱不是"失败"

**现象**：300 并发永远升不上去，失败率显示 4.14%。
**真因**：11 个失败全是 `not_found`（谱面已下架），被计入健康失败率。

**修复**：Go 下载器拆成 `soft`（not_found）和 `hard`（network/timeout）。
修复后健康失败率 0.00%，顺利升到 300。

**规则**：把「预期结果」和「异常」混进一个指标，会得到错误的自动决策。

### 3. 瞬时过载：并发不是设了就行

**现象**：300 并发跑 13 分钟，20:11 一分钟内爆 70 个 network。
**真因**：升压瞬间的连接风暴，不是持续性问题。

**修复**：`--retry-failed --only-err network`，降到 120 重跑 → **113/113 全成功**。

**规则**：300 可用，但**必须配重试**。高并发 + 无重试 = 档案不完整。

### 4. 快照 diff 顺序

**现象**：第二次巡检 diff 永远是 0。
**真因**：在写本次快照**之后**才读上一个快照，读到的是刚写的。

**修复**：先读 prev，再写 cur。

## 性能基线（本机实测）

| 操作 | 吞吐 | 备注 |
|---|---:|---|
| 巡检全量 9,824 张 | 34.2s / 328页 | 24 线程 |
| 谱面下载 120 并发 | ~2.6 张/s | 网络受限 |
| 成绩：串行翻页 | 40s/张 | 单张 6 万条 = 2,000 页 |
| 成绩：谱内并发 6 | 16.7s/张 | **2.4× 提升** |
| Rust 打包 tar.zst | 498 MB/s | |
| Rust 解压 | 1,290 MB/s | |

## 容量

| 数据 | 数量 | 体积 |
|---|---:|---:|
| 谱面（含音频） | 11,771 | 70.6 GB |
| 成绩 | 9,824 × 6MB | ~59 GB |
| 归档压缩后 | 同上 | ~40 GB（zstd） |

200 样本 HEAD 实测：平均 6.00 MB / 中位 4.27 MB / p90 11.31 MB / 最大 37.5 MB。

## 校验命令

```bash
python tools/verify_archive.py
```

输出完整率，异常写到 `logs/archive-bad.txt`。

## 失败码表

| 码 | 含义 | 处理 |
|---|---|---|
| `not_found` | 谱面已下架 | 永久，记录 retired_at，存档保留 |
| `network` | 连接抖动 | 可重试，`--retry-failed --only-err network` |
| `timeout` | 超时 | 可重试 |
| `rate_limit` | 429/503 | 长退避 |
| `forbidden` | 403 | 连续 5 次熔断全局 |
| `parse` | 返回体异常 | 人工看 |
| `no_audio` | 校验器误报常见 | 先查 flac/ogg |
| `no_chart` | 校验器误报常见 | 先查 pec |

## GitHub 参考过的实现

| 项目 | 借鉴点 |
|---|---|
| `Surge`（比 aria2c 快 1.38×） | WorkerPool、慢连接淘汰、SQLite 状态 |
| `wsshow/dl` | 断点续传、代理支持、事件回调 |
| `rock-rabbit/rain` | 分块、限速、进度监听 |

**没有照搬分块下载**——我们是 11,771 个 7MB 小文件，不是几个大文件，分块无收益。
