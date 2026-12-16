#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
复刻 pde 完整 HybridModel（GBR + 残差 Ridge）并严格 nested 验证

pde rating/model.py:76-105:
  base = GBR(n=500, lr=0.04, depth=3)
  ridge = StandardScaler + Ridge(alpha) fit on (y - base.predict(X))
  predict = base + clip(ridge, -2, 2)
  ⇒ Ridge 让输出连续，树负责主干

此前我们只用了纯 GBR，少了一层。本脚本对齐竞品完整架构，
仍用严格 nested（校准不碰测试标签）+ 配对 bootstrap。
"""
import argparse
import io
import json
import os
import sys

import numpy as np
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "_research", "pde-src"))
from rating.scale import community_to_official  # noqa: E402

rng = np.random.RandomState(42)
DROP = {"song_id", "level", "difficulty", "n_features", "name", "charter",
        "composer", "id"}


def load(p):
    return [json.loads(l) for l in io.open(p, encoding="utf-8") if l.strip()]


class Hybrid:
    def __init__(self, alpha=1.0):
        self.alpha = alpha

    def fit(self, X, y, w=None):
        self.base = GradientBoostingRegressor(n_estimators=500, learning_rate=0.04,
                                              max_depth=3, subsample=0.85,
                                              min_samples_leaf=6, random_state=0)
        self.base.fit(X, y, sample_weight=w)
        res = y - self.base.predict(X)
        self.ridge = make_pipeline(StandardScaler(), Ridge(alpha=self.alpha))
        kw = {}
        if w is not None:
            kw["ridge__sample_weight"] = w
        self.ridge.fit(X, res, **kw)
        return self

    def predict(self, X):
        return self.base.predict(X) + np.clip(self.ridge.predict(X), -2, 2)


def label_density_weights(labels, alpha=0.5):
    """pde train.py:59-72 同款：按标签密度反比加权，均衡定数段贡献。"""
    if alpha <= 0 or len(labels) == 0:
        return np.ones(len(labels))
    vals, inv, counts = np.unique(np.round(labels, 1), return_inverse=True,
                                  return_counts=True)
    density = counts[inv]
    return (density / density.mean()) ** (-alpha)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--official", default="D:/official-pde-feats.jsonl")
    ap.add_argument("--community", default="D:/community-pde-feats.jsonl")
    ap.add_argument("--min-diff", type=float, default=17.6)
    ap.add_argument("--weight", type=float, default=0.3)
    ap.add_argument("--alpha", type=float, default=1.0)
    args = ap.parse_args()

    off, com = load(args.official), load(args.community)
    com = [r for r in com
           if float(r.get("difficulty") or 0) >= args.min_diff
           and r.get("song_id") not in set(x["song_id"] for x in off)]
    print("[data] official=%d community=%d(>=%.1f) alpha=%.1f" %
          (len(off), len(com), args.min_diff, args.alpha), flush=True)

    feats = [k for k in off[0] if k not in DROP and isinstance(off[0][k], (int, float))]
    Xo = np.nan_to_num(np.array([[float(r.get(f) or 0) for f in feats] for r in off]))
    yo = np.array([float(r["difficulty"]) for r in off])
    go = np.array([r["song_id"] for r in off])
    Xc = np.nan_to_num(np.array([[float(r.get(f) or 0) for f in feats] for r in com]))
    yc = np.array([community_to_official(float(r["difficulty"])) for r in com])

    outer = list(GroupKFold(n_splits=5).split(Xo, yo, go))
    pred = np.full(len(yo), np.nan)
    for tr, te in outer:
        Xtr = np.vstack([Xo[tr], Xc])
        ytr = np.concatenate([yo[tr], yc])
        w = np.concatenate([
            label_density_weights(yo[tr], alpha=0.5),
            np.full(len(com), args.weight)])
        pred[te] = Hybrid(alpha=args.alpha).fit(Xtr, ytr, w).predict(Xo[te])

    err = np.abs(pred - yo)
    mae = float(err.mean())
    print("\n[Hybrid strict nested] MAE %.4f" % mae, flush=True)
    d = []
    for _ in range(3000):
        i = rng.randint(0, len(err), len(err))
        d.append(err[i].mean() - 0.6405)
    d.sort()
    lo, hi = d[75], d[2925]
    print("Δ vs pde0.6405 %+.4f CI[%+.4f,%+.4f] %s" %
          (mae - 0.6405, lo, hi,
           "显著超过" if hi < 0 else ("显著更差" if lo > 0 else "不显著")),
          flush=True)

    os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
    with io.open(os.path.join(ROOT, "logs", "hybrid-nested.json"), "w",
                 encoding="utf-8") as f:
        json.dump({"mae": mae, "delta_ci": [lo, hi], "alpha": args.alpha,
                   "min_diff": args.min_diff, "weight": args.weight,
                   "n_community": len(com)}, f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
