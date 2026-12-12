#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
charter_sample_size —— 谱师要发多少张谱，尺子才测得出？

用户要求：「谱师要发多的谱子，我们才能预测，按照这个测测」

理论（MixedLM 方差分量）
------------------------
  Reliability(n) = σ²_u / (σ²_u + σ²_e/n)
  σ²_u=1.780, σ²_e=4.742（上次 MixedLM 拟合结果）
  ⇒ n=1: 0.27 / n=5: 0.65 / n=10: 0.79 / n=20: 0.88

实测验证：leave-one-per-chart-out
---------------------------------
  对每张谱 i（属于谱师 j）：
    用 j 的其余 n−1 张谱估 severity（收缩后 BLUP 近似）
    预测这张谱的偏差
  按谱师作品数 n 分层，看 |误差| 是否随 n 下降

判据
----
  · 实际误差随 n 单调下降 → 用户假设成立
  · 找到「误差降到可接受」的临界 n
  · 对照：不校正（severity=0）的基线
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
OUT = os.path.join(ROOT, 'tmp', 'charter_loo_by_n.jsonl')

VAR_U = 1.7798
VAR_E = 4.7420


def main():
    try:
        from scipy.stats import spearmanr
    except ImportError:
        print('需要 scipy', file=sys.stderr)
        return 2

    std = {}
    for l in io.open(STD, encoding='utf-8'):
        r = json.loads(l)
        if r.get('applicable') and r.get('official_est') is not None:
            std[r['id']] = float(r['declared']) - float(r['official_est'])

    clones = {}
    for l in io.open(CLONES, encoding='utf-8'):
        r = json.loads(l)
        clones[r['id']] = r.get('cls', '')

    ch = {}
    for l in io.open(os.path.join(ROOT, 'data', 'community.jsonl'), encoding='utf-8'):
        try:
            d = json.loads(l)
        except json.JSONDecodeError:
            continue
        cid = str(d.get('id') or '')
        if cid in std:
            ch[cid] = str(d.get('charter') or '_none')

    by = defaultdict(list)
    for cid, dev in std.items():
        c = ch.get(cid, '_none')
        if not c or c == '_none':
            continue
        if cid in clones and clones[cid].startswith(('A', 'B')):
            continue
        by[c].append((cid, dev))

    # ── 理论可靠性 ──
    print('【1】理论可靠性 Reliability(n) = σ²u/(σ²u + σ²e/n)')
    print('  %-6s %10s %10s' % ('n', 'Reliability', 'SE(级)'))
    for n in (1, 2, 3, 5, 8, 10, 15, 20, 30, 50):
        rel = VAR_U / (VAR_U + VAR_E / n)
        se = np.sqrt(VAR_U * (1 - rel))
        print('  %-6d %10.3f %10.3f' % (n, rel, se))

    # ── 实测 leave-one-out ──
    print('')
    print('【2】留一实测：按谱师作品数分层')
    print('  %-12s %7s %7s %10s %10s %10s'
          % ('作品数区间', '谱师', '谱数', '原始|偏|', '校正|偏|', '改善'))

    loo = []
    for c, rs in by.items():
        n = len(rs)
        if n < 2:
            continue
        for i, (cid, dev) in enumerate(rs):
            others = [v for k, v in rs if k != cid]
            m = len(others)
            shrink = VAR_U / (VAR_U + VAR_E / m)
            sev = np.mean(others) * shrink
            loo.append({'ch': c, 'n': n, 'raw': abs(dev), 'corr': abs(dev - sev),
                        'dev': dev, 'sev': sev})

    bins = [(2, 2), (3, 4), (5, 9), (10, 14), (15, 19), (20, 99)]
    rows_out = []
    for lo, hi in bins:
        grp = [r for r in loo if lo <= r['n'] <= hi]
        if len(grp) < 20:
            continue
        raw = np.array([r['raw'] for r in grp])
        cor = np.array([r['corr'] for r in grp])
        # bootstrap CI
        rng = np.random.default_rng(20261212)
        d = []
        for _ in range(2000):
            ix = rng.integers(0, len(raw), len(raw))
            d.append(np.median(raw[ix]) - np.median(cor[ix]))
        d = np.asarray(d)
        l, h = np.quantile(d, [0.025, 0.975])
        sig = '✓' if l > 0 else ('✗更差' if h < 0 else '~')
        print('  %2d-%-9d %7d %7d %10.3f %10.3f %+10.3f %s CI[%+.2f,%+.2f]'
              % (lo, hi, len(set(r['ch'] for r in grp)), len(grp),
                 np.median(raw), np.median(cor), d.mean(), sig, l, h))
        rows_out.append({'bin': '%d-%d' % (lo, hi),
                         'n_chars': len(set(r['ch'] for r in grp)),
                         'n': len(grp), 'raw_med': float(np.median(raw)),
                         'corr_med': float(np.median(cor)),
                         'delta': float(d.mean()), 'ci_lo': float(l), 'ci_hi': float(h)})

    # ── 单调性检验 ──
    print('')
    print('【3】用户假设检验：谱越多越准？')
    if len(rows_out) >= 3:
        ns = [r['n_chars'] for r in rows_out]
        dels = [r['delta'] for r in rows_out]
        rho = spearmanr(range(len(dels)), dels).correlation
        print('  改善量随作品数区间的 Spearman = %+.3f（正=越写越准）' % rho)
        winners = [r for r in rows_out if r['ci_lo'] > 0]
        print('  显著改善的区间: %s'
              % (', '.join(r['bin'] for r in winners) if winners else '无'))

    # ── 关键分界：找显著改善的最小 n ──
    print('')
    print('【4】临界作品数（精确 n，不是区间）')
    for n in (2, 3, 4, 5, 6, 8, 10, 12, 15, 20):
        grp = [r for r in loo if r['n'] == n]
        if len(grp) < 30:
            continue
        raw = np.array([r['raw'] for r in grp])
        cor = np.array([r['corr'] for r in grp])
        rng = np.random.default_rng(20261212)
        d = []
        for _ in range(2000):
            ix = rng.integers(0, len(raw), len(raw))
            d.append(np.median(raw[ix]) - np.median(cor[ix]))
        l, h = np.quantile(np.asarray(d), [0.025, 0.975])
        print('  n=%-3d n谱=%-4d 改善 %+.3f CI[%+.3f,%+.3f] %s'
              % (n, len(grp), np.mean(d), l, h,
                 '显著' if l > 0 else '不显著'))

    with io.open(OUT, 'w', encoding='utf-8') as f:
        for r in rows_out:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    print('')
    print('明细 → %s' % OUT)
    return 0


if __name__ == '__main__':
    sys.exit(main())
