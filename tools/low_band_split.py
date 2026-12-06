#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
low_band_split.py —— 低难段偏离的子集结构

上一步发现：低难段（定数<12）的偏离不均匀
  稀疏（NPS<4）且定数<12：n=198，差异 −1.33
  其余低难谱：偏离更大

本脚本把低难段按 NPS 拆开，定位偏离真正集中在哪一类。

如果偏离集中在「NPS 高但定数低」的谱上，说明：
  这些谱实际不简单（密度不低），是**定数标低了** —— 即锚定效应的残留。
  那么 behavior 不是「测错了」，而是「发现了定数的错」。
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
                         'nn': float(d.get('notes_real') or 0)})
    if len(rows) < 200:
        print('样本不足', file=sys.stderr)
        return 1

    b = np.array([r['b'] for r in rows])
    h = np.array([r['h'] for r in rows])
    nps = np.array([r['nps'] for r in rows])
    dur = np.array([r['dur'] for r in rows])
    nn = np.array([r['nn'] for r in rows])

    order = np.argsort(np.argsort(b))
    aligned = np.sort(h)[np.clip((order / len(b) * len(h)).astype(int), 0, len(h) - 1)]
    res = h - aligned

    print('低难段（定数<12，n=%d）按 NPS 拆开：' % int((h < 12).sum()))
    print('  %-18s %6s %10s %11s %10s' % ('子集', '谱数', '定数中位', 'behavior', '差异'))
    for m, lab in [((h < 12) & (nps < 4), '稀疏 NPS<4'),
                   ((h < 12) & (nps >= 4) & (nps < 8), '中密 4-8'),
                   ((h < 12) & (nps >= 8), '高密 NPS>=8')]:
        if m.sum() >= 15:
            print('  %-18s %6d %10.1f %11.1f %+10.2f'
                  % (lab, int(m.sum()), np.median(h[m]), np.median(b[m]), res[m].mean()))

    print('')
    m = (nps >= 8) & (h < 12)
    print('高密但定数低（NPS>=8 且定数<12）：')
    print('  n=%d  behavior 中位 %.1f  定数中位 %.1f  behavior−定数 中位 %+.1f'
          % (int(m.sum()), np.median(b[m]), np.median(h[m]),
             np.median(b[m] - h[m])))
    print('  时长中位 %.0fs · 音符数中位 %d' % (np.median(dur[m]), np.median(nn[m])))

    m2 = (nps >= 8) & (h >= 14)
    print('')
    print('对照：高密且高定数（NPS>=8 且定数>=14）：')
    print('  n=%d  behavior 中位 %.1f  定数中位 %.1f  behavior−定数 中位 %+.1f'
          % (int(m2.sum()), np.median(b[m2]), np.median(h[m2]),
             np.median(b[m2] - h[m2])))

    print('')
    print('读法：')
    print('  若「高密但定数低」的 behavior−定数 明显为正，说明这些谱被定数低估；')
    print('  那么低难段的偏离不是测量错误，而是定数本身有问题（锚定效应残留）。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
