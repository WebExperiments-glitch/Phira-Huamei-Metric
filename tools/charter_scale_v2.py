#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
charter_scale_v2 —— 用官谱标准锚定，算每个谱师的尺子

为什么 v1 失败（必须记下来）
----------------------------
MFRM 的 ALS 要求同一 item 被多个 rater 评：
  y_ij = d_i + s_j
但 Phira 里**每张谱只有一个谱师**，d_i 会完全吸收 s_j → s 全为 0。
这是**不可识别**，不是代码 bug。

解法：用外部锚点固定 d_i
------------------------
  用我们刚做的「官方标准公式」（官谱 R²=0.943，ρ=0.974）估每张谱的 d_i
  ⇒ severity_j = mean(社区定数 − 官标)   over 该谱师的作品

这比前人的「k-NN 残差均值」更准：
  前人 d_i 来自 k-NN（社区谱 R²=0.33，噪声大）
  我们 d_i 来自官谱公式（R²=0.94，几乎无噪声）

判据（MFRM 文献）
----------------
  · separation index > 2.0 才算谱师间有真差异
  · split-half ρ > 0.5 才算 severity 稳定（前人在这条上失败）
  · infit/outfit MNSQ ∈ [0.5, 1.5] 才算该谱师打分自洽
"""
import io
import json
import os
import sys
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLONES = os.path.join(ROOT, 'tmp', 'official_clones.jsonl')
STD = os.path.join(ROOT, 'tmp', 'official_standard_v2.jsonl')
OUT = os.path.join(ROOT, 'tmp', 'charter_scales_v2.jsonl')


def main():
    try:
        from scipy.stats import spearmanr
    except ImportError:
        print('需要 scipy', file=sys.stderr)
        return 2

    # 官标估计（来自 official_standard_v2.py，已做适用性判断）
    std = {}
    for l in io.open(STD, encoding='utf-8'):
        r = json.loads(l)
        if r.get('applicable') and r.get('official_est') is not None:
            std[r['id']] = {'est': float(r['official_est']),
                            'declared': float(r['declared']),
                            'name': r.get('name') or ''}

    # 谱师
    clones = {}
    for l in io.open(CLONES, encoding='utf-8'):
        r = json.loads(l)
        clones[r['id']] = r.get('cls', '')

    # 从 community 取 charter
    charter = {}
    for l in io.open(os.path.join(ROOT, 'data', 'community.jsonl'), encoding='utf-8'):
        try:
            d = json.loads(l)
        except json.JSONDecodeError:
            continue
        cid = str(d.get('id') or '')
        if cid in std:
            charter[cid] = str(d.get('charter') or '_none')

    rows = []
    for cid, v in std.items():
        ch = charter.get(cid, '_none')
        if not ch or ch == '_none':
            continue
        # 排除已标注的复刻谱（它们是官谱影子，不是独立判断）
        if cid in clones and clones[cid].startswith(('A', 'B')):
            continue
        rows.append({'id': cid, 'ch': ch, 'h': v['declared'],
                     'off': v['est'], 'dev': v['declared'] - v['est']})

    by = defaultdict(list)
    for r in rows:
        by[r['ch']].append(r)
    counts = {c: len(v) for c, v in by.items()}
    print('可用谱 %d（有官标 + 非复刻）· 谱师 %d' % (len(rows), len(by)))
    print('谱师作品数：中位 %d，≥2 有 %d 人，≥5 有 %d 人'
          % (int(np.median(list(counts.values()))),
             sum(v >= 2 for v in counts.values()),
             sum(v >= 5 for v in counts.values())))

    # ── severity = mean(定数 − 官标) ──
    sev = {}
    for c, rs in by.items():
        if len(rs) >= 2:
            sev[c] = float(np.mean([r['dev'] for r in rs]))

    vals = np.array(list(sev.values()))
    print('')
    print('【1】谱师 severity（定数 − 官标），n=%d' % len(vals))
    print('  中位 %+.2f | 均值 %+.2f | SD %.2f | 范围 %+.2f ~ %+.2f'
          % (np.median(vals), vals.mean(), vals.std(), vals.min(), vals.max()))

    # ── split-half 稳定性 ──
    print('')
    print('【2】split-half 稳定性（前人失败的地方）')
    for kmin in (2, 3, 5, 10):
        a, b = [], []
        for c, rs in by.items():
            if len(rs) < kmin:
                continue
            # 按 id 排序后交替分两半，避免时间聚集
            rs2 = sorted(rs, key=lambda x: x['id'])
            aa, bb = rs2[::2], rs2[1::2]
            if not aa or not bb:
                continue
            a.append(np.mean([r['dev'] for r in aa]))
            b.append(np.mean([r['dev'] for r in bb]))
        if len(a) >= 15:
            rho = spearmanr(a, b).correlation
            print('  作品≥%-2d n=%-4d ρ(A半,B半) = %+.4f  %s'
                  % (kmin, len(a), rho,
                     '稳定' if rho > 0.5 else '不稳定'))

    # ── separation index ──
    mse = []
    for c, rs in by.items():
        if len(rs) < 2:
            continue
        rs2 = sorted(rs, key=lambda x: x['id'])
        aa, bb = rs2[::2], rs2[1::2]
        if not aa or not bb:
            continue
        d = np.mean([r['dev'] for r in aa]) - np.mean([r['dev'] for r in bb])
        mse.append(d ** 2 / 2)
    err_var = np.mean(mse) if mse else np.nan
    obs_var = vals.var(ddof=1)
    sep = np.sqrt(max(obs_var - err_var, 0) / err_var) if err_var and err_var > 0 else np.nan
    print('')
    print('【3】separation index = %.3f（>2.0 才算谱师间有真差异）' % sep)
    print('  观测方差 %.3f / 误差方差 %.3f' % (obs_var, err_var))

    # ── fit: 每个谱师内部残差的离散度 ──
    fits = []
    for c, rs in by.items():
        if len(rs) < 3:
            continue
        dv = np.array([r['dev'] for r in rs])
        fits.append((dv.std(), c, len(rs)))
    fits.sort()
    print('')
    print('【4】谱师自洽度（内部残差 SD，越小越自洽）')
    print('  中位 %.2f | p10 %.2f | p90 %.2f' %
          (np.median([f[0] for f in fits]),
           np.quantile([f[0] for f in fits], .1),
           np.quantile([f[0] for f in fits], .9)))
    print('  最自洽：%s' % ', '.join('%s(%.2f)' % (c[:12], v) for v, c, n in fits[:3]))
    print('  最散：  %s' % ', '.join('%s(%.2f)' % (c[:12], v) for v, c, n in fits[-3:]))

    # ── 最严/最宽 ──
    print('')
    print('【5】谱师尺子（作品≥5，最严/最宽各 6 个）')
    dense = sorted([(v, c, counts[c]) for c, v in sev.items() if counts[c] >= 5])
    for tag, arr in [('最严（标得低）', dense[:6]),
                     ('最宽（标得高）', dense[-6:][::-1])]:
        print('  %s：' % tag)
        for v, c, n in arr:
            print('    %-26s n=%-3d severity %+.2f' % (c[:26], n, v))

    # ── 应用：去偏差后是否更接近官标 ──
    dev_raw = np.array([r['dev'] for r in rows])
    dev_corr = np.array([r['dev'] - sev.get(r['ch'], 0) for r in rows])
    multi = np.array([counts[r['ch']] >= 2 for r in rows])
    print('')
    print('【6】去谱师偏差后的效果（作品≥2 的谱 n=%d）' % multi.sum())
    print('  |偏差| 中位：原始 %.3f → 校正 %.3f'
          % (np.median(np.abs(dev_raw[multi])),
             np.median(np.abs(dev_corr[multi]))))
    print('  观测：改善 = %.3f' %
          (np.median(np.abs(dev_raw[multi])) - np.median(np.abs(dev_corr[multi]))))

    # 存盘
    with io.open(OUT, 'w', encoding='utf-8') as f:
        for c, v in sorted(sev.items(), key=lambda x: x[1]):
            rs = by[c]
            dv = np.array([r['dev'] for r in rs])
            f.write(json.dumps({'charter': c, 'n': len(rs),
                                'severity': round(v, 4),
                                'within_sd': round(float(dv.std()), 4)},
                               ensure_ascii=False) + '\n')
    print('')
    print('明细 → %s' % OUT)
    return 0


def out_of_sample_check():
    """严格样本外：用 A 半估 severity，应用到 B 半，看偏差是否真降。"""
    from scipy.stats import spearmanr as spr

    std = {}
    for l in io.open(STD, encoding='utf-8'):
        r = json.loads(l)
        if r.get('applicable') and r.get('official_est') is not None:
            std[r['id']] = float(r['declared']) - float(r['official_est'])

    clones = {}
    for l in io.open(CLONES, encoding='utf-8'):
        r = json.loads(l)
        clones[r['id']] = r.get('cls', '')

    ch = {}
    for l in io.open(os.path.join(ROOT, 'data', 'community.jsonl'), encoding='utf-8'):
        try:
            d = json.loads(l)
        except json.JSONDecodeError:
            continue
        cid = str(d.get('id') or '')
        if cid in std:
            ch[cid] = str(d.get('charter') or '_none')

    by = defaultdict(list)
    for cid, dev in std.items():
        c = ch.get(cid, '_none')
        if not c or c == '_none':
            continue
        if cid in clones and clones[cid].startswith(('A', 'B')):
            continue
        by[c].append((cid, dev))

    rng = np.random.default_rng(20261212)
    raws, corrs = [], []
    for c, rs in by.items():
        if len(rs) < 4:
            continue
        rs = sorted(rs)
        order = rng.permutation(len(rs))
        half = len(rs) // 2
        tr = [rs[i] for i in order[:half]]
        te = [rs[i] for i in order[half:]]
        sev_tr = np.mean([v for _, v in tr])
        raws += [v for _, v in te]
        corrs += [v - sev_tr for _, v in te]

    raws, corrs = np.asarray(raws), np.asarray(corrs)
    print('')
    print('【7】严格样本外（A半估severity → B半应用），n=%d' % len(raws))
    print('  |偏差| 中位：原始 %.3f → 校正 %.3f  (差 %+.3f)'
          % (np.median(np.abs(raws)), np.median(np.abs(corrs)),
             np.median(np.abs(raws)) - np.median(np.abs(corrs))))
    # 配对 bootstrap（硬约束 4）
    d = []
    for _ in range(4000):
        ix = rng.integers(0, len(raws), len(raws))
        d.append(np.median(np.abs(raws[ix])) - np.median(np.abs(corrs[ix])))
    d = np.asarray(d)
    lo, hi = np.quantile(d, [0.025, 0.975])
    print('  配对bootstrap Δ|偏差| %+.3f  95%%CI [%+.3f, %+.3f]  %s'
          % (d.mean(), lo, hi,
             '显著改善' if lo > 0 else ('显著变差' if hi < 0 else '无显著差异')))
    verdict = '校正有效' if lo > 0 else '无显著增益（与前人一致）'
    print('  verdict = %s' % verdict)


if __name__ == '__main__':
    sys.exit(main())
