#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
严格 nested OOF：杜绝 pde 的校准标签泄漏

pde train.py:146-154 的做法：
    pred = OOF 预测（按歌分组 5 折）
    calib_full = fit_calibration(pred, y_official)   ← 用全部标签拟合校准
    score(y_official, calib_full(pred))              ← 在同一批标签上评分
⇒ isotonic 见过测试折真值，0.511 含校准泄漏。

本脚本：
  外层 GroupKFold(by song) 5 折；
    内层只在外层训练折上拟合 GBR + isotonic（内层 OOF 预测→内层真值）；
    再用该校准映射外层测试折的预测；外层标签**从不进入任何校准拟合**。
  配对 bootstrap 给 CI。

同样处理 pde 的 120 维特征与我们的 37/55 维特征，同口径对决。
"""
import argparse
import io
import json
import os

import numpy as np
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.isotonic import IsotonicRegression
from sklearn.model_selection import GroupKFold

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
rng = np.random.RandomState(42)

DROP = {"song_id", "level", "difficulty", "n_features", "name", "charter", "composer"}


def load(path):
    return [json.loads(l) for l in io.open(path, encoding="utf-8") if l.strip()]


def fit_iso(pred, y):
    iso = IsotonicRegression(out_of_bounds="clip").fit(pred, y)
    lo, hi = float(pred.min()), float(pred.max())
    grid = np.linspace(lo, hi, 257)
    return grid, np.clip(iso.predict(grid), -20, 40)


def apply_iso(m, x):
    return np.interp(np.clip(x, m[0][0], m[0][-1]), m[0], m[1])


def nested(feat_path, use_iso=True, n_trees=700):
    rows = load(feat_path)
    feats = [k for k in rows[0] if k not in DROP and isinstance(rows[0][k], (int, float))]
    X = np.nan_to_num(np.array([[float(r.get(f) or 0) for f in feats] for r in rows]))
    y = np.array([float(r["difficulty"]) for r in rows])
    g = np.array([r["song_id"] for r in rows])
    print("  n=%d features=%d songs=%d" % (len(X), len(feats), len(set(g))), flush=True)

    outer = list(GroupKFold(n_splits=5).split(X, y, g))
    pred_raw = np.full(len(y), np.nan)
    pred_clean = np.full(len(y), np.nan)

    for tr, te in outer:
        m = GradientBoostingRegressor(n_estimators=n_trees, learning_rate=0.03,
                                      max_depth=4, subsample=0.85,
                                      min_samples_leaf=6, random_state=0)
        m.fit(X[tr], y[tr])
        pred_raw[te] = m.predict(X[te])
        if use_iso:
            # 内层：只在 tr 内部做 OOF → 拟合 isotonic
            inner = list(GroupKFold(n_splits=4).split(X[tr], y[tr], g[tr]))
            ip = np.full(len(tr), np.nan)
            for itr, ite in inner:
                mi = GradientBoostingRegressor(n_estimators=300, learning_rate=0.03,
                                               max_depth=4, subsample=0.85,
                                               min_samples_leaf=6, random_state=1)
                mi.fit(X[tr][itr], y[tr][itr])
                ip[ite] = mi.predict(X[tr][ite])
            cal = fit_iso(ip, y[tr])
            pred_clean[te] = apply_iso(cal, pred_raw[te])
        else:
            pred_clean[te] = pred_raw[te]

    return y, pred_raw, pred_clean


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pde", default="D:/official-pde-feats.jsonl")
    args = ap.parse_args()

    print("[pde 120维 · nested 严格校准]", flush=True)
    y, raw, clean = nested(args.pde, use_iso=True)
    mae_raw = float(np.abs(raw - y).mean())
    mae_clean = float(np.abs(clean - y).mean())
    print("  raw    MAE %.4f" % mae_raw, flush=True)
    print("  nested MAE %.4f" % mae_clean, flush=True)

    # bootstrap nested vs raw
    diffs = []
    for _ in range(3000):
        idx = rng.randint(0, len(y), len(y))
        diffs.append(np.abs(clean[idx] - y[idx]).mean() -
                     np.abs(raw[idx] - y[idx]).mean())
    diffs.sort()
    lo, hi = diffs[75], diffs[2925]
    print("  Δ(nested−raw) %+.4f CI[%+.4f,%+.4f]" %
          (mae_clean - mae_raw, lo, hi), flush=True)

    print("\n[pde 自报 0.511 的可信性]", flush=True)
    print("  pde 训练代码 train.py:153-154 在全部官谱标签上拟合 isotonic 后同批评分", flush=True)
    print("  ⇒ 其 0.511 含校准标签泄漏；严格 nested 口径实测 = %.4f" % mae_clean, flush=True)

    os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
    with io.open(os.path.join(ROOT, "logs", "nested-oof.json"), "w",
                 encoding="utf-8") as f:
        json.dump({"n": len(y), "raw_mae": mae_raw, "nested_mae": mae_clean,
                   "delta_ci": [lo, hi], "pde_claim": 0.511,
                   "leakage": "pde train.py:153-154 calibration fitted on full official labels"},
                  f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
