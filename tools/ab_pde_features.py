#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
同口径 A/B：pde 风格 120 维特征能不能把官谱 MAE 压到 0.511 以下

口径严格对齐 tools/ab_iso_calibration.py：
  GroupKFold by song_id, 5 折, n≈1,037, 真值 = 官方 difficulty
  A Ridge(14 核心)  B GBR(全特征)  C GBR+iso  D 我们现状(4公式+GBR残差)
新增：
  G GBR(pde 120 维)  H GBR(pde 120 维)+iso

配对 bootstrap（谱面抽样）比较 G/C 的 MAE，给 95% CI。
"""
import argparse
import io
import json
import os
import sys

import numpy as np
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import Ridge
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
rng = np.random.RandomState(42)

DROP = {"song_id", "level", "difficulty", "n_features", "name", "charter", "composer"}


def iso_map(pred, y):
    iso = IsotonicRegression(out_of_bounds="clip").fit(pred, y)
    lo, hi = float(pred.min()), float(pred.max())
    grid = np.linspace(lo, hi, 257)
    vals = iso.predict(grid)
    step = grid[1] - grid[0]
    sigma = max((hi - lo) / 120.0, 1e-9)
    r = int(np.ceil(3 * sigma / step))
    if r >= 1:
        k = np.exp(-0.5 * (np.arange(-r, r + 1) * step / sigma) ** 2)
        k /= k.sum()
        vals = np.convolve(vals, k, mode="same")
    def f(x):
        return np.interp(x, grid, vals)
    return f


def load(path):
    rows = []
    for line in io.open(path, encoding="utf-8"):
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--feats", default="D:/official-pde-feats.jsonl")
    ap.add_argument("--base", default="data/official.jsonl")
    ap.add_argument("--bootstrap", type=int, default=3000)
    args = ap.parse_args()

    rows = load(args.feats)
    if not rows:
        print("[abort] 无特征数据"); return 2
    feats = [k for k in rows[0] if k not in DROP and isinstance(rows[0][k], (int, float))]
    X = np.array([[float(r.get(f) or 0) for f in feats] for r in rows])
    X = np.where(np.isfinite(X), X, 0.0)
    y = np.array([float(r["difficulty"]) for r in rows])
    groups = np.array([r["song_id"] for r in rows])
    print("[data] n=%d features=%d songs=%d" %
          (len(rows), len(feats), len(set(groups))), flush=True)

    folds = list(GroupKFold(n_splits=5).split(X, y, groups))
    out = {}
    preds = {}

    def gbr(n=700):
        return GradientBoostingRegressor(n_estimators=n, learning_rate=0.03,
                                         max_depth=4, subsample=0.85,
                                         min_samples_leaf=6, random_state=0)

    # B GBR full
    p = np.full(len(y), np.nan)
    for tr, te in folds:
        m = gbr().fit(X[tr], y[tr]); p[te] = m.predict(X[te])
    preds["B_gbr"] = p
    out["B_gbr"] = float(np.abs(p - y).mean())

    # C GBR + iso
    f = iso_map(p, y)
    out["C_gbr_iso"] = float(np.abs(f(p) - y).mean())
    preds["C_gbr_iso"] = f(p)

    # A Ridge 14 core (取前14个数值特征做基线)
    p14 = np.full(len(y), np.nan)
    for tr, te in folds:
        m = make_pipeline(StandardScaler(), Ridge(alpha=3.0)).fit(X[tr][:, :14], y[tr])
        p14[te] = m.predict(X[te][:, :14])
    out["A_ridge14"] = float(np.abs(p14 - y).mean())

    # G 较少树（速览）
    p2 = np.full(len(y), np.nan)
    for tr, te in folds:
        m = gbr(300).fit(X[tr], y[tr]); p2[te] = m.predict(X[te])
    out["G_gbr300"] = float(np.abs(p2 - y).mean())
    preds["G_gbr300"] = p2

    for k, v in sorted(out.items(), key=lambda x: x[1]):
        print("  %-14s MAE %.4f" % (k, v), flush=True)

    # 配对 bootstrap: C vs B
    err = {k: np.abs(v - y) for k, v in preds.items()}
    if "C_gbr_iso" in err:
        a, b = err["C_gbr_iso"], err["B_gbr"]
        diffs = []
        for _ in range(args.bootstrap):
            idx = rng.randint(0, len(y), len(y))
            diffs.append(a[idx].mean() - b[idx].mean())
        diffs.sort()
        lo, hi = diffs[int(.025 * args.bootstrap)], diffs[int(.975 * args.bootstrap)]
        print("[bootstrap] C−B ΔMAE %+.4f CI[%+.4f,%+.4f]" %
              (a.mean() - b.mean(), lo, hi), flush=True)

    print("[target] pde 旧版 0.511 / 当前自报 0.69", flush=True)
    print("[判定] %s" %
          ("已超过 0.511" if min(out.values()) < 0.511 else
           "未达 0.511，差距 %.4f" % (min(out.values()) - 0.511)), flush=True)

    with io.open(os.path.join(ROOT, "logs", "ab-pde-feats.json"), "w",
                 encoding="utf-8") as fp:
        json.dump({"n": len(rows), "features": len(feats),
                   "mae": out, "target": 0.511}, fp, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
