#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ab_pure_gbr_community —— 社区域验证「纯 GBR 是否打败 4 项公式」

背景
----
官谱域已证（tools/ab_iso_calibration.py）：
  公式+GBR残差 0.6419  >  纯 GBR 55 维 0.6087（纯 GBR 好 0.033）

但**产品给的是社区谱定数**，官谱域结论不能直接搬。

本实验（社区域，n=10,923）
--------------------------
  谱师分组 GroupKFold（同一个谱师不能同时出现在训练和测试折）
  目标：社区谱 declarations（difficulty）
  比较：
    K  k-NN 参照（现产品口径）
    F  4 项公式（可手写，不含 GBR）
    D  4 项公式 + GBR 残差（现架构）
    B  纯 GBR 全数值特征
    C  纯 GBR + iso 校准
    R  Ridge 全特征（最笨基线）

判据
----
  配对 bootstrap（同一批谱重抽样 3,000 次）ΔMAE = MAE(基准) − MAE(候选)
  CI 跨 0 → 写「无显著差异」，不许写「有提升」
  且必须同时报「中位绝对偏差」——产品实际展示的是它
"""
import io
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMUNITY = os.path.join(ROOT, 'data', 'community.jsonl')
SEED = 20261213

DROP = {'id', 'difficulty', 'level', 'name', 'charter', 'composer', 'illustrator',
        'description', 'file_size', 'fetched_at', 'chart_file', 'format',
        'rpe_version', 'bpm_items', 'cards', 'song_file'}
LEVEL_CODE = {'EZ': 0.0, 'HD': 1.0, 'IN': 2.0, 'AT': 3.0}


def load():
    rows = []
    for line in io.open(COMMUNITY, encoding='utf-8'):
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        try:
            y = float(d.get('difficulty'))
        except (TypeError, ValueError):
            continue
        if not (0 < y < 20):
            continue
        d['_y'] = y
        d['_lv'] = LEVEL_CODE.get(str(d.get('level', '')).upper(), np.nan)
        rows.append(d)
    return rows


def numeric_columns(rows):
    out = []
    for k in rows[0]:
        if k in DROP or k.startswith('_'):
            continue
        ok = True
        for r in rows[:400]:
            v = r.get(k)
            if v is None or isinstance(v, (str, list, dict, bool)):
                ok = False
                break
            try:
                float(v)
            except (TypeError, ValueError):
                ok = False
                break
        if ok:
            out.append(k)
    return out


def fit_iso(pred, target):
    from scipy.interpolate import PchipInterpolator
    from sklearn.isotonic import IsotonicRegression
    iso = IsotonicRegression(out_of_bounds='clip').fit(pred, target)
    lo, hi = float(pred.min()), float(pred.max())
    grid = np.linspace(lo, hi, 257)
    vals = iso.predict(grid)
    step = grid[1] - grid[0]
    sigma = max((hi - lo) / 120.0, 1e-9)
    radius = int(np.ceil(3 * sigma / step))
    if radius >= 1:
        k = np.exp(-0.5 * (np.arange(-radius, radius + 1) * step / sigma) ** 2)
        k /= k.sum()
        vals = np.convolve(np.pad(vals, radius, mode='edge'), k, mode='valid')
    vals = np.maximum.accumulate(vals)
    curve = PchipInterpolator(grid, vals)
    return lambda x: curve(np.clip(np.asarray(x, dtype=float), lo, hi))


def boot_delta(err_base, err_cand, n=3000, seed=SEED):
    """ΔMAE = mean|err_base| − mean|err_cand|，配对重抽样。"""
    rng = np.random.default_rng(seed)
    a, b = np.abs(err_base), np.abs(err_cand)
    idx = rng.integers(0, len(a), (n, len(a)))
    d = a[idx].mean(axis=1) - b[idx].mean(axis=1)
    return float(a.mean() - b.mean()), float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975))


def main():
    from sklearn.ensemble import GradientBoostingRegressor
    from sklearn.linear_model import Ridge
    from sklearn.model_selection import GroupKFold
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    rows = load()
    feats = numeric_columns(rows)
    y = np.array([r['_y'] for r in rows])
    grp = np.array([str(r.get('charter') or '_') for r in rows])
    lv = np.array([r['_lv'] for r in rows])
    lv = np.where(np.isfinite(lv), lv, 1.0)

    X = np.array([[float(r.get(f) or 0.0) for f in feats] for r in rows])
    X = np.where(np.isfinite(X), X, 0.0)
    print('样本 %d · 谱师 %d · 数值特征 %d' % (len(y), len(set(grp)), len(feats)))
    print('切分：GroupKFold by 谱师（同谱师不进两折）')

    folds = list(GroupKFold(n_splits=5).split(X, y, grp))
    out = {}

    def report(tag, pred):
        err = pred - y
        mae = float(np.abs(err).mean())
        med = float(np.median(np.abs(err)))
        print('  %-30s MAE %.4f  中位|偏差| %.4f  bias %+.4f' % (tag, mae, med, err.mean()))
        out[tag] = (mae, med, err)
        return err

    print()
    print('=== 各组 ===')

    # R Ridge 全特征
    p = np.full(len(y), np.nan)
    for tr, te in folds:
        m = make_pipeline(StandardScaler(), Ridge(alpha=3.0)).fit(X[tr], y[tr])
        p[te] = m.predict(X[te])
    report('R Ridge 全特征', p)

    # B 纯 GBR 全特征
    Xg = np.column_stack([lv, X])
    pg = np.full(len(y), np.nan)
    for tr, te in folds:
        m = GradientBoostingRegressor(n_estimators=500, learning_rate=0.04, max_depth=3,
                                      subsample=0.85, min_samples_leaf=6, random_state=0)
        m.fit(Xg[tr], y[tr])
        pg[te] = m.predict(Xg[te])
    report('B 纯 GBR 全特征', pg)

    # C 纯 GBR + iso
    cal = fit_iso(pg, y)
    report('C 纯 GBR + iso 校准', cal(pg))

    # F 4 项公式（社区口径重新拟合系数？用官谱系数直接套）
    i = {f: feats.index(f) for f in feats}
    need = ['nps', 'hold_ratio', 'avg_chord_size']
    if all(n in i for n in need):
        base = (1.2635
                + 5.0049 * np.log1p(np.maximum(X[:, i['nps']], 0))
                + 2.3522 * lv
                - 2.6853 * X[:, i['hold_ratio']]
                - 0.8345 * X[:, i['avg_chord_size']])
        report('F 4 项公式（官谱系数）', base)

        # D 公式 + GBR 残差
        pd_ = np.full(len(y), np.nan)
        for tr, te in folds:
            m = GradientBoostingRegressor(n_estimators=120, max_depth=2, learning_rate=0.04,
                                          subsample=0.8, random_state=20261210)
            m.fit(Xg[tr], (y - base)[tr])
            pd_[te] = base[te] + m.predict(Xg[te])
        report('D 公式 + GBR 残差（现架构）', pd_)
        out['D'] = out['D 公式 + GBR 残差（现架构）']
        out['B'] = out['B 纯 GBR 全特征']
        out['C'] = out['C 纯 GBR + iso 校准']
    else:
        print('  ! 缺 %s，跳过 F/D' % [n for n in need if n not in i])

    # 关键对比
    print()
    print('=== 配对 bootstrap（ΔMAE，正 = 后者更好）===')
    pairs = [('B 纯 GBR 全特征', 'D 公式 + GBR 残差（现架构）'),
             ('C 纯 GBR + iso 校准', 'D 公式 + GBR 残差（现架构）'),
             ('C 纯 GBR + iso 校准', 'B 纯 GBR 全特征'),
             ('B 纯 GBR 全特征', 'R Ridge 全特征')]
    for a, b in pairs:
        if a in out and b in out:
            d, lo, hi = boot_delta(out[a][2], out[b][2])
            verdict = ('显著更好' if lo > 0 else ('显著更差' if hi < 0 else '无显著差异'))
            print('  %-26s vs %-26s Δ%+.4f CI[%+.4f,%+.4f] %s'
                  % (a[:26], b[:26], d, lo, hi, verdict))
    return 0


if __name__ == '__main__':
    sys.exit(main())
