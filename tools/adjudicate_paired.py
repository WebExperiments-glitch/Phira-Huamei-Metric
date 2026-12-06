#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
adjudicate_paired.py —— 控制玩家后的判决（配对比较）

上一版的漏洞
------------
T 组（定数 10.0、NPS≥8）通关率只有 15.2%，H 组（定数 14.9）是 50.7%。
但打 10 分谱的人平均水平可能低于打 15 分谱的人 —— **玩家选择偏差**。

修法：只取**同时打过 T 组和 H 组**的玩家，分别算他在两组的通关率，配对比较。

同一批人、两组谱 → 任何差异都只能来自谱面本身，不是人的水平。

判据
----
  · T 组通关率 < H 组  → 定数 10 的这批谱确实比 15 分谱还难，定数错了
  · T 组通关率 ≈ H 组  → 两者难度相当，定数至少差 5 级，仍说明定数错
  · T 组通关率 > H 组  → 定数是对的，之前的差距来自玩家构成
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

PASS = 0.95


def main():
    try:
        from scipy.stats import wilcoxon
    except ImportError:
        print('需要 scipy', file=sys.stderr)
        return 2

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
            if 1.0 < v < 20.0:
                meta[cid] = {'h': v, 'nps': float(d.get('real_notes_per_second') or 0)}

    T = {c for c, m in meta.items() if m['nps'] >= 8 and m['h'] < 12}
    H = {c for c, m in meta.items() if 14.0 <= m['h'] < 15.5}
    L = {c for c, m in meta.items() if m['nps'] < 4 and m['h'] < 12}
    want = T | H | L
    print('T=%d  H=%d  L=%d' % (len(T), len(H), len(L)))

    # 收集 (player, group) -> [是否通关]
    by_pt = defaultdict(list)
    by_ph = defaultdict(list)
    by_pl = defaultdict(list)
    n = 0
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
            p = d.get('player')
            ok = 1.0 if float(a) >= PASS else 0.0
            if cid in T:
                by_pt[p].append(ok)
            elif cid in H:
                by_ph[p].append(ok)
            elif cid in L:
                by_pl[p].append(ok)
            n += 1
    print('扫描 %d 条' % n)

    def paired(da, db, na, nb, label):
        common = [p for p in da if p in db and len(da[p]) >= 3 and len(db[p]) >= 3]
        if len(common) < 30:
            print('%s：共同玩家不足（%d）' % (label, len(common)))
            return
        a = np.array([np.mean(da[p]) for p in common])
        b = np.array([np.mean(db[p]) for p in common])
        d = a - b
        try:
            stat, pval = wilcoxon(a, b)
        except ValueError:
            pval = float('nan')
        print('%s  共同玩家 %d' % (label, len(common)))
        print('   %s 通关率 %.3f  |  %s 通关率 %.3f  |  差 %+.3f（配对 Wilcoxon p=%.4f）'
              % (na, a.mean(), nb, b.mean(), d.mean(), pval))
        win = (d < 0).mean()
        print('   在 %s 上更难过关的玩家占比：%.0f%%' % (na, 100 * win))

    print('')
    paired(by_pt, by_ph, 'T(定数10 高密)', 'H(定数15)', '【1】T vs H（同一批人）')
    print('')
    paired(by_pl, by_ph, 'L(定数10 稀疏)', 'H(定数15)', '【2】L vs H（同一批人，作对照）')
    print('')
    paired(by_pt, by_pl, 'T(定数10 高密)', 'L(定数10 稀疏)', '【3】T vs L（同为定数10）')

    print('')
    print('读法：')
    print('  【1】若 T 与 H 通关率相近或 T 更低 → 定数 10 的这批谱实际难到 15 级')
    print('  【3】若 T 明显低于 L   → 同为「10 分」，高密那批确实更难')
    print('  两者都指向：定数没反映密度差异')
    return 0


if __name__ == '__main__':
    sys.exit(main())
