#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
verify_low_difficulty.py —— 验证低难段偏离的成因

STATUS.md 里唯一的口子
---------------------
`behavior` 方法（时间偏差 log std + 双向固定效应）在定数 ≥12 的谱上
与定数差异 <0.7 级；但 <12 的低难段偏 3–4.5 级（定数比行为难度低）。

两个竞争假设
------------
A. **态度混杂**：低难谱有人认真打、有人随手点，混在一起的抖动大 → 被判「难」
B. **定数偏低**：这些谱其实不简单，是定数标低了

分辨方法（不需要 timing 原始数据，只用 matrix.jsonl 的 acc）
------------------------------------------------------------
若 A 成立，低难谱的 acc 分布应该**更散**（p90−p10 更大、双峰）；
若 B 成立，则分布形态应与中高段类似，只是整体偏低。

同时看「高 acc 玩家占比」：
· A 成立 → 一部分人 acc 极高（认真），另一部分很低（乱打）
· B 成立 → 整体 acc 都偏低

用法
----
  python tools/verify_low_difficulty.py
  python tools/verify_low_difficulty.py --min-obs 50
"""
import argparse
import io
import json
import os
import sys
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MATRIX = os.path.join(ROOT, 'data', 'scores', 'matrix.jsonl')
COMMUNITY = os.path.join(ROOT, 'data', 'community.jsonl')


def load():
    # 定数
    diff = {}
    with io.open(COMMUNITY, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            cid = str(d.get('id') or d.get('chart_id') or '')
            v = d.get('difficulty')
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            if 1.0 < v < 20.0:
                diff[cid] = v

    # acc 按谱聚合（只保留有定数的）
    acc = defaultdict(list)
    with io.open(MATRIX, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            cid = str(d.get('chart'))
            if cid not in diff:
                continue
            a = d.get('acc')
            if a is None:
                continue
            acc[cid].append(float(a))
    return diff, acc


def bimodality(x):
    """简单的双峰性指标：直方图两峰之间是否有谷。越大越双峰。"""
    if len(x) < 30:
        return np.nan, np.nan
    h, edges = np.histogram(x, bins=20, range=(0, 1))
    h = h / max(h.sum(), 1)
    # 找最大峰与次大峰（间隔 ≥3 个 bin）之间的最小值
    order = np.argsort(-h)
    if len(order) < 2:
        return np.nan, np.nan
    i1 = order[0]
    i2 = None
    for j in order[1:]:
        if abs(j - i1) >= 3:
            i2 = j
            break
    if i2 is None:
        return np.nan, np.nan
    lo, hi = min(i1, i2), max(i1, i2)
    valley = h[lo:hi + 1].min()
    peak = h[[i1, i2]].min()
    return float(peak - valley), float(peak)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--min-obs', type=int, default=40)
    args = ap.parse_args()

    diff, acc = load()
    print('有定数的谱 %d 张，其中观测 ≥%d 的：' % (len(diff), args.min_obs))

    buckets = [(1, 10), (10, 12), (12, 14), (14, 15.5), (15.5, 17), (17, 21)]
    stats = {b: [] for b in buckets}
    for cid, xs in acc.items():
        if len(xs) < args.min_obs:
            continue
        d = diff[cid]
        for lo, hi in buckets:
            if lo <= d < hi:
                stats[(lo, hi)].append(np.asarray(xs, dtype=float))
                break

    print('')
    print('【1】acc 分布形态（按定数段）')
    print('  %-11s %6s %7s %7s %7s %8s %8s %8s'
          % ('定数段', '谱数', 'p10', 'p50', 'p90', 'p90-p10', '通关率', '峰值acc'))
    for b, arrs in stats.items():
        if not arrs:
            continue
        allx = np.concatenate(arrs)
        p10, p50, p90 = np.quantile(allx, [.1, .5, .9])
        passrate = (allx >= 0.95).mean()
        print('  %5.1f-%-5.1f %6d %7.3f %7.3f %7.3f %8.3f %7.1f%% %8.3f'
              % (b[0], b[1], len(arrs), p10, p50, p90, p90 - p10,
                 100 * passrate, np.quantile(allx, .99)))

    # 每张谱内部的离散度（而不是跨谱）
    print('')
    print('【2】谱内离散度（每张谱自己算，再取中位）—— 这才是「同一张谱上人是否两极」')
    print('  %-11s %6s %10s %10s %10s'
          % ('定数段', '谱数', 'p90-p10', 'acc 标准差', '高acc占比'))
    for b, arrs in stats.items():
        if not arrs:
            continue
        sp, sd, hi = [], [], []
        for x in arrs:
            sp.append(np.quantile(x, .9) - np.quantile(x, .1))
            sd.append(x.std())
            hi.append((x >= 0.95).mean())
        print('  %5.1f-%-5.1f %6d %10.3f %10.3f %9.1f%%'
              % (b[0], b[1], len(arrs), np.median(sp), np.median(sd),
                 100 * np.median(hi)))

    # 双峰性
    print('')
    print('【3】双峰性（峰值密度 − 两峰之间的谷；>0.03 视为明显双峰）')
    for b, arrs in stats.items():
        if not arrs:
            continue
        vals = [bimodality(x)[0] for x in arrs[:400]]
        vals = [v for v in vals if np.isfinite(v)]
        if vals:
            print('  %5.1f-%-5.1f %6d 双峰性中位 %+.3f  p75 %+.3f  显著双峰占比 %.0f%%'
                  % (b[0], b[1], len(arrs), np.median(vals),
                     np.quantile(vals, .75), 100 * np.mean(np.array(vals) > 0.03)))

    # 关键判据：低难段如果只有「认真打」的人，p90 应该接近 1
    print('')
    print('【4】判据')
    low = [x for b, arrs in stats.items() if b[1] <= 12 for x in arrs]
    if low:
        allx = np.concatenate(low)
        print('  低难段（<12）合并：n谱=%d  通关率 %.1f%%  acc p99 %.3f  p10 %.3f'
              % (len(low), 100 * (allx >= 0.95).mean(),
                 np.quantile(allx, .99), np.quantile(allx, .1)))
        print('  · 若 p99≈1 且 p10 明显低 → 假设 A（混了两类人）')
        print('  · 若 p99 也低 → 假设 B（谱真的难，定数偏低）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
