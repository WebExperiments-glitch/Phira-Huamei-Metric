#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_read_feats.py —— 读谱/手感类特征能否把 b 的 ρ 推上去

四种组合（控制变量：同批谱、同 Ridge、同 GroupKFold）
------------------------------------------------------
  1. 57 维 → 人类定数        （基线 A）
  2. 57 + 40 维 → 人类定数
  3. 57 维 → b               （基线 B，已知 0.663）
  4. 57 + 40 维 → b          ← 关键

判据
----
若 (4) 明显高于 (3)，说明新特征补上了「读谱/手感」的缺口。
若 (2) 也高于 (1)，说明对人类定数也有增益（但理论上接近 0.78 天花板，余地不大）。

⚠ 40 个新特征与旧特征有共线性（如 d1_max 与 real_core_nps）。
   Ridge 能处理，但要看系数稳定性。

用法
----
  python tools/test_read_feats.py
  python tools/test_read_feats.py --se-max 0.5
"""
import argparse
import io
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMUNITY = os.path.join(ROOT, 'data', 'community.jsonl')
READ = os.path.join(ROOT, 'tmp', 'read-feats', 'feats.jsonl')
RASCH = os.path.join(ROOT, 'tmp', 'rasch_b.jsonl')

META = {'id', 'chart_id', 'charter', 'difficulty', 'chart_file', 'name', 'song',
        'level', 'fake', 'behind'}


def load():
    base = {}
    with io.open(COMMUNITY, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            cid = str(d.get('id') or d.get('chart_id') or '')
            v = d.get('difficulty')
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            if not (1.0 < v < 20.0):
                continue
            base[cid] = {'d': d, 'human': v,
                         'charter': d.get('charter') or ('_%s' % cid)}

    extra = {}
    with io.open(READ, encoding='utf-8') as f:
        for line in f:
            r = json.loads(line)
            extra[str(r['id'])] = r['feats']

    rasch = {}
    with io.open(RASCH, encoding='utf-8') as f:
        for line in f:
            r = json.loads(line)
            rasch[str(r['chart'])] = {'b': float(r['b']), 'se': float(r['se'])}

    rows = []
    for cid, b in base.items():
        if cid not in extra or cid not in rasch:
            continue
        rows.append({'id': cid, 'base': b['d'], 'extra': extra[cid],
                     'human': b['human'], 'charter': b['charter'],
                     'b': rasch[cid]['b'], 'se': rasch[cid]['se']})
    return rows


def build(rows, with_extra):
    base_cols = sorted({k for r in rows for k, v in r['base'].items()
                        if isinstance(v, (int, float)) and k not in META})
    extra_cols = sorted({k for r in rows for k, v in r['extra'].items()
                         if isinstance(v, (int, float))}) if with_extra else []
    cols = [(c, 'b') for c in base_cols] + [(c, 'e') for c in extra_cols]
    X = np.zeros((len(rows), len(cols)), dtype=float)
    for i, r in enumerate(rows):
        for j, (c, src) in enumerate(cols):
            v = (r['base'] if src == 'b' else r['extra']).get(c)
            try:
                v = float(v)
            except (TypeError, ValueError):
                v = 0.0
            if not np.isfinite(v) or v < 0:
                v = 0.0
            X[i, j] = np.log1p(v)
    return X, [c for c, _ in cols]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--folds', type=int, default=5)
    ap.add_argument('--boot', type=int, default=4000)
    ap.add_argument('--seed', type=int, default=20261206)
    ap.add_argument('--se-max', type=float, default=None)
    args = ap.parse_args()

    try:
        from sklearn.linear_model import Ridge
        from sklearn.model_selection import GroupKFold
        from sklearn.preprocessing import StandardScaler
        from scipy.stats import spearmanr
    except ImportError:
        print('需要 sklearn + scipy', file=sys.stderr)
        return 2

    rows = load()
    if args.se_max is not None:
        rows = [r for r in rows if r['se'] <= args.se_max]
    if len(rows) < 120:
        print('样本不足 %d' % len(rows), file=sys.stderr)
        return 1

    Xb, cb = build(rows, False)
    Xe, ce = build(rows, True)
    y_h = np.array([r['human'] for r in rows])
    y_b = np.array([r['b'] for r in rows])
    groups = np.array([r['charter'] for r in rows])
    print('样本 %d · 基特征 %d 维 · 新增 %d 维'
          % (len(rows), len(cb), len(ce) - len(cb)))
    print('SE 中位 %.3f' % np.median([r['se'] for r in rows]))

    def oof(X, y):
        pred = np.full(len(y), np.nan)
        for tr, te in GroupKFold(n_splits=args.folds).split(X, y, groups):
            sc = StandardScaler().fit(X[tr])
            m = Ridge(alpha=3.0).fit(sc.transform(X[tr]), y[tr])
            pred[te] = m.predict(sc.transform(X[te]))
        return pred

    print('\n%-30s %10s' % ('组合', 'OOF ρ'))
    print('-' * 42)
    res = {}
    for tag, X, y in [
        ('1. 57维 → 人类定数', Xb, y_h),
        ('2. 57+40维 → 人类定数', Xe, y_h),
        ('3. 57维 → b', Xb, y_b),
        ('4. 57+40维 → b', Xe, y_b),
    ]:
        p = oof(X, y)
        r = spearmanr(p, y).correlation
        res[tag[:1]] = (p, r)
        print('%-30s %10.4f' % (tag, r))

    def boot_delta(a, b, y, label):
        pa, pb = res[a][0], res[b][0]
        rng = np.random.default_rng(args.seed)
        n = len(y)
        d = []
        for _ in range(args.boot):
            ix = rng.integers(0, n, n)
            if np.std(y[ix]) < 1e-9:
                continue
            d.append(spearmanr(pb[ix], y[ix]).correlation
                     - spearmanr(pa[ix], y[ix]).correlation)
        if not d:
            return
        d = np.asarray(d)
        lo, hi = np.quantile(d, [0.025, 0.975])
        print('  %-22s Δρ %+.4f  95%%CI [%+.4f, %+.4f]  %s'
              % (label, d.mean(), lo, hi,
                 '显著提升' if lo > 0 else ('显著下降' if hi < 0 else '无显著差异')))

    print('\n配对 bootstrap（重采样谱面）：')
    boot_delta('1', '2', y_h, '加特征→定数')
    boot_delta('3', '4', y_b, '加特征→b')

    # 新特征的分组贡献：只加某一类
    print('\n按类别单独测试（只用于判断哪类有用）：')
    groups_of = {
        '密度/锐度': [c for c in ce if c.startswith(('d0', 'd1_', 'd2_', 'd4_', 'd8_')) or c == 'peak_sharpness'],
        '续航/趋势': [c for c in ce if c in ('sustain_frac', 'rest_ratio', 'trend_late_early')],
        '多判定线': [c for c in ce if c.startswith('ml') or c.startswith('line_') or c == 'off_main_line_frac'],
        '长条/切换': [c for c in ce if c.startswith('hold_') or c.startswith('type_switch')],
        '手部/抖动': [c for c in ce if c.startswith(('hand_', 'x_jagged', 'alternation', 'frac_'))],
    }
    idx_of = {c: j for j, c in enumerate(ce)}
    for gname, cols in groups_of.items():
        keep = [c for c in cb if c in idx_of] + [c for c in cols if c in idx_of]
        if len(keep) <= len(cb):
            continue
        Xs = Xe[:, [idx_of[c] for c in keep]]
        p = oof(Xs, y_b)
        r = spearmanr(p, y_b).correlation
        print('  +%-12s (%2d 维)  → b ρ = %.4f  (%+.4f)'
              % (gname, len(cols), r, r - res['3'][1]))
    return 0


if __name__ == '__main__':
    sys.exit(main())
