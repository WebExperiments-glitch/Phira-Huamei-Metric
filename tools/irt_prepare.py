#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
irt_prepare.py —— 把 2,356 万条成绩压成「可做 IRT 的二元矩阵」

为什么要压
----------
原始规模：13,805 谱 × 200 万玩家 = 277 亿格，密集矩阵绝无可能。
IRT 又必须用密集矩阵（girth 的 twopl_mml）。

所以要先筛选：
  · 谱面：至少 N_chart 人打过（否则 b_i 估计不可信）
  · 玩家：至少打过 N_player 张「入选谱」（否则 θ_j 不可信）

二元化的三个阈值同时产出
------------------------
acc >= 0.98 / 0.995 / 1.0 三种「通关」定义。
⚠ 阈值不同，难度排序会不同 —— 这不是 bug，是定义问题。
  必须全部报，不能只挑最好看的那个。

输出
----
tmp/irt/
  meta.json          筛选参数与各阶段的样本量
  pairs_{thr}.npz    稀疏矩阵（行=玩家，列=谱）+ 阈值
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
OUTDIR = os.path.join(ROOT, 'tmp', 'irt')

THRESHOLDS = [0.98, 0.995, 1.0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--min-chart', type=int, default=60,
                    help='每张谱至少多少人打过（太大矩阵会更小但样本更少）')
    ap.add_argument('--min-player', type=int, default=30,
                    help='每个玩家至少打过多少张入选谱')
    ap.add_argument('--max-charts', type=int, default=3000,
                    help='最终谱面上限（按观测数取前 N，控制矩阵体积）')
    ap.add_argument('--max-players', type=int, default=6000,
                    help='最终玩家上限')
    args = ap.parse_args()

    os.makedirs(OUTDIR, exist_ok=True)

    # ── 第一遍：只统计计数（不存明细，省内存）──
    chart_cnt = defaultdict(int)
    pair_cnt = defaultdict(int)
    player_cnt = defaultdict(int)
    n_rows = 0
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
            player_cnt[p] += 1
            pair_cnt[(p, c)] += 1
            n_rows += 1
    print('第一遍：%d 条观测 · %d 谱 · %d 玩家 · %d 对'
          % (n_rows, len(chart_cnt), len(player_cnt), len(pair_cnt)))

    # 入选谱：观测数 >= min_chart，按观测数降序取前 max_charts
    cand = [(c, k) for c, k in chart_cnt.items() if k >= args.min_chart]
    cand.sort(key=lambda x: -x[1])
    charts = [c for c, _ in cand[:args.max_charts]]
    cset = set(charts)
    print('入选谱：%d 张（阈值 >=%d 观测，取前 %d）' % (len(charts), args.min_chart, args.max_charts))

    # ── 第二遍：只保留入选谱的明细 ──
    best = {}                      # (p, c) -> 最高 acc
    chart_seen = defaultdict(int)
    player_seen = defaultdict(int)
    with io.open(MATRIX, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            c, p, a = d.get('chart'), d.get('player'), d.get('acc')
            if c not in cset or p is None or a is None:
                continue
            key = (p, c)
            a = float(a)
            prev = best.get(key)
            if prev is None or a > prev:
                if prev is None:
                    chart_seen[c] += 1
                    player_seen[p] += 1
                best[key] = a
    print('第二遍：入选对 %d · 覆盖谱 %d · 覆盖玩家 %d'
          % (len(best), len(chart_seen), len(player_seen)))

    # 入选玩家：打过 >= min_player 张入选谱，取前 max_players
    pcand = [(p, k) for p, k in player_seen.items() if k >= args.min_player]
    pcand.sort(key=lambda x: -x[1])
    players = [p for p, _ in pcand[:args.max_players]]
    pset = set(players)
    print('入选玩家：%d 人（阈值 >=%d 张，取前 %d）'
          % (len(players), args.min_player, args.max_players))

    # ── 构建稀疏矩阵 ──
    pidx = {p: i for i, p in enumerate(players)}
    cidx = {c: j for j, c in enumerate(charts)}
    rows, cols, vals = [], [], []
    for (p, c), a in best.items():
        if p in pset:
            rows.append(pidx[p])
            cols.append(cidx[c])
            vals.append(a)
    print('矩阵非零元：%d（占 %.2f%%）'
          % (len(rows), 100.0 * len(rows) / (len(players) * len(charts))))

    rows = np.array(rows, dtype=np.int32)
    cols = np.array(cols, dtype=np.int32)
    vals = np.array(vals, dtype=np.float32)

    for thr in THRESHOLDS:
        binary = (vals >= thr).astype(np.int8)
        path = os.path.join(OUTDIR, f'pairs_{thr:g}.npz')
        np.savez_compressed(path, rows=rows, cols=cols, binary=binary, acc=vals)
        pos = int(binary.sum())
        print('  thr=%.3f  通关 %d / %d = %.1f%%  → %s'
              % (thr, pos, binary.size, 100.0 * pos / max(binary.size, 1),
                 os.path.basename(path)))

    meta = {
        'n_rows_raw': n_rows,
        'min_chart': args.min_chart,
        'min_player': args.min_player,
        'n_charts': len(charts),
        'n_players': len(players),
        'n_entries': int(len(rows)),
        'thresholds': THRESHOLDS,
        'density': float(len(rows) / (len(players) * len(charts))),
    }
    with io.open(os.path.join(OUTDIR, 'meta.json'), 'w', encoding='utf-8') as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    print('\nmeta → %s' % os.path.join(OUTDIR, 'meta.json'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
