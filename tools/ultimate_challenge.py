#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""终极对决：迁移预训练 + pde 完整 Hybrid 架构 + 密度权重，严格 nested。"""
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
rng = np.random.RandomState(42)
DROP = {"song_id", "level", "difficulty", "n_features", "name", "charter",
        "composer", "id"}


def load(p):
    return [json.loads(l) for l in io.open(p, encoding="utf-8") if l.strip()]


def density_w(y, alpha=0.5):
    vals, inv, cnt = np.unique(np.round(y, 1), return_inverse=True, return_counts=True)
    d = cnt[inv]
    return (d / d.mean()) ** (-alpha)


def fit_hybrid(X, y, w, alpha=8.0):
    base = GradientBoostingRegressor(n_estimators=500, learning_rate=0.04,
                                     max_depth=3, subsample=0.85,
                                     min_samples_leaf=6, random_state=0)
    base.fit(X, y, sample_weight=w)
    res = y - base.predict(X)
    ridge = make_pipeline(StandardScaler(), Ridge(alpha=alpha))
    ridge.fit(X, res, ridge__sample_weight=w)
    return base, ridge


def pred_hybrid(models, X):
    b, r = models
    return b.predict(X) + np.clip(r.predict(X), -2, 2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--official", default="D:/official-pde-feats.jsonl")
    ap.add_argument("--community", default="D:/community-pde-feats.jsonl")
    ap.add_argument("--min-diff", type=float, default=17.0)
    ap.add_argument("--pre-n", type=int, default=300)
    ap.add_argument("--alpha", type=float, default=8.0)
    args = ap.parse_args()

    off, com = load(args.official), load(args.community)
    osongs = set(r["song_id"] for r in off)
    com = [r for r in com if r.get("song_id") not in osongs
           and float(r.get("difficulty") or 0) >= args.min_diff]
    print("[data] official=%d community=%d" % (len(off), len(com)), flush=True)

    feats = [k for k in off[0] if k not in DROP and isinstance(off[0][k], (int, float))]
    Xo = np.nan_to_num(np.array([[float(r.get(f) or 0) for f in feats] for r in off]))
    yo = np.array([float(r["difficulty"]) for r in off])
    go = np.array([r["song_id"] for r in off])
    Xc = np.nan_to_num(np.array([[float(r.get(f) or 0) for f in feats] for r in com]))
    yc = np.array([float(r["difficulty"]) for r in com])

    outer = list(GroupKFold(n_splits=5).split(Xo, yo, go))
    pred = np.full(len(yo), np.nan)
    for tr, te in outer:
        # 预训练（社区，学相对难度）
        pre = GradientBoostingRegressor(n_estimators=args.pre_n, learning_rate=0.04,
                                        max_depth=3, subsample=0.85,
                                        min_samples_leaf=20, random_state=7)
        pre.fit(Xc, yc)
        po = pre.predict(Xo).reshape(-1, 1)
        Xtr = np.hstack([Xo[tr], po[tr]])
        Xte = np.hstack([Xo[te], po[te]])
        w = density_w(yo[tr], alpha=0.5)
        models = fit_hybrid(Xtr, yo[tr], w, alpha=args.alpha)
        pred[te] = pred_hybrid(models, Xte)

    err = np.abs(pred - yo)
    mae = float(err.mean())
    print("\n[transfer+Hybrid strict nested] MAE %.4f" % mae, flush=True)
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
    with io.open(os.path.join(ROOT, "logs", "ultimate-nested.json"), "w",
                 encoding="utf-8") as f:
        json.dump({"mae": mae, "delta_ci": [lo, hi], "alpha": args.alpha,
                   "min_diff": args.min_diff, "pre_n": args.pre_n},
                  f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
