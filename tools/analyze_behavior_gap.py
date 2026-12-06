#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
analyze_behavior_gap.py —— 定数与「行为难度」的那 0.33 差异是什么

背景（读前人的东西才发现的）
--------------------------
`data/scores/chart_difficulty_behavior.json`（2026-11-09）是前人做的：
  用「玩家击打时间偏差的 log std」+ 双向固定效应（player FE + chart FE）反推难度
  spearman_vs_declared = 0.6747，覆盖 9,230 张，1,356 万条观测

⚠ 这个结果比 2026-12-06 我做的 IRT（ρ=0.33~0.50，827 张）**好一倍、覆盖多 10 倍**。
  今天重做 IRT 是重复劳动。

本脚本要回答前人留下的口子：ρ=0.67 意味着 0.33 的差异没解释。它是什么？

拆三个候选：
  1. 难度段（是否存在系统性偏离）
  2. 标签质量（1 位人工 vs ≥4 位聚合）
  3. ratingCount（参与讨论的人数 —— 锚定效应的代理）

定义：差异 = 定数 − 行为难度（正 = 定数偏高）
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
            s = str(d.get('difficulty'))
            rows.append({
                'b': float(beh[cid]), 'h': v,
                'nd': len(s.split('.')[1]) if '.' in s else 0,
                'rc': float(d.get('ratingCount') or 0),
            })

    if len(rows) < 200:
        print('样本不足 %d' % len(rows), file=sys.stderr)
        return 1

    b = np.array([r['b'] for r in rows])
    h = np.array([r['h'] for r in rows])
    nd = np.array([r['nd'] for r in rows])
    rc = np.array([r['rc'] for r in rows])
    res = h - b

    print('对齐 %d 张' % len(rows))
    print('ρ(behavior, 定数) = %+.4f' % spearmanr(b, h).correlation)
    print('差异(定数−behavior): 中位 %+.2f | 均值 %+.2f | SD %.2f'
          % (np.median(res), res.mean(), res.std()))

    print('')
    print('【1】按定数段（正 = 定数偏高）')
    for lo, hi in [(1, 12), (12, 14), (14, 15.5), (15.5, 17), (17, 21)]:
        m = (h >= lo) & (h < hi)
        if m.sum() >= 30:
            print('  %5.1f-%-4.1f n=%-4d 均值 %+.2f  中位 %+.2f'
                  % (lo, hi, int(m.sum()), res[m].mean(), np.median(res[m])))

    print('')
    print('【2】按标签质量')
    for cond, lab in [(nd == 1, '1位(人工)'), (nd >= 4, '4位以上(聚合)'), (nd == 0, '整数')]:
        if cond.sum() >= 30:
            print('  %-14s n=%-4d 差异均值 %+.2f  |差异|中位 %.2f'
                  % (lab, int(cond.sum()), res[cond].mean(),
                     np.median(np.abs(res[cond]))))

    print('')
    print('【3】按 ratingCount 四分位（参与人数 = 锚定效应的粗代理）')
    print('  ρ(ratingCount, 差异) = %+.4f' % spearmanr(rc, res).correlation)
    q = np.quantile(rc, [0, .25, .5, .75, 1.0])
    for i in range(4):
        m = (rc >= q[i]) & (rc <= q[i + 1])
        if m.sum() >= 30:
            print('  rc %.0f-%.0f n=%-4d 差异均值 %+.2f'
                  % (q[i], q[i + 1], int(m.sum()), res[m].mean()))

    # 交叉：标签质量 × 评分人数
    print('')
    print('【4】交叉：人工标注的谱，评分人数多少时差异更大？')
    for cond, lab in [(nd == 1, '1位(人工)'), (nd >= 4, '聚合')]:
        sub = cond
        if sub.sum() < 60:
            continue
        hi_rc = sub & (rc >= np.median(rc))
        lo_rc = sub & (rc < np.median(rc))
        print('  %-10s 高评分人数 n=%-4d 差异 %+.2f | 低评分人数 n=%-4d 差异 %+.2f'
              % (lab, int(hi_rc.sum()), res[hi_rc].mean() if hi_rc.sum() else 0,
                 int(lo_rc.sum()), res[lo_rc].mean() if lo_rc.sum() else 0))

    # 偏差最大的谱（供人工检查）
    print('')
    print('【5】定数比行为难度高最多 / 低最多的各 6 张')
    order = np.argsort(-res)
    for tag, idxs in [('定数偏高', order[:6]), ('定数偏低', order[-6:][::-1])]:
        print('  %s：' % tag)
        for i in idxs:
            print('    定数 %5.1f  行为 %5.1f  差异 %+.2f  nd=%d  rc=%d'
                  % (h[i], b[i], res[i], nd[i], rc[i]))
    return 0


if __name__ == '__main__':
    sys.exit(main())
