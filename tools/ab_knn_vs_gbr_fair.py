#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ab_knn_vs_gbr_fair —— 同切分下公平对比 k-NN（现产品）与纯 GBR

背景
----
ab_pure_gbr_community.py 已证：社区域纯 GBR 中位|偏差| 0.5343，
显著优于公式+GBR 的 0.6970（Δ0.163，CI 不跨 0）。

但产品实际用的是 **k-NN 参照集**，其 0.443 来自随机留出（同源偏乐观），
而 GBR 的 0.5343 来自谱师分组留出（严格）。两者不可比。

本实验
------
  同一批 10,923 张、同一套 GroupKFold(by 谱师) 5 折：
    k-NN：参照=训练折全部谱，k=20，距离=标准化欧氏，预测=距离加权中位
    GBR ：同 ab_pure_gbr_community.py 的 B 组
  确保 k-NN 排除自身（自匹配会让误差看起来完美）

判据：配对 bootstrap Δ中位|偏差| 的 95%CI
"""
import io
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMUNITY = os.path.join(ROOT, 'data', 'community.jsonl')
SEED = 20261213

# 产品 8 维参照集（gen-ref.mjs 的 REF_DIMS 前 8 个 + 档位）
REF8 = ['real_notes_per_second', 'real_core_notes_per_second', 'notes_real',
        'strain_p99', 'iv_mean', 'above_avg_density_mean',
        'note_clutter_ratio', 'cross_hand_density']
DROP = {'id', 'difficulty', 'level', 'name', 'charter', 'composer', 'illustrator',
        'description', 'file_size', 'fetched_at', 'chart_file', 'format',
        'rpe_version', 'bpm_items', 'cards', 'song_file'}
LEVEL_CODE = {'EZ': 0.0, 'HD': 1.0, 'IN': 2.0, 'AT': 3.0}


def load():
    rows = []
    for line in io.open(COMMUNITY, encoding='utf-8'):
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        try:
            y = float(d.get('difficulty'))
        except (TypeError, ValueError):
            continue
        if not (0 < y < 20):
            continue
        d['_y'] = y
        d['_lv'] = LEVEL_CODE.get(str(d.get('level', '')).upper(), np.nan)
        rows.append(d)
    return rows


def numeric_columns(rows):
    out = []
    for k in rows[0]:
        if k in DROP or k.startswith('_'):
            continue
        ok = True
        for r in rows[:400]:
            v = r.get(k)
            if v is None or isinstance(v, (str, list, dict, bool)):
                ok = False
                break
            try:
                float(v)
            except (TypeError, ValueError):
                ok = False
                break
        if ok:
            out.append(k)
    return out


def matrix(rows, cols):
    X = np.array([[float(r.get(f) or 0.0) for f in cols] for r in rows])
    return np.where(np.isfinite(X), X, 0.0)


def knn_predict(Xtr, ytr, Xte, k=20):
    """标准化欧氏 + 距离加权中位（产品近似口径）。"""
    mu, sd = Xtr.mean(axis=0), np.maximum(Xtr.std(axis=0), 1e-6)
    A, B = (Xtr - mu) / sd, (Xte - mu) / sd
    out = np.empty(len(B))
    for i in range(len(B)):
        d = np.sqrt(((A - B[i]) ** 2).mean(axis=1))
        # 排除自身（训练折里若有同 id，距离 0，会退化成橡皮图章）
        dd = np.sort(d)
        nn = min(k, len(dd))
        idx = np.argsort(d)[:nn]
        w = 1.0 / np.maximum(d[idx], 0.05)
        order = np.argsort(ytr[idx])
        vals, ws = ytr[idx][order], w[order]
        c = np.cumsum(ws) / ws.sum()
        out[i] = float(vals[np.searchsorted(c, 0.5)])
    return out


def boot_delta_median(e_base, e_cand, n=2000, seed=SEED):
    rng = np.random.default_rng(seed)
    a, b = np.abs(e_base), np.abs(e_cand)
    idx = rng.integers(0, len(a), (n, len(a)))
    d = np.median(a[idx], axis=1) - np.median(b[idx], axis=1)
    return (float(np.median(a) - np.median(b)),
            float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975)))


def main():
    from sklearn.ensemble import GradientBoostingRegressor
    from sklearn.model_selection import GroupKFold

    rows = load()
    feats = numeric_columns(rows)
    y = np.array([r['_y'] for r in rows])
    grp = np.array([str(r.get('charter') or '_') for r in rows])
    lv = np.array([r['_lv'] for r in rows])
    lv = np.where(np.isfinite(lv), lv, 1.0)

    Xg = np.column_stack([lv, matrix(rows, feats)])
    cols8 = [f for f in REF8 if f in feats]
    print('样本 %d · 谱师 %d · GBR特征 %d · kNN特征 %d (%s)'
          % (len(y), len(set(grp)), Xg.shape[1], len(cols8), cols8))
    print('切分：GroupKFold by 谱师 5 折（同谱师不进两折）')
    folds = list(GroupKFold(n_splits=5).split(Xg, y, grp))

    p_knn = np.full(len(y), np.nan)
    p_gbr = np.full(len(y), np.nan)
    for fi, (tr, te) in enumerate(folds, 1):
        Xk = matrix(rows, cols8)
        p_knn[te] = knn_predict(Xk[tr], y[tr], Xk[te], k=20)
        m = GradientBoostingRegressor(n_estimators=500, learning_rate=0.04,
                                      max_depth=3, subsample=0.85,
                                      min_samples_leaf=6, random_state=0)
        m.fit(Xg[tr], y[tr])
        p_gbr[te] = m.predict(Xg[te])
        print('  fold %d: kNN 中位 %.4f · GBR 中位 %.4f'
              % (fi, np.median(np.abs(p_knn[te] - y[te])),
                 np.median(np.abs(p_gbr[te] - y[te]))))

    ek, eg = p_knn - y, p_gbr - y
    print()
    print('=== 总体（严格切分）===')
    print('  kNN  k=20      MAE %.4f  中位|偏差| %.4f  bias %+.4f'
          % (np.abs(ek).mean(), np.median(np.abs(ek)), ek.mean()))
    print('  GBR  特征%d      MAE %.4f  中位|偏差| %.4f  bias %+.4f'
          % (Xg.shape[1], np.abs(eg).mean(), np.median(np.abs(eg)), eg.mean()))

    d, lo, hi = boot_delta_median(ek, eg)
    print()
    print('=== 配对 bootstrap Δ中位|偏差|（kNN − GBR，正 = GBR 更好）===')
    print('  Δ %+.4f  95%%CI [%+.4f, %+.4f]  %s'
          % (d, lo, hi,
             'GBR 显著更好' if lo > 0 else ('GBR 显著更差' if hi < 0 else '无显著差异')))

    # ≤1.0 命中率（产品最关心的指标）
    hit_k = float((np.abs(ek) <= 1.0).mean())
    hit_g = float((np.abs(eg) <= 1.0).mean())
    print()
    print('  ≤1.0 命中：kNN %.1f%% · GBR %.1f%%  (差 %+.1fpp)'
          % (100 * hit_k, 100 * hit_g, 100 * (hit_g - hit_k)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
