#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
invert_errors —— 把三层误差剪掉，能否还原精确值？

用户假设（第七层）
------------------
既然压缩、台阶、谱师偏移都量出来了，能不能逐个剪掉，反推出真实难度？

文献给的预警
------------
量化不可逆（信息永久丢失）；更致命的是**逆变换放大噪声**：
  压缩系数 1+b = 0.347 → 逆压缩放大 2.88 倍
  社区定数噪声 SD 2.18 → 逆推后 6.27 级
  档位量化损失只有 0.4 级（远小于放大）
⇒ 理论上逆推会**更差**，不是更好。

但要实测，因为数据可能有意料之外的东西。

实验设计（干净版）
------------------
样本：**同名匹配谱**（同时有 ① 官标真值 ② 社区定数 ③ 谱面特征）
  · 真值 = 该曲最接近档的官标
  · 严格按歌留一（GroupKFold by song），同曲多版本不跨折

五条路径
--------
  A 直接用社区定数
  B 去谱师 BLUP 偏移
  C B + 逆压缩（off = (declared−a)/(1+b)）
  D C + 台阶反演（按社区档位 → 该档官标中位）
  E **官标模型**（谱面特征，我们的 0.712 基线）← 真正的竞争者
  F 融合：E + D（ridge，看社区定数有无增量）

判据
----
  如果 F 显著优于 E → 社区定数里有官标模型没有的信息（假设成立）
  如果 F ≈ E 或更差 → 逆推无效（理论预测成立）
"""
import io
import json
import os
import sys
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OFFICIAL = os.path.join(ROOT, 'data', 'official.jsonl')
COMMUNITY = os.path.join(ROOT, 'data', 'community.jsonl')
BLUP = os.path.join(ROOT, 'tmp', 'charter_severity_mixedlm.jsonl')
OUT = os.path.join(ROOT, 'tmp', 'invert_errors.jsonl')

FEATS = ['nps', 'strain_p99', 'eff_peak_tps_1s', 'chord_ratio', 'avg_chord_size',
         'note_clutter_ratio', 'position_entropy', 't_flick', 't_hold', 't_drag',
         'lines', 'tempo_change_count', 'hold_ratio', 'fast_ratio']


def norm_name(s):
    import re
    if not s:
        return ''
    s = str(s).lower()
    s = re.sub(r'[\(\[（【].*?[\)\]）】]', '', s)
    return re.sub(r'[^0-9a-z\u3040-\u30ff\u4e00-\u9fff]', '', s)


def main():
    try:
        from sklearn.linear_model import Ridge
        from sklearn.model_selection import GroupKFold
        from sklearn.preprocessing import StandardScaler
        from scipy.stats import spearmanr
    except ImportError as e:
        print('缺依赖', e, file=sys.stderr)
        return 2

    # 官谱：歌名 → 各档
    off = defaultdict(list)
    for l in io.open(OFFICIAL, encoding='utf-8'):
        r = json.loads(l)
        k = norm_name(r.get('name'))
        if k:
            off[k].append(float(r['difficulty']))

    # 谱师 BLUP
    blup = {}
    for l in io.open(BLUP, encoding='utf-8'):
        r = json.loads(l)
        blup[r['charter']] = float(r['blup_severity'])

    rows = []
    for l in io.open(COMMUNITY, encoding='utf-8'):
        try:
            d = json.loads(l)
        except json.JSONDecodeError:
            continue
        k = norm_name(d.get('name'))
        if k not in off:
            continue
        v = d.get('difficulty')
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        if not (1.0 < v < 20.0):
            continue
        # 真值：最接近的官标档
        cand = off[k]
        truth = min(cand, key=lambda x: abs(x - v))
        f = {}
        for c in FEATS:
            try:
                x = float(d.get(c) or 0)
            except (TypeError, ValueError):
                x = 0.0
            f[c] = x if np.isfinite(x) else 0.0
        rows.append({'id': str(d.get('id') or ''), 'song': k,
                     'declared': v, 'truth': truth,
                     'charter': str(d.get('charter') or ''),
                     'feat': f})

    print('同名谱样本 %d 张（有官标真值 + 社区定数 + 特征）' % len(rows))
    if len(rows) < 100:
        print('样本不足', file=sys.stderr)
        return 1

    y = np.array([r['truth'] for r in rows])
    decl = np.array([r['declared'] for r in rows])
    groups = np.array([r['song'] for r in rows])
    n = len(rows)
    print('真值范围 %.1f~%.1f · 社区定数范围 %.1f~%.1f'
          % (y.min(), y.max(), decl.min(), decl.max()))

    X = np.array([[r['feat'][c] for c in FEATS] for r in rows])
    mu, sd = X.mean(axis=0), np.maximum(X.std(axis=0), 1e-9)
    Xs = (X - mu) / sd

    folds = list(GroupKFold(n_splits=5).split(Xs, y, groups))
    preds = {}

    # A/B/C/D 都是 declared 的变换，不需要训练，但 a,b 要从训练折估
    preds['A 直接用社区定数'] = decl.copy()
    preds['B 去谱师BLUP'] = np.array([r['declared'] - blup.get(r['charter'], 0.0)
                                   for r in rows])

    # 官标模型的折外预测
    def oof_feat(Xm):
        p = np.full(n, np.nan)
        for tr, te in folds:
            m = Ridge(alpha=3.0).fit(Xm[tr], y[tr])
            p[te] = m.predict(Xm[te])
        return p

    pE = oof_feat(Xs)
    preds['E 官标模型(特征)'] = pE

    # C：逆压缩（a,b 在训练折估，用 declared 对 truth 回归）
    pC = np.full(n, np.nan)
    pD = np.full(n, np.nan)
    for tr, te in folds:
        # 拟合 truth ~ declared（这不是逆压缩，是直接映射；同时算真逆压缩对照）
        A = np.column_stack([np.ones(len(tr)), decl[tr]])
        coef = np.linalg.lstsq(A, y[tr], rcond=None)[0]
        pC[te] = coef[0] + coef[1] * decl[te]
        # D：台阶反演 —— 按社区定数分档，用训练折的该档官标中位
        pD_te = np.full(len(te), np.nan)
        for lo, hi in [(0, 11), (11, 13), (13, 14.5), (14.5, 16), (16, 99)]:
            mtr = (decl[tr] >= lo) & (decl[tr] < hi)
            mte = (decl[te] >= lo) & (decl[te] < hi)
            if mtr.sum() >= 5 and mte.any():
                pD_te[mte] = np.median(y[tr][mtr])
        pD_te[~np.isfinite(pD_te)] = np.median(y[tr])
        pD[te] = pD_te
    preds['C 社区定数→官标(线性)'] = pC
    preds['D +台阶反演'] = pD

    # F：融合 E + D
    pF = np.full(n, np.nan)
    for tr, te in folds:
        Xm = np.column_stack([pE[tr], pD[tr]])
        ok = np.isfinite(Xm).all(axis=1) & np.isfinite(y[tr])
        if ok.sum() < 20:
            pF[te] = pE[te]
            continue
        m = Ridge(alpha=1.0).fit(Xm[ok], y[tr][ok])
        Xte = np.column_stack([pE[te], pD[te]])
        Xte[~np.isfinite(Xte)] = 0.0
        pF[te] = m.predict(Xte)
    preds['F 融合 E+社区定数'] = pF

    print('')
    print('%-24s %8s %8s %8s' % ('路径', 'MAE', 'ρ', 'R²'))
    print('-' * 52)
    for tag, p in preds.items():
        ok = np.isfinite(p)
        mae = np.mean(np.abs(p[ok] - y[ok]))
        rho = spearmanr(p[ok], y[ok]).correlation
        r2 = 1 - np.sum((y[ok] - p[ok]) ** 2) / np.sum((y[ok] - y[ok].mean()) ** 2)
        print('%-24s %8.3f %8.3f %8.3f' % (tag, mae, rho, r2))

    # 配对 bootstrap：F vs E
    print('')
    print('【关键判据】融合 vs 只用官标模型')
    rng = np.random.default_rng(20261212)
    a, b2 = preds['E 官标模型(特征)'], preds['F 融合 E+社区定数']
    d = []
    for _ in range(4000):
        ix = rng.integers(0, n, n)
        d.append(np.mean(np.abs(a[ix] - y[ix])) - np.mean(np.abs(b2[ix] - y[ix])))
    d = np.asarray(d)
    lo, hi = np.quantile(d, [0.025, 0.975])
    print('  ΔMAE %+.3f  CI[%+.3f,%+.3f]  %s'
          % (d.mean(), lo, hi,
             '融合显著更好（社区定数有增量）' if lo > 0 else
             ('融合显著更差' if hi < 0 else '无显著差异')))

    # 记录
    with io.open(OUT, 'w', encoding='utf-8') as f:
        for i, r in enumerate(rows):
            f.write(json.dumps({'id': r['id'], 'song': r['song'],
                                'declared': r['declared'], 'truth': r['truth'],
                                'pred_feat': round(float(pE[i]), 3),
                                'pred_fuse': round(float(pF[i]), 3)},
                               ensure_ascii=False) + '\n')
    print('')
    print('明细 → %s' % OUT)
    return 0


if __name__ == '__main__':
    sys.exit(main())
