#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
charter_drift —— 第六层（最后一个）：社区定数标准随时间漂移吗？

为什么这是最后一层
------------------
前五层都是**截面**分析：谱师是什么样、尺子是什么形状。
从没问过：这把尺子会不会随时间变？

Phira 的 chart id 递增，可作时间代理。
锚定效应的动态版：一张谱的定数会不会随社区讨论越久越往上爬？

方法
----
  dev = 社区定数 − 官标
  按 chart id 分箱（时间先后），看 dev 均值是否单调变化

⚠ 必须控制官标分布：不同时期的谱难度构成不同，
  若早期谱偏简单、后期偏难，dev 的变化只是构成效应。
  做法：① 报原始 dev by id 箱  ② 报控制官标档位后的 dev by id 箱
  ③ 回归 dev ~ id + 官标（偏回归系数）

判据：偏回归系数显著 ≠ 0 → 有漂移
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
OUT = os.path.join(ROOT, 'tmp', 'charter_drift.jsonl')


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
            std[r['id']] = {'off': float(r['official_est']),
                            'dev': float(r['declared']) - float(r['official_est'])}

    clones = {}
    for l in io.open(CLONES, encoding='utf-8'):
        r = json.loads(l)
        clones[r['id']] = r.get('cls', '')

    rows = []
    for cid, v in std.items():
        if cid in clones and clones[cid].startswith(('A', 'B')):
            continue
        try:
            iid = int(float(cid))
        except (TypeError, ValueError):
            continue
        rows.append({'id': iid, 'off': v['off'], 'dev': v['dev']})
    rows.sort(key=lambda x: x['id'])

    ids = np.array([r['id'] for r in rows])
    off = np.array([r['off'] for r in rows])
    dev = np.array([r['dev'] for r in rows])
    print('样本 %d 张 · id 范围 %d ~ %d' % (len(rows), ids.min(), ids.max()))

    # ── 原始：按 id 分箱 ──
    print('')
    print('【1】按 chart id 分箱（时间代理）')
    print('  %-14s %6s %9s %9s %9s' % ('id 区间', 'n', '官标中位', 'dev中位', 'dev均值'))
    q = np.quantile(ids, np.linspace(0, 1, 7))
    for i in range(6):
        m = (ids >= q[i]) & (ids < q[i + 1] + (1e-9 if i == 5 else 0))
        if m.sum() < 20:
            continue
        print('  %7d-%-7d %6d %9.1f %+9.2f %+9.2f'
              % (q[i], q[i + 1], m.sum(), np.median(off[m]),
                 np.median(dev[m]), dev[m].mean()))

    print('')
    print('  ρ(id, dev) = %+.4f' % spearmanr(ids, dev).correlation)
    print('  ρ(id, 官标) = %+.4f  ← 若不等于0，说明构成在变，必须控制'
          % spearmanr(ids, off).correlation)

    # ── 控制官标：分层内看时间 ──
    print('')
    print('【2】控制官标档位后，各层内的时间偏回归（dev ~ log_id）')
    x = np.log1p(ids)
    coefs = []
    for lo, hi in [(0, 12), (12, 14), (14, 15.5), (15.5, 17), (17, 99)]:
        m = (off >= lo) & (off < hi)
        if m.sum() < 50:
            continue
        xx, yy = x[m], dev[m]
        b = np.cov(xx, yy)[0, 1] / max(np.var(xx, ddof=1), 1e-9)
        rho = spearmanr(xx, yy).correlation
        coefs.append((b, lo, hi, int(m.sum())))
        print('  官标 %4.1f-%-4.1f n=%-4d 偏斜率 %+8.3f  ρ=%+.3f'
              % (lo, hi, m.sum(), b, rho))

    if coefs:
        bs = np.array([c[0] for c in coefs])
        print('  → %d 层中 %d 层为正、%d 层为负'
              % (len(bs), (bs > 0).sum(), (bs < 0).sum()))

    # ── 多元偏回归 dev ~ x + 官标 ──
    X = np.column_stack([np.ones(len(rows)), x, off])
    coef, *_ = np.linalg.lstsq(X, dev, rcond=None)
    resid = dev - X @ coef
    # 简化 SE
    se = np.sqrt(np.sum(resid ** 2) / (len(rows) - 3) *
                 np.diag(np.linalg.inv(X.T @ X)))
    print('')
    print('【3】多元偏回归 dev = a + b·log(id) + c·官标')
    print('  b = %+.4f  SE %.4f  t = %+.2f  %s'
          % (coef[1], se[1], coef[1] / se[1],
             '显著漂移' if abs(coef[1] / se[1]) > 1.96 else '无显著漂移'))
    print('  c = %+.4f  SE %.4f  （官标系数，应与第四层负斜率一致）'
          % (coef[2], se[2]))

    # ── 极端 id 的谱 ──
    print('')
    print('【4】极老 / 极新谱的 dev（控制官标 14-15.5）')
    m = (off >= 14) & (off < 15.5)
    sub = sorted([r for r in rows if 14 <= r['off'] < 15.5], key=lambda x: x['id'])
    if len(sub) >= 30:
        for tag, arr in [('最老 8 张', sub[:8]), ('最新 8 张', sub[-8:][::-1])]:
            print('  %s: dev 中位 %+.2f  官标中位 %.1f'
                  % (tag, np.median([r['dev'] for r in arr]),
                     np.median([r['off'] for r in arr])))

    with io.open(OUT, 'w', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps(r) + '\n')
    print('')
    print('明细 → %s' % OUT)
    print('')
    print('判据：若偏回归 b 不显著 → 社区标准稳定，锚定效应在发行时已定，不随时间漂移')
    return 0


if __name__ == '__main__':
    sys.exit(main())
