#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
expand_manifest.py —— 找出「归档里有谱面、但 community 里没特征」的谱

发现
----
  data/crawl/charts.jsonl   13,916 张元数据（全量清单）
  data/charts-archive.tar.gz 11,771 张原始谱面
  data/community.jsonl       9,684 张有特征

⇒ 归档里有但没提特征 ≈ 2,087 张，其中 2,086 张有成绩
  补上后池子 +21.6%

输出
----
  tmp/expand-manifest.jsonl   待补谱的完整元数据（供 extract 使用）
"""
import io
import json
import os
import sys

import tarfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CRAWL = os.path.join(ROOT, 'data', 'crawl', 'charts.jsonl')
COMMUNITY = os.path.join(ROOT, 'data', 'community.jsonl')
ARCHIVE = os.path.join(ROOT, 'data', 'charts-archive.tar.gz')
OUT = os.path.join(ROOT, 'tmp', 'expand-manifest.jsonl')


def main():
    have = set()
    for l in io.open(COMMUNITY, encoding='utf-8'):
        try:
            have.add(str(json.loads(l).get('id')))
        except json.JSONDecodeError:
            continue
    print('community 有特征 %d 张' % len(have))

    meta = {}
    for l in io.open(CRAWL, encoding='utf-8'):
        try:
            d = json.loads(l)
        except json.JSONDecodeError:
            continue
        cid = str(d.get('id'))
        if cid:
            meta[cid] = d
    print('crawl 元数据 %d 张' % len(meta))

    arc = set()
    with tarfile.open(ARCHIVE, 'r:gz') as t:
        for m in t:
            p = m.name.split('/')
            if len(p) > 1 and p[1]:
                arc.add(p[1])
    print('归档谱面 %d 张' % len(arc))

    target = []
    for cid in arc:
        if cid in have:
            continue
        if cid not in meta:
            continue
        d = dict(meta[cid])
        v = d.get('difficulty')
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        if not (1.0 < v < 20.0):
            continue
        target.append(d)

    print('')
    print('可补谱面 %d 张（归档有 + 有元数据 + 定数在 (1,20)）' % len(target))
    missing_meta = len(arc - have - set(meta))
    print('归档有但无元数据（跳过）%d 张' % missing_meta)

    # 估算体积
    sizes = {}
    with tarfile.open(ARCHIVE, 'r:gz') as t:
        for m in t:
            p = m.name.split('/')
            if len(p) > 1 and p[1] in {str(x.get('id')) for x in target}:
                sizes[p[1]] = sizes.get(p[1], 0) + m.size
    total = sum(sizes.values())
    print('预计解压体积 %.2f GB' % (total / 1024 ** 3))

    # 谱师分布预览
    from collections import Counter
    ch = Counter(str(x.get('charter') or '') for x in target)
    print('')
    print('待补谱的谱师数 %d · 其中作品数≥5 的谱师 %d'
          % (len(ch), sum(1 for v in ch.values() if v >= 5)))
    print('补完后（与现有合并）多产谱师会增加')

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, 'w', encoding='utf-8') as f:
        for d in target:
            f.write(json.dumps(d, ensure_ascii=False) + '\n')
    print('')
    print('manifest → %s（%d 条）' % (OUT, len(target)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
