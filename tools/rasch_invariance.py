#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
rasch_invariance.py —— specific objectivity 检验（自实现 Rasch，不依赖 girth）

为什么不用 girth
----------------
`tag_missing_data` 会把数据转成 float，导致 girth 误判为 polytomous，
走 graded response 路径并报 IndexError。绕开它，自己实现更可控。

方法：两阶段 Rasch（条件式）
---------------------------
1. 玩家能力：
       θ_i = logit( (通关数 + 0.5) / (打过的谱数 + 1) )     ← 拉普拉斯平滑
2. 谱面难度（固定 θ 后一维求解）：
       b_j 满足   Σ_i σ(θ_i − b_j) = Σ_i y_ij
   用 brentq 对每张谱二分求解。

这是条件的边际估计，不是完全 MLE —— 但 sample invariance 检验只需要
b 的**相对排序**，不需要绝对精度。

核心检验
--------
随机把玩家分两半，各自估一套 b_i，比较两组 b 的相关性：
    > 0.9   → 难度满足样本不变性，可以称之为「客观」
    0.7–0.9 → 有客观成分，但样本影响明显
    < 0.7   → 这个概念在 Phira 上不稳

三个通关阈值必须全报。

用法
----
  python tools/rasch_invariance.py --charts 2000 --min-player 20
  python tools/rasch_invariance.py --charts 8000 --min-player 20
"""
import argparse
import io
import json
import os
import sys
import time
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MATRIX = os.path.join(ROOT, 'data', 'scores', 'matrix.jsonl')


def scan_once(max_charts, min_player):
    """一次扫描，构建 chart -> {player: best_acc}，再筛谱筛人。"""
    chart_cnt = defaultdict(int)
    best = defaultdict(dict)
    with io.open(MATRIX, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            c, p, a = d.get('chart'), d.get('player'), d.get('acc')
            if c is None or p is None or a is None:
                continue
            chart_cnt[c] += 1
            a = float(a)
            cur = best[c].get(p)
            if cur is None or a > cur:
                best[c][p] = a

    charts = [c for c, _ in sorted(chart_cnt.items(), key=lambda x: -x[1])[:max_charts]]
    pcnt = defaultdict(int)
    for c in charts:
        for p in best[c]:
            pcnt[p] += 1
    players = [p for p, v in pcnt.items() if v >= min_player]
    return charts, players, best


def matrix_of(charts, players, best, thr):
    """返回 float32 矩阵，NaN = 没打过。"""
    pi = {p: i for i, p in enumerate(players)}
    M = np.full((len(players), len(charts)), np.nan, dtype=np.float32)
    for j, c in enumerate(charts):
        for p, a in best[c].items():
            i = pi.get(p)
            if i is not None:
                M[i, j] = 1.0 if a >= thr else 0.0
    return M


def rasch_b(M):
    """两阶段 Rasch：先 θ，再逐谱求 b。返回 b 数组（NaN 表示不可估）。"""
    from scipy.optimize import brentq
    from scipy.special import expit, logit

    n, m = M.shape
    mask = ~np.isnan(M)
    y = np.where(mask, M, 0.0)

    n_played = mask.sum(axis=1).astype(float)
    n_pass = (y * mask).sum(axis=1)
    theta = logit((n_pass + 0.5) / (n_played + 1.0))

    b = np.full(m, np.nan)
    for j in range(m):
        col = mask[:, j]
        k = int(col.sum())
        if k < 20:
            continue
        tj = theta[col]
        yj = y[col, j]
        target = yj.sum()

        def f(bj):
            return expit(tj - bj).sum() - target

        lo, hi = -15.0, 15.0
        flo, fhi = f(lo), f(hi)
        if not (flo > 0 > fhi):
            continue
        try:
            b[j] = brentq(f, lo, hi, maxiter=200)
        except (ValueError, RuntimeError):
            continue
    return b, theta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--charts', type=int, default=2000)
    ap.add_argument('--min-player', type=int, default=20)
    ap.add_argument('--min-col', type=int, default=20,
                    help='每张谱至少多少个玩家才估 b')
    ap.add_argument('--seed', type=int, default=20261205)
    ap.add_argument('--thresholds', nargs='+', type=float,
                    default=[0.95, 0.98, 0.995])
    args = ap.parse_args()

    try:
        from scipy.stats import spearmanr, pearsonr
    except ImportError:
        print('需要 scipy', file=sys.stderr)
        return 2

    t0 = time.time()
    charts, players, best = scan_once(args.charts, args.min_player)
    print('谱 %d · 玩家 %d（打过 ≥%d 张）· 扫描 %.0fs'
          % (len(charts), len(players), args.min_player, time.time() - t0))

    rng = np.random.default_rng(args.seed)
    perm = rng.permutation(len(players))
    half = len(players) // 2
    ia, ib = perm[:half], perm[half:2 * half]

    print('\n%-7s %8s %10s %10s %11s  %s'
          % ('阈值', '可用谱', 'b 相关 ρ', 'b 相关 r', '中位|Δb|', '判定'))
    print('-' * 68)

    for thr in args.thresholds:
        M = matrix_of(charts, players, best, thr)
        pr = np.nansum(M) / np.sum(~np.isnan(M))
        bA, _ = rasch_b(M[ia])
        bB, _ = rasch_b(M[ib])
        ok = np.isfinite(bA) & np.isfinite(bB)
        if ok.sum() < 100:
            print('%-7.3f %8d  可用谱不足' % (thr, int(ok.sum())))
            continue
        rho = spearmanr(bA[ok], bB[ok]).correlation
        r = pearsonr(bA[ok], bB[ok])[0]
        md = float(np.median(np.abs(bA[ok] - bB[ok])))
        verdict = ('客观 >0.9' if rho > 0.9 else
                   '部分 0.7-0.9' if rho > 0.7 else '不稳 <0.7')
        print('%-7.3f %8d %10.4f %10.4f %11.4f  %s'
              % (thr, int(ok.sum()), rho, r, md, verdict))
        b_stats = (np.nanmin(bA[ok]), np.nanmax(bA[ok]))
        print('        通关率 %.1f%% · b 范围 %.2f ~ %.2f' % (100 * pr, *b_stats))

    print('\n总耗时 %.0fs' % (time.time() - t0))
    return 0


if __name__ == '__main__':
    sys.exit(main())
