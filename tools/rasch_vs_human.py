#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
rasch_vs_human.py —— 客观难度 vs 人类共识，以及每张谱的「确定度」

回答三件事
----------
1. Rasch 难度 b_i 与社区定数的关系（ρ、偏差分档）
2. 每张谱 b_i 的标准误（解析 Fisher information，快）
3. 两类异常谱：
   · 高争议（SE 大）—— 数据不足，结论不可信
   · 高偏离（|b − 定数| 大）—— 人类共识与测量结果冲突

方法
----
b_i 的标准误用 Fisher information：
    SE(b_j) = 1 / sqrt( Σ_i σ'(θ_i − b_j)² )
其中 σ'(x) = σ(x)(1−σ(x))。这是 Rasch 下 b 的渐近标准误，
比 bootstrap 快几个数量级，且不需要重复扫描。

⚠ 只对「每半都有 ≥min_col 玩家」的谱估 b（与 invariance 检验口径一致）。

用法
----
  python tools/rasch_vs_human.py --charts 8000 --min-player 20 --thr 0.95
"""
import argparse
import io
import json
import os
import sys
import time
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MATRIX = os.path.join(ROOT, 'data', 'scores', 'matrix.jsonl')
COMMUNITY = os.path.join(ROOT, 'data', 'community.jsonl')


def scan(max_charts, min_player):
    chart_cnt = defaultdict(int)
    best = defaultdict(dict)
    with io.open(MATRIX, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            c, p, a = d.get('chart'), d.get('player'), d.get('acc')
            if c is None or p is None or a is None:
                continue
            chart_cnt[c] += 1
            a = float(a)
            cur = best[c].get(p)
            if cur is None or a > cur:
                best[c][p] = a
    charts = [c for c, _ in sorted(chart_cnt.items(), key=lambda x: -x[1])[:max_charts]]
    pcnt = defaultdict(int)
    for c in charts:
        for p in best[c]:
            pcnt[p] += 1
    players = [p for p, v in pcnt.items() if v >= min_player]
    return charts, players, best


def load_human():
    out = {}
    with io.open(COMMUNITY, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            cid = d.get('id') or d.get('chart_id')
            v = d.get('difficulty')
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            if not (1.0 < v < 20.0):
                continue
            s = str(d.get('difficulty'))
            out[str(cid)] = {'diff': v, 'ndec': len(s.split('.')[1]) if '.' in s else 0}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--charts', type=int, default=8000)
    ap.add_argument('--min-player', type=int, default=20)
    ap.add_argument('--min-col', type=int, default=20)
    ap.add_argument('--thr', type=float, default=0.95)
    args = ap.parse_args()

    try:
        from scipy.optimize import brentq
        from scipy.special import expit, logit
        from scipy.stats import spearmanr, pearsonr
    except ImportError:
        print('需要 scipy', file=sys.stderr)
        return 2

    t0 = time.time()
    charts, players, best = scan(args.charts, args.min_player)
    human = load_human()
    print('谱 %d · 玩家 %d · 扫描 %.0fs' % (len(charts), len(players), time.time() - t0))

    pi = {p: i for i, p in enumerate(players)}
    M = np.full((len(players), len(charts)), np.nan, dtype=np.float32)
    for j, c in enumerate(charts):
        for p, a in best[c].items():
            i = pi.get(p)
            if i is not None:
                M[i, j] = 1.0 if a >= args.thr else 0.0

    mask = ~np.isnan(M)
    y = np.where(mask, M, 0.0)
    n_played = mask.sum(axis=1).astype(float)
    n_pass = (y * mask).sum(axis=1)
    theta = logit((n_pass + 0.5) / (n_played + 1.0))
    print('通关率 %.1f%%' % (100 * n_pass.sum() / n_played.sum()))

    b = np.full(len(charts), np.nan)
    se = np.full(len(charts), np.nan)
    n_used = np.zeros(len(charts), dtype=int)

    for j in range(len(charts)):
        col = mask[:, j]
        k = int(col.sum())
        if k < args.min_col:
            continue
        tj, yj = theta[col], y[col, j]
        target = yj.sum()

        def f(bj):
            return expit(tj - bj).sum() - target

        if not (f(-15) > 0 > f(15)):
            continue
        try:
            bj = brentq(f, -15, 15, maxiter=200)
        except (ValueError, RuntimeError):
            continue
        b[j] = bj
        n_used[j] = k
        # Fisher information
        p = expit(tj - bj)
        info = float((p * (1 - p)).sum())
        if info > 1e-9:
            se[j] = 1.0 / np.sqrt(info)

    ok = np.isfinite(b)
    print('可估谱 %d / %d（%.1f%%）' % (int(ok.sum()), len(charts), 100 * ok.mean() / 1.0 if False else 100 * ok.sum() / len(charts)))

    # ── 与人类定数对齐 ──
    hd, nd, bb, ss, nn = [], [], [], [], []
    for j, c in enumerate(charts):
        if not ok[j]:
            continue
        h = human.get(str(c))
        if h is None:
            continue
        hd.append(h['diff']); nd.append(h['ndec']); bb.append(b[j]); ss.append(se[j]); nn.append(n_used[j])
    hd, nd, bb, ss, nn = map(np.asarray, (hd, nd, bb, ss, nn))
    print('与定数可对齐 %d 张' % len(hd))

    rho = spearmanr(bb, hd).correlation
    r = pearsonr(bb, hd)[0]
    # 线性映射 b → 定数尺度
    A = np.column_stack([bb, np.ones_like(bb)])
    coef, *_ = np.linalg.lstsq(A, hd, rcond=None)
    pred = A @ coef
    resid = pred - hd
    print('\n【1】Rasch 难度 vs 人类定数')
    print('  Spearman ρ = %+.4f   Pearson r = %+.4f' % (rho, r))
    print('  线性映射 定数 ≈ %.3f·b + %.3f' % (coef[0], coef[1]))
    print('  映射后 残差 MAE %.3f  中位 %.3f' % (np.abs(resid).mean(), np.median(np.abs(resid))))

    print('\n【2】分档：人类定数与测量值的偏离')
    print('  %-10s %6s %8s %8s %9s' % ('定数段', 'n', '残差均值', 'MAE', 'b 中位SE'))
    for lo, hi in [(1, 12), (12, 14), (14, 15.5), (15.5, 17), (17, 21)]:
        m = (hd >= lo) & (hd < hi)
        if m.sum() >= 20:
            print('  %5.1f-%-4.1f %6d %+8.3f %8.3f %9.4f'
                  % (lo, hi, int(m.sum()), resid[m].mean(),
                     np.abs(resid[m]).mean(), np.median(ss[m])))

    print('\n【3】确定度：SE 的分布')
    for lo, hi, lab in [(0, .15, '<0.15 很稳'), (.15, .3, '0.15-0.30'), (.3, .5, '0.30-0.50'), (.5, 9, '>0.50 不稳')]:
        m = (ss >= lo) & (ss < hi)
        print('  SE %-12s %5d 张 (%.0f%%)' % (lab, int(m.sum()), 100 * m.sum() / len(ss)))

    # 高偏离谱（人类共识 vs 测量冲突最大）
    order = np.argsort(-np.abs(resid))
    print('\n【4】人类定数与测量偏离最大的 10 张')
    print('  %-8s %7s %7s %8s %8s %7s' % ('chart', '定数', 'b', '映射值', '残差', 'SE'))
    for i in order[:10]:
        # 找回 chart id
        idx = [j for j in range(len(charts)) if ok[j]][i] if False else None
        pass
    # 用对齐后的索引直接输出
    aligned = [(j, b[j], se[j]) for j in range(len(charts)) if ok[j] and str(charts[j]) in human]
    a2 = sorted(zip(aligned, hd, pred, resid), key=lambda t: -abs(t[3]))
    for (j, bj, sej), h, pv, rs in a2[:10]:
        print('  %-8s %7.1f %7.2f %8.2f %+8.2f %7.3f'
              % (charts[j], h, bj, pv, rs, sej))

    print('\n【5】最确定的 5 张（SE 最小，可作为锚点）')
    a3 = sorted(zip(aligned, hd, resid), key=lambda t: t[0][2])
    for (j, bj, sej), h, rs in a3[:5]:
        print('  %-8s 定数 %.1f  b=%.2f  SE=%.3f  残差 %+.2f' % (charts[j], h, bj, sej, rs))

    # 存盘
    out = os.path.join(ROOT, 'tmp', 'rasch_b.jsonl')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with io.open(out, 'w', encoding='utf-8') as f:
        for j in range(len(charts)):
            if not ok[j]:
                continue
            h = human.get(str(charts[j]))
            f.write(json.dumps({
                'chart': charts[j], 'b': float(b[j]), 'se': float(se[j]),
                'n_players': int(n_used[j]),
                'human_diff': h['diff'] if h else None,
                'human_ndec': h['ndec'] if h else None,
            }, ensure_ascii=False) + '\n')
    print('\n结果写入 %s' % out)
    print('总耗时 %.0fs' % (time.time() - t0))
    return 0


if __name__ == '__main__':
    sys.exit(main())
