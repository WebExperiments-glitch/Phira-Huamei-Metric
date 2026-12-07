#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
official_ablation.py —— 用「同一首歌的 EZ/HD/IN」做难度消融实验

为什么这是目前最好的一块数据
----------------------------
`data/official.jsonl`：327 首歌，每首 3 个难度版本（56 首还有 AT）。
**同一首歌 = 音乐、BPM、时长、节奏全相同**，只有谱面配置不同。

所以同一首歌内，定数差异**可以归因于谱面改动**，而不是「这首歌本身难」。
这是观测数据里最接近因果设计的结构。

要回答的问题
------------
在控制住「歌」之后：
  1. 哪个谱面改动最能解释定数差？（音符数？类型占比？判定线？）
  2. 这个关系稳不稳（同一首歌内 vs 跨歌）？
  3. 官方定数是否有一个「隐含公式」？

方法
----
对每首歌的版本两两配对（EZ→HD、HD→IN、EZ→IN），算：
  Δ定数 = 高版本定数 − 低版本定数
  Δln音符 = ln(高音符/低音符)
  Δ类型占比、Δ判定线、Δ假键率
然后回归 Δ定数 ~ Δ特征。

⚠ 这是观测数据的「准实验」，不是真实验。官谱版本之间可能同时改了多项，
   所以系数是「平均边际效应」，不是「单独改一项的效果」。
"""
import io
import json
import os
import sys
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OFFICIAL = os.path.join(ROOT, 'data', 'official.jsonl')

PAIRS = [('EZ', 'HD'), ('HD', 'IN'), ('EZ', 'IN')]


def feats(r):
    n = float(r.get('notes_real') or 0)
    tap = float(r.get('t_tap') or 0)
    hold = float(r.get('t_hold') or 0)
    flick = float(r.get('t_flick') or 0)
    tot = max(tap + hold + flick, 1.0)
    return {
        'ln_n': np.log(max(n, 1.0)),
        'n': n,
        'tap_p': tap / tot,
        'hold_p': hold / tot,
        'flick_p': flick / tot,
        'lines': float(r.get('lines') or 0),
        'fake_p': float(r.get('fake') or 0) / max(n, 1.0),
        'behind_p': float(r.get('behind') or 0) / max(n, 1.0),
    }


def main():
    try:
        from sklearn.linear_model import LinearRegression
        from sklearn.model_selection import GroupKFold
        from scipy.stats import spearmanr, pearsonr
    except ImportError:
        print('需要 sklearn + scipy', file=sys.stderr)
        return 2

    songs = defaultdict(dict)
    with io.open(OFFICIAL, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            lv = d.get('level')
            if lv in ('EZ', 'HD', 'IN', 'AT'):
                songs[d['song_id']][lv] = d

    print('歌 %d 首' % len(songs))

    # 构造成对样本
    rows = []
    for sid, vs in songs.items():
        for lo, hi in PAIRS:
            if lo in vs and hi in vs:
                fl, fh = feats(vs[lo]), feats(vs[hi])
                rows.append({
                    'song': sid, 'pair': '%s->%s' % (lo, hi),
                    'd_diff': float(vs[hi]['difficulty']) - float(vs[lo]['difficulty']),
                    'd_ln_n': fh['ln_n'] - fl['ln_n'],
                    'd_tap': fh['tap_p'] - fl['tap_p'],
                    'd_hold': fh['hold_p'] - fl['hold_p'],
                    'd_flick': fh['flick_p'] - fl['flick_p'],
                    'd_lines': fh['lines'] - fl['lines'],
                    'd_fake': fh['fake_p'] - fl['fake_p'],
                    'd_behind': fh['behind_p'] - fl['behind_p'],
                })
    print('成对样本 %d 个' % len(rows))

    y = np.array([r['d_diff'] for r in rows])
    groups = np.array([r['song'] for r in rows])
    cols = ['d_ln_n', 'd_tap', 'd_hold', 'd_flick', 'd_lines', 'd_fake', 'd_behind']
    X = np.array([[r[c] for c in cols] for r in rows])

    print('')
    print('【1】单变量相关（Δ定数 vs Δ特征）')
    print('  %-12s %10s %10s' % ('特征', 'Spearman', 'Pearson'))
    for i, c in enumerate(cols):
        print('  %-12s %+10.4f %+10.4f'
              % (c, spearmanr(X[:, i], y).correlation, pearsonr(X[:, i], y)[0]))

    print('')
    print('【2】多元回归 Δ定数 ~ Δ特征（GroupKFold by song，防同曲泄漏）')
    pred = np.full(len(y), np.nan)
    for tr, te in GroupKFold(n_splits=5).split(X, y, groups):
        m = LinearRegression().fit(X[tr], y[tr])
        pred[te] = m.predict(X[te])
    ok = np.isfinite(pred)
    r2 = 1 - np.sum((y[ok] - pred[ok]) ** 2) / np.sum((y[ok] - y[ok].mean()) ** 2)
    print('  R² = %.4f   ρ = %+.4f   MAE = %.3f'
          % (r2, spearmanr(pred[ok], y[ok]).correlation,
             np.mean(np.abs(pred[ok] - y[ok]))))

    m = LinearRegression().fit(X, y)
    print('  全样本系数（仅供解释方向，不是预测指标）：')
    for c, w in zip(cols, m.coef_):
        print('    %-12s %+.4f' % (c, w))

    print('')
    print('【3】按版本对拆开（看官方是否对不同档位用不同规则）')
    for pair in ('EZ->HD', 'HD->IN', 'EZ->IN'):
        idx = np.array([i for i, r in enumerate(rows) if r['pair'] == pair])
        if len(idx) < 20:
            continue
        yy, XX = y[idx], X[idx]
        p = np.full(len(yy), np.nan)
        # 单一特征也报，便于看哪一项主导
        top = []
        for i, c in enumerate(cols):
            r = spearmanr(XX[:, i], yy).correlation
            top.append((abs(r), c, r))
        top.sort(reverse=True)
        print('  %-8s n=%-4d Δ定数 中位 %+.2f | 最强相关: %s (%+.3f)'
              % (pair, len(idx), np.median(yy), top[0][1], top[0][2]))

    print('')
    print('【4】解读口径')
    print('  · d_ln_n 系数 ≈ "音符数每翻一倍（ln 增 0.693），定数涨多少"')
    print('  · 若该系数在三组版本对之间稳定 → 官方对密度有一条隐性规则')
    print('  · 若不稳定 → 说明还改了别的（类型/结构），密度不是唯一决定项')
    return 0


if __name__ == '__main__':
    sys.exit(main())
