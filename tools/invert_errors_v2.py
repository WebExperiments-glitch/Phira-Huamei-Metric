#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
invert_errors_v2 —— 用「同档匹配」做无偏的真值，重测能否剪掉误差

v1 的缺陷
---------
真值用「社区定数最接近的官标档」构造 → 天然让社区定数看起来准（选择偏差）。
去掉"抄对了"的谱后，融合变好（1.188→1.003），但口径仍不干净。

v2 修正
-------
用 community 的 `level` 字段（如 "AT Lv.16"）解析前缀，**严格同档匹配**官谱：
真值 = 该曲该档的官标，无任何选择。

样本：243 张（同名 + 同档）。

五条路径（全部按歌留一）
------------------------
  A 直接用社区定数
  B 去谱师 BLUP
  C 社区定数 → 官标（线性映射，训练折拟合）
  D C + 台阶反演（按社区档位）
  E 官标模型（谱面特征）
  F 融合 E + C

判据：F vs E 的配对 bootstrap CI。
  · F 显著优于 E → 社区定数含独立信息 → 用户假设成立
  · F ≈ E → 逆推无效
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
BLUP = os.path.join(ROOT, 'tmp', 'charter_severity_mixedlm.jsonl')
OUT = os.path.join(ROOT, 'tmp', 'invert_errors_v2.jsonl')

FEATS = ['nps', 'strain_p99', 'eff_peak_tps_1s', 'chord_ratio', 'avg_chord_size',
         'note_clutter_ratio', 'position_entropy', 't_flick', 't_hold', 't_drag',
         'lines', 'tempo_change_count', 'hold_ratio', 'fast_ratio']


def norm_name(s):
    if not s:
        return ''
    s = str(s).lower()
    s = re.sub(r'[\(\[（【].*?[\)\]）】]', '', s)
    return re.sub(r'[^0-9a-z\u3040-\u30ff\u4e00-\u9fff]', '', s)


def main():
    try:
        from sklearn.linear_model import Ridge
        from sklearn.model_selection import GroupKFold
        from scipy.stats import spearmanr
    except ImportError as e:
        print('缺依赖', e, file=sys.stderr)
        return 2

    off = defaultdict(dict)
    for l in io.open(OFFICIAL, encoding='utf-8'):
        r = json.loads(l)
        k = norm_name(r.get('name'))
        if k:
            off[k][str(r.get('level'))] = float(r['difficulty'])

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
        m = re.match(r'^\s*([A-Za-z]+)', str(d.get('level') or ''))
        if not m:
            continue
        lv = m.group(1).upper()
        if lv not in off[k]:
            continue
        try:
            v = float(d.get('difficulty'))
        except (TypeError, ValueError):
            continue
        if not (1.0 < v < 20.0):
            continue
        f = {}
        for c in FEATS:
            try:
                x = float(d.get(c) or 0)
            except (TypeError, ValueError):
                x = 0.0
            f[c] = x if np.isfinite(x) else 0.0
        rows.append({'id': str(d.get('id') or ''), 'song': k, 'level': lv,
                     'declared': v, 'truth': off[k][lv],
                     'charter': str(d.get('charter') or ''), 'feat': f})

    if len(rows) < 100:
        print('样本不足 %d' % len(rows), file=sys.stderr)
        return 1
    print('同档匹配样本 %d 张（无选择偏差的真值）' % len(rows))

    y = np.array([r['truth'] for r in rows])
    decl = np.array([r['declared'] for r in rows])
    groups = np.array([r['song'] for r in rows])
    n = len(rows)

    X = np.array([[r['feat'][c] for c in FEATS] for r in rows])
    mu, sd = X.mean(axis=0), np.maximum(X.std(axis=0), 1e-9)
    Xs = (X - mu) / sd
    folds = list(GroupKFold(n_splits=5).split(Xs, y, groups))

    preds = {}
    preds['A 直接用社区定数'] = decl.copy()
    preds['B 去谱师BLUP'] = np.array([r['declared'] - blup.get(r['charter'], 0.0)
                                   for r in rows])

    def oof_feat():
        p = np.full(n, np.nan)
        for tr, te in folds:
            m = Ridge(alpha=3.0).fit(Xs[tr], y[tr])
            p[te] = m.predict(Xs[te])
        return p

    pE = oof_feat()
    preds['E 官标模型(特征)'] = pE

    pC = np.full(n, np.nan)
    pD = np.full(n, np.nan)
    for tr, te in folds:
        A = np.column_stack([np.ones(len(tr)), decl[tr]])
        coef = np.linalg.lstsq(A, y[tr], rcond=None)[0]
        pC[te] = coef[0] + coef[1] * decl[te]
        pDte = np.full(len(te), np.median(y[tr]))
        for lo, hi in [(0, 11), (11, 13), (13, 14.5), (14.5, 16), (16, 99)]:
            mtr = (decl[tr] >= lo) & (decl[tr] < hi)
            mte = (decl[te] >= lo) & (decl[te] < hi)
            if mtr.sum() >= 5 and mte.any():
                pDte[mte] = np.median(y[tr][mtr])
        pD[te] = pDte
    preds['C 社区定数→官标(线性)'] = pC
    preds['D +台阶反演'] = pD

    pF = np.full(n, np.nan)
    for tr, te in folds:
        Xm = np.column_stack([pE[tr], pC[tr]])
        ok = np.isfinite(Xm).all(axis=1)
        if ok.sum() < 20:
            pF[te] = pE[te]
            continue
        mm = Ridge(alpha=1.0).fit(Xm[ok], y[tr][ok])
        Xte = np.column_stack([pE[te], pC[te]])
        Xte[~np.isfinite(Xte)] = 0.0
        pF[te] = mm.predict(Xte)
    preds['F 融合 E+社区定数'] = pF

    print('')
    print('%-24s %8s %8s %8s' % ('路径', 'MAE', 'ρ', 'R²'))
    print('-' * 52)
    for tag, p in preds.items():
        ok = np.isfinite(p)
        print('%-24s %8.3f %8.3f %8.3f'
              % (tag, np.mean(np.abs(p[ok] - y[ok])),
                 spearmanr(p[ok], y[ok]).correlation,
                 1 - np.sum((y[ok] - p[ok]) ** 2)
                 / np.sum((y[ok] - y[ok].mean()) ** 2)))

    print('')
    print('【关键】配对 bootstrap（4000 次）')
    rng = np.random.default_rng(20261212)
    for other, tag in [('C 社区定数→官标(线性)', 'F vs C'),
                       ('E 官标模型(特征)', 'F vs E'),
                       ('A 直接用社区定数', 'C vs A')]:
        pass
    def cmp(a_tag, b_tag, label):
        a, b = preds[a_tag], preds[b_tag]
        ok = np.isfinite(a) & np.isfinite(b)
        d = []
        for _ in range(4000):
            ix = rng.integers(0, ok.sum(), ok.sum())
            idx = np.where(ok)[0][ix]
            d.append(np.mean(np.abs(a[idx] - y[idx])) - np.mean(np.abs(b[idx] - y[idx])))
        d = np.asarray(d)
        lo, hi = np.quantile(d, [0.025, 0.975])
        print('  %-22s ΔMAE %+.3f CI[%+.3f,%+.3f] %s'
              % (label, d.mean(), lo, hi,
                 '后者更好' if lo > 0 else ('前者更好' if hi < 0 else '无显著差异')))

    cmp('E 官标模型(特征)', 'F 融合 E+社区定数', 'E − F')
    cmp('A 直接用社区定数', 'C 社区定数→官标(线性)', 'A − C')
    cmp('E 官标模型(特征)', 'C 社区定数→官标(线性)', 'E − C')

    with io.open(OUT, 'w', encoding='utf-8') as f:
        for i, r in enumerate(rows):
            f.write(json.dumps({'id': r['id'], 'song': r['song'], 'level': r['level'],
                                'declared': r['declared'], 'truth': r['truth'],
                                'pred_feat': round(float(pE[i]), 3),
                                'pred_lin': round(float(pC[i]), 3),
                                'pred_fuse': round(float(pF[i]), 3)},
                               ensure_ascii=False) + '\n')
    print('')
    print('明细 → %s' % OUT)
    return 0


if __name__ == '__main__':
    sys.exit(main())
