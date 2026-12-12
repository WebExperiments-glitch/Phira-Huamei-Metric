#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
charter_8plus —— 只针对「作品数 ≥8」的谱师，验证个人尺子

为什么单独做
------------
上次分层发现：
  n=5~9   改善 +0.162 CI[+0.04,+0.30] ✓
  n=10~14 改善 -0.047 CI 跨 0（只有 14 个谱师，样本太少）
  n≥20    改善 +0.973 CI[+0.51,+1.44] ✓
中间段证据不足。用户要求「只看 ≥8 的谱师」，这里专门做。

池子：46 个谱师 / 581 张谱。

两种口径
--------
A. 留一（LOO）：用该谱师其余谱估 severity，预测这张
B. 独立 split-half：A 半估 severity → B 半应用（更严格）
C. 用全局 MixedLM 估的 BLUP（不是用该谱师自己的谱重估）→ 最严格

全部给配对 bootstrap 95%CI（硬约束 4）。

还要回答：哪些谱师的尺子最值得给？按 |severity| 排序看极端用户。
"""
import io
import json
import os
import sys
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STD = os.path.join(ROOT, 'tmp', 'official_standard_v2.jsonl')
CLONES = os.path.join(ROOT, 'tmp', 'official_clones.jsonl')
BLUP = os.path.join(ROOT, 'tmp', 'charter_severity_mixedlm.jsonl')
OUT = os.path.join(ROOT, 'tmp', 'charter_8plus.jsonl')

VAR_U = 1.7798
VAR_E = 4.7420
MIN_N = 8


def main():
    try:
        from scipy.stats import spearmanr
    except ImportError:
        print('需要 scipy', file=sys.stderr)
        return 2

    std = {}
    for l in io.open(STD, encoding='utf-8'):
        r = json.loads(l)
        if r.get('applicable') and r.get('official_est') is not None:
            std[r['id']] = {'dev': float(r['declared']) - float(r['official_est']),
                            'name': r.get('name') or ''}

    clones = {}
    for l in io.open(CLONES, encoding='utf-8'):
        r = json.loads(l)
        clones[r['id']] = r.get('cls', '')

    ch = {}
    for l in io.open(os.environ.get('PHM_COMMUNITY') or os.path.join(ROOT, 'data', 'community.jsonl'), encoding='utf-8'):
        try:
            d = json.loads(l)
        except json.JSONDecodeError:
            continue
        cid = str(d.get('id') or '')
        if cid in std:
            ch[cid] = str(d.get('charter') or '_none')

    by = defaultdict(list)
    for cid, v in std.items():
        c = ch.get(cid, '_none')
        if not c or c == '_none':
            continue
        if cid in clones and clones[cid].startswith(('A', 'B')):
            continue
        by[c].append((cid, v['dev'], v['name']))

    keep = {c: rs for c, rs in by.items() if len(rs) >= MIN_N}
    print('池子：%d 个谱师 / %d 张谱（作品数≥%d）'
          % (len(keep), sum(len(v) for v in keep.values()), MIN_N))
    sizes = [len(v) for v in keep.values()]
    print('作品数中位 %d / 最大 %d' % (int(np.median(sizes)), max(sizes)))

    # 全局 BLUP（MixedLM）
    blup = {}
    if os.path.exists(BLUP):
        for l in io.open(BLUP, encoding='utf-8'):
            r = json.loads(l)
            blup[r['charter']] = float(r['blup_severity'])
    print('有全局 BLUP 的谱师：%d' % sum(1 for c in keep if c in blup))

    def boot(raw, cor, tag):
        raw, cor = np.asarray(raw), np.asarray(cor)
        rng = np.random.default_rng(20261212)
        d = []
        for _ in range(5000):
            ix = rng.integers(0, len(raw), len(raw))
            d.append(np.median(np.abs(raw[ix])) - np.median(np.abs(cor[ix])))
        d = np.asarray(d)
        lo, hi = np.quantile(d, [0.025, 0.975])
        verdict = '显著改善 ✓' if lo > 0 else ('显著变差 ✗' if hi < 0 else '无显著差异 ~')
        print('  %-22s n=%-4d |偏差| %.3f→%.3f  Δ %+.3f CI[%+.3f,%+.3f] %s'
              % (tag, len(raw), np.median(np.abs(raw)), np.median(np.abs(cor)),
                 d.mean(), lo, hi, verdict))
        return d.mean(), lo, hi

    print('')
    print('【1】三种口径')

    # A. LOO
    rA, cA = [], []
    for c, rs in keep.items():
        for cid, dev, _ in rs:
            others = [v for k, v, _ in rs if k != cid]
            m = len(others)
            shrink = VAR_U / (VAR_U + VAR_E / m)
            sev = np.mean(others) * shrink
            rA.append(dev)
            cA.append(dev - sev)
    boot(rA, cA, 'A 留一(自己谱估)')

    # B. split-half
    rB, cB = [], []
    for c, rs in keep.items():
        rs2 = sorted(rs)
        order = np.random.default_rng(20261212).permutation(len(rs2))
        half = len(rs2) // 2
        tr = [rs2[i] for i in order[:half]]
        te = [rs2[i] for i in order[half:]]
        m = len(tr)
        shrink = VAR_U / (VAR_U + VAR_E / m)
        sev = np.mean([v for _, v, _ in tr]) * shrink
        for _, dev, _ in te:
            rB.append(dev)
            cB.append(dev - sev)
    boot(rB, cB, 'B split-half')

    # C. 全局 BLUP（最严格：谱师尺子由全库 MixedLM 估，不是临时重估）
    rC, cC = [], []
    for c, rs in keep.items():
        if c not in blup:
            continue
        for _, dev, _ in rs:
            rC.append(dev)
            cC.append(dev - blup[c])
    boot(rC, cC, 'C 全局BLUP')

    # 【2】按作品数再分层（在 ≥8 的池子里）
    print('')
    print('【2】≥8 池子内部再分层（留一口径）')
    for lo_n, hi_n, lab in [(8, 9, '8-9'), (10, 14, '10-14'), (15, 19, '15-19'), (20, 99, '20+')]:
        rr, cc = [], []
        for c, rs in keep.items():
            if not (lo_n <= len(rs) <= hi_n):
                continue
            for cid, dev, _ in rs:
                others = [v for k, v, _ in rs if k != cid]
                m = len(others)
                shrink = VAR_U / (VAR_U + VAR_E / m)
                rr.append(dev)
                cc.append(dev - np.mean(others) * shrink)
        if len(rr) >= 30:
            boot(rr, cc, '  作品数 ' + lab)

    # 【3】尺子最极端的谱师
    print('')
    print('【3】尺子最极端（全局 BLUP，作品≥8）')
    ranked = sorted([(blup[c], c, len(rs)) for c, rs in keep.items() if c in blup])
    for tag, arr in [('标得最低', ranked[:6]), ('标得最高', ranked[-6:][::-1])]:
        print('  %s：' % tag)
        for v, c, n in arr:
            print('    %-26s n=%-3d BLUP %+.2f' % (c[:26], n, v))

    # 【4】BLUP 与作品数的关系
    ok = [(len(rs), blup[c]) for c, rs in keep.items() if c in blup]
    if len(ok) >= 20:
        ns = np.array([x[0] for x in ok])
        ss = np.array([x[1] for x in ok])
        print('')
        print('【4】作品数 vs |BLUP| 的相关：ρ=%+.3f'
              % spearmanr(ns, np.abs(ss)).correlation)
        print('  （若为正，说明写得多的谱师偏移更大——可能是因为他们专攻极端谱型）')

    # 存盘
    with io.open(OUT, 'w', encoding='utf-8') as f:
        for c, rs in sorted(keep.items()):
            f.write(json.dumps({'charter': c, 'n': len(rs),
                                'blup': blup.get(c),
                                'mean_dev': round(float(np.mean([v for _, v, _ in rs])), 4),
                                'names': [n for _, _, n in rs[:3]]},
                               ensure_ascii=False) + '\n')
    print('')
    print('明细 → %s' % OUT)
    return 0


if __name__ == '__main__':
    sys.exit(main())
