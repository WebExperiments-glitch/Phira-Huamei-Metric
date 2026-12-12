#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
charter_curvature —— 第五层：压缩是直线，还是弯的？

前四层
------
1 固定效应全否 / 2 MixedLM存在 / 3 分层可测 / 4 全社区负斜率直线

第五层
------
MFRM 的 judge-scale model 允许 F_jk：**每个评分档位有自己的阈值**。
如果谱师/社区不是简单地「压缩」，而是在某一段（如 15 分附近）特别异常，
那第四层的直线模型就是错的，前面所有基于直线的结论都要改。

三个模型对比（同一批 36 谱师 / 453 张谱）
------------------------------------------
  M1 线性：    dev = a + b·(off−12)
  M2 二次：    dev = a + b·x + c·x²     x=off−12
  M3 分档：    dev = a + Σ β_k·I(off in bin k)   （阶梯，MFRM F_jk 思路）

判据
----
  · M2 显著优于 M1（配对 bootstrap CI 不跨 0）→ 有曲率
  · M3 显著优于 M1 → 有档位特异效应
  · 看二次项 c 的符号和显著性
  · 按档位看残差曲线，找拐点

⚠ 分档模型参数多，必须用按谱师留一防过拟合。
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
OUT = os.path.join(ROOT, 'tmp', 'charter_curvature.jsonl')

BINS = [(0, 10), (10, 12), (12, 14), (14, 15.5), (15.5, 17), (17, 99)]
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
    return {c: rs for c, rs in by.items() if len(rs) >= MIN_N}


def design(off, kind):
    x = off - 12.0
    if kind == 'M1 线性':
        return np.column_stack([np.ones(len(x)), x])
    if kind == 'M2 二次':
        return np.column_stack([np.ones(len(x)), x, x ** 2 / 10.0])
    if kind == 'M3 分档':
        cols = [np.ones(len(x))]
        for lo, hi in BINS[1:]:
            cols.append(((off >= lo) & (off < hi)).astype(float))
        return np.column_stack(cols)
    raise ValueError(kind)


def main():
    try:
        from scipy.stats import spearmanr
    except ImportError:
        print('需要 scipy', file=sys.stderr)
        return 2

    keep = load()
    print('池子：%d 谱师 / %d 张谱' % (len(keep), sum(len(v) for v in keep.values())))

    # ── 每谱师分别拟合三模型（样本内，看形状）──
    print('')
    print('【1】每谱师的二次项 c_j（x=off−12，x²已/10）')
    cs = []
    for c, rs in keep.items():
        off = np.array([v for _, v, _ in rs])
        dev = np.array([v for _, _, v in rs])
        X = design(off, 'M2 二次')
        if np.linalg.matrix_rank(X) < X.shape[1]:
            continue
        coef, *_ = np.linalg.lstsq(X, dev, rcond=None)
        cs.append((coef[2], c, len(rs), coef[1]))
    arr = np.array([x[0] for x in cs])
    print('  n=%d  中位 %+.3f  均值 %+.3f  SD %.3f  正号占比 %.0f%%'
          % (len(arr), np.median(arr), arr.mean(), arr.std(), 100 * (arr > 0).mean()))
    print('  （c>0 = U型：两端偏差大中间小；c<0 = 倒U：中间偏差大）')

    print('  曲率最强：')
    for tag, a in [('U型', sorted(cs)[-4:][::-1]), ('倒U', sorted(cs)[:4])]:
        print('    %s: %s' % (tag, ', '.join('%s(%+.2f)' % (c[:12], v) for v, c, n, b in a)))

    # ── 全社区合并的残差曲线（关键）──
    print('')
    print('【2】全社区按官标档位的平均偏差（线性模型残差）')
    all_off = np.concatenate([np.array([v for _, v, _ in rs]) for rs in keep.values()])
    all_dev = np.concatenate([np.array([v for _, _, v in rs]) for rs in keep.values()])
    X1 = design(all_off, 'M1 线性')
    coef1, *_ = np.linalg.lstsq(X1, all_dev, rcond=None)
    resid1 = all_dev - X1 @ coef1
    for lo, hi in BINS:
        m = (all_off >= lo) & (all_off < hi)
        if m.sum() >= 15:
            print('  官标 %4.1f-%-4.1f n=%-4d 线性残差均值 %+.3f  原始偏差均值 %+.3f'
                  % (lo, hi, m.sum(), resid1[m].mean(), all_dev[m].mean()))

    # ── 严格按谱师留一：三模型对比 ──
    print('')
    print('【3】严格样本外（GroupKFold by 谱师，5折）')
    from sklearn.model_selection import GroupKFold
    groups = np.array([c for c, rs in keep.items() for _ in rs])
    Xs = {k: np.zeros((len(all_off), 0)) for k in ()}
    preds = {}
    for kind in ('M1 线性', 'M2 二次', 'M3 分档'):
        X = design(all_off, kind)
        p = np.full(len(all_off), np.nan)
        for tr, te in GroupKFold(n_splits=5).split(X, all_dev, groups):
            # 截断过少的档位列（防奇异）
            Xtr, Xte = X[tr], X[te]
            keepcols = np.where(Xtr.std(axis=0) > 1e-9)[0]
            m = np.linalg.lstsq(Xtr[:, keepcols], all_dev[tr], rcond=None)[0]
            p[te] = Xte[:, keepcols] @ m
        preds[kind] = p
        mae = np.mean(np.abs(all_dev - p))
        print('  %-10s MAE %.4f' % (kind, mae))

    def boot(a, b, tag):
        rng = np.random.default_rng(20261212)
        d = []
        for _ in range(4000):
            ix = rng.integers(0, len(a), len(a))
            d.append(np.mean(np.abs(a[ix] - all_dev[ix]))
                     - np.mean(np.abs(b[ix] - all_dev[ix])))
        d = np.asarray(d)
        lo, hi = np.quantile(d, [0.025, 0.975])
        print('  %-22s ΔMAE %+.4f CI[%+.4f,%+.4f] %s'
              % (tag, d.mean(), lo, hi,
                 '显著更好' if lo > 0 else ('显著更差' if hi < 0 else '无显著差异')))
        return d.mean(), lo, hi

    print('')
    print('【4】配对 bootstrap（vs M1 线性）')
    boot(preds['M1 线性'], preds['M2 二次'], 'M2 二次 − M1 线性')
    boot(preds['M1 线性'], preds['M3 分档'], 'M3 分档 − M1 线性')

    # 存盘
    with io.open(OUT, 'w', encoding='utf-8') as f:
        for c2, c, n, b in sorted(cs):
            f.write(json.dumps({'charter': c, 'n': n, 'quadratic': round(float(c2), 4),
                                'linear': round(float(b), 4)}, ensure_ascii=False) + '\n')
    print('')
    print('明细 → %s' % OUT)
    return 0


if __name__ == '__main__':
    sys.exit(main())
