#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ab_iso_calibration —— 分离「特征」与「iso 校准」的贡献

背景
----
竞品 `pde-src` 官谱按歌分组 5 折 OOF MAE = **0.511**，我们 0.712。
它 180 维特征、GBR(depth4,700 树)，且**在 GBR 输出上叠了 isotonic 校准**。
我们 37 维、4 项公式 + GBR 残差、**没有在 GBR 上做 iso 校准**。

本实验（同口径：GroupKFold by 歌名，5 折，n=1,037）
---------------------------------------------------
  A  Ridge 14 维                          ← 最笨基线
  B  GBR（37 维，无校准）
  C  GBR + iso 校准（OOF 上拟合，同它的做法）
  D  4 项公式 + GBR 残差                   ← 我们的现状（应复现 0.712）
  E  4 项公式 + GBR 残差 + iso 校准        ← 加校准能到多少？

判据
----
  C − B  = iso 校准的纯贡献
  E − D  = 在「我们的架构」上加校准的贡献
  若 E 接近 0.55 → 校准是关键缺口，与特征无关
  若 E 仍 0.70  → 特征是关键缺口
"""
import io
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OFFICIAL = os.path.join(ROOT, 'data', 'official.jsonl')

# 排除非数值/标识列
DROP = {'song_id', 'name', 'composer', 'charter', 'level', 'difficulty'}
LEVEL_CODE = {'EZ': 0.0, 'HD': 1.0, 'IN': 2.0, 'AT': 3.0}


def load():
    rows = []
    for line in io.open(OFFICIAL, encoding='utf-8'):
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        try:
            y = float(d['difficulty'])
        except (KeyError, TypeError, ValueError):
            continue
        if not (0 < y < 20):
            continue
        d['_y'] = y
        d['_lv'] = LEVEL_CODE.get(str(d.get('level', '')).upper(), np.nan)
        rows.append(d)
    return rows


def build_matrix(rows, feats):
    X = np.array([[float(r.get(f) or 0.0) for f in feats] for r in rows])
    X = np.where(np.isfinite(X), X, 0.0)
    return X


def fit_iso(pred, target):
    """与竞品同做法：isotonic 拟合 OOF 预测 → 目标，再平滑。返回可调用映射。"""
    from sklearn.isotonic import IsotonicRegression
    iso = IsotonicRegression(out_of_bounds='clip').fit(pred, target)
    lo, hi = float(pred.min()), float(pred.max())
    grid = np.linspace(lo, hi, 257)
    vals = iso.predict(grid)
    # 高斯平滑（竞品同款 sigma = span/120）
    step = grid[1] - grid[0]
    sigma = max((hi - lo) / 120.0, 1e-9)
    radius = int(np.ceil(3 * sigma / step))
    if radius >= 1:
        k = np.exp(-0.5 * (np.arange(-radius, radius + 1) * step / sigma) ** 2)
        k /= k.sum()
        vals = np.convolve(np.pad(vals, radius, mode='edge'), k, mode='valid')
    vals = np.maximum.accumulate(vals)
    from scipy.interpolate import PchipInterpolator
    curve = PchipInterpolator(grid, vals)
    s_hi = float((vals[-1] - vals[-2]) / step)
    s_lo = float((vals[1] - vals[0]) / step)

    def apply(x):
        x = np.asarray(x, dtype=float)
        y = curve(np.clip(x, lo, hi))
        y = y + np.where(x > hi, (x - hi) * max(min(s_hi, 1.0), 0.0), 0.0)
        y = y + np.where(x < lo, (x - lo) * max(min(s_lo, 1.0), 0.0), 0.0)
        return y
    return apply


def formula(X, lv, i_nps, i_hold, i_chord):
    """我们的 4 项公式（系数来自 docs/结果/最终架构-4项公式加残差GBR.md）。"""
    return (1.2635
            + 5.0049 * np.log1p(np.maximum(X[:, i_nps], 0))
            + 2.3522 * lv
            - 2.6853 * X[:, i_hold]
            - 0.8345 * X[:, i_chord])


def main():
    from sklearn.ensemble import GradientBoostingRegressor
    from sklearn.linear_model import Ridge
    from sklearn.model_selection import GroupKFold
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    rows = load()
    groups = np.array([str(r.get('name', '')) for r in rows])
    y = np.array([r['_y'] for r in rows])
    lv = np.array([r['_lv'] for r in rows])
    lv = np.where(np.isfinite(lv), lv, 1.0)
    rows_feats = sorted({k for r in rows for k in r if not k.startswith('_')
                         and k not in DROP})
    # 只保留全数值的列
    feats = []
    for f in rows_feats:
        try:
            [float(r.get(f) or 0.0) for r in rows]
        except (TypeError, ValueError):
            continue
        feats.append(f)
    X = build_matrix(rows, feats)
    Xlv = np.column_stack([lv, X])
    print('样本 %d 张 · 歌 %d 首 · 数值特征 %d 列' % (len(rows), len(set(groups)), len(feats)))

    core14 = ['nps', 'strain_p99', 'eff_peak_tps_1s', 'chord_ratio', 'avg_chord_size',
              'note_clutter_ratio', 'position_entropy', 'hold_ratio', 'fast_ratio',
              'lines', 'tempo_change_count', 't_flick', 't_hold', 't_drag']
    idx14 = [feats.index(f) for f in core14 if f in feats]
    print('14 维命中 %d/%d' % (len(idx14), len(core14)))

    folds = list(GroupKFold(n_splits=5).split(X, y, groups))

    def evalp(tag, p):
        err = p - y
        print('  %-34s MAE %.4f  bias %+.4f' % (tag, np.abs(err).mean(), err.mean()))
        return float(np.abs(err).mean())

    out = {}

    # A Ridge 14 维
    p = np.full(len(y), np.nan)
    for tr, te in folds:
        m = make_pipeline(StandardScaler(), Ridge(alpha=3.0)).fit(X[tr][:, idx14], y[tr])
        p[te] = m.predict(X[te][:, idx14])
    out['A'] = evalp('A Ridge 14 维', p)

    # B GBR 全特征（无校准）
    pg = np.full(len(y), np.nan)
    for tr, te in folds:
        m = GradientBoostingRegressor(n_estimators=700, learning_rate=0.03, max_depth=4,
                                      subsample=0.85, min_samples_leaf=6, random_state=0)
        m.fit(Xlv[tr], y[tr])
        pg[te] = m.predict(Xlv[te])
    out['B'] = evalp('B GBR %d 维（无校准）' % (len(feats) + 1), pg)

    # C GBR + iso（OOF 上拟合，同竞品）
    cal = fit_iso(pg, y)
    out['C'] = evalp('C GBR + iso 校准', cal(pg))

    # D 4 项公式 + GBR 残差
    i_lv = feats.index('level') if 'level' in feats else None
    i_nps = feats.index('nps')
    i_hold = feats.index('hold_ratio') if 'hold_ratio' in feats else None
    i_chord = feats.index('avg_chord_size') if 'avg_chord_size' in feats else None
    if None not in (i_nps, i_hold, i_chord):
        base = formula(X, lv, i_nps, i_hold, i_chord)
        pform = np.full(len(y), np.nan)
        for tr, te in folds:
            m = GradientBoostingRegressor(n_estimators=120, max_depth=2, learning_rate=0.04,
                                          subsample=0.8, random_state=20261210)
            m.fit(Xlv[tr], (y - base)[tr])
            pform[te] = base[te] + m.predict(Xlv[te])
        out['D'] = evalp('D 4项公式 + GBR 残差（我们）', pform)

        # E D + iso
        cal2 = fit_iso(pform, y)
        out['E'] = evalp('E D + iso 校准', cal2(pform))
    else:
        print('  跳过 D/E：缺 hold_ratio 或 avg_chord_size')

    # F GBR 只用 14 维核心（看特征数的影响）
    p14 = np.full(len(y), np.nan)
    for tr, te in folds:
        m = GradientBoostingRegressor(n_estimators=700, learning_rate=0.03, max_depth=4,
                                      subsample=0.85, min_samples_leaf=6, random_state=0)
        X14 = np.column_stack([lv, X[:, idx14]])
        m.fit(X14[tr], y[tr])
        p14[te] = m.predict(X14[te])
    out['F'] = evalp('F GBR 15 维（仅核心 14+level）', p14)

    print()
    print('=== 结论 ===')
    if 'B' in out and 'C' in out:
        print('  iso 校准纯贡献（C−B）      = %+.4f MAE' % (out['B'] - out['C']))
    if 'D' in out and 'E' in out:
        print('  我们架构上加校准（E−D）    = %+.4f MAE' % (out['D'] - out['E']))
    print('  竞品 0.511 的参照位置：%s'
          % ('已接近' if 'E' in out and out['E'] < 0.56 else '仍有距离 → 差距在特征'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
