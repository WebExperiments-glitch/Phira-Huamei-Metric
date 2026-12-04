#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ensemble_players.py —— 集合预报的正确形式：玩家间的真实异质性

跟上一版的区别（重要）
----------------------
`ensemble_test.py` 做的是 **bootstrap**：对同一批观测重采样 1000 次，
测的是「如果重新采样，这个统计量会怎么变」→ 只反映**样本量**。

而用户要的是 **集合预报**：跑 1000 个**不同的玩家**，
测的是「不同人打同一张谱，感受差多少」→ 反映**真实异质性**。

两者是不同来源的不确定性：
    抽样不确定性  ∝ 1/√n        （bootstrap 能测，与标签质量无关）
    真实异质性    = 玩家间方差  （只有按玩家拆分才能测）

上一版已经证明：bootstrap 的 IQR 与标签质量**无关**（0.95 倍）。
本脚本测后者。

做法
----
对每张谱：
  1. 把观测按 player 分组，每个玩家算一个平均 acc（或通关率）
  2. 玩家间的 IQR / SD = 「这张谱的争议度」
  3. 只用「至少打过 1 次」的不同玩家数 ≥ 阈值 的谱

关键指标
--------
* `spread_players`：玩家间 acc 的四分位距
* `hard_rate`：通关率（acc ≥ 阈值）
* `spread_hard`：玩家间「是否通关」的离散度（0 = 所有人都过或都不过）

判据
----
1. 玩家间异质性是否与标签质量相关（人工 vs 聚合）
2. 玩家间异质性是否随难度上升（难谱是否更「见仁见智」）
3. 抽样不确定性（bootstrap）与真实异质性是否独立

用法
----
  python tools/ensemble_players.py
  python tools/ensemble_players.py --min-players 5
"""
import argparse
import io
import json
import os
import sys
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MATRIX = os.path.join(ROOT, 'data', 'scores', 'matrix.jsonl')
COMMUNITY = os.path.join(ROOT, 'data', 'community.jsonl')


def load_pairs(max_rows=None):
    """chart -> player -> [acc, ...]"""
    by_chart = defaultdict(lambda: defaultdict(list))
    n = 0
    with io.open(MATRIX, encoding='utf-8') as f:
        for line in f:
            if max_rows and n >= max_rows:
                break
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            a = d.get('acc')
            if a is None:
                continue
            by_chart[str(d['chart'])][d['player']].append(float(a))
            n += 1
    return by_chart, n


def load_labels():
    out = {}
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
            s = str(d.get('difficulty'))
            out[cid] = {'difficulty': v,
                        'ndec': len(s.split('.')[1]) if '.' in s else 0}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--min-players', type=int, default=5,
                    help='至少多少个不同玩家才纳入（少于这个数，玩家间方差不可信）')
    ap.add_argument('--pass-acc', type=float, default=0.98)
    ap.add_argument('--max-rows', type=int, default=2000000)
    args = ap.parse_args()

    try:
        from scipy.stats import spearmanr
    except ImportError:
        print('需要 scipy', file=sys.stderr)
        return 2

    by_chart, n_rows = load_pairs(args.max_rows)
    labels = load_labels()
    print('扫描 %d 条观测 / %d 张谱' % (n_rows, len(by_chart)))

    rows = []
    for cid, pmap in by_chart.items():
        if cid not in labels:
            continue
        if len(pmap) < args.min_players:
            continue
        per_player = np.array([np.mean(v) for v in pmap.values()], dtype=float)
        hard = np.array([1.0 if np.mean(v) >= args.pass_acc else 0.0 for v in pmap.values()])
        rows.append({
            'id': cid,
            'n_players': len(pmap),
            'n_obs': int(sum(len(v) for v in pmap.values())),
            'difficulty': labels[cid]['difficulty'],
            'ndec': labels[cid]['ndec'],
            'mean_acc': float(per_player.mean()),
            'spread_players': float(np.quantile(per_player, 0.75) - np.quantile(per_player, 0.25)),
            'sd_players': float(per_player.std()),
            'hard_rate': float(hard.mean()),
            'spread_hard': float(hard.std()),
        })

    print('可用样本 %d 张（≥%d 个不同玩家且有定数）' % (len(rows), args.min_players))
    if len(rows) < 100:
        print('样本不足', file=sys.stderr)
        return 1

    diff = np.array([r['difficulty'] for r in rows])
    sp = np.array([r['spread_players'] for r in rows])
    sd = np.array([r['sd_players'] for r in rows])
    sh = np.array([r['spread_hard'] for r in rows])
    hr = np.array([r['hard_rate'] for r in rows])
    np_ = np.array([r['n_players'] for r in rows], dtype=float)
    ndec = np.array([r['ndec'] for r in rows])

    print('\n【1】玩家间异质性 vs 难度（难谱是否更见仁见智）')
    print('  Spearman(spread_players, 定数) = %+.4f' % spearmanr(sp, diff).correlation)
    print('  Spearman(spread_hard   , 定数) = %+.4f' % spearmanr(sh, diff).correlation)
    print('  Spearman(hard_rate     , 定数) = %+.4f  ← 应与难度负相关'
          % spearmanr(hr, diff).correlation)
    for lo, hi in [(1, 12), (12, 14), (14, 15.5), (15.5, 17), (17, 21)]:
        m = (diff >= lo) & (diff < hi)
        if m.sum() >= 30:
            print('    %5.1f-%-4.1f n=%-4d 中位 spread_players %.4f · 中位通关率 %.3f'
                  % (lo, hi, int(m.sum()), float(np.median(sp[m])), float(np.median(hr[m]))))

    print('\n【2】玩家间异质性 vs 标签质量（核心）')
    for cond, lab in [(ndec == 1, '1位小数(人工)'), (ndec >= 4, '≥4位(聚合)'), (ndec == 0, '整数')]:
        if cond.sum() >= 30:
            print('  %-16s n=%-5d 中位 spread %.4f · 中位 sd %.4f'
                  % (lab, int(cond.sum()), float(np.median(sp[cond])), float(np.median(sd[cond]))))
    if (ndec == 1).sum() >= 30 and (ndec >= 4).sum() >= 30:
        r = np.median(sp[ndec == 1]) / max(np.median(sp[ndec >= 4]), 1e-9)
        print('  → 人工/聚合 异质性比 = %.2f 倍' % r)

    print('\n【3】异质性是否只是「样本少」的假象')
    print('  Spearman(spread_players, n_players) = %+.4f' % spearmanr(sp, np_).correlation)
    for lo, hi, lab in [(5, 10, '5-9'), (10, 30, '10-29'), (30, 100, '30-99'), (100, 10 ** 9, '100+')]:
        m = (np_ >= lo) & (np_ < hi)
        if m.sum() >= 30:
            print('    玩家数 %-8s %5d 张  中位 spread %.4f' % (lab, int(m.sum()), float(np.median(sp[m]))))

    print('\n【4】争议最大 / 最小的谱')
    print('  最见仁见智的 8 张：')
    print('  %-10s %9s %8s %10s %10s' % ('chart', 'n_players', '定数', '通关率', 'spread'))
    for r in sorted(rows, key=lambda x: -x['spread_players'])[:8]:
        print('  %-10s %9d %8.1f %10.3f %10.4f'
              % (r['id'], r['n_players'], r['difficulty'], r['hard_rate'], r['spread_players']))
    print('  最一致的 5 张：')
    for r in sorted(rows, key=lambda x: x['spread_players'])[:5]:
        print('  %-10s n_players=%-5d 定数 %.1f  spread %.4f'
              % (r['id'], r['n_players'], r['difficulty'], r['spread_players']))

    out = os.path.join(ROOT, 'tmp', 'ensemble_players.jsonl')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with io.open(out, 'w', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    print('\n结果写入 %s（%d 行）' % (out, len(rows)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
