#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ab_ordinal.py —— 回归 vs 序数回归（承认标签是「有序但不可靠」）

为什么试这个
------------
三条独立证据指向同一件事：难度标签是**低可靠度的序数测量**，不是精确标量。

1. MT-BCN 论文（IEEE 2026）：五个标注者 Likert 打分，**ICC(2,k) = 0.227**
2. 本项目：官方定数 vs 玩家表现 r = 0.478（r² = 0.228）
3. 本项目：ρ 能做到 0.82，而 MAE 卡在 0.44 —— 排序远好于数值

序数回归的文献结论（PMLR v129 / SOL）：
> 序数标签**没有距离度量**，只有相对顺序；用 MSE 回归等于假设标签精确，
> 而这个假设在主观评分上必然被违反。

做法
----
* 基线：`Ridge` 回归（现有线上形式，MSE 目标）
* 实验：`OrdinalRidge`（mord），把难度按 `--step` 离散成有序档
* 两者同一套特征、同一套 GroupKFold 切分
* 同时报 MAE 与 Spearman ρ，**分别做配对 bootstrap**

判据（重要）
------------
如果 ρ 显著提升、MAE 不显著变差 —— 那是**目标函数对齐了真实测量性质**，
比再堆特征或再切片更有价值。

用法
----
  python tools/ab_ordinal.py
  python tools/ab_ordinal.py --step 0.25     # 更细的档
  python tools/ab_ordinal.py --alpha 1.0
"""
import argparse
import io
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMUNITY = os.path.join(ROOT, 'data', 'community.jsonl')

META = {'id', 'chart_id', 'charter', 'difficulty', 'chart_file', 'name', 'song',
        'level', 'fake', 'behind'}


def load():
    rows, y = [], []
    with io.open(COMMUNITY, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            v = d.get('difficulty')
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            if not (1.0 < v < 20.0):
                continue
            rows.append(d)
            y.append(v)
    return rows, np.asarray(y, dtype=float)


def matrix(rows):
    cols = sorted({k for d in rows for k, v in d.items()
                   if isinstance(v, (int, float)) and k not in META})
    X = np.zeros((len(rows), len(cols)), dtype=float)
    for i, d in enumerate(rows):
        for j, c in enumerate(cols):
            v = d.get(c)
            try:
                v = float(v)
            except (TypeError, ValueError):
                v = 0.0
            if not np.isfinite(v) or v < 0:
                v = 0.0
            X[i, j] = np.log1p(v)
    return X, cols


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--folds', type=int, default=5)
    ap.add_argument('--boot', type=int, default=10000)
    ap.add_argument('--seed', type=int, default=20261129)
    ap.add_argument('--step', type=float, default=0.5,
                    help='离散档宽（难度单位）。0.5 = 每半级一档')
    ap.add_argument('--alpha', type=float, default=1.0)
    args = ap.parse_args()

    try:
        from sklearn.linear_model import Ridge
        from sklearn.model_selection import GroupKFold
        from sklearn.preprocessing import StandardScaler
        from scipy.stats import spearmanr
        import mord
    except ImportError as e:
        print('缺依赖：%s（mord 需要 pip install mord）' % e, file=sys.stderr)
        return 2

    rows, y = load()
    X, cols = matrix(rows)
    groups = np.array([d.get('charter') or ('__solo_%d' % i) for i, d in enumerate(rows)])
    print('样本 %d · 特征 %d 维 · 档宽 %.2f（约 %d 档）'
          % (len(y), len(cols), args.step,
             len(np.unique(np.round(y / args.step).astype(int)))))

    # 离散化：难度 -> 有序整数档
    y_bin = np.round(y / args.step).astype(int)
    lo_bin = y_bin.min()
    y_idx = y_bin - lo_bin                       # 从 0 开始的连续整数

    n = len(y)
    p_reg = np.full(n, np.nan)
    p_ord = np.full(n, np.nan)

    gkf = GroupKFold(n_splits=args.folds)
    for k, (tr, te) in enumerate(gkf.split(X, y, groups), 1):
        sc = StandardScaler().fit(X[tr])
        Xtr, Xte = sc.transform(X[tr]), sc.transform(X[te])

        m_reg = Ridge(alpha=3.0).fit(Xtr, y[tr])
        p_reg[te] = m_reg.predict(Xte)

        m_ord = mord.OrdinalRidge(alpha=args.alpha).fit(Xtr, y_idx[tr])
        # OrdinalRidge 输出档位索引，还原到难度尺度
        p_ord[te] = m_ord.predict(Xte) * args.step + lo_bin * args.step
        if k == 1:
            print('  （第一折跑通：回归 + 序数回归）')

    ok = ~np.isnan(p_reg) & ~np.isnan(p_ord)
    e_reg = np.abs(p_reg - y)
    e_ord = np.abs(p_ord - y)

    def rep(tag, p, e):
        rho = spearmanr(p[ok], y[ok]).correlation
        print('  %-10s MAE %.4f  中位 %.4f  p90 %.4f  ρ %.4f  偏差 %+.4f'
              % (tag, e[ok].mean(), np.median(e[ok]), np.quantile(e[ok], 0.90),
                 rho, (p - y)[ok].mean()))
        return rho

    print('\n全区间：')
    rho_reg = rep('Ridge', p_reg, e_reg)
    rho_ord = rep('序数回归', p_ord, e_ord)

    def boot_stat(diff, label, better_negative=True):
        d = diff[ok]
        rng = np.random.default_rng(args.seed)
        idx = rng.integers(0, d.size, size=(args.boot, d.size))
        b = d[idx].mean(axis=1)
        lo, hi = np.quantile(b, [0.025, 0.975])
        if better_negative:
            flag = '显著更好' if hi < 0 else ('显著更差' if lo > 0 else '无显著差异')
        else:
            flag = '显著更好' if lo > 0 else ('显著更差' if hi < 0 else '无显著差异')
        print('  %-16s %+.4f  95%%CI [%+.4f, %+.4f]  %s' % (label, d.mean(), lo, hi, flag))

    print('\n配对 bootstrap：')
    print(' ΔMAE（序数 − Ridge，负=序数更好）')
    boot_stat(e_ord - e_reg, 'ΔMAE')
    print(' Δρ（序数 − Ridge，正=序数更好）—— 逐样本贡献无法直接配对，'
          '此处用 bootstrap 重采样整批看 ρ 差')
    # ρ 是整体统计量，配对重采样后分别算 ρ 再相减
    rng = np.random.default_rng(args.seed + 1)
    idxs = rng.integers(0, int(ok.sum()), size=(min(args.boot, 2000), int(ok.sum())))
    pr, po, yy = p_reg[ok], p_ord[ok], y[ok]
    dr = []
    for ix in idxs:
        if np.std(yy[ix]) < 1e-9 or np.std(pr[ix]) < 1e-9:
            continue
        dr.append(spearmanr(po[ix], yy[ix]).correlation
                  - spearmanr(pr[ix], yy[ix]).correlation)
    dr = np.asarray(dr)
    if dr.size:
        lo, hi = np.quantile(dr, [0.025, 0.975])
        print('  Δρ 点估计 %+.4f  95%%CI [%+.4f, %+.4f]  %s'
              % (rho_ord - rho_reg, lo, hi,
                 '显著更好' if lo > 0 else ('显著更差' if hi < 0 else '无显著差异')))

    print('\n分档 ΔMAE（负=序数更好）：')
    for lo_d, hi_d in [(1, 12), (12, 14), (14, 15.5), (15.5, 17), (17, 21)]:
        m = ok & (y >= lo_d) & (y < hi_d)
        if m.sum() >= 30:
            print('  %5.1f-%-4.1f n=%-4d %+.4f' % (lo_d, hi_d, int(m.sum()),
                                                  (e_ord - e_reg)[m].mean()))
    return 0


if __name__ == '__main__':
    sys.exit(main())
