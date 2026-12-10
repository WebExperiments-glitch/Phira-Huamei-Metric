#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
arch_compare.py —— 架构选型对比：公式 vs GBDT vs MLP

问题
----
用户要「几乎准确的公式」，或训练一个 AI 模型。选架构必须用数据说话。

候选架构（全部按歌留一 GroupKFold，防同曲泄漏）
------------------------------------------------
  A. log 幂律单行公式      diff = a·log1p(nps) + b        （最简，纯公式）
  B. 手工公式 + 修正项      log(nps) + hold_ratio + 档位 + 3 维残差特征（可手写）
  C. Ridge 14 维           （已知 R²≈0.84）
  D. HistGradientBoosting  sklearn 内置，无需额外库
  E. 小型 MLP              torch，2 层 32/16

判据
----
  · 先按 MAE / R² / ρ 排序
  · 再按「能否写成公式」排序（用户明确要公式）
  · 所有对比给配对 bootstrap CI（项目硬约束 4）

数据：官谱 1,037 张，n 很小 —— 深度模型的容量上限本来就低。
"""
import io
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OFFICIAL = os.path.join(ROOT, 'data', 'official.jsonl')

LEVELS = {'EZ': 0, 'HD': 1, 'IN': 2, 'AT': 3}
HAND_FEATS = ['hold_ratio', 'tempo_change_count', 'lines', 't_flick', 'avg_chord_size']


def main():
    try:
        from sklearn.linear_model import LinearRegression, Ridge
        from sklearn.ensemble import HistGradientBoostingRegressor
        from sklearn.neural_network import MLPRegressor
        from sklearn.model_selection import GroupKFold
        from sklearn.preprocessing import StandardScaler
        from scipy.stats import spearmanr
    except ImportError as e:
        print('缺依赖 %s' % e, file=sys.stderr)
        return 2

    rows = [json.loads(l) for l in io.open(OFFICIAL, encoding='utf-8') if l.strip()]
    y = np.array([float(r['difficulty']) for r in rows])
    groups = np.array([str(r['song_id']) for r in rows])
    n = len(y)

    def col(c):
        return np.array([float(r.get(c) or 0) for r in rows])

    lognps = np.log1p(col('nps'))
    lvl = np.array([LEVELS.get(r.get('level'), 2) for r in rows], dtype=float)
    hand = np.column_stack([lognps, col('hold_ratio'), lvl,
                            col('tempo_change_count'), col('lines'),
                            col('t_flick'), col('avg_chord_size')])

    ALL = ['nps', 'strain_p99', 'eff_peak_tps_1s', 'chord_ratio', 'avg_chord_size',
           'note_clutter_ratio', 'position_entropy', 't_flick', 't_hold', 't_drag',
           'lines', 'tempo_change_count', 'hold_ratio', 'fast_ratio']
    Xall = np.column_stack([col(c) for c in ALL])

    models = {
        'A log幂律单行公式': ('hand', lambda: LinearRegression()),
        'B 手工公式+修正项': ('hand7', lambda: LinearRegression()),
        'C Ridge 14维': ('all', lambda: Ridge(alpha=3.0)),
        'D HistGBDT': ('all', lambda: HistGradientBoostingRegressor(
            max_iter=180, learning_rate=0.05, max_leaf_nodes=15,
            min_samples_leaf=25, l2_regularization=2.0, random_state=20261210)),
        'E MLP 32/16': ('all', lambda: MLPRegressor(
            hidden_layer_sizes=(32, 16), alpha=5.0, max_iter=800,
            early_stopping=True, random_state=20261210)),
    }

    preds = {}
    folds = list(GroupKFold(n_splits=5).split(Xall, y, groups))
    print('官谱 %d 张 · 按歌留一 5 折' % n)

    for tag, (which, make) in models.items():
        p = np.full(n, np.nan)
        for tr, te in folds:
            if which == 'hand':
                Xtr, Xte = lognps[tr, None], lognps[te, None]
            elif which == 'hand7':
                Xtr, Xte = hand[tr], hand[te]
            else:
                sc = StandardScaler().fit(Xall[tr])
                Xtr, Xte = sc.transform(Xall[tr]), sc.transform(Xall[te])
            m = make().fit(Xtr, y[tr])
            p[te] = m.predict(Xte)
        preds[tag] = p

    def metrics(p):
        ok = np.isfinite(p)
        r2 = 1 - np.sum((y[ok] - p[ok]) ** 2) / np.sum((y[ok] - y[ok].mean()) ** 2)
        return r2, spearmanr(p[ok], y[ok]).correlation, np.mean(np.abs(p[ok] - y[ok]))

    print('')
    print('%-22s %8s %8s %8s' % ('架构', 'R²', 'ρ', 'MAE'))
    print('-' * 48)
    for tag, p in preds.items():
        r2, rho, mae = metrics(p)
        print('%-22s %8.4f %8.4f %8.3f' % (tag, r2, rho, mae))

    # 配对所有比 B（手写公式）vs D（GBDT）/ E（MLP）
    print('')
    print('配对 bootstrap（重采样谱面 3000 次，ΔMAE，负=前者更好）：')
    rng = np.random.default_rng(20261210)
    for other in ('C Ridge 14维', 'D HistGBDT', 'E MLP 32/16'):
        a = preds['B 手工公式+修正项']
        b = preds[other]
        d = []
        for _ in range(3000):
            ix = rng.integers(0, n, n)
            d.append(np.abs(a[ix] - y[ix]).mean() - np.abs(b[ix] - y[ix]).mean())
        d = np.asarray(d)
        lo, hi = np.quantile(d, [0.025, 0.975])
        print('  B − %-14s ΔMAE %+.3f  95%%CI [%+.3f, %+.3f]  %s'
              % (other.split()[0], d.mean(), lo, hi,
                 'B 显著更好' if hi < 0 else ('B 显著更差' if lo > 0 else '无显著差异')))

    # 输出 B 的可手写公式
    sc = None
    m = LinearRegression().fit(hand, y)
    print('')
    print('【B 的可手写公式】（全样本拟合系数，用于展示形态）')
    names = ['log1p(nps)', 'hold_ratio', 'level(0=EZ,1=HD,2=IN,3=AT)',
             'tempo_change', 'lines', 't_flick', 'avg_chord_size']
    print('  定数 = %+.3f' % m.intercept_)
    for nm, w in zip(names, m.coef_):
        print('        %+.3f × %s' % (w, nm))
    return 0


if __name__ == '__main__':
    sys.exit(main())
