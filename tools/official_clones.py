#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
official_clones.py —— 标出「官谱复刻谱」，并区分两种复刻

为什么要分类
------------
`match_official.py` 发现 515 张社区谱能匹配到官谱曲目，其中 32% 的定数
**精确等于官谱某一档**（偏差 0.00）。

但「定数相同」有两种完全不同的情况，必须分开：

  A. **真复刻（影子）**：谱面本身也是官谱的拷贝 → 音符数也接近
     → 它不是独立样本，训练时必须剔除（否则同一首歌被算两遍）

  B. **借定数**：谱面是自己写的，只是把定数对着官谱某一档填
     → 它是独立样本，但它的定数不是独立判断（受官谱锚定）
     → 可以进训练，但要标注「定数受官谱影响」

判据
----
定数偏差 = 社区定数 − 最接近的官谱档位
音符比   = 社区音符数 / 官谱同档音符数

  |偏差| <= 0.05 且 音符比 in [0.8, 1.25]  → A 真复刻
  |偏差| <= 0.05 且 音符比 超出该范围      → B 借定数
  其他                                     → C 定数接近但不等（弱锚定）

输出
----
tmp/official_clones.jsonl   逐条记录
控制台打印分类统计与样例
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
OUT = os.path.join(ROOT, 'tmp', 'official_clones.jsonl')

STOP = re.compile(r'[\(\[（【].*?[\)\]）】]')


def norm(s):
    if not s:
        return ''
    s = str(s).lower()
    s = STOP.sub('', s)
    return re.sub(r'[^0-9a-z\u3040-\u30ff\u4e00-\u9fff]', '', s)


def main():
    off = defaultdict(dict)
    with io.open(OFFICIAL, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            key = norm(d.get('name'))
            if key:
                off[key][d.get('level')] = {
                    'diff': float(d['difficulty']),
                    'notes': float(d.get('notes_real') or 0),
                    'lines': float(d.get('lines') or 0),
                    'charter': d.get('charter') or '',
                }

    rows = []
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
            if key not in off:
                continue
            levels = off[key]
            # 最接近的档位
            lv_near = min(levels.items(), key=lambda kv: abs(kv[1]['diff'] - v))
            lv_name, meta = lv_near
            dev = v - meta['diff']
            n_comm = float(d.get('notes_real') or 0)
            n_off = meta['notes']
            ratio = n_comm / max(n_off, 1.0)
            if abs(dev) <= 0.05 and 0.8 <= ratio <= 1.25:
                cls = 'A 真复刻'
            elif abs(dev) <= 0.05:
                cls = 'B 借定数'
            elif abs(dev) <= 0.3:
                cls = 'C 弱锚定'
            else:
                cls = 'D 仅同名'
            rows.append({
                'id': str(d.get('id') or ''),
                'name': d.get('name'),
                'charter': d.get('charter') or '',
                'community_diff': v,
                'community_notes': n_comm,
                'official_level': lv_name,
                'official_diff': meta['diff'],
                'official_notes': n_off,
                'official_charter': meta['charter'],
                'dev': round(dev, 3),
                'note_ratio': round(ratio, 3),
                'cls': cls,
            })

    if not rows:
        print('无匹配', file=sys.stderr)
        return 1

    from collections import Counter
    cnt = Counter(r['cls'] for r in rows)
    print('匹配 %d 张' % len(rows))
    print('')
    print('%-14s %6s %8s' % ('分类', '张数', '占比'))
    for k in sorted(cnt):
        print('%-14s %6d %7.1f%%' % (k, cnt[k], 100 * cnt[k] / len(rows)))

    print('')
    print('判据：|偏差|<=0.05 且 音符比在 [0.8,1.25] → 真复刻')
    print('      |偏差|<=0.05 但音符比偏离 → 借定数（谱面自己写）')

    # A 类样例
    print('')
    print('【A 真复刻】样例（社区谱 / 官谱同档 / 音符比）')
    for r in [x for x in rows if x['cls'] == 'A 真复刻'][:8]:
        print('  %-26s %5.1f  官谱%2s %5.1f  音符 %4d→%4d (%.2f)'
              % (str(r['name'])[:26], r['community_diff'], r['official_level'],
                 r['official_diff'], r['community_notes'], r['official_notes'],
                 r['note_ratio']))

    print('')
    print('【B 借定数】样例（定数一样，音符完全不同）')
    for r in [x for x in rows if x['cls'] == 'B 借定数'][:8]:
        print('  %-26s %5.1f  官谱%2s %5.1f  音符 %4d vs %4d (%.2f)'
              % (str(r['name'])[:26], r['community_diff'], r['official_level'],
                 r['official_diff'], r['community_notes'], r['official_notes'],
                 r['note_ratio']))

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, 'w', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    print('')
    print('明细 → %s' % OUT)

    # 训练集护栏建议
    a = cnt.get('A 真复刻', 0)
    b = cnt.get('B 借定数', 0)
    print('')
    print('训练集处理建议：')
    print('  · A 真复刻 %d 张：**必须剔除**（同一首歌被算两遍，且它是官谱的拷贝）' % a)
    print('  · B 借定数 %d 张：保留，但标注「定数受官谱锚定」' % b)
    return 0


if __name__ == '__main__':
    sys.exit(main())
