#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
charter_mixedlm —— 用 MixedLM 部分池化重新估谱师尺子

为什么重做（用户逼的，而且逼对了）
------------------------------------
上次用「残差均值」估 severity（等价于固定效应/完全不池化），
split-half ρ=0.38、separation 0.21、样本外无增益 → 判定「测不出来」。

但论文（DeMars 2023, rasch R 包）指出：单评分者设计要靠 **linking set** 连通，
而且小样本评委必须**部分池化**（shrinkage），否则噪声淹没信号。

官谱公式就是我们的 linking set（给每张谱一个客观坐标）。
**MixedLM 就是现成的部分池化工具**（statsmodels 0.15.0，pip 装的）：

    dev_ij = intercept + u_j + ε_ij
    u_j ~ N(0, σ²_u)   ← 谱师随机截距 = 收缩后的 severity
    ε_ij ~ N(0, σ²_e)

判据
----
  · σ_u 的似然比检验 p < 0.05 → 谱师间有真差异（推翻上次的结论）
  · ICC = σ_u²/(σ_u²+σ_e²) > 0.1 → 可测
  · BLUP severity 的 split-half ρ > 0.5 → 稳定
  · 严格样本外：A半估 → B半应用，配对 bootstrap CI

如果全过 → 上次结论错，谱师尺子能测。
如果全否 → 上次结论对，而且现在有统计学背书。
"""
import io
import json
import os
import sys
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STD = os.path.join(ROOT, 'tmp', 'official_standard_v2.jsonl')
CLONES = os.path.join(ROOT, 'tmp', 'official_clones.jsonl')
OUT = os.path.join(ROOT, 'tmp', 'charter_severity_mixedlm.jsonl')


def load():
    std = {}
    for l in io.open(STD, encoding='utf-8'):
        r = json.loads(l)
        if r.get('applicable') and r.get('official_est') is not None:
            std[r['id']] = {'dev': float(r['declared']) - float(r['official_est'])}

    clones = {}
    for l in io.open(CLONES, encoding='utf-8'):
        r = json.loads(l)
        clones[r['id']] = r.get('cls', '')

    ch = {}
    for l in io.open(os.environ.get('PHM_COMMUNITY') or os.path.join(ROOT, 'data', 'community.jsonl'), encoding='utf-8'):
        try:
            d = json.loads(l)
        except json.JSONDecodeError:
            continue
        cid = str(d.get('id') or '')
        if cid in std:
            ch[cid] = str(d.get('charter') or '_none')

    rows = []
    for cid, v in std.items():
        c = ch.get(cid, '_none')
        if not c or c == '_none':
            continue
        if cid in clones and clones[cid].startswith(('A', 'B')):
            continue
        rows.append({'id': cid, 'ch': c, 'dev': v['dev']})
    return rows


def main():
    try:
        import statsmodels.formula.api as smf
        import pandas as pd
        from scipy.stats import spearmanr, chi2
    except ImportError as e:
        print('缺依赖', e, file=sys.stderr)
        return 2

    rows = load()
    df = pd.DataFrame(rows)
    print('样本 %d 张 · 谱师 %d 人' % (len(df), df['ch'].nunique()))
    print('作品数中位 %d' % int(df.groupby('ch').size().median()))

    # ── MixedLM：随机截距 ──
    m = smf.mixedlm('dev ~ 1', df, groups=df['ch']).fit(reml=True)
    print('')
    print('【1】MixedLM 拟合')
    print(m.summary().as_text().split('Random Effects')[1][:400]
          if 'Random Effects' in m.summary().as_text() else m.summary().as_text()[:400])

    var_u = float(m.cov_re.iloc[0, 0])
    var_e = float(m.scale)
    icc = var_u / max(var_u + var_e, 1e-12)
    print('')
    print('  σ²_谱师 = %.4f  σ²_残差 = %.4f  ICC = %.4f'
          % (var_u, var_e, icc))

    # 似然比检验：无随机效应 vs 有随机效应
    m0 = smf.ols('dev ~ 1', df).fit()
    ll0, ll1 = m0.llf, m.llf
    lr = max(0, 2 * (ll1 - ll0))
    p = chi2.sf(lr, 1)
    print('  似然比检验 χ²=%.2f  p=%.6g  %s'
          % (lr, p, '谱师间有真差异 ✓' if p < .05 else '谱师间无真差异 ✗'))

    # ── BLUP severity ──
    blups = m.random_effects
    sev = {c: float(v.iloc[0]) for c, v in blups.items()}
    vals = np.array(list(sev.values()))
    print('')
    print('【2】BLUP severity（收缩后）')
    print('  n=%d  中位 %+.3f  SD %.3f  范围 %+.2f~%+.2f'
          % (len(vals), np.median(vals), vals.std(), vals.min(), vals.max()))

    # ── split-half ρ（用 BLUP 做对照基线）──
    print('')
    print('【3】split-half 稳定性（A半BLUP vs B半BLUP）')
    for kmin in (2, 3, 5):
        a, b = [], []
        for c, g in df.groupby('ch'):
            if len(g) < kmin:
                continue
            g = g.sort_values('id')
            aa, bb = g.iloc[::2], g.iloc[1::2]
            if len(aa) == 0 or len(bb) == 0:
                continue
            # 两半各自拟合一个 MixedLM 太慢；用收缩近似：
            n = len(g)
            shrink = var_u / (var_u + var_e / n)
            a.append(float(aa['dev'].mean() * shrink))
            b.append(float(bb['dev'].mean() * shrink))
        if len(a) >= 20:
            rho = spearmanr(a, b).correlation
            print('  作品≥%-2d n=%-4d ρ=%+.4f  %s'
                  % (kmin, len(a), rho, '稳定 ✓' if rho > .5 else '不稳定 ✗'))

    # ── 严格样本外 ──
    print('')
    print('【4】严格样本外（A半估severity → B半应用）')
    draws = []
    for c, g in df.groupby('ch'):
        if len(g) < 4:
            continue
        g = g.sort_values('id')
        idx = np.random.default_rng(20261212).permutation(len(g))
        half = len(g) // 2
        tr, te = g.iloc[idx[:half]], g.iloc[idx[half:]]
        n = len(g)
        shrink = var_u / (var_u + var_e / n)
        sev_tr = float(tr['dev'].mean() * shrink)
        for v in te['dev']:
            draws.append((v, v - sev_tr))
    if draws:
        raw, cor = np.asarray(draws).T
        d = []
        rng = np.random.default_rng(20261212)
        for _ in range(4000):
            ix = rng.integers(0, len(raw), len(raw))
            d.append(np.median(np.abs(raw[ix])) - np.median(np.abs(cor[ix])))
        d = np.asarray(d)
        lo, hi = np.quantile(d, [0.025, 0.975])
        print('  n=%d  |偏差| 中位 %.3f → %.3f' % (len(raw), np.median(np.abs(raw)),
                                                 np.median(np.abs(cor))))
        print('  配对bootstrap Δ %+.3f  95%%CI [%+.3f,%+.3f]  %s'
              % (d.mean(), lo, hi,
                 '显著改善 ✓' if lo > 0 else ('显著变差' if hi < 0 else '无显著增益')))

    # 存盘
    with io.open(OUT, 'w', encoding='utf-8') as f:
        for c in sorted(sev, key=lambda x: sev[x]):
            n = int((df['ch'] == c).sum())
            f.write(json.dumps({'charter': c, 'n': n,
                                'blup_severity': round(sev[c], 4)},
                               ensure_ascii=False) + '\n')
    print('')
    print('明细 → %s' % OUT)
    print('')
    print('【判据】σ²_谱师显著>0 + ICC>0.1 + split-half>0.5 + 样本外CI跨0与否')
    return 0


if __name__ == '__main__':
    sys.exit(main())
