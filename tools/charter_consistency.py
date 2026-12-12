#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
charter_consistency.py —— 同一谱师的谱，定数之间有没有关联

与前人工作的区别
----------------
`谱师先验可行性.md` 问的是「谱师偏移能否**修正预测**」→ 答案：不能，越修越差。
本脚本问的是另一件事：**同一谱师的多张谱，定数是否聚集？**
这是描述性问题（相关/ICC），不是预测任务。两者可以同时成立：
效应存在，但估计噪声太大，无法用于修正。

三种口径（必须并列）
--------------------
① 原始定数的组内相关 ICC(1) —— 谱师之间定数是否聚集
② 控制档位后的残差 ICC      —— 排除「谱师只写某一档」的选曲偏好
③ 控制谱面特征后的残差 ICC  —— 排除「谱师只写某一类谱」的风格偏好

对照：把谱师标签随机打乱，看 ICC 掉到多少（必须做，否则不知道 0.3 是高是低）

分层：谱师作品数 >=2 / >=3 / >=5 / >=10
⚠ 58% 的谱属于单例谱师，必须单独报告，不能混进 ICC
"""
import io
import json
import os
import sys
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMUNITY = os.path.join(ROOT, 'data', 'community.jsonl')

FEATS = ['nps', 'strain_p99', 'eff_peak_tps_1s', 'chord_ratio', 'avg_chord_size',
         'note_clutter_ratio', 'position_entropy', 't_flick', 't_hold', 't_drag',
         'lines', 'tempo_change_count', 'hold_ratio', 'fast_ratio']


def icc_oneway(groups):
    """ICC(1) = (MSB - MSW) / (MSB + (k-1)*MSW)，用平均组大小 k。"""
    groups = [np.asarray(g, dtype=float) for g in groups if len(g) >= 2]
    if len(groups) < 2:
        return np.nan, len(groups)
    k = np.mean([len(g) for g in groups])
    grand = np.concatenate(groups).mean()
    n_total = sum(len(g) for g in groups)
    ssb = sum(len(g) * (g.mean() - grand) ** 2 for g in groups)
    ssw = sum(((g - g.mean()) ** 2).sum() for g in groups)
    dfb = len(groups) - 1
    dfw = n_total - len(groups)
    if dfw <= 0:
        return np.nan, len(groups)
    msb, msw = ssb / dfb, ssw / dfw
    return (msb - msw) / (msb + (k - 1) * msw), len(groups)


def main():
    try:
        from sklearn.linear_model import LinearRegression
    except ImportError:
        print('需要 sklearn', file=sys.stderr)
        return 2

    rows = []
    with io.open(COMMUNITY, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            v = d.get('difficulty')
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            if 1.0 < v < 20.0:
                rows.append(d)

    y = np.array([float(r['difficulty']) for r in rows])
    ch = [str(r.get('charter') or '_none') for r in rows]
    print('社区谱 %d 张，谱师 %d 人' % (len(rows), len(set(ch))))

    cnt = defaultdict(int)
    for c in ch:
        cnt[c] += 1
    n1 = sum(1 for v in cnt.values() if v == 1)
    print('单例谱师 %d 人，覆盖 %d 张谱（%.0f%%）'
          % (n1, n1, 100 * n1 / len(rows)))

    # ② 控制档位后的残差
    lvl = np.array([str(r.get('level') or '') for r in rows])
    res_lvl = y.copy()
    for L in set(lvl):
        m = lvl == L
        if m.sum() >= 10:
            res_lvl[m] = y[m] - y[m].mean()

    # ③ 控制谱面特征后的残差（采用公认的完整特征）
    X = np.zeros((len(rows), len(FEATS)))
    for i, r in enumerate(rows):
        for j, c in enumerate(FEATS):
            try:
                v = float(r.get(c) or 0)
            except (TypeError, ValueError):
                v = 0.0
            X[i, j] = v if np.isfinite(v) else 0.0
    res_feat = y - LinearRegression().fit(X, y).predict(X)

    targets = [('① 原始定数', y), ('② 控制档位残差', res_lvl),
               ('③ 控制特征残差', res_feat)]

    rng = np.random.default_rng(20261212)
    print('')
    print('%-10s %6s %10s %10s %10s' % ('口径', '最少谱数', 'ICC(1)', '随机打乱', '差值'))
    print('-' * 52)
    for name, vals in targets:
        for min_n in (2, 3, 5, 10):
            by = defaultdict(list)
            for c, v in zip(ch, vals):
                by[c].append(v)
            gs = [v for v in by.values() if len(v) >= min_n]
            icc, ng = icc_oneway(gs)
            if not np.isfinite(icc) or ng < 2:
                continue
            # 随机打乱：把同一批谱的标签随机重排，保持组大小结构
            sizes = [len(g) for g in gs]
            flat = np.concatenate(gs)
            rnd_icc = []
            for _ in range(20):
                perm = rng.permutation(flat)
                idx, fake = 0, []
                for s in sizes:
                    fake.append(perm[idx:idx + s])
                    idx += s
                v, _ = icc_oneway(fake)
                if np.isfinite(v):
                    rnd_icc.append(v)
            rmean = np.mean(rnd_icc) if rnd_icc else np.nan
            print('%-10s >=%-4d %10.4f %10.4f %+10.4f  (组数 %d)'
                  % (name.split()[0], min_n, icc, rmean, icc - rmean, ng))

    print('')
    print('读法：')
    print('  · ICC > 0 且明显高于随机打乱 → 同谱师的谱确实聚集（谱师是一把尺子）')
    print('  · ① 高但 ②③ 掉到 0 附近 → 所谓「聚集」只是选曲偏好/风格偏好')
    print('  · ③ 仍显著为正 → 谱师有独立于谱面特征的定数习惯（但前人证明它估不准）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
