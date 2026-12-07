#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
match_official.py —— 验证「社区谱师在拟合官谱」这个假说

假说
----
用户推断：Phigros 先于 Phira，谱师都玩过官方，所以社区定数是对官方标准的「二阶模仿」。
若成立，则：**Phira 里与原曲官方谱难度接近的谱，其定数应该与官谱定数同向且接近。**

做法
----
1. 归一化歌名（小写/去括号/去符号），把社区谱匹配到官谱歌曲
2. 对匹配上的谱，比较社区定数 vs 该曲官方定数（EZ/HD/IN 取最接近的那档）
3. 看：命中率、偏差、以及「是否比随机谱更接近」

判据
----
  · 若匹配谱的 |社区定数 − 官方定数| 明显小于未匹配谱 → 假说成立
  · 若两者无差异 → 谱师并没有在拟合官方，纯靠自己的感觉
  · 另报：匹配谱的定数是否系统性地「贴着官方档位」（EZ/HD/IN 附近）
"""
import io
import json
import os
import re
import sys
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OFFICIAL = os.path.join(ROOT, 'data', 'official.jsonl')
COMMUNITY = os.path.join(ROOT, 'data', 'community.jsonl')

STOP = re.compile(r'[\(\[（【].*?[\)\]）】]')


def norm(s):
    if not s:
        return ''
    s = str(s).lower()
    s = STOP.sub('', s)                   # 去括号注释
    s = re.sub(r'[^0-9a-z\u3040-\u30ff\u4e00-\u9fff]', '', s)
    return s


def main():
    try:
        from scipy.stats import spearmanr
    except ImportError:
        print('需要 scipy', file=sys.stderr)
        return 2

    # 官谱：歌名 → 各档定数
    off = defaultdict(dict)
    with io.open(OFFICIAL, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            key = norm(d.get('name'))
            if key:
                off[key][d.get('level')] = float(d['difficulty'])
    print('官谱曲目（归一化后）: %d' % len(off))

    # 社区谱
    match, nomatch = [], []
    with io.open(COMMUNITY, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            v = d.get('difficulty')
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            if not (1.0 < v < 20.0):
                continue
            key = norm(d.get('name'))
            row = {'id': str(d.get('id') or ''), 'h': v, 'name': d.get('name'),
                   'charter': d.get('charter') or ''}
            if key in off:
                row['off'] = off[key]
                match.append(row)
            else:
                nomatch.append(row)

    print('社区谱: 匹配 %d / 未匹配 %d（匹配率 %.1f%%）'
          % (len(match), len(nomatch), 100 * len(match) / max(len(match) + len(nomatch), 1)))

    if len(match) < 30:
        print('匹配样本不足，无法下结论', file=sys.stderr)
        return 1

    # 对每张匹配谱，找官谱里最接近的档位，算偏差
    dev = []
    for r in match:
        cand = list(r['off'].values())
        nearest = min(cand, key=lambda x: abs(x - r['h']))
        r['off_near'] = nearest
        r['dev'] = r['h'] - nearest
        r['n_levels'] = len(cand)
        dev.append(abs(r['dev']))
    dev = np.asarray(dev)

    print('')
    print('【1】匹配谱 vs 最近官谱档位的偏差')
    print('  |偏差| 中位 %.2f | 均值 %.2f | p90 %.2f' % (np.median(dev), dev.mean(), np.quantile(dev, .9)))
    for lo, hi, lab in [(0, .5, '<0.5'), (.5, 1, '0.5-1'), (1, 2, '1-2'), (2, 9, '>2')]:
        m = (dev >= lo) & (dev < hi)
        print('  %-6s %4d 张 (%.0f%%)' % (lab, int(m.sum()), 100 * m.mean()))

    # 对照：未匹配谱与「全体官谱定数分布」的最近距离
    allo = np.array(sorted({v for d in off.values() for v in d.values()}))
    d2 = []
    for r in nomatch[:4000]:
        nearest = allo[np.argmin(np.abs(allo - r['h']))]
        d2.append(abs(r['h'] - nearest))
    d2 = np.asarray(d2)
    print('')
    print('【2】对照：未匹配谱 vs 全体官谱定数的最近距离')
    print('  |偏差| 中位 %.2f | 均值 %.2f' % (np.median(d2), d2.mean()))
    print('  → 匹配谱 %.2f vs 未匹配谱 %.2f（差 %.2f）'
          % (np.median(dev), np.median(d2), np.median(d2) - np.median(dev)))

    # 官谱共有几档与社区谱定数的关系
    print('')
    print('【3】匹配谱的定数落在官谱档位「附近」的比例（±1 级内）')
    for tol in (0.5, 1.0, 1.5):
        print('  ±%.1f 内: %.0f%%' % (tol, 100 * (dev <= tol).mean()))

    # 三档官谱 vs 社区定数的相关（若社区在模仿，应正相关）
    three = [r for r in match if r['n_levels'] >= 3]
    if len(three) >= 30:
        hh = np.array([r['h'] for r in three])
        mx = np.array([max(r['off'].values()) for r in three])
        mn = np.array([min(r['off'].values()) for r in three])
        print('')
        print('【4】三档官谱曲目 n=%d：社区定数 vs 官谱最高/最低档' % len(three))
        print('  vs 官谱 IN 档: ρ=%+.3f   vs EZ 档: ρ=%+.3f'
              % (spearmanr(hh, mx).correlation, spearmanr(hh, mn).correlation))

    # 输出样例
    print('')
    print('【5】样例（社区谱 / 官谱各档 / 偏差）')
    for r in sorted(match, key=lambda x: abs(x['dev']))[:8]:
        lv = ' '.join('%s=%.1f' % (k, v) for k, v in sorted(r['off'].items()))
        print('  %-28s 社区 %5.1f  | 官谱 %s  | 偏差 %+.1f'
              % (str(r['name'])[:28], r['h'], lv, r['dev']))
    return 0


if __name__ == '__main__':
    sys.exit(main())
