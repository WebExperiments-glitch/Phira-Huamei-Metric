#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
irt_invariance.py —— specific objectivity 的决定性检验

核心问题
--------
如果难度是「客观」的，那么：**用一半玩家估出的难度，应该和用另一半估出的高度一致。**

这在测量学里叫 sample invariance，是 specific objectivity 的直接操作化。
Rasch 原话：题目参数不依赖用哪些样本来估计。

做法
----
1. 构建 玩家 × 谱面 的二元通关矩阵（NaN = 没打过）
2. 随机把玩家分两半（种子固定）
3. 两半各自拟合 2PL IRT，得到两套 b_i
4. 对齐后算相关性

判据
----
* b 的相关 **> 0.9** → 难度满足样本不变性，可以称之为「客观」
* 0.7 ~ 0.9 → 有客观成分，但受样本影响
* < 0.7 → 这个概念在 Phira 上不稳，不该在它上面做优化

⚠ 三个通关阈值（0.98 / 0.995 / 1.0）必须全部报，不能挑。

用法
----
  python tools/irt_invariance.py --charts 2000 --min-player 20
  python tools/irt_invariance.py --charts 8000 --min-player 20   # 更大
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


def build(max_charts, min_player):
    chart_cnt = defaultdict(int)
    chart_best = defaultdict(dict)      # chart -> {player: best_acc}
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
            cur = chart_best[c].get(p)
            if cur is None or a > cur:
                chart_best[c][p] = a

    charts = [c for c, _ in sorted(chart_cnt.items(), key=lambda x: -x[1])[:max_charts]]
    pcnt = defaultdict(int)
    for c in charts:
        for p in chart_best[c]:
            pcnt[p] += 1
    players = [p for p, v in pcnt.items() if v >= min_player]
    print('谱 %d · 玩家 %d（打过 ≥%d 张）' % (len(charts), len(players), min_player))
    return charts, players, chart_best


def to_matrix(charts, players, chart_best, thr):
    pi = {p: i for i, p in enumerate(players)}
    M = np.full((len(players), len(charts)), np.nan, dtype=np.float32)
    for j, c in enumerate(charts):
        for p, a in chart_best[c].items():
            i = pi.get(p)
            if i is not None:
                M[i, j] = 1.0 if a >= thr else 0.0
    return M


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--charts', type=int, default=2000)
    ap.add_argument('--min-player', type=int, default=20)
    ap.add_argument('--seed', type=int, default=20261205)
    args = ap.parse_args()

    try:
        from girth import tag_missing_data, twopl_mml
        from scipy.stats import spearmanr, pearsonr
    except ImportError as e:
        print('缺依赖：%s' % e, file=sys.stderr)
        return 2

    t0 = time.time()
    charts, players, chart_best = build(args.charts, args.min_player)
    print('构建耗时 %.1fs' % (time.time() - t0))

    rng = np.random.default_rng(args.seed)
    perm = rng.permutation(len(players))
    half = len(players) // 2
    idxA, idxB = perm[:half], perm[half:2 * half]
    print('分半：A=%d 人 / B=%d 人' % (len(idxA), len(idxB)))

    print('\n%-8s %10s %10s %10s %10s %8s' %
          ('阈值', '共同谱数', 'b 相关(ρ)', 'b 相关(r)', 'b 差异中位', '耗时'))
    print('-' * 62)

    for thr in (0.98, 0.995, 1.0):
        M = to_matrix(charts, players, chart_best, thr)
        pos = np.nansum(M) / np.sum(~np.isnan(M))
        print('  thr=%.3f 通关率 %.1f%%' % (thr, 100 * pos))

        bs = {}
        for tag, idx in (('A', idxA), ('B', idxB)):
            sub = M[idx]
            tagged = tag_missing_data(sub.astype(np.float64), [0.0, 1.0])
            try:
                est = twopl_mml(tagged)
            except Exception as e:                       # noqa: BLE001
                print('    拟合失败 %s: %s' % (tag, str(e)[:90]))
                bs = None
                break
            bs[tag] = np.asarray(est['Difficulty'], dtype=float)

        if not bs:
            continue
        bA, bB = bs['A'], bs['B']
        ok = np.isfinite(bA) & np.isfinite(bB)
        if ok.sum() < 100:
            print('    可用谱数不足（%d）' % int(ok.sum()))
            continue
        rho = spearmanr(bA[ok], bB[ok]).correlation
        r = pearsonr(bA[ok], bB[ok])[0]
        md = float(np.median(np.abs(bA[ok] - bB[ok])))
        verdict = ('客观（>0.9）' if rho > 0.9 else
                   '部分客观（0.7–0.9）' if rho > 0.7 else '不稳（<0.7）')
        print('%-8.3f %10d %10.4f %10.4f %10.4f   %s'
              % (thr, int(ok.sum()), rho, r, md, verdict))

    print('\n总耗时 %.1fs' % (time.time() - t0))
    return 0


if __name__ == '__main__':
    sys.exit(main())
