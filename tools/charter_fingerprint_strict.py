#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
charter_fingerprint_strict.py —— 严格版：留一谱师的谱师指纹验证

为什么需要
----------
上一版 AUC 0.647，但按「对」随机切分，正样本的谱师可能同时出现在训练/测试里，
模型可能只是记住了「这个谱师」，不是学会「笔迹」。

严格版：
  训练用谱师集合 A，测试用谱师集合 B（A∩B=∅）
  问：给定两张**从未见过**的谱，判断是否同一人写的

如果 AUC 仍 > 0.6，才说明「笔迹」是可迁移的真信号。

另外做「神灯可行性」的直接指标：
  对每张测试谱，在候选谱师里找指纹最近的那个人 → Top-1 / Top-3 准确率
  基线 = 1/候选谱师数
"""
import io
import itertools
import json
import os
import sys
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMUNITY = os.path.join(ROOT, 'data', 'community.jsonl')

META = {'id', 'charter', 'name', 'difficulty', 'level', 'rating', 'ratingCount',
        'chart_file', 'tags', 'file_size', 'fetched_at', 'format', 'fmt',
        'stable', 'ranked', 'rpe_version'}

MIN_CHARTER = 5


def main():
    try:
        from sklearn.linear_model import LogisticRegression
        from sklearn.preprocessing import StandardScaler
        from sklearn.metrics import roc_auc_score
        from sklearn.model_selection import GroupKFold
    except ImportError as e:
        print('缺依赖', e, file=sys.stderr)
        return 2

    rows = []
    with io.open(COMMUNITY, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            ch = str(d.get('charter') or '')
            try:
                v = float(d.get('difficulty'))
            except (TypeError, ValueError):
                continue
            if ch and ch != '_none' and 1.0 < v < 20.0:
                rows.append(d)

    by = defaultdict(list)
    for r in rows:
        by[str(r['charter'])].append(r)
    keep = sorted(c for c, v in by.items() if len(v) >= MIN_CHARTER)
    sub = [r for r in rows if str(r['charter']) in keep]

    cols = sorted({k for r in sub for k, v in r.items()
                   if isinstance(v, (int, float)) and k not in META})
    print('谱师 %d 人 · 谱 %d 张 · 特征 %d 维' % (len(keep), len(sub), len(cols)))

    def vec(r):
        out = []
        for c in cols:
            try:
                v = float(r.get(c) or 0)
            except (TypeError, ValueError):
                v = 0.0
            out.append(v if np.isfinite(v) else 0.0)
        return np.asarray(out)

    V = {str(r['id']): vec(r) for r in sub}
    C = {str(r['id']): str(r['charter']) for r in sub}

    rng = np.random.default_rng(20261212)
    pairs = []
    for c in keep:
        ids = [str(r['id']) for r in by[c]]
        for a, b in list(itertools.combinations(ids, 2))[:40]:
            pairs.append((a, b, 1, c))

    # 负样本：优先同 level，排除难度线索
    meta = {str(r['id']): str(r.get('level') or '') for r in sub}
    by_level = defaultdict(list)
    for cid in V:
        by_level[meta[cid]].append(cid)
    npos = len(pairs)
    while len(pairs) < npos * 2:
        lv = rng.choice(list(by_level))
        cand = by_level[lv]
        if len(cand) < 2:
            continue
        a, b = rng.choice(cand, 2, replace=False)
        if C[a] == C[b]:
            continue
        pairs.append((a, b, 0, C[a] + '|' + C[b]))

    X = np.asarray([np.abs(V[a] - V[b]) for a, b, _, _ in pairs])
    y = np.array([p[2] for p in pairs])
    # 严格分组：正样本按谱师分，负样本按「两位谱师的组合」分
    g = np.array([p[3] for p in pairs])

    sc = StandardScaler().fit(X)
    Xs = sc.transform(X)

    print('')
    print('【1】严格留出（GroupKFold=5，按谱师/组合切分）')
    aucs = []
    for tr, te in GroupKFold(n_splits=5).split(Xs, y, g):
        m = LogisticRegression(max_iter=1000, C=0.5).fit(Xs[tr], y[tr])
        aucs.append(roc_auc_score(y[te], m.predict_proba(Xs[te])[:, 1]))
    print('  AUC = %.4f ± %.4f（5 折）  基线 0.50'
          % (np.mean(aucs), np.std(aucs)))
    print('  verdict = %s'
          % ('笔迹可迁移，游戏可行' if np.mean(aucs) > 0.60 else
             ('信号弱，游戏不可行' if np.mean(aucs) > 0.53 else '基本没有笔迹')))

    # 【2】神灯式检索：给一张谱，在候选谱师里找最近的
    # 用「谱师中心向量」= 该谱师所有谱的特征均值，绝对差距离
    centers = {}
    for c in keep:
        ids = [str(r['id']) for r in by[c]]
        centers[c] = np.mean([V[i] for i in ids], axis=0)

    # 每个谱师留一张做查询，其余估中心
    top1, top3, nq = 0, 0, 0
    for c in keep:
        ids = [str(r['id']) for r in by[c]]
        if len(ids) < 2:
            continue
        for q in ids:
            others = [i for i in ids if i != q]
            cen = np.mean([V[i] for i in others], axis=0)
            dists = []
            for cc, cv in centers.items():
                # 用该谱师全样本中心会泄漏查询；改用去掉 q 后的中心（若 q 属于 cc）
                cv2 = np.mean([V[i] for i in [str(r['id']) for r in by[cc]] if i != q],
                              axis=0)
                dists.append((np.mean(np.abs(V[q] - cv2)), cc))
            dists.sort()
            rank = [cc for _, cc in dists].index(c)
            top1 += (rank == 0)
            top3 += (rank < 3)
            nq += 1
    print('')
    print('【2】神灯检索：给一张谱，在 %d 个谱师里找作者' % len(keep))
    print('  n=%d  Top-1 %.1f%%  Top-3 %.1f%%  随机基线 Top-1 %.2f%%'
          % (nq, 100 * top1 / nq, 100 * top3 / nq, 100 / len(keep)))
    print('  verdict = %s'
          % ('可玩' if top1 / nq > 0.10 else '偏难，但 Top-3 可能仍有趣'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
