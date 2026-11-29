#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
surprise_test.py —— 「意外度」能不能预测难度？

假设
----
预测编码（predictive coding）：大脑不断预测下一个输入，预测误差 = 认知负荷。
用一个 n-gram 模型充当"大脑的预测器"，它惊讶的地方就是难的地方。

    surprise(第 i 个符号) = -log2 P(符号_i | 前 k 个符号)
    意外度 = 平均 surprise

**完全无监督**：n-gram 只学符号转移，不看任何定数。

严谨性
------
按 charter 分组 5 折：用 4 折的符号训练 n-gram，算第 5 折的 surprise。
（不这样做的话，谱面自己出现在训练集里，surprise 会被系统性低估。）

必须全部报的变体
----------------
* 1-gram / 2-gram / 3-gram（阶数越高，越接近"模式"而非"频率"）
* 只用 dt（纯节奏）vs 全符号（节奏+位移+类型）

用法
----
  python tools/surprise_test.py
  python tools/surprise_test.py --alpha 0.5
"""
import argparse
import io
import json
import math
import os
import sys
from collections import Counter, defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEQ = os.path.join(ROOT, 'tmp', 'phys-sample2', 'seq.jsonl')


def load():
    rows = []
    with io.open(SEQ, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def syms_dt_only(row):
    """只用时间间隔的符号（把 dt 桶单独抽出来）"""
    return [s // 100 for s in row['syms']]


def syms_full(row):
    return row['syms']


def train_ngram(seqs, k, alpha, vocab):
    """返回 context -> Counter，带拉普拉斯平滑的参数"""
    table = defaultdict(Counter)
    for s in seqs:
        for i in range(len(s)):
            if i < k:
                continue
            ctx = tuple(s[i - k:i])
            table[ctx][s[i]] += 1
    return table


def surprise_of(seq, table, k, alpha, vocab):
    """平均 surprise（bits），跳过前 k 个无法预测的符号"""
    if len(seq) <= k:
        return None
    total = 0.0
    n = 0
    V = vocab
    for i in range(k, len(seq)):
        ctx = tuple(seq[i - k:i])
        c = table.get(ctx)
        if c is None:
            p = 1.0 / V                 # 没见过这个上下文：最大不确定性
        else:
            tot = sum(c.values())
            p = (c.get(seq[i], 0) + alpha) / (tot + alpha * V)
        total += -math.log2(max(p, 1e-12))
        n += 1
    return total / n if n else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--folds', type=int, default=5)
    ap.add_argument('--alpha', type=float, default=0.2)
    ap.add_argument('--seed', type=int, default=20261129)
    args = ap.parse_args()

    try:
        from scipy.stats import spearmanr
        from sklearn.model_selection import GroupKFold
    except ImportError:
        print('需要 scipy + sklearn', file=sys.stderr)
        return 2

    rows = load()
    print('样本 %d 张' % len(rows))
    y = np.array([r['difficulty'] for r in rows])
    groups = np.array([r['charter'] or ('_%d' % i) for i, r in enumerate(rows)])

    variants = {
        'dt-only': syms_dt_only,
        'dt+dx+type': syms_full,
    }
    results = {}

    for vname, fn in variants.items():
        seqs = [fn(r) for r in rows]
        vocab = len({s for seq in seqs for s in seq}) or 1
        for k in (1, 2, 3):
            surp = np.full(len(rows), np.nan)
            for tr, te in GroupKFold(n_splits=args.folds).split(np.zeros(len(rows)), y, groups):
                table = train_ngram([seqs[i] for i in tr], k, args.alpha, vocab)
                for i in te:
                    s = surprise_of(seqs[i], table, k, args.alpha, vocab)
                    if s is not None:
                        surp[i] = s
            ok = ~np.isnan(surp)
            if ok.sum() < 100:
                continue
            rho = spearmanr(surp[ok], y[ok]).correlation
            results[(vname, k)] = (rho, surp, ok)
            print('  %-12s %d-gram  vocab=%-4d  ρ = %+.4f  (n=%d)'
                  % (vname, k, vocab, rho, int(ok.sum())))

    print('\n最好的组合：')
    best = max(results.items(), key=lambda kv: kv[1][0])
    (vname, k), (rho, surp, ok) = best
    print('  %s / %d-gram  ρ = %+.4f' % (vname, k, rho))

    # 与「密度」的关系：意外度是不是只是密度的另一种写法？
    print('\n意外度是否只是密度的变形（关键排他性检验）：')
    n = np.array([r['n'] for r in rows], dtype=float)
    dur = np.array([r['dur'] for r in rows], dtype=float)
    nps = n / np.maximum(dur, 1e-6)
    print('  意外度 vs NPS      ρ = %+.4f' % spearmanr(surp[ok], nps[ok]).correlation)
    print('  意外度 vs 定数     ρ = %+.4f' % rho)
    print('  NPS    vs 定数     ρ = %+.4f' % spearmanr(nps[ok], y[ok]).correlation)

    # 双变量：意外度在控制密度后还有信息吗？
    print('\n控制密度后（按 NPS 分 5 层，层内算 ρ）：')
    qs = np.quantile(nps[ok], np.linspace(0, 1, 6))
    for b in range(5):
        m = ok & (nps >= qs[b]) & (nps < qs[b + 1] + (1e-9 if b == 4 else 0))
        if m.sum() >= 40:
            print('  NPS 第 %d 层 n=%-4d 层内 ρ(surprise, 定数) = %+.4f'
                  % (b + 1, int(m.sum()), spearmanr(surp[m], y[m]).correlation))
    return 0


if __name__ == '__main__':
    sys.exit(main())
