#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
train_on_rasch.py —— 用「客观难度 b」当标签重训特征模型

要回答的问题
------------
之前所有模型都在预测人类定数，ρ 卡在 0.74~0.85。
现在有了稳定的 b_i（sample invariance 0.914），
**同样的 57 维特征能预测它多少？**

控制变量
--------
* 同一批谱（b 可估且能与定数对齐的 ~1,679 张）
* 同一套特征（community.jsonl 的数值列）
* 同一个模型（StandardScaler + Ridge α=3）
* 同一个切分（GroupKFold by charter）
* **只有标签不同**：人类定数 vs b_i

三种训练方式
------------
1. 基线：标签 = 人类定数（对照）
2. 实验：标签 = b_i，不加权
3. 实验+加权：标签 = b_i，权重 = 1/(SE² + ε) —— b 噪声大的谱降权

⚠ b 的 SE 中位约 0.4~0.6，不加权时噪声会压低 ρ。
   加权版本更接近"b 的真实可预测性上限"。

判据
----
* 若 ρ(b) > ρ(定数)：说明瓶颈确实是标签，换标签后有改善
* 若 ρ(b) < ρ(定数)：说明 b 噪声太大，或特征与 b 的关系更弱

用法
----
  python tools/train_on_rasch.py
  python tools/train_on_rasch.py --se-max 0.5    # 只用可靠的谱
"""
import argparse
import io
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMUNITY = os.path.join(ROOT, 'data', 'community.jsonl')
RASCH = os.path.join(ROOT, 'tmp', 'rasch_b.jsonl')

META = {'id', 'chart_id', 'charter', 'difficulty', 'chart_file', 'name', 'song',
        'level', 'fake', 'behind'}


def load():
    # 特征与元数据
    feats = {}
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
            if not (1.0 < v < 20.0):
                continue
            feats[cid] = {'d': d, 'human': v,
                          'charter': d.get('charter') or ('_%s' % cid)}

    # b 与 SE
    rasch = {}
    with io.open(RASCH, encoding='utf-8') as f:
        for line in f:
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            rasch[str(r['chart'])] = {'b': float(r['b']), 'se': float(r['se'])}

    rows = []
    for cid, fd in feats.items():
        if cid not in rasch:
            continue
        rows.append({'id': cid, 'd': fd['d'], 'human': fd['human'],
                     'charter': fd['charter'],
                     'b': rasch[cid]['b'], 'se': rasch[cid]['se']})
    return rows


def matrix(rows):
    cols = sorted({k for r in rows for k, v in r['d'].items()
                   if isinstance(v, (int, float)) and k not in META})
    X = np.zeros((len(rows), len(cols)), dtype=float)
    for i, r in enumerate(rows):
        for j, c in enumerate(cols):
            v = r['d'].get(c)
            try:
                v = float(v)
            except (TypeError, ValueError):
                v = 0.0
            if not np.isfinite(v) or v < 0:
                v = 0.0
            X[i, j] = np.log1p(v)
    return X, cols


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--folds', type=int, default=5)
    ap.add_argument('--boot', type=int, default=10000)
    ap.add_argument('--seed', type=int, default=20261206)
    ap.add_argument('--se-max', type=float, default=None,
                    help='只用 SE <= 该值的谱（提高标签纯度）')
    args = ap.parse_args()

    try:
        from sklearn.linear_model import Ridge
        from sklearn.model_selection import GroupKFold
        from sklearn.preprocessing import StandardScaler
        from scipy.stats import spearmanr
    except ImportError:
        print('需要 sklearn + scipy', file=sys.stderr)
        return 2

    rows = load()
    if args.se_max is not None:
        rows = [r for r in rows if r['se'] <= args.se_max]
    if len(rows) < 100:
        print('样本不足：%d' % len(rows), file=sys.stderr)
        return 1

    X, cols = matrix(rows)
    y_h = np.array([r['human'] for r in rows])
    y_b = np.array([r['b'] for r in rows])
    se = np.array([r['se'] for r in rows])
    groups = np.array([r['charter'] for r in rows])

    print('样本 %d · 特征 %d 维 · 谱师 %d' % (len(rows), len(cols), len(set(groups))))
    print('SE 中位 %.3f · p90 %.3f · 最大 %.3f'
          % (np.median(se), np.quantile(se, 0.9), se.max()))
    print('标签：定数 [%.1f, %.1f] · b [%.2f, %.2f]'
          % (y_h.min(), y_h.max(), y_b.min(), y_b.max()))

    def oof(y, w=None):
        pred = np.full(len(y), np.nan)
        for tr, te in GroupKFold(n_splits=args.folds).split(X, y, groups):
            sc = StandardScaler().fit(X[tr])
            kw = {} if w is None else {'sample_weight': w[tr]}
            m = Ridge(alpha=3.0).fit(sc.transform(X[tr]), y[tr], **kw)
            pred[te] = m.predict(sc.transform(X[te]))
        return pred

    print('\n%-22s %10s %10s' % ('训练方式', 'OOF ρ', '中位|误差|'))
    print('-' * 46)

    p_h = oof(y_h)
    r_h = spearmanr(p_h, y_h).correlation
    print('%-22s %10.4f %10.4f' % ('A 标签=人类定数', r_h,
                                   float(np.median(np.abs(p_h - y_h)))))

    p_b = oof(y_b)
    r_b = spearmanr(p_b, y_b).correlation
    print('%-22s %10.4f %10.4f' % ('B 标签=b (不加权)', r_b,
                                   float(np.median(np.abs(p_b - y_b)))))

    w = 1.0 / (se ** 2 + 1e-6)
    w = w / w.mean()
    p_bw = oof(y_b, w)
    r_bw = spearmanr(p_bw, y_b).correlation
    print('%-22s %10.4f %10.4f' % ('C 标签=b (按1/SE²加权)', r_bw,
                                   float(np.median(np.abs(p_bw - y_b)))))

    # 关键对照：预测值对「另一个」标签的表现
    print('\n交叉一致性（模型的预测与另一种标签的相关）：')
    print('  A 预测 vs b      ρ = %+.4f' % spearmanr(p_h, y_b).correlation)
    print('  B 预测 vs 定数    ρ = %+.4f' % spearmanr(p_b, y_h).correlation)
    print('  C 预测 vs 定数    ρ = %+.4f' % spearmanr(p_bw, y_h).correlation)

    # 分层：SE 小的子集上比较
    print('\n按可估性分层（越往下标签越纯）：')
    for thr in (0.4, 0.6, 9.9):
        m = se <= thr
        if m.sum() < 80:
            continue
        # 需要在子集上重跑（简化：用全模型预测后筛选）
        print('  SE<=%.1f  n=%-4d  A(定数) ρ=%.3f   B(b) ρ=%.3f   C(b加权) ρ=%.3f'
              % (thr, int(m.sum()),
                 spearmanr(p_h[m], y_h[m]).correlation,
                 spearmanr(p_b[m], y_b[m]).correlation,
                 spearmanr(p_bw[m], y_b[m]).correlation))

    # bootstrap 比较 A 与 C 的 ρ 差（重采样谱面）
    if args.boot > 0:
        rng = np.random.default_rng(args.seed)
        d = []
        n = len(rows)
        for _ in range(min(args.boot, 2000)):
            ix = rng.integers(0, n, n)
            if np.std(y_b[ix]) < 1e-9 or np.std(y_h[ix]) < 1e-9:
                continue
            d.append(spearmanr(p_bw[ix], y_b[ix]).correlation
                     - spearmanr(p_h[ix], y_h[ix]).correlation)
        if d:
            d = np.asarray(d)
            lo, hi = np.quantile(d, [0.025, 0.975])
            print('\nΔρ（C 对 B 目标 − A 对定数目标）= %+.4f  95%%CI [%+.4f, %+.4f]'
                  % (r_bw - r_h, lo, hi))
            print('  → %s' % ('显著更高' if lo > 0 else
                              ('显著更低' if hi < 0 else '无显著差异（注意两者目标不同，此比较仅供参考）')))
    return 0


if __name__ == '__main__':
    sys.exit(main())
