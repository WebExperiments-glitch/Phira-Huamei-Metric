#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
verify_nps_mechanism.py —— behavior 难度在低难段偏高的机制检验

上一轮的结论
------------
低难段（定数<12）的 behavior 难度比定数高 3–4.5 级（对齐后）。
假设「乱打」（玩家两极分化）已被否证：低难段的 acc 双峰性只有 12%，
而 17–21 段有 46%。

新假设：**音符间隔**
  低难谱 NPS ≈ 3.87（间隔约 260ms），高难谱 12.32（间隔约 81ms）。
  时间偏移的抖动与间隔可能**非单调**：太快来不及（偏移大），
  太慢会过度预期（偏移也大），中间最小。
  而 behavior 难度 = log(std of timing offset) 的固定效应，
  所以「抖得厉害」会被读成「难」。

检验方式
--------
1. 按 NPS 分位箱，看 behavior 与定数的差（对齐后）
2. 稀疏谱（NPS<4）内部，behavior 与定数的相关是否更弱
3. 稀疏谱的 behavior 是否系统性偏高

本脚本只用现有数据（无原始 timing），所以只能证明「相关模式」，
不能直接证明「抖动机制」。这一点必须写在结论里。
"""
import io
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BEH = os.path.join(ROOT, 'data', 'scores', 'chart_difficulty_behavior.json')
COMMUNITY = os.path.join(ROOT, 'data', 'community.jsonl')


def main():
    try:
        from scipy.stats import spearmanr
    except ImportError:
        print('需要 scipy', file=sys.stderr)
        return 2

    with io.open(BEH, encoding='utf-8') as f:
        beh = json.load(f)['scaled']

    rows = []
    with io.open(COMMUNITY, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            cid = str(d.get('id') or d.get('chart_id') or '')
            if cid not in beh:
                continue
            v = d.get('difficulty')
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            if not (1.0 < v < 20.0):
                continue
            rows.append({'b': float(beh[cid]), 'h': v,
                         'nps': float(d.get('real_notes_per_second') or 0),
                         'dur': float(d.get('duration_s') or 0),
                         'n': float(d.get('notes_real') or 0)})

    b = np.array([r['b'] for r in rows])
    h = np.array([r['h'] for r in rows])
    nps = np.array([r['nps'] for r in rows])
    print('n=%d' % len(rows))

    # 分位数对齐（避免尺度不同造成的假差异）
    order = np.argsort(np.argsort(b))
    aligned = np.sort(h)[np.clip((order / len(b) * len(h)).astype(int), 0, len(h) - 1)]
    res = h - aligned

    print('')
    print('【1】按 NPS 分位箱（对齐后的差异，正=定数高于行为难度）')
    print('  %-15s %6s %9s %9s %9s' % ('NPS 区间', '谱数', '定数中位', 'behavior', '差异'))
    q = np.quantile(nps, np.linspace(0, 1, 9))
    for i in range(8):
        hi_edge = q[i + 1] + (1e-9 if i == 7 else 0)
        m = (nps >= q[i]) & (nps < hi_edge)
        if m.sum() < 40:
            continue
        print('  %5.2f-%-8.2f %6d %9.1f %9.1f %+9.2f'
              % (q[i], q[i + 1], int(m.sum()), np.median(h[m]),
                 np.median(b[m]), res[m].mean()))

    print('')
    print('【2】稀疏谱 vs 其余（NPS<4 为稀疏）')
    for m, lab in [(nps < 4, 'NPS<4'), (nps >= 4, 'NPS>=4')]:
        if m.sum() < 50:
            continue
        print('  %-8s n=%-5d ρ(behavior,定数)=%+.3f  定数中位 %.1f  behavior %.1f  差异 %+.2f'
              % (lab, int(m.sum()), spearmanr(b[m], h[m]).correlation,
                 np.median(h[m]), np.median(b[m]), res[m].mean()))

    print('')
    print('【3】稀疏谱内部：定数低的那批是不是 behavior 特别高')
    low = (nps < 4) & (h < 12)
    rest_sparse = (nps < 4) & (h >= 12)
    for m, lab in [(low, '稀疏 & 定数<12'), (rest_sparse, '稀疏 & 定数>=12')]:
        if m.sum() >= 20:
            print('  %-16s n=%-4d behavior 中位 %.1f  差异 %+.2f'
                  % (lab, int(m.sum()), np.median(b[m]), res[m].mean()))

    print('')
    print('【4】结论口径')
    print('  · 本脚本能证明的：稀疏谱 / 低难段的 behavior 是否系统性偏高')
    print('  · 本脚本不能证明的：抖动机制本身（需要原始 timing offset 数据）')
    print('  · 若【1】显示 NPS 最低箱的差异最负，则「间隔-抖动」假设值得进一步验证')
    return 0


if __name__ == '__main__':
    sys.exit(main())
