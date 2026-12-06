#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_flash.py —— flash_load 对 b 有没有增益

背景
----
补 40 维读谱特征后 b 从 0.666 → 0.698。剩下唯一没测的、有理论依据的是 flash_load
（pde-src 认为重要：流速快 → 下落时间短 → 读谱压力）。

实测数据（`tmp/flash/feats.jsonl`，1653 张）：
  speed_mean 中位 12.0（p10 10.75 / p90 13.46）—— 大部分谱流速集中在 10-13
  flash_load_0.35 中位 0.576，但 **SD 只有 0.046**（p10-p90 差 0.077）

⚠ 方差这么小，增益可能有限。本脚本要量出来。

组合
----
  1. 57 维（基线）
  2. 57 + flash（9 维）
  3. 57 + 读谱（40 维）
  4. 57 + 读谱 + flash

两个标签（b / 人类定数）都跑。

用法
----
  python tools/test_flash.py
"""
import io
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMUNITY = os.path.join(ROOT, 'data', 'community.jsonl')
READ = os.path.join(ROOT, 'tmp', 'read-feats', 'feats.jsonl')
FLASH = os.path.join(ROOT, 'tmp', 'flash', 'feats.jsonl')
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
                         'charter': d.get('charter') or ('c' + cid)}

    def read_dict(path, key):
        out = {}
        with io.open(path, encoding='utf-8') as f:
            for line in f:
                r = json.loads(line)
                out[str(r['id'])] = r[key]
        return out

    read = read_dict(READ, 'feats')
    flash = read_dict(FLASH, 'flash')

    rasch = {}
    with io.open(RASCH, encoding='utf-8') as f:
        for line in f:
            r = json.loads(line)
            rasch[str(r['chart'])] = float(r['b'])

    rows = []
    for cid, b in base.items():
        if cid not in read or cid not in flash or cid not in rasch:
            continue
        rows.append({'base': b['d'], 'read': read[cid], 'flash': flash[cid],
                     'human': b['human'], 'charter': b['charter'], 'b': rasch[cid]})
    return rows


def build(rows, use_read, use_flash):
    bc = sorted({k for r in rows for k, v in r['base'].items()
                 if isinstance(v, (int, float)) and k not in META})
    rc = sorted({k for r in rows for k, v in r['read'].items()
                 if isinstance(v, (int, float))}) if use_read else []
    fc = sorted({k for r in rows for k, v in r['flash'].items()
                 if isinstance(v, (int, float))}) if use_flash else []
    cols = [(c, 0) for c in bc] + [(c, 1) for c in rc] + [(c, 2) for c in fc]
    X = np.zeros((len(rows), len(cols)), dtype=float)
    for i, r in enumerate(rows):
        for j, (c, src) in enumerate(cols):
            v = (r['base'] if src == 0 else r['read'] if src == 1 else r['flash']).get(c)
            try:
                v = float(v)
            except (TypeError, ValueError):
                v = 0.0
            if not np.isfinite(v) or v < 0:
                v = 0.0
            X[i, j] = np.log1p(v)
    return X


def main():
    try:
        from sklearn.linear_model import Ridge
        from sklearn.model_selection import GroupKFold
        from sklearn.preprocessing import StandardScaler
        from scipy.stats import spearmanr
    except ImportError:
        print('需要 sklearn + scipy', file=sys.stderr)
        return 2

    rows = load()
    print('样本 %d' % len(rows))
    y = np.array([r['b'] for r in rows])
    yh = np.array([r['human'] for r in rows])
    g = np.array([r['charter'] for r in rows])

    def oof(X, target):
        p = np.full(len(target), np.nan)
        for tr, te in GroupKFold(n_splits=5).split(X, target, g):
            sc = StandardScaler().fit(X[tr])
            m = Ridge(alpha=3.0).fit(sc.transform(X[tr]), target[tr])
            p[te] = m.predict(sc.transform(X[te]))
        return p

    print('\n%-24s %10s %10s' % ('组合', '→ b ρ', '→ 定数 ρ'))
    print('-' * 46)
    results = {}
    for lab, ur, uf in [('1. 基线 57', False, False),
                        ('2. 57 + flash', False, True),
                        ('3. 57 + 读谱 40', True, False),
                        ('4. 57 + 读谱 + flash', True, True)]:
        X = build(rows, ur, uf)
        rb = spearmanr(oof(X, y), y).correlation
        rh = spearmanr(oof(X, yh), yh).correlation
        results[lab[0]] = (rb, rh)
        print('%-24s %10.4f %10.4f' % (lab, rb, rh))

    print('\nΔb（相对基线）：')
    base_b = results['1'][0]
    for k in '234':
        print('  %s  %+.4f' % (k, results[k][0] - base_b))

    # flash 与已有流速类特征的相关（判断是否冗余）
    print('\nflash 特征 vs 已有特征的共线性：')
    fc = sorted({k for r in rows for k, v in r['flash'].items()
                 if isinstance(v, (int, float))})
    for name in ('flash_load_0.35', 'flash_load_0.15', 'speed_p90'):
        if name not in fc:
            continue
        fv = np.array([float(r['flash'].get(name, 0)) for r in rows])
        best = []
        for key in ('bpmfactor_non1', 'stair_speed_p90', 'stair_speed_max',
                    'real_core_notes_per_second', 'eff_peak_tps_1s'):
            ev = np.array([float(r['base'].get(key, 0) or 0) for r in rows])
            if ev.std() > 1e-9 and fv.std() > 1e-9:
                c = spearmanr(fv, ev).correlation
                best.append((abs(c), key, c))
        best.sort(reverse=True)
        if best:
            print('  %-18s 最相关: %s ρ=%+.3f' % (name, best[0][1], best[0][2]))
    return 0


def bootstrap_ci():
    """补项目硬约束 4：任何 ρ 提升必须给配对 bootstrap 的 95% CI。"""
    from sklearn.linear_model import Ridge
    from sklearn.model_selection import GroupKFold
    from sklearn.preprocessing import StandardScaler
    from scipy.stats import spearmanr

    rows = load()
    y = np.array([r['b'] for r in rows])
    g = np.array([r['charter'] for r in rows])
    rng = np.random.default_rng(20261206)

    def oof(X):
        p = np.full(len(y), np.nan)
        for tr, te in GroupKFold(n_splits=5).split(X, y, g):
            sc = StandardScaler().fit(X[tr])
            m = Ridge(alpha=3.0).fit(sc.transform(X[tr]), y[tr])
            p[te] = m.predict(sc.transform(X[te]))
        return p

    p_base = oof(build(rows, False, False))
    p_flash = oof(build(rows, False, True))
    p_both = oof(build(rows, True, True))

    n = len(y)
    print('')
    print('配对 bootstrap（重采样谱面 4000 次，目标=b）：')
    for tag, pa, pb in (('+flash  vs 基线', p_base, p_flash),
                        ('+两者  vs 基线', p_base, p_both)):
        r0 = spearmanr(pb, y).correlation - spearmanr(pa, y).correlation
        d = []
        for _ in range(4000):
            ix = rng.integers(0, n, n)
            if np.std(y[ix]) < 1e-9:
                continue
            d.append(spearmanr(pb[ix], y[ix]).correlation
                     - spearmanr(pa[ix], y[ix]).correlation)
        d = np.asarray(d)
        lo, hi = np.quantile(d, [0.025, 0.975])
        verdict = '显著提升' if lo > 0 else ('显著下降' if hi < 0 else '无显著差异')
        print('  %-16s dRho %+.4f  95%%CI [%+.4f, %+.4f]  %s'
              % (tag, r0, lo, hi, verdict))


if __name__ == '__main__':
    sys.exit(main())
