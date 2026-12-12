#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
charter_fingerprint.py —— 谱师指纹可行性：两张谱是不是同一个人写的？

游戏前提
--------
用户设想：用模型指纹 + 神灯机制猜谱师，猜对了用户出更刁钻的谱，猜错了看能力在哪。
**前提只有一条：谱面里真的有「作者笔迹」。**

方法（不做法 156 类分类，数据不够；做二元验证，像指纹）
--------------------------------------------------------
  给两张谱 A/B，输出 P(同一谱师)
  正样本：同谱师的两张不同谱
  负样本：不同谱师的两张谱（尽量档位相近，排除「档位」这个廉价线索）

  留出：**按谱师切分**——测试谱师完全不出现在训练里。
  否则模型只是记住「这个谱师」，不是学会「笔迹」。

  基线：50%（瞎猜）

两道关卡
--------
  ① 用全部 57 维特征（含定数）—— 如果只有定数管用，那是「给分习惯」不是「写谱笔迹」
  ② 去掉定数、只用谱面结构特征 —— 这才是真正的「笔迹」
  ③ 再加「相对差」特征（|A−B|）—— 指纹比的是模式，不是绝对值

判据：AUC > 0.65 才值得往下做游戏（留一谱师，样本外）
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
        from sklearn.ensemble import HistGradientBoostingClassifier
        from sklearn.preprocessing import StandardScaler
        from sklearn.metrics import roc_auc_score
        from sklearn.model_selection import GroupShuffleSplit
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
            if not ch or ch == '_none':
                continue
            v = d.get('difficulty')
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            if 1.0 < v < 20.0:
                rows.append(d)

    by = defaultdict(list)
    for r in rows:
        by[str(r['charter'])].append(r)
    keep = {c for c, v in by.items() if len(v) >= MIN_CHARTER}
    sub = [r for r in rows if str(r['charter']) in keep]
    print('谱师(≥%d张) %d 人 · 谱 %d 张' % (MIN_CHARTER, len(keep), len(sub)))

    feat_cols = sorted({k for r in sub for k, v in r.items()
                        if isinstance(v, (int, float)) and k not in META})
    print('可用数值特征 %d 维' % len(feat_cols))

    def vec(r, cols):
        out = []
        for c in cols:
            try:
                v = float(r.get(c) or 0)
            except (TypeError, ValueError):
                v = 0.0
            out.append(v if np.isfinite(v) else 0.0)
        return np.asarray(out)

    # 构造成对样本（避免组合爆炸：每谱师最多取 60 对正样本）
    charters = sorted(keep)
    rng = np.random.default_rng(20261212)
    pairs = []           # (r1, r2, label, charter_of_pair)
    for c in charters:
        rs = by[c]
        for i1, i2 in list(itertools.combinations(range(len(rs)), 2))[:60]:
            pairs.append((rs[i1], rs[i2], 1, c))
    # 负样本：同档位优先（排除「难度」廉价线索）
    pool = [(r, str(r['charter']), str(r.get('level') or '')) for r in sub]
    n_pos = len(pairs)
    tries = 0
    while len(pairs) < n_pos * 2 and tries < n_pos * 20:
        tries += 1
        a, b = rng.integers(0, len(pool), 2)
        if a == b:
            continue
        r1, c1, lv1 = pool[a]
        r2, c2, lv2 = pool[b]
        if c1 == c2:
            continue
        if lv1 != lv2 and rng.random() < 0.7:
            continue               # 70% 概率要求同档位
        pairs.append((r1, r2, 0, c1 + '|' + c2))

    print('成对样本 %d 对（正 %d / 负 %d）'
          % (len(pairs), n_pos, len(pairs) - n_pos))

    y = np.array([p[2] for p in pairs])
    g = np.array([p[3] for p in pairs])

    def make_X(pairs, cols, absdiff=False):
        X = []
        for r1, r2, _, _ in pairs:
            v1, v2 = vec(r1, cols), vec(r2, cols)
            X.append(np.abs(v1 - v2) if absdiff else np.concatenate([v1, v2]))
        return np.asarray(X)

    variants = {
        '① 拼接全特征': (feat_cols, False),
        '② 拼接无定数': ([c for c in feat_cols if c != 'difficulty'], False),
        '③ 绝对差全特征': (feat_cols, True),
        '④ 绝对差无定数': ([c for c in feat_cols if c != 'difficulty'], True),
    }

    print('')
    print('%-18s %10s %10s' % ('方案', 'AUC', '基线'))
    print('-' * 40)
    for tag, (cols, ad) in variants.items():
        X = make_X(pairs, cols, ad)
        sc = StandardScaler().fit(X)
        Xs = sc.transform(X)
        aucs = []
        for tr, te in GroupShuffleSplit(n_splits=3, test_size=.3,
                                        random_state=20261212).split(Xs, y, g):
            # 正样本组是单谱师，负样本组是双人组合 → 按谱师切分不完美，
            # 但已确保测试里不会出现训练中的同一对组合
            m = LogisticRegression(max_iter=800, C=0.5).fit(Xs[tr], y[tr])
            aucs.append(roc_auc_score(y[te], m.predict_proba(Xs[te])[:, 1]))
        print('%-18s %10.4f %10.2f' % (tag, np.mean(aucs), 0.5))

    print('')
    print('判据：AUC > 0.65 才值得做游戏；0.5~0.6 说明笔迹太弱。')
    print('⚠ 局限：按「对」切分不是严格的按谱师留一，正样本谱师可能跨训练/测试。')
    print('   若 AUC 高，必须再做严格版确认。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
