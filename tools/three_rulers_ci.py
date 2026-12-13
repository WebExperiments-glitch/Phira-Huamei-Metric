#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
three_rulers_ci —— 给「三把尺子」终裁补配对 bootstrap CI

背景（2026-12-12 的疏漏）
--------------------------
昨天给出「社区定数排序比真官标更接近玩家实际（0.768 vs 0.669）」，
但**只有点估计，没有 CI**。按项目硬约束 4，这不构成结论。

三套口径（必须分开说，不能混）
------------------------------
  A 真官标 × 社区 × 行为   —— 仅复刻谱（234 张），真官标，**最公平**
  B 模型估 × 社区 × 行为   —— 全库 7,716 张，官标侧是模型输出，有模型误差
  C 排除抄写后            —— |社区−真官标| ≥ 0.06

判据
----
  配对 bootstrap（同一批谱重抽样 5,000 次）Δρ = ρ(社区,行为) − ρ(官标,行为)
  CI 跨 0 → 写「无显著差异」，不许写「社区更准」
  CI 不跨 0 → 才能说社区排序显著更贴近行为
"""
import io
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BEHAVIOR = os.path.join(ROOT, 'data', 'scores', 'chart_difficulty_behavior.json')
V2 = os.path.join(ROOT, 'tmp', 'invert_errors_v2.jsonl')
STD = os.path.join(ROOT, 'tmp', 'official_standard_v2.jsonl')
SEED = 20261213


def boot_delta_rho(x, y, z, n_boot=5000, seed=SEED):
    """Δρ = ρ(x,z) − ρ(y,z)，配对重抽样。"""
    from scipy.stats import spearmanr
    rng = np.random.default_rng(seed)
    d = []
    n = len(x)
    for _ in range(n_boot):
        ix = rng.integers(0, n, n)
        try:
            r1 = spearmanr(x[ix], z[ix]).correlation
            r2 = spearmanr(y[ix], z[ix]).correlation
        except ValueError:
            continue
        if np.isfinite(r1) and np.isfinite(r2):
            d.append(r1 - r2)
    d = np.asarray(d)
    return d.mean(), np.quantile(d, 0.025), np.quantile(d, 0.975), len(d)


def main():
    try:
        from scipy.stats import spearmanr
    except ImportError:
        print('需要 scipy', file=sys.stderr)
        return 2

    bh = json.load(io.open(BEHAVIOR, encoding='utf-8'))['scaled']

    # ── A：复刻谱（真官标） ──
    rowsA = []
    for l in io.open(V2, encoding='utf-8'):
        r = json.loads(l)
        cid = str(r['id'])
        if cid in bh:
            rowsA.append((r['truth'], r['declared'], bh[cid]))
    A = np.asarray(rowsA)
    print('【A】复刻谱（真官标）n=%d' % len(A))
    t, dcl, beh = A[:, 0], A[:, 1], A[:, 2]
    r_off = spearmanr(t, beh).correlation
    r_com = spearmanr(dcl, beh).correlation
    print('  ρ(真官标, 行为) = %+.4f' % r_off)
    print('  ρ(社区定数, 行为) = %+.4f' % r_com)
    print('  Δρ = %+.4f' % (r_com - r_off))
    m, lo, hi, nb = boot_delta_rho(dcl, t, beh)
    print('  配对 bootstrap: Δρ 均值 %+.4f  CI[%+.4f, %+.4f]  (有效 %d 次)'
          % (m, lo, hi, nb))
    print('  判定: %s' % ('社区显著更贴近行为 ✓' if lo > 0 else
                        ('社区显著更差 ✗' if hi < 0 else '无显著差异 ~')))
    print()

    # ── A2：排除抄写 ──
    gap = np.abs(dcl - t)
    for tag, mask in [('排除 |差|>=0.06', gap >= 0.06), ('排除 |差|>=0.5', gap >= 0.5)]:
        if mask.sum() < 40:
            continue
        tt, dd, bb = t[mask], dcl[mask], beh[mask]
        r1 = spearmanr(tt, bb).correlation
        r2 = spearmanr(dd, bb).correlation
        m2, lo2, hi2, _ = boot_delta_rho(dd, tt, bb)
        print('  [%s] n=%d  ρ官标 %+.4f · ρ社区 %+.4f · Δ %+.4f CI[%+.4f,%+.4f] %s'
              % (tag, mask.sum(), r1, r2, r2 - r1, lo2, hi2,
                 '显著' if lo2 > 0 else ('更差' if hi2 < 0 else '不显著')))
    print()

    # ── B：全库（官标侧是模型输出，有模型误差，只能作参考） ──
    rowsB = []
    for l in io.open(STD, encoding='utf-8'):
        r = json.loads(l)
        cid = str(r.get('id'))
        if r.get('applicable') and r.get('official_est') is not None and cid in bh:
            rowsB.append((float(r['official_est']), float(r['declared']), bh[cid]))
    B = np.asarray(rowsB)
    o, dd, bb = B[:, 0], B[:, 1], B[:, 2]
    r1 = spearmanr(o, bb).correlation
    r2 = spearmanr(dd, bb).correlation
    m3, lo3, hi3, _ = boot_delta_rho(dd, o, bb)
    print('【B】全库（官标侧=模型输出，n=%d）' % len(B))
    print('  ρ(模型估, 行为) %+.4f · ρ(社区, 行为) %+.4f · Δ %+.4f CI[%+.4f,%+.4f]'
          % (r1, r2, r2 - r1, lo3, hi3))
    print('  ⚠ 口径注意：官标侧是 4 项公式+GBR 的输出，含模型误差，')
    print('    这一组只能说明「模型 vs 社区」，不能替代 A 组的「真官标 vs 社区」。')
    print()

    # ── 三把尺子的中位/量程（同批谱，避免口径混淆） ──
    print('【C】三把尺子在 A 组同一批谱上的刻度')
    from scipy.stats import spearmanr as spr
    for name, v in [('真官标', t), ('社区定数', dcl), ('行为难度', beh)]:
        q = np.quantile(v, [0.05, 0.5, 0.95])
        print('  %-6s 中位 %.2f  p5 %.2f  p95 %.2f  跨度 %.2f'
              % (name, q[1], q[0], q[2], q[2] - q[0]))
    return 0


if __name__ == '__main__':
    sys.exit(main())
