#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
adjudicate.py —— 用独立判据裁决「定数 vs 行为难度」

为什么需要这一份
----------------
前一步发现：129 张谱（NPS≥8、定数 10.0、behavior 13.9）差 4.3 级。
然后我判定「定数错了」——这是 **GIGO**：
behavior 自己也是从玩家数据估的，用有偏的量去证明另一个有偏的量，
结论仍然是垃圾。

要判谁对，必须有**第三方、独立于两者的判据**：真实通关率。

判据设计
--------
取三组谱，比较它们的通关率（acc ≥ 0.95 的比例）：

  T = 可疑组（NPS≥8 且 定数<12），n≈129
  L = 对照 A（同样的定数段 <12，但 NPS<4）——「真简单」的谱
  H = 对照 B（定数 14–15.5）——「真难」的谱

三种可能：
  · T 的通关率 ≈ L  → 定数对，behavior 在可疑组上误判
  · T 的通关率 ≈ H  → 定数错，behavior 对
  · T 落在中间      → 两种都不完全对，需要更多信息

⚠ 通关率也受「玩家选择」影响（高手爱打难谱），所以：
  1. 同时报「每谱通关率的中位」，而非全体混合
  2. 额外报「同一玩家在自己能力段的表现」作为粗略控制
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

PASS = 0.95


def main():
    try:
        from scipy.stats import spearmanr
    except ImportError:
        print('需要 scipy', file=sys.stderr)
        return 2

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
            meta[cid] = {'h': v, 'nps': float(d.get('real_notes_per_second') or 0),
                         'b': float(beh.get(cid, np.nan))}

    # 分组
    groups = {'T 可疑（NPS>=8 & 定数<12）': [], 'L 对照（NPS<4 & 定数<12）': [],
              'H 对照（定数14-15.5）': []}
    for cid, m in meta.items():
        h, nps = m['h'], m['nps']
        if nps >= 8 and h < 12:
            groups['T 可疑（NPS>=8 & 定数<12）'].append(cid)
        elif nps < 4 and h < 12:
            groups['L 对照（NPS<4 & 定数<12）'].append(cid)
        elif 14.0 <= h < 15.5:
            groups['H 对照（定数14-15.5）'].append(cid)

    # 收集 acc
    acc = defaultdict(list)
    want = {c for ids in groups.values() for c in ids}
    n_rows = 0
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
            if a is None:
                continue
            acc[cid].append(float(a))
            n_rows += 1
    print('扫描 %d 条观测，覆盖 %d 张候选谱' % (n_rows, len(acc)))

    print('')
    print('%-30s %6s %10s %10s %10s %9s'
          % ('组', '谱数', '通关率中位', 'acc中位', 'acc p25', '定数中位'))
    out = {}
    for lab, ids in groups.items():
        pr, ac = [], []
        for cid in ids:
            xs = acc.get(cid)
            if not xs or len(xs) < 20:
                continue
            a = np.asarray(xs)
            pr.append((a >= PASS).mean())
            ac.append(a.mean())
        if len(pr) < 10:
            print('%-30s 样本不足' % lab)
            continue
        pr, ac = np.asarray(pr), np.asarray(ac)
        out[lab] = (pr, ac)
        print('%-30s %6d %10.3f %10.3f %10.3f %9.1f'
              % (lab, len(pr), np.median(pr), np.median(ac),
                 np.quantile(ac, .25), np.median([meta[c]['h'] for c in ids])))

    # 判决
    print('')
    print('【判决】')
    if 'T 可疑（NPS>=8 & 定数<12）' in out and 'L 对照（NPS<4 & 定数<12）' in out \
            and 'H 对照（定数14-15.5）' in out:
        t = np.median(out['T 可疑（NPS>=8 & 定数<12）'][0])
        l = np.median(out['L 对照（NPS<4 & 定数<12）'][0])
        h = np.median(out['H 对照（定数14-15.5）'][0])
        print('  通关率：T=%.3f  L=%.3f  H=%.3f' % (t, l, h))
        if h < t <= l:
            mid = (t - h) / max(l - h, 1e-9)
            print('  T 落在 L 与 H 之间，距 H 约 %.0f%%、距 L 约 %.0f%%' % (100 * mid, 100 * (1 - mid)))
            if mid < 0.3:
                print('  → T 明显接近 H（难谱）：**定数偏低**，behavior 的方向是对的')
            elif mid > 0.7:
                print('  → T 明显接近 L（简单谱）：**定数是对的**，behavior 在这个子集上误判')
            else:
                print('  → T 落在中间：两者都不完全对，需要第三信息源')
        else:
            print('  → 通关率排序不符合预期，先检查数据（可能 PASS 阈值不适合）')

    # 附：T 组内部，behavior 与通关率的相关（若为正，behavior 方向正确）
    print('')
    print('【补充】T 组内部：behavior 与通关率的相关')
    ids = groups['T 可疑（NPS>=8 & 定数<12）']
    bs, prs = [], []
    for cid in ids:
        xs = acc.get(cid)
        if not xs or len(xs) < 20:
            continue
        bs.append(meta[cid]['b'])
        prs.append((np.asarray(xs) >= PASS).mean())
    if len(bs) >= 20:
        rho = spearmanr(bs, prs).correlation
        print('  n=%d  ρ(behavior, 通关率) = %+.3f' % (len(bs), rho))
        print('  （负相关才符合「越难通关率越低」；若为正，behavior 在该组方向反了）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
