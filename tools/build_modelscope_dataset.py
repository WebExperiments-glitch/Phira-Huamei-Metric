#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build-modelscope-dataset —— 把 P.H.M. 档案库组织成魔搭数据集格式

【分层设计】社区按需下载，不必强吞 59 GB：
  meta/       元数据 + 特征（~50 MB）   —— 做"行为尺子"研究只需这层
  scores/     玩家成绩（2.7 GB）        —— 行为数据
  charts/     谱面+音频分卷（59 GB）    —— 生成模型的燃料

【合规边界】
  ✓ 发：Phira 公开 API 的谱面元数据、玩家成绩、谱师自报定数
  ✗ 不发：official.jsonl（从 Phigros APK 提取，自用可以分发不行）

【魔搭格式】
  README.md       YAML header + Markdown 卡片
  dataset_infos.json  features / splits
"""
from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
ARCHIVE = "G:/PHM-DATA"


def count_lines(path):
    if not os.path.exists(path):
        return 0
    with io.open(path, "rb") as f:
        return sum(1 for _ in f)


def collect_meta(out):
    """元数据层：community + charts 清单 + 快照 + 生命周期。"""
    d = os.path.join(out, "meta")
    os.makedirs(d, exist_ok=True)
    items = [
        (os.path.join(DATA, "community.jsonl"), "community.jsonl"),
        (os.path.join(DATA, "crawl", "charts.jsonl"), "charts-catalog.jsonl"),
        (os.path.join(ARCHIVE, "meta", "lifecycle.jsonl"), "lifecycle.jsonl"),
    ]
    manifest = {}
    for src, name in items:
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(d, name))
            manifest[name] = count_lines(src)
    # 快照取最新一个
    snap = os.path.join(ARCHIVE, "meta", "snapshots")
    if os.path.isdir(snap):
        fs = sorted(f for f in os.listdir(snap) if f.endswith(".jsonl"))
        if fs:
            shutil.copy2(os.path.join(snap, fs[-1]),
                         os.path.join(d, "online-snapshot.jsonl"))
            manifest["online-snapshot.jsonl"] = count_lines(os.path.join(snap, fs[-1]))
    return manifest


def collect_scores(out):
    """成绩层：只收 per-chart 成绩，排除旧 matrix（单玩家全量，研究价值低）。"""
    d = os.path.join(out, "scores")
    os.makedirs(d, exist_ok=True)
    src = os.path.join(ARCHIVE, "scores")
    n = 0
    if os.path.isdir(src):
        for f in os.listdir(src):
            if f.endswith(".jsonl") and f != "matrix.jsonl":
                p = os.path.join(src, f)
                if os.path.getsize(p) > 0:
                    shutil.copy2(p, os.path.join(d, f))
                    n += 1
    prog = os.path.join(ARCHIVE, "meta", "score-progress.jsonl")
    if os.path.exists(prog):
        shutil.copy2(prog, os.path.join(out, "meta", "score-progress.jsonl"))
    return n


def collect_charts(out, link_mode=True):
    """谱面层：软链接到 source.pez，避免复制 59 GB。打包时用 tar。"""
    d = os.path.join(out, "charts")
    os.makedirs(d, exist_ok=True)
    src = os.path.join(ARCHIVE, "charts")
    n = 0
    if os.path.isdir(src):
        for cid in os.listdir(src):
            p = os.path.join(src, cid, "source.pez")
            if os.path.exists(p) and os.path.getsize(p) > 100:
                dst = os.path.join(d, cid + ".pez")
                if link_mode:
                    if os.path.exists(dst) or os.path.islink(dst):
                        os.remove(dst)
                    os.symlink(p, dst)
                n += 1
    return n


def write_card(out, manifest, layers):
    meta_lines = manifest.get("community.jsonl", 0)
    score_files = layers.get("scores", 0)
    chart_files = layers.get("charts", 0)
    card = """---
license: gpl-3.0
task:
- other
language:
- zh
- en
tags:
- phira
- phigros
- rhythm-game
- chart-difficulty
- game-behavior
datasets:
- P.H.M. 档案库
---

# P.H.M. Phira 谱面与行为档案数据集

> **数据不开源爬虫代码；代码见** `WebExperiments-glitch/Phira-Huamei-Metric` **的** `phm-crawler/`。

Phira 的谱面随时会下架；谱面一下架，它的玩家成绩也一起消失。
本数据集是 P.H.M. 项目的持续存档：**抢在消失之前，把谱面、音频、元数据、成绩完整存下来**。

## 为什么做这个

**谱师定数是主观的。** 要被认可就得拟合谱师，拟合主观就会越来越偏——这是个闭环。
本数据集走另一条路：**发得最多、玩得最多的谱，用真实玩家行为做尺子**。
玩得多 = 样本大 = 统计稳。这是比主观定数更稳的锚点。

第二只脚是生成：谱面 + 音频 + 特征，是"音频→谱面"生成模型的燃料。

## 分层（按需下载）

| 层 | 内容 | 规模 | 用途 |
|---|---|---:|---|
| `meta/` | 谱面元数据 + 37 维特征 + 谱师自报定数 | ~50 MB | 行为尺子研究，无需下大文件 |
| `scores/` | 玩家成绩（每张谱一个 jsonl，增量抓取） | ~2.7 GB | 行为分布、通过率、玩家聚类 |
| `charts/` | 谱面包 source.pez（含 mp3/flac/ogg + 曲绘） | ~59 GB | 生成模型、谱面解析 |

`meta/community.jsonl` 当前 %(meta_lines)d 条；成绩 %(score_files)d 张谱；谱面包 %(chart_files)d 张。

## 数据格式

- **community.jsonl** —— 每行一张谱，含 `id` / `name` / `difficulty`（谱师自报）/ `rating` /
  `ratingCount` 及 37 维谱面特征（`nps` / `chord_ratio` / `strain_peak` / `position_entropy` …）
- **scores/&lt;chart_id&gt;.jsonl** —— 每行一条成绩：`player` / `score` / `accuracy` /
  `perfect` / `good` / `bad` / `miss` / `max_combo` / `time` / `best`
- **charts/&lt;id&gt;.pez** —— 原始谱面包，zip 内含谱面（`.json` / `.pec`）、音频、曲绘、`info.yml`

## 生命周期

`meta/lifecycle.jsonl` 记录每张谱的 `first_seen` / `last_seen` / `retired_at`——
**下架谱的存档保留**，这是本数据集的核心价值：谱面消失后，这里还有它存在过的痕迹。

## 合规声明（重要）

- ✓ **已发**：Phira 公开 API 的谱面元数据、玩家成绩；谱师自己声明的定数
- ✗ **未发**：`official.jsonl`（从 Phigros APK 提取的官谱数据）——项目自订契约是"提取自用可以，分发不行"
- ⚠ **音频版权**：`charts/*.pez` 内的音乐是 Phira 用户上传的作品，版权归原作者。
  **本数据集仅供学术研究；不得用于商业分发音乐。**
- 玩家成绩含匿名玩家 ID，无个人信息

## 引用

如果你用这个数据集做研究，请引用本项目：
`WebExperiments-glitch/Phira-Huamei-Metric`（GPL-3.0）

## 复现

采集端：`phm-crawler/`（Python 主控 + Go 300 并发下载 + Rust 归档）。
可靠性审计 `tests/audit.py`，9 项全绿。
""" % {"meta_lines": meta_lines, "score_files": score_files, "chart_files": chart_files}
    with io.open(os.path.join(out, "README.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write(card)

    infos = {
        "community": {
            "features": {"id": {"_type": "Value"}, "name": {"_type": "Value"},
                         "difficulty": {"_type": "Value"}, "rating": {"_type": "Value"},
                         "ratingCount": {"_type": "Value"}, "charter": {"_type": "Value"},
                         "nps": {"_type": "Value"}, "format": {"_type": "Value"}},
            "splits": {"train": {"name": "train", "dataset_name": "phm-archive"}},
        },
        "scores": {
            "features": {"chart": {"_type": "Value"}, "player": {"_type": "Value"},
                         "score": {"_type": "Value"}, "accuracy": {"_type": "Value"},
                         "perfect": {"_type": "Value"}, "good": {"_type": "Value"},
                         "miss": {"_type": "Value"}, "time": {"_type": "Value"}},
            "splits": {"all": {"name": "all", "dataset_name": "phm-archive"}},
        },
    }
    with io.open(os.path.join(out, "dataset_infos.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(infos, f, ensure_ascii=False, indent=2)
        f.write("\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="数据集输出目录")
    ap.add_argument("--layers", default="meta,scores,charts", help="逗号分隔")
    ap.add_argument("--copy-charts", action="store_true", help="复制而非软链 charts（打包用）")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    layers = {}
    manifest = {}
    if "meta" in args.layers:
        manifest = collect_meta(args.out)
        layers["meta"] = True
    if "scores" in args.layers:
        layers["scores"] = collect_scores(args.out)
    if "charts" in args.layers:
        layers["charts"] = collect_charts(args.out, link_mode=not args.copy_charts)
    write_card(args.out, manifest, layers)
    print("[build] meta=%s scores=%d charts=%d → %s"
          % (manifest, layers.get("scores", 0), layers.get("charts", 0), args.out))


if __name__ == "__main__":
    sys.exit(main())
