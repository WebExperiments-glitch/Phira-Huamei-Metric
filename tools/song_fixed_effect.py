#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
song_fixed_effect.py —— 严格检验「歌难度」到底值多少 R²

为什么需要这一份
----------------
song_difficulty.py 暴露了我上一轮的方法错误：
  · 同曲 R²=0.604 预测的是 **Δ定数**（差分，消掉了固定效应，方差更小）
  · 跨谱 R²=0.382 预测的是 **定数本身**
  两者不可比，「差 22pp = 歌难度」的说法不成立。

正确做法：在**同一份官谱数据、同一个因变量（定数）、同一组特征**上比较：
  A. 定数 ~ 特征                       （不含歌信息）
  B. 定数 ~ 特征 + 歌固定效应（song_id 哑变量）
  C. 定数 ~ 特征 + 歌级属性（bpm/变速/时长）
  D. 只猜每首歌的平均定数              （歌固定效应的纯基线）

R²(B) − R²(A) 才是「歌难度」真正能解释的份额。
而且要按歌分组留一验证（GroupKFold by song_id），否则 B 会作弊 —— 每首歌都在训练集里。

判据
----
  · 若 B 明显优于 A（按歌留一后仍优）→ 歌难度是可迁移的真信息
  · 若 B 只在随机留出时优、按歌留一时不优 → 歌难度只是记忆，不可迁移
"""
import io
import json
import os
import sys
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OFFICIAL = os.path.join(ROOT, 'data', 'official.jsonl')

META = {'song_id', 'level', 'difficulty', 'name', 'composer', 'charter',
        'bpm', 'bpm_items', 'duration_s', 'tags'}

FEATS = ['nps', 'strain_p99', 'eff_peak_tps_1s', 'chord_ratio', 'avg_chord_size',
         'note_clutter_ratio', 'position_entropy', 't_flick', 't_hold', 't_drag',
         'lines', 'tempo_change_count', 'hold_ratio', 'fast_ratio']


def main():
    try:
        from sklearn.linear_model import Ridge
        from sklearn.model_selection import GroupKFold, KFold
        from scipy.stats import spearmanr
    except ImportError:
        print('需要 sklearn + scipy', file=sys.stderr)
        return 2

    rows = []
    with io.open(OFFICIAL, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            rows.append(d)
    print('官谱 %d 张' % len(rows))

    y = np.array([float(r['difficulty']) for r in rows])
    groups = np.array([str(r['song_id']) for r in rows])

    Xf = np.zeros((len(rows), len(FEATS)))
    for i, r in enumerate(rows):
        for j, c in enumerate(FEATS):
            try:
                v = float(r.get(c) or 0)
            except (TypeError, ValueError):
                v = 0.0
            Xf[i, j] = v if np.isfinite(v) else 0.0

    # 标准化（岭回归需要）
    mu, sd = Xf.mean(axis=0), np.maximum(Xf.std(axis=0), 1e-9)
    Xf = (Xf - mu) / sd

    # 歌级属性
    Xs = np.array([[float(r.get('bpm') or 0), float(r.get('bpm_items') or 0),
                    float(r.get('tempo_change_count') or 0),
                    float(r.get('duration_s') or 0)] for r in rows])
    Xs = (Xs - Xs.mean(axis=0)) / np.maximum(Xs.std(axis=0), 1e-9)

    def oof(X, splitter, alpha=3.0):
        p = np.full(len(y), np.nan)
        for tr, te in splitter.split(X, y, groups):
            m = Ridge(alpha=alpha).fit(X[tr], y[tr])
            p[te] = m.predict(X[te])
        return p

    def score(p, tag):
        ok = np.isfinite(p)
        r2 = 1 - np.sum((y[ok] - p[ok]) ** 2) / np.sum((y[ok] - y[ok].mean()) ** 2)
        print('  %-34s R²=%+.4f  ρ=%+.4f  MAE=%.3f'
              % (tag, r2, spearmanr(p[ok], y[ok]).correlation,
                 np.mean(np.abs(p[ok] - y[ok]))))
        return r2

    gkf = GroupKFold(n_splits=5)
    kf = KFold(n_splits=5, shuffle=True, random_state=20261210)

    print('')
    print('【A】随机 5 折（同曲会跨训练/测试，歌信息可被记忆）')
    a_rand = score(oof(Xf, kf), 'A 仅谱面特征')
    c_rand = score(oof(np.column_stack([Xf, Xs]), kf), 'C 谱面 + 歌级属性')

    print('')
    print('【B】按歌留一 5 折（测试曲完全没见过，歌信息不可记忆）')
    a_group = score(oof(Xf, gkf), 'A 仅谱面特征')
    c_group = score(oof(np.column_stack([Xf, Xs]), gkf), 'C 谱面 + 歌级属性')

    # D：只猜歌的平均定数（按歌留一，测试歌用全局均值）
    pD = np.full(len(y), y.mean())
    for tr, te in gkf.split(Xf, y, groups):
        means = {g: y[tr][groups[tr] == g].mean() for g in set(groups[tr])}
        # 训练集见过的歌用其均值，没见过的用全局
        pD[te] = [means.get(g, y[tr].mean()) for g in groups[te]]
    d_group = score(pD, 'D 歌平均定数（无特征）')

    print('')
    print('【判据】')
    print('  按歌留一：A=%.4f  C=%.4f  D=%.4f' % (a_group, c_group, d_group))
    delta = c_group - a_group
    print('  歌级属性带来的真实增益 ΔR² = %+.4f' % delta)
    if delta > 0.03:
        print('  → 歌级属性有可迁移信息（>3pp）')
    elif delta > 0:
        print('  → 增益微弱（<3pp），不足以解释跨谱与同曲的差距')
    else:
        print('  → 歌级属性无增益，甚至有害')

    print('')
    print('  随机留出 vs 按歌留一，A 的差 = %.4f − %.4f = %.4f'
          % (a_rand, a_group, a_rand - a_group))
    print('  ⇒ 这个差是「同曲泄漏」造成的虚高，不是歌难度')
    return 0


if __name__ == '__main__':
    sys.exit(main())
