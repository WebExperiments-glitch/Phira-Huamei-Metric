#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
irt_grid.py —— 在「矩阵体积」与「样本量」之间找可行点

问题
----
Phira 玩家不是"刷题"模式：200 万人平均只打 12.8 次。
若要求"每个玩家打过 ≥30 张热门谱"，只剩 44 人 —— IRT 无法估计。

所以要先量清楚：在可接受的矩阵体积内，能凑出多少玩家 × 多少谱。

做法
----
一次扫描构建稀疏矩阵，然后在多个 (min_chart_obs, min_player_charts) 组合下
统计：能留下多少谱、多少玩家、每人平均打过多少张、矩阵密度。

判据（IRT 的经验门槛）
--------------------
* 每张谱 ≥ 30 个不同玩家（b_i 才稳）
* 每个玩家 ≥ 8 张谱（θ_j 才稳）
* 矩阵 ≤ 6000×4000（float64 约 190 MB，girth 可承受）

用法
----
  python tools/irt_grid.py
"""
import io
import json
import os
import sys
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MATRIX = os.path.join(ROOT, 'data', 'scores', 'matrix.jsonl')


def main():
    chart_cnt = defaultdict(int)
    pair = {}                      # (player, chart) -> 1（只保留存在性）
    with io.open(MATRIX, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            c, p, a = d.get('chart'), d.get('player'), d.get('acc')
            if c is None or p is None or a is None:
                continue
            chart_cnt[c] += 1
            pair[(p, c)] = 1

    print('谱 %d · 玩家 %d · 对 %d' % (len(chart_cnt), len({p for p, _ in pair}), len(pair)))
    print()

    # 谱面候选：按观测数降序
    charts_by_obs = sorted(chart_cnt.items(), key=lambda x: -x[1])

    print('%-12s %-12s %8s %9s %10s %10s' %
          ('谱上限', '玩家阈值', '谱数', '玩家数', '每人均值', '密度'))
    print('-' * 66)

    for max_charts in (2000, 4000, 8000):
        cset = {c for c, _ in charts_by_obs[:max_charts]}
        # 统计每个玩家在这个谱集上打了多少张
        pcnt = defaultdict(int)
        for (p, c) in pair:
            if c in cset:
                pcnt[p] += 1
        plist = np.array(list(pcnt.values()))

        for min_player in (3, 5, 8, 12, 20):
            keep_p = sum(1 for v in pcnt.values() if v >= min_player)
            if keep_p < 50:
                continue
            entries = sum(v for v in pcnt.values() if v >= min_player)
            density = entries / (keep_p * len(cset))
            print('%-12d %-12d %8d %9d %10.1f %9.2f%%' %
                  (max_charts, min_player, len(cset), keep_p,
                   entries / keep_p, 100 * density))
        print()

    # 补充：每谱在入选玩家中的实际观测数
    print('参考：不同 player 阈值下，谱面的实际覆盖（参加玩家数）分布')
    for min_player in (5, 8):
        cset = {c for c, _ in charts_by_obs[:4000]}
        pcnt = defaultdict(int)
        for (p, c) in pair:
            if c in cset:
                pcnt[p] += 1
        keep = {p for p, v in pcnt.items() if v >= min_player}
        ccnt = defaultdict(int)
        for (p, c) in pair:
            if c in cset and p in keep:
                ccnt[c] += 1
        v = np.array(list(ccnt.values()))
        if v.size:
            print('  min_player=%d → 谱 %d 张，每谱玩家数 中位 %d / p10 %d / p90 %d'
                  % (min_player, v.size, int(np.median(v)),
                     int(np.quantile(v, .10)), int(np.quantile(v, .90))))
    return 0


if __name__ == '__main__':
    sys.exit(main())
