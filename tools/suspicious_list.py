#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
suspicious_list.py —— 输出「定数可疑」的谱清单

判据（已由通关率独立验证，不依赖定数、也不依赖 behavior）
--------------------------------------------------------
  NPS >= 8 且 定数 < 12   →  通关率显著低于定数 15 的谱

实测：同一批 22,425 名玩家上，T 组通关率 0.135，定数 15 组 0.254；
      同为定数 10，高密组 0.082 vs 稀疏组 0.521。
"""
import io
import json
import os
import sys
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMUNITY = os.path.join(ROOT, 'data', 'community.jsonl')
MATRIX = os.path.join(ROOT, 'data', 'scores', 'matrix.jsonl')
BEH = os.path.join(ROOT, 'data', 'scores', 'chart_difficulty_behavior.json')
OUT = os.path.join(ROOT, 'tmp', 'suspicious_charts.jsonl')


def main():
    with io.open(BEH, encoding='utf-8') as f:
        beh = json.load(f)['scaled']

    meta = {}
    with io.open(COMMUNITY, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            cid = str(d.get('id') or d.get('chart_id') or '')
            v = d.get('difficulty')
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            if not (1.0 < v < 20.0):
                continue
            meta[cid] = {
                'id': cid, 'declared': v,
                'behavior': float(beh.get(cid, np.nan)),
                'nps': float(d.get('real_notes_per_second') or 0),
                'duration': float(d.get('duration_s') or 0),
                'notes': float(d.get('notes_real') or 0),
                'charter': (d.get('charter') or '')[:20],
                'name': (d.get('name') or '')[:40],
            }

    cand = [m for m in meta.values() if m['nps'] >= 8 and m['declared'] < 12]

    # 实测通关率
    acc = defaultdict(list)
    want = {m['id'] for m in cand}
    with io.open(MATRIX, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            cid = str(d.get('chart'))
            if cid not in want:
                continue
            a = d.get('acc')
            if a is not None:
                acc[cid].append(float(a))

    out = []
    for m in cand:
        xs = acc.get(m['id'], [])
        m['n_obs'] = len(xs)
        m['pass_rate'] = float((np.asarray(xs) >= 0.95).mean()) if xs else None
        m['acc_median'] = float(np.median(xs)) if xs else None
        out.append(m)

    out.sort(key=lambda m: -(m['behavior'] - m['declared']))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, 'w', encoding='utf-8') as f:
        for m in out:
            f.write(json.dumps(m, ensure_ascii=False) + '\n')

    print('可疑谱 %d 张 → %s' % (len(out), OUT))
    print('')
    print('%-7s %6s %7s %7s %7s %8s %6s  %s'
          % ('id', '定数', 'behavior', '通关率', 'NPS', '观测', '音符', '名称'))
    for m in out[:20]:
        pr = m['pass_rate']
        print('%-7s %6.1f %7.1f %7s %7.2f %8d %6d  %s'
              % (m['id'], m['declared'], m['behavior'],
                 ('%.3f' % pr) if pr is not None else '  -  ',
                 m['nps'], m['n_obs'], int(m['notes']), m['name']))
    print('')
    prs = [m['pass_rate'] for m in out if m['pass_rate'] is not None]
    if prs:
        print('通关率分布：中位 %.3f | p25 %.3f | p75 %.3f'
              % (np.median(prs), np.quantile(prs, .25), np.quantile(prs, .75)))
    print('定数中位 %.1f | behavior 中位 %.1f'
          % (np.median([m['declared'] for m in out]),
             np.median([m['behavior'] for m in out])))
    return 0


if __name__ == '__main__':
    sys.exit(main())
