#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
charter_scale.py —— 给每个谱师算一把尺子（MFRM 思路）

论文依据
--------
Many-Facet Rasch Model (Linacre 1989) 用于主观评分：
  ln(P(n,i,j,k)/P(n,i,j,k-1)) = B_n − D_i − C_j − F_k
  B=被评对象水平  D=项目难度  C=评委宽严  F=评分档位阈值

映射到 Phira：
  谱师 j 给谱面 i 标了定数 y_ij
  ⇒ y_ij = 真实难度_i + 谱师宽严_j + 误差

**与前人「谱师先验」的区别**
----------------------------
前人：用谱师历史**残差均值**修正 k-NN 的预测 → 失败（0.456→0.477）
本脚本：**同时估「谱面真实难度」和「谱师宽严」**，用 alternating least squares，
       并且新增两个 MFRM 判据：
         · separation index > 2.0 才算谱师间有真差异
         · 每个谱师的 fit (infit/outfit MNSQ) ∈ [0.5,1.5] 才算自洽

关键：这也给出「去谱师偏差后的真实难度」，可以直接对照官谱标准。

判据（全部要过才算成功）
------------------------
1. 谱师宽严估计的**样本外稳定性**：同一谱师分两半，两半估出的 severity 相关 > 0.5
   （前人失败的地方，这里用 ALS 而不是残差均值，看能否救回来）
2. separation index > 2.0
3. 去偏差后的难度与官谱标准的相关 ≥ 原始定数

⚠ 58% 的谱是单例谱师，根本估不出 severity —— 必须分层报告。
"""
import io
import json
import os
import sys
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMUNITY = os.path.join(ROOT, 'data', 'community.jsonl')
OFFICIAL = os.path.join(ROOT, 'data', 'official.jsonl')

MIN_N = 2   # 至少 2 张谱才有 severity 可言


def main():
    try:
        from scipy.stats import spearmanr
    except ImportError:
        print('需要 scipy', file=sys.stderr)
        return 2

    rows = []
    with io.open(COMMUNITY, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            ch = str(d.get('charter') or '')
            try:
                v = float(d.get('difficulty'))
            except (TypeError, ValueError):
                continue
            if ch and ch != '_none' and 1.0 < v < 20.0:
                rows.append({'id': str(d.get('id') or ''), 'h': v,
                             'ch': ch, 'd': d})

    y = np.array([r['h'] for r in rows])
    charts = [r['id'] for r in rows]
    chs = [r['ch'] for r in rows]
    print('谱 %d · 谱师 %d' % (len(rows), len(set(chs))))

    # 索引
    ci = {c: i for i, c in enumerate(charts)}
    u_ch = sorted(set(chs))
    ji = {c: j for j, c in enumerate(u_ch)}
    I = np.array([ci[c] for c in charts])
    J = np.array([ji[c] for c in chs])
    nI, nJ = len(charts), len(u_ch)
    counts = np.bincount(J, minlength=nJ)
    print('谱师作品数：中位 %d，最大 %d，≥%d 的有 %d 人'
          % (int(np.median(counts)), counts.max(), MIN_N,
             int((counts >= MIN_N).sum())))

    # ── ALS 拟合：y_ij = d_i + s_j （中心化约束 mean(s)=0）──
    d = y.copy()          # 谱面「真实难度」初值
    s = np.zeros(nJ)      # 谱师宽严
    for it in range(60):
        # 更新 s_j = mean(y_ij − d_i)，只对该谱师的谱
        for j in range(nJ):
            m = J == j
            s[j] = np.mean(y[m] - d[m])
        s -= s[counts >= MIN_N].mean() if (counts >= MIN_N).any() else s.mean()
        # 更新 d_i = mean(y_ij − s_j)（每谱只有 1 个观测，直接解析）
        d = y - s[J]
        if it > 0 and np.max(np.abs(d - d_prev)) < 1e-7:
            break
        d_prev = d.copy()

    resid = y - (d[J] + s[J])
    print('')
    print('【1】拟合结果（全样本 ALS）')
    print('  残差 SD = %.3f（原始定数 SD %.3f）' % (resid.std(), y.std()))
    multi = counts >= MIN_N
    if multi.any():
        print('  谱师 severity 范围 %.2f ~ %.2f  SD %.3f'
              % (s[multi].min(), s[multi].max(), s[multi].std()))

        # separation index（MFRM）：真方差 / (真方差 + 误差方差)
        obs_var = s[multi].var(ddof=1)
        # 用 split-half 估误差方差
        se2 = []
        for j in np.where(multi)[0]:
            idx = np.where(J == j)[0]
            if len(idx) < 2:
                continue
            a, b = idx[::2], idx[1::2]
            se2.append((np.mean(y[a] - d[a]) - np.mean(y[b] - d[b])) ** 2 / 2)
        err_var = np.mean(se2) if se2 else np.nan
        sep = np.sqrt(max(obs_var - err_var, 0) / err_var) if err_var and err_var > 0 else np.nan
        print('  separation index = %.3f  (>2.0 才算谱师间有真差异)' % sep)

    # ── 判据 1：谱师 severity 的样本外稳定性 ──
    print('')
    print('【2】谱师 severity 稳定性（每人分两半，独立估，看相关）')
    for kmin in (2, 3, 5):
        sa, sb = [], []
        for j in np.where(counts >= kmin)[0]:
            idx = np.where(J == j)[0]
            if len(idx) < kmin:
                continue
            a, b = idx[::2], idx[1::2]
            if len(a) < 1 or len(b) < 1:
                continue
            sa.append(np.mean(y[a] - d[a]))
            sb.append(np.mean(y[b] - d[b]))
        if len(sa) >= 20:
            rho = spearmanr(sa, sb).correlation
            print('  作品数≥%d：n=%d  ρ(A半, B半) = %+.4f  %s'
                  % (kmin, len(sa), rho,
                     '稳定' if rho > 0.5 else '不稳定（与前人失败一致）'))

    # ── 谱师尺子明细 ──
    print('')
    print('【3】谱师尺子（作品≥5，最严/最宽的 10 个）')
    dense = np.where(counts >= 5)[0]
    if len(dense):
        order = dense[np.argsort(s[dense])]
        for tag, idxs in [('最严（标得低）', order[:5]),
                          ('最宽（标得高）', order[-5:][::-1])]:
            print('  %s：' % tag)
            for j in idxs:
                print('    %-24s n=%-3d severity %+.2f'
                      % (u_ch[j][:24], counts[j], s[j]))

    # ── 对照官谱标准 ──
    off = {}
    for line in io.open(OFFICIAL, encoding='utf-8'):
        r = json.loads(line)
        key = str(r.get('name') or '').lower().strip()
        off.setdefault(key, []).append(float(r['difficulty']))
    matched = []
    for r in rows:
        k = str(r['d'].get('name') or '').lower().strip()
        if k in off:
            matched.append((r['h'], d[J[ci[r['id']]]], np.mean(off[k])))
    if len(matched) >= 30:
        h = np.array([m[0] for m in matched])
        dd = np.array([m[1] for m in matched])
        o = np.array([m[2] for m in matched])
        print('')
        print('【4】对照官谱标准（同名谱 n=%d）' % len(matched))
        print('  ρ(原始定数, 官谱) = %+.4f' % spearmanr(h, o).correlation)
        print('  ρ(去谱师偏差后, 官谱) = %+.4f' % spearmanr(dd, o).correlation)
        print('  |偏差| 中位：原始 %.2f → 校正后 %.2f'
              % (np.median(np.abs(h - o)), np.median(np.abs(dd - o))))

    # 存盘
    out = os.path.join(ROOT, 'tmp', 'charter_scales.jsonl')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with io.open(out, 'w', encoding='utf-8') as f:
        for j, c in enumerate(u_ch):
            f.write(json.dumps({'charter': c, 'n': int(counts[j]),
                                'severity': round(float(s[j]), 4)},
                               ensure_ascii=False) + '\n')
    print('')
    print('明细 → %s' % out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
