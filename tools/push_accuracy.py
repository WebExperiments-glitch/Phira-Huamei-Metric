#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
push_accuracy.py —— 压精度的三条路，哪条真的有用

目标：4 项公式 MAE=0.811（官谱按歌留一），pde-src 报到 0.69。
差 0.12。要拆清楚是「特征不够」还是「后处理不够」。

三条路（全部按歌留一 5 折，同一批数据）
---------------------------------------
A. 4 项公式（基线，MAE≈0.811）
B. + 单调校准（IsotonicRegression）——pde-src 用的后处理
C. + 分档偏差校正（按 EZ/HD/IN/AT 减均值残差）
D. + 两阶段（线性公式 → GBR 拟合残差）——pde-src 的架构
E. + 更多特征（本地已有的 57 维 pde-src 风格特征）

判据：配对 bootstrap CI，项目硬约束 4。

⚠ 校准/分档校正如果在同一批数据上 fit 再 eval，会作弊。
   必须严格在 fold 内 fit：训练折拟合校准，测试折应用。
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
        from sklearn.linear_model import LinearRegression, Ridge
        from sklearn.ensemble import GradientBoostingRegressor
        from sklearn.isotonic import IsotonicRegression
        from sklearn.model_selection import GroupKFold
        from sklearn.preprocessing import StandardScaler
        from scipy.stats import spearmanr
    except ImportError as e:
        print('缺依赖', e, file=sys.stderr)
        return 2

    rows = [json.loads(l) for l in io.open(OFFICIAL, encoding='utf-8') if l.strip()]
    y = np.array([float(r['difficulty']) for r in rows])
    groups = np.array([str(r['song_id']) for r in rows])
    lvl = np.array([LEVELS.get(r.get('level'), 2) for r in rows])
    n = len(y)

    def col(c):
        return np.array([float(r.get(c) or 0) for r in rows])

    X4 = np.column_stack([np.log1p(col('nps')), lvl.astype(float),
                          col('hold_ratio'), col('avg_chord_size')])

    # pde-src 风格 57 维（community 有但 official 没有的先用 official 的字段）
    ALL = ['nps', 'strain_p99', 'eff_peak_tps_1s', 'chord_ratio', 'avg_chord_size',
           'note_clutter_ratio', 'position_entropy', 't_flick', 't_hold', 't_drag',
           'lines', 'tempo_change_count', 'hold_ratio', 'fast_ratio',
           'strain_p90', 'iv_mean', 'above_avg_density_mean', 'jline_move_disp_per_sec',
           'jline_rotate_density', 'pattern_switch_rate', 'type_switch_per_sec',
           'weighted_mf_score_per_sec', 'multi_finger_3plus_events']
    avail = [c for c in ALL if any(c in r for r in rows)]
    Xmany = np.column_stack([col(c) for c in avail])

    folds = list(GroupKFold(n_splits=5).split(X4, y, groups))
    preds = {}

    def run(tag, fn):
        p = np.full(n, np.nan)
        for tr, te in folds:
            p[te] = fn(tr, te)
        preds[tag] = p

    def base(tr, te):
        m = LinearRegression().fit(X4[tr], y[tr])
        return m.predict(X4[te])

    run('A 4项公式', base)

    def isotonic(tr, te):
        p = base(tr, te)
        ir = IsotonicRegression(out_of_bounds='clip').fit(y[tr], y[tr])
        return ir.predict(p)

    run('B +单调校准', isotonic)

    def level_bias(tr, te):
        p = base(tr, te)
        for L in np.unique(lvl[tr]):
            m = lvl[tr] == L
            if m.sum() < 20:
                continue
            b = np.mean(y[tr][m] - p0[tr][m]) if False else None
        # 用训练折的残差均值校正
        ptr = base(tr, tr)
        for L in np.unique(lvl[tr]):
            mtrain = lvl[tr] == L
            mtest = lvl[te] == L
            if mtrain.sum() >= 20 and mtest.sum():
                bias = np.mean(y[tr][mtrain] - ptr[mtrain])
                p[mtest] -= bias
        return p

    run('C +分档偏差校正', level_bias)

    def two_stage(tr, te):
        m = LinearRegression().fit(X4[tr], y[tr])
        p = m.predict(X4[te])
        rtr = y[tr] - m.predict(X4[tr])
        g = GradientBoostingRegressor(n_estimators=120, max_depth=2,
                                      learning_rate=0.04, subsample=0.8,
                                      random_state=20261210)
        g.fit(X4[tr], rtr)
        return p + g.predict(X4[te])

    run('D +GBR残差', two_stage)

    def more_feats(tr, te):
        sc = StandardScaler().fit(Xmany[tr])
        m = Ridge(alpha=5.0).fit(sc.transform(Xmany[tr]), y[tr])
        return m.predict(sc.transform(Xmany[te]))

    run('E 多维特征Ridge', more_feats)

    def combo(tr, te):
        # 两阶段 + 分档校正（pde-src 的栈）
        p = two_stage(tr, te)
        ptr = two_stage(tr, tr)
        for L in np.unique(lvl[tr]):
            mtrain = lvl[tr] == L
            mtest = lvl[te] == L
            if mtrain.sum() >= 20 and mtest.sum():
                bias = np.mean(y[tr][mtrain] - ptr[mtrain])
                p[mtest] -= bias
        return p

    run('F 两阶段+分档', combo)

    def metrics(p):
        ok = np.isfinite(p)
        r2 = 1 - np.sum((y[ok] - p[ok]) ** 2) / np.sum((y[ok] - y[ok].mean()) ** 2)
        return r2, spearmanr(p[ok], y[ok]).correlation, np.mean(np.abs(p[ok] - y[ok]))

    print('特征维度：4 项 / 多维 %d 维' % Xmany.shape[1])
    print('')
    print('%-20s %8s %8s %8s' % ('方案', 'R²', 'ρ', 'MAE'))
    print('-' * 46)
    for tag, p in preds.items():
        r2, rho, mae = metrics(p)
        print('%-20s %8.4f %8.4f %8.3f' % (tag, r2, rho, mae))

    print('')
    print('配对 bootstrap（ΔMAE vs A，负=改进，3000 次）：')
    rng = np.random.default_rng(20261210)
    a = preds['A 4项公式']
    for tag in list(preds)[1:]:
        b = preds[tag]
        d = []
        for _ in range(3000):
            ix = rng.integers(0, n, n)
            d.append(np.abs(a[ix] - y[ix]).mean() - np.abs(b[ix] - y[ix]).mean())
        d = np.asarray(d)
        lo, hi = np.quantile(d, [0.025, 0.975])
        print('  A − %-18s Δ %+.3f  CI[%+.3f,%+.3f]  %s'
              % (tag, d.mean(), lo, hi,
                 '显著改进' if lo > 0 else ('显著变差' if hi < 0 else '不显著')))
    return 0


if __name__ == '__main__':
    sys.exit(main())
