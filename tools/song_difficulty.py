#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
song_difficulty.py —— 量「歌的难度」：同曲固定效应 + 歌级属性回归

背景
----
跨谱 R²=0.382，同曲内 R²=0.604。差 22pp 来源是「歌本身」。
本项目此前从未建模歌级属性（BPM/变速/时长）。

分三步
------
1. 官谱 327 首 × 3 档：用同曲固定效应分离
       difficulty = 谱面特征贡献 + 歌的基线
   歌的基线 = 同曲三档「扣掉密度后」的平均残差 → 这就是「歌难度」
2. 检验歌难度是否稳定：
   用两档估出的歌难度，能否预测第三档？（留一档交叉）
3. 歌难度 ~ 歌级属性（bpm / bpm_items / tempo_change_count / duration）
   若 R² 可观，则该模型可应用到社区谱（字段齐全）

⚠ 这是探索性分析。三个判据必须全报，不能只挑好看的。
"""
import io
import json
import os
import sys
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OFFICIAL = os.path.join(ROOT, 'data', 'official.jsonl')


def load():
    songs = defaultdict(dict)
    with io.open(OFFICIAL, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            lv = d.get('level')
            if lv in ('EZ', 'HD', 'IN'):
                songs[d['song_id']][lv] = d
    return songs


def main():
    try:
        from sklearn.linear_model import LinearRegression
        from scipy.stats import spearmanr
    except ImportError:
        print('需要 sklearn + scipy', file=sys.stderr)
        return 2

    songs = load()
    trio = {sid: vs for sid, vs in songs.items() if all(k in vs for k in ('EZ', 'HD', 'IN'))}
    print('官谱曲目 %d，三档齐全 %d' % (len(songs), len(trio)))

    # 歌级属性（一首歌取一次，三档应相同）
    song_feats = {}
    for sid, vs in trio.items():
        d = vs['IN']
        song_feats[sid] = {
            'bpm': float(d.get('bpm') or 0),
            'bpm_items': float(d.get('bpm_items') or 0),
            'tempo_change': float(d.get('tempo_change_count') or 0),
            'duration': float(d.get('duration_s') or 0),
            'name': d.get('name'),
        }

    # ── 判据 1：歌难度是否稳定 ──
    # 用 EZ+HD 估「歌难度」= 两档定数的平均减去各自密度贡献，
    # 再看它能否预测 IN 档定数（在控制 IN 密度之后）。
    def ln_n(d):
        return np.log(max(float(d.get('notes_real') or 0), 1.0))

    g_est, g_true, names = [], [], []
    for sid, vs in trio.items():
        dE, dH, dI = vs['EZ'], vs['HD'], vs['IN']
        # 用官谱隐含密度系数 4.21 扣掉密度贡献
        base_e = float(dE['difficulty']) - 4.21 * ln_n(dE)
        base_h = float(dH['difficulty']) - 4.21 * ln_n(dH)
        g_est.append(0.5 * (base_e + base_h))
        g_true.append(float(dI['difficulty']) - 4.21 * ln_n(dI))
        names.append(song_feats[sid]['name'])

    g_est, g_true = np.asarray(g_est), np.asarray(g_true)
    print('')
    print('【1】歌难度稳定性：用 EZ+HD 估基线 → 预测 IN 基线')
    print('  ρ = %+.4f    Pearson r = %+.4f' %
          (spearmanr(g_est, g_true).correlation, np.corrcoef(g_est, g_true)[0, 1]))
    print('  ⇒ ρ 高说明「歌难度」是稳定的量，不是每档重新随机定')

    # ── 判据 2：歌难度 ~ 歌级属性 ──
    X = np.array([[song_feats[s]['bpm'], song_feats[s]['bpm_items'],
                   song_feats[s]['tempo_change'], song_feats[s]['duration']]
                  for s in trio])
    y = np.asarray([0.5 * ((float(vs['EZ']['difficulty']) - 4.21 * ln_n(vs['EZ'])) +
                           (float(vs['HD']['difficulty']) - 4.21 * ln_n(vs['HD'])))
                    for vs in trio.values()])

    print('')
    print('【2】歌难度 vs 单个歌级属性（n=%d）' % len(y))
    cols = ['bpm', 'bpm_items', 'tempo_change', 'duration']
    for i, c in enumerate(cols):
        print('  %-14s ρ = %+.4f' % (c, spearmanr(X[:, i], y).correlation))

    m = LinearRegression().fit(X, y)
    pred = m.predict(X)
    r2 = 1 - np.sum((y - pred) ** 2) / np.sum((y - y.mean()) ** 2)
    print('')
    print('  四属性联合 R² = %.4f   ρ = %+.4f' %
          (r2, spearmanr(pred, y).correlation))
    print('  系数: bpm %+.4f / bpm_items %+.4f / tempo_change %+.4f / duration %+.4f'
          % tuple(m.coef_))

    # ── 判据 3：歌难度能否解释跨谱残差 ──
    # 对全部 1,037 张官谱：定数 − 4.21·ln(notes) 的残差，
    # 看同曲内残差是否一致（组内方差 vs 组间方差）
    resid = defaultdict(list)
    for sid, vs in songs.items():
        for lv, d in vs.items():
            resid[sid].append(float(d['difficulty']) - 4.21 * ln_n(d))
    within, between = [], []
    for sid, rs in resid.items():
        if len(rs) >= 2:
            within.append(np.var(rs, ddof=1))
        if len(rs) >= 3:
            between.append(np.mean(rs))
    within, between = np.asarray(within), np.asarray(between)
    total_var = np.var([r for rs in resid.values() for r in rs], ddof=1)
    print('')
    print('【3】方差分解（扣除密度后的残差）')
    print('  组内方差均值 %.3f | 组间方差 %.3f | 总方差 %.3f'
          % (within.mean(), between.var(ddof=1), total_var))
    print('  ⇒ 组间占总方差 %.0f%%（这是「歌难度」能解释的上限）'
          % (100 * between.var(ddof=1) / total_var))

    # 样例：歌难度最高/最低
    order = np.argsort(-y)
    print('')
    print('【4】歌难度最高/最低的歌（基线 = 扣掉密度后的定数）')
    for lbl, idxs in [('最高', order[:5]), ('最低', order[-5:][::-1])]:
        print('  %s：' % lbl)
        for i in idxs:
            sid = list(trio)[i]
            print('    %-32s bpm=%-5.0f 变速=%-3.0f 时长=%-4.0fs 基线 %+.2f'
                  % (str(song_feats[sid]['name'])[:32],
                     song_feats[sid]['bpm'], song_feats[sid]['tempo_change'],
                     song_feats[sid]['duration'], y[i]))

    print('')
    print('判读：')
    print('  · 【1】ρ 高 → 歌难度稳定存在，值得建模')
    print('  · 【2】R² 高 → 可由 BPM/变速/时长复现，能迁移到社区谱')
    print('  · 【3】组间占比 → 加入歌难度后跨谱 R² 的理论上限')
    return 0


if __name__ == '__main__':
    sys.exit(main())
