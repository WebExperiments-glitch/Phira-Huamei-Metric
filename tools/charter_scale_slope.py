#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
charter_scale_slope —— 第四层：谱师不只是平移，还有自己的刻度（斜率）

前三层
------
1. 固定效应全否 → 错（过度结论）
2. MixedLM 部分池化 → 存在但测不准
3. 分层留一 → 能测，≥8 有效

第四层（本次）
--------------
前三层都假设：谱师 = 一个标量偏移（尺子整体平移）。
MFRM 文献（Linacre 书 A.2 式 judge-scale model）指出：
  每个评委可能有自己的评分量表解释 → F_jk
  映射到我们：谱师可能**拉大或压缩量程**
    dev_ij = a_j + b_j · official_ij
    b_j > 0 且显著 ≠ 1 → 谱师的尺子刻度与官方不同
      b_j > 0（相对官标）：简单的标更低、难的标更高 → 拉大量程
      b_j < 0：压缩量程

验证方法
--------
对每个作品≥8的谱师，拟合 dev ~ official_est（估计 a_j, b_j）
看 b_j 分布与显著性；再做严格 split-half：
  A半估 (a,b) → B半应用，对比「只校正截距」vs「截距+斜率」

判据
----
  · b_j 显著偏离 0（或 1）→ 刻度确实不同
  · 斜率校正的样本外误差 < 只校正截距 → 有实际价值
  · 配对 bootstrap 95%CI 不跨 0

⚠ 样本少（≥8 只有 46 人），必须报 CI，不许只看点估计。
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
BLUP = os.path.join(ROOT, 'tmp', 'charter_severity_mixedlm.jsonl')
OUT = os.path.join(ROOT, 'tmp', 'charter_slopes.jsonl')

VAR_U = 1.7798
VAR_E = 4.7420
MIN_N = 8


def load():
    std = {}
    for l in io.open(STD, encoding='utf-8'):
        r = json.loads(l)
        if r.get('applicable') and r.get('official_est') is not None:
            std[r['id']] = {'off': float(r['official_est']),
                            'dev': float(r['declared']) - float(r['official_est'])}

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

    by = defaultdict(list)
    for cid, v in std.items():
        c = ch.get(cid, '_none')
        if not c or c == '_none':
            continue
        if cid in clones and clones[cid].startswith(('A', 'B')):
            continue
        by[c].append((cid, v['off'], v['dev']))
    return by


def fit_slope(rs, shrink=0.0):
    """dev = a + b*(off - 12)，返回收缩后的 a,b（b 向 0 收缩）。"""
    x = np.array([v for _, v, _ in rs]) - 12.0
    y = np.array([v for _, _, v in rs])
    if len(x) < 2 or x.std() < 1e-6:
        return float(y.mean()), 0.0
    b = np.cov(x, y)[0, 1] / max(np.var(x, ddof=1), 1e-9)
    a = y.mean() - b * x.mean()
    # 简单收缩：样本少时把 b 拉向 0
    n = len(x)
    k = n / (n + 8.0)
    return a, b * k


def main():
    try:
        from scipy.stats import spearmanr, ttest_1samp
    except ImportError:
        print('需要 scipy', file=sys.stderr)
        return 2

    by = load()
    keep = {c: rs for c, rs in by.items() if len(rs) >= MIN_N}
    print('池子：%d 谱师 / %d 张谱（作品≥%d）'
          % (len(keep), sum(len(v) for v in keep.values()), MIN_N))

    blup = {}
    for l in io.open(BLUP, encoding='utf-8'):
        r = json.loads(l)
        blup[r['charter']] = float(r['blup_severity'])

    # ── 每个谱师的斜率 ──
    slopes = []
    for c, rs in keep.items():
        a, b = fit_slope(rs)
        slopes.append((b, a, c, len(rs)))
    bs = np.array([x[0] for x in slopes])
    print('')
    print('【1】谱师「刻度斜率」b_j（dev = a + b·(官标−12)）')
    print('  中位 %+.3f | 均值 %+.3f | SD %.3f | 范围 %+.2f~%+.2f'
          % (np.median(bs), bs.mean(), bs.std(), bs.min(), bs.max()))
    t, p = ttest_1samp(bs, 0)
    print('  t 检验 b=0: t=%.2f p=%.5f  %s'
          % (t, p, '谱师刻度确实不同于官标 ✓' if p < .05 else '无证据 ✗'))

    print('')
    print('  斜率最陡（拉大量程）/ 最平（压缩量程）：')
    for tag, arr in [('拉大', sorted(slopes)[-6:][::-1]),
                     ('压缩', sorted(slopes)[:6])]:
        print('    %s：' % tag)
        for b, a, c, n in arr:
            print('      %-24s n=%-3d b=%+.3f  a=%+.2f' % (c[:24], n, b, a))

    # ── 斜率与作品数的关系 ──
    ns = np.array([x[3] for x in slopes])
    print('')
    print('  作品数 vs |b| 的 ρ = %+.3f（若负，说明样本少的斜率是噪声）'
          % spearmanr(ns, np.abs(bs)).correlation)

    # ── 严格 split-half：截距 vs 截距+斜率 ──
    print('')
    print('【2】严格 split-half：A半估 → B半应用')
    raw_all, int_all, slope_all = [], [], []
    rng = np.random.default_rng(20261212)
    for c, rs in keep.items():
        if len(rs) < 4:
            continue
        rs2 = sorted(rs)
        order = rng.permutation(len(rs2))
        half = len(rs2) // 2
        tr = [rs2[i] for i in order[:half]]
        te = [rs2[i] for i in order[half:]]
        a_tr, b_tr = fit_slope(tr)
        if c in blup:
            a_blup = blup[c]
        else:
            a_blup = np.mean([v for _, _, v in tr])
        for _, off, dev in te:
            raw_all.append(dev)
            int_all.append(dev - a_blup)
            slope_all.append(dev - (a_tr + b_tr * (off - 12)))

    def boot(raw, cor, tag):
        raw, cor = np.asarray(raw), np.asarray(cor)
        d = []
        rng2 = np.random.default_rng(20261212)
        for _ in range(5000):
            ix = rng2.integers(0, len(raw), len(raw))
            d.append(np.median(np.abs(raw[ix])) - np.median(np.abs(cor[ix])))
        d = np.asarray(d)
        lo, hi = np.quantile(d, [0.025, 0.975])
        print('  %-18s n=%-4d |偏差| %.3f→%.3f  Δ %+.3f CI[%+.3f,%+.3f] %s'
              % (tag, len(raw), np.median(np.abs(raw)), np.median(np.abs(cor)),
                 d.mean(), lo, hi,
                 '显著' if lo > 0 else ('显著更差' if hi < 0 else '不显著')))
        return d.mean(), lo, hi

    boot(raw_all, int_all, '只校正截距')
    boot(raw_all, slope_all, '截距+斜率')

    # 直接对比两者
    d = []
    rng3 = np.random.default_rng(20261212)
    ia, sa = np.asarray(int_all), np.asarray(slope_all)
    for _ in range(5000):
        ix = rng3.integers(0, len(ia), len(ia))
        d.append(np.median(np.abs(ia[ix])) - np.median(np.abs(sa[ix])))
    d = np.asarray(d)
    lo, hi = np.quantile(d, [0.025, 0.975])
    print('')
    print('  斜率 vs 只截距: Δ|偏差| %+.3f CI[%+.3f,%+.3f]  %s'
          % (d.mean(), lo, hi,
             '斜率显著更好 ✓' if lo > 0 else ('斜率显著更差' if hi < 0 else '无显著差异')))

    # 存盘
    with io.open(OUT, 'w', encoding='utf-8') as f:
        for b, a, c, n in sorted(slopes):
            f.write(json.dumps({'charter': c, 'n': n,
                                'slope': round(float(b), 4),
                                'intercept': round(float(a), 4)},
                               ensure_ascii=False) + '\n')
    print('')
    print('明细 → %s' % OUT)
    return 0


if __name__ == '__main__':
    sys.exit(main())
