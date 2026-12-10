#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
formula_fit.py —— 精简公式：找出真正起作用的项，给出可手写最终版

arch_compare.py 发现 7 项手工公式 R²=0.945 / MAE=0.792，优于 GBDT 和 MLP。
但其中 3 项系数几乎为 0。本脚本做消融，找最小够用公式。

判据：每减一项，MAE 变化用配对 bootstrap 的 95%CI 判断（项目硬约束 4）。

最终产品：一个能写在纸上、任何人能手算的公式。
"""
import io
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OFFICIAL = os.path.join(ROOT, 'data', 'official.jsonl')
LEVELS = {'EZ': 0, 'HD': 1, 'IN': 2, 'AT': 3}


def main():
    try:
        from sklearn.linear_model import LinearRegression
        from sklearn.model_selection import GroupKFold
        from scipy.stats import spearmanr
    except ImportError as e:
        print('缺依赖', e, file=sys.stderr)
        return 2

    rows = [json.loads(l) for l in io.open(OFFICIAL, encoding='utf-8') if l.strip()]
    y = np.array([float(r['difficulty']) for r in rows])
    groups = np.array([str(r['song_id']) for r in rows])
    n = len(y)

    def col(c):
        return np.array([float(r.get(c) or 0) for r in rows])

    pool = {
        'lognps': np.log1p(col('nps')),
        'hold_ratio': col('hold_ratio'),
        'level': np.array([LEVELS.get(r.get('level'), 2) for r in rows], dtype=float),
        'avg_chord_size': col('avg_chord_size'),
        'tempo_change': col('tempo_change_count'),
        'lines': col('lines'),
        't_flick': col('t_flick'),
        'strain_p99': col('strain_p99'),
        'position_entropy': col('position_entropy'),
        'nps': col('nps'),
    }

    formulas = {
        'F1 lognps': ['lognps'],
        'F2 +level': ['lognps', 'level'],
        'F3 +hold': ['lognps', 'level', 'hold_ratio'],
        'F4 +chord': ['lognps', 'level', 'hold_ratio', 'avg_chord_size'],
        'F5 +tempo': ['lognps', 'level', 'hold_ratio', 'avg_chord_size', 'tempo_change'],
        'F6 全7项': ['lognps', 'level', 'hold_ratio', 'avg_chord_size',
                   'tempo_change', 'lines', 't_flick'],
        'F7 +strain': ['lognps', 'level', 'hold_ratio', 'avg_chord_size', 'strain_p99'],
        'F8 +pos_ent': ['lognps', 'level', 'hold_ratio', 'avg_chord_size', 'position_entropy'],
    }

    folds = list(GroupKFold(n_splits=5).split(y.reshape(-1, 1), y, groups))
    preds = {}
    print('%-16s %8s %8s %8s' % ('公式', 'R²', 'ρ', 'MAE'))
    print('-' * 42)
    for tag, names in formulas.items():
        X = np.column_stack([pool[k] for k in names])
        p = np.full(n, np.nan)
        for tr, te in folds:
            m = LinearRegression().fit(X[tr], y[tr])
            p[te] = m.predict(X[te])
        preds[tag] = p
        ok = np.isfinite(p)
        r2 = 1 - np.sum((y[ok] - p[ok]) ** 2) / np.sum((y[ok] - y[ok].mean()) ** 2)
        print('%-16s %8.4f %8.4f %8.3f'
              % (tag, r2, spearmanr(p[ok], y[ok]).correlation,
                 np.mean(np.abs(p[ok] - y[ok]))))

    # 逐项增量 significance
    print('')
    print('逐项增量的 ΔMAE（配对 bootstrap 3000 次）：')
    rng = np.random.default_rng(20261210)
    chain = ['F1 lognps', 'F2 +level', 'F3 +hold', 'F4 +chord', 'F5 +tempo', 'F6 全7项']
    for i in range(1, len(chain)):
        a, b = preds[chain[i - 1]], preds[chain[i]]
        d = []
        for _ in range(3000):
            ix = rng.integers(0, n, n)
            d.append(np.abs(a[ix] - y[ix]).mean() - np.abs(b[ix] - y[ix]).mean())
        d = np.asarray(d)
        lo, hi = np.quantile(d, [0.025, 0.975])
        print('  %-12s → %-12s Δ %+.3f  CI[%+.3f,%+.3f]  %s'
              % (chain[i - 1], chain[i], d.mean(), lo, hi,
                 '显著改善' if lo > 0 else ('无显著改善' if hi < 0 else '不显著')))

    # 最终公式系数（用最简够用版）
    best = 'F4 +chord'
    names = formulas[best]
    X = np.column_stack([pool[k] for k in names])
    m = LinearRegression().fit(X, y)
    print('')
    print('【最终公式】%s' % best)
    print('  定数 = %+.4f' % m.intercept_)
    for k, w in zip(names, m.coef_):
        print('        %+.4f × %s' % (w, k))
    print('')
    print('  变体：level 用 EZ=0 / HD=1 / IN=2 / AT=3；hold_ratio 与 avg_chord_size 来自 engine 特征')
    return 0


if __name__ == '__main__':
    sys.exit(main())
