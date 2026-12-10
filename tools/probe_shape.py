#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
probe_shape.py —— 探 nps→定数的函数形状，为架构选择提供依据

为什么先做这个
--------------
选架构前必须知道目标函数的形状：
  · 若是幂律 → 公式就够了（log-log 线性）
  · 若是分段 → 需要分段/树模型
  · 若残差有结构 → 需要两阶段（公式 + 残差模型）

数据：官谱 1,037 张（官方规范最干净）
"""
import io
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OFFICIAL = os.path.join(ROOT, 'data', 'official.jsonl')


def main():
    try:
        from scipy.stats import spearmanr
    except ImportError:
        print('需要 scipy', file=sys.stderr)
        return 2

    rows = [json.loads(l) for l in io.open(OFFICIAL, encoding='utf-8') if l.strip()]
    y = np.array([float(r['difficulty']) for r in rows])
    nps = np.array([float(r.get('nps') or 0) for r in rows])
    notes = np.array([float(r.get('notes_real') or 0) for r in rows])
    print('官谱 %d 张' % len(rows))

    # 三种变换下与定数的线性相关
    print('')
    print('【1】nps 的什么变换与定数最线性？')
    for name, x in [('nps', nps), ('log(nps)', np.log1p(nps)),
                    ('sqrt(nps)', np.sqrt(nps)), ('nps^2', nps ** 2),
                    ('1/nps', 1 / np.maximum(nps, .01))]:
        print('  %-12s Pearson r = %+.4f  Spearman = %+.4f'
              % (name, np.corrcoef(x, y)[0, 1], spearmanr(x, y).correlation))

    # 分箱看形状：每个 nps 区间的定数均值
    print('')
    print('【2】nps 分箱 → 定数（看是否单调、是否线性）')
    q = np.quantile(nps, np.linspace(0, 1, 11))
    print('  %-14s %6s %8s %8s %8s' % ('nps 区间', 'n', '定数中位', '定数均值', '残差SD'))
    for i in range(10):
        m = (nps >= q[i]) & (nps < q[i + 1] + (1e-9 if i == 9 else 0))
        if m.sum() < 5:
            continue
        pred_bin = y[m].mean()
        print('  %5.2f-%-7.2f %6d %8.2f %8.2f %8.2f'
              % (q[i], q[i + 1], int(m.sum()), np.median(y[m]),
                 pred_bin, y[m].std()))

    # 残差结构：用 log(nps) 线性拟合后残差与什么相关
    A = np.column_stack([np.log1p(nps), np.ones(len(y))])
    coef, *_ = np.linalg.lstsq(A, y, rcond=None)
    pred = A @ coef
    res = y - pred
    print('')
    print('【3】log(nps) 线性拟合: 定数 ≈ %.3f·log1p(nps) %+.3f' % (coef[0], coef[1]))
    print('  残差 SD = %.3f' % res.std())

    extras = ['strain_p99', 'eff_peak_tps_1s', 'chord_ratio', 'lines',
              'tempo_change_count', 't_flick', 'avg_chord_size',
              'note_clutter_ratio', 'fast_ratio', 't_drag', 'hold_ratio']
    rr = []
    for c in extras:
        v = np.array([float(r.get(c) or 0) for r in rows])
        if v.std() > 1e-9:
            rr.append((abs(spearmanr(res, v).correlation), c,
                       spearmanr(res, v).correlation))
    rr.sort(reverse=True)
    print('  残差与哪些特征还相关（残差里还剩什么）：')
    for a, c, rho in rr[:8]:
        print('    %-24s ρ=%+.3f' % (c, rho))

    # 按 level 看：档位是不是系统性偏差
    print('')
    print('【4】按档位的残差（log nps 模型）')
    for lv in ('EZ', 'HD', 'IN', 'AT'):
        idx = [i for i, r in enumerate(rows) if r.get('level') == lv]
        if len(idx) > 5:
            print('  %-3s n=%-4d 残差均值 %+.3f  SD %.3f'
                  % (lv, len(idx), res[idx].mean(), res[idx].std()))
    return 0


if __name__ == '__main__':
    sys.exit(main())
