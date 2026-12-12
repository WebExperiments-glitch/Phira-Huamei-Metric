#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
unpack_expand.py —— 从归档里解出待补的谱面

遍历 tar.gz 一次，只解出 manifest 里的 id 到 data/charts/{id}/。
不整包解压（36GB），只解需要的（约 2.5GB）。
"""
import io
import json
import os
import sys

import tarfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARCHIVE = os.path.join(ROOT, 'data', 'charts-archive.tar.gz')
MANIFEST = os.path.join(ROOT, 'tmp', 'expand-manifest.jsonl')
DEST = os.path.join(ROOT, 'data', 'charts')


def main():
    want = set()
    for l in io.open(MANIFEST, encoding='utf-8'):
        want.add(str(json.loads(l).get('id')))
    print('目标 %d 张 → %s' % (len(want), DEST))
    os.makedirs(DEST, exist_ok=True)

    got = 0
    written = 0
    with tarfile.open(ARCHIVE, 'r:gz') as t:
        for m in t:
            parts = m.name.split('/')
            if len(parts) < 3:
                continue
            cid, fname = parts[1], parts[2]
            if cid not in want:
                continue
            if fname not in ('chart.json', 'info.yml'):
                continue
            outdir = os.path.join(DEST, cid)
            os.makedirs(outdir, exist_ok=True)
            f = t.extractfile(m)
            if f is None:
                continue
            data = f.read()
            with open(os.path.join(outdir, fname), 'wb') as o:
                o.write(data)
            written += len(data)
            if fname == 'chart.json':
                got += 1
            if got % 300 == 0:
                print('  [%d/%d] %.2f GB' % (got, len(want), written / 1024 ** 3))

    print('')
    print('解出 %d / %d 张，共 %.2f GB' % (got, len(want), written / 1024 ** 3))
    missing = want - set(os.listdir(DEST))
    if missing:
        print('缺失 %d 张（归档里没有该 id）' % len(missing))
        print('样例:', sorted(missing)[:5])
    return 0


if __name__ == '__main__':
    sys.exit(main())
