#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
迁移学习对决：社区谱预训练 → 官谱微调

思路：社区定数不是官标度，直接混训会污染（已实测 MAE 0.7531 更差）。
正确做法是两阶段：
  阶段1：用 10,922 张社区谱 + 120 维特征预训练（学「谱面结构→相对难度」）
  阶段2：用官谱微调（校准到官标度）

严格 nested：外层 GroupKFold by 歌名，测试折官谱标签从不进入任何阶段。
"""
import argparse
import io
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "_research", "pde-src"))
from rating.scale import community_to_official  # noqa: E402

import numpy as np
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.model_selection import GroupKFold

sys.path.insert(0, os.path.join(ROOT, "_research", "pde-src"))
from rating.scale import community_to_official  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
rng = np.random.RandomState(42)
DROP = {"song_id", "level", "difficulty", "n_features", "name", "charter",
        "composer", "id"}


def load(p):
    return [json.loads(l) for l in io.open(p, encoding="utf-8") if l.strip()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--official", default="D:/official-pde-feats.jsonl")
    ap.add_argument("--community", default="D:/community-pde-feats.jsonl")
    ap.add_argument("--min-diff", type=float, default=0.0)
    ap.add_argument("--pre-n", type=int, default=300)
    ap.add_argument("--pre-lr", type=float, default=0.04)
    args = ap.parse_args()

    off, com = load(args.official), load(args.community)
    osongs = set(r["song_id"] for r in off)
    com = [r for r in com
           if r.get("song_id") not in osongs
           and float(r.get("difficulty") or 0) >= args.min_diff]
    print("[data] official=%d community=%d(min=%.1f)" %
          (len(off), len(com), args.min_diff), flush=True)

    feats = [k for k in off[0] if k not in DROP and isinstance(off[0][k], (int, float))]
    Xo = np.nan_to_num(np.array([[float(r.get(f) or 0) for f in feats] for r in off]))
    yo = np.array([float(r["difficulty"]) for r in off])
    go = np.array([r["song_id"] for r in off])
    Xc = np.nan_to_num(np.array([[float(r.get(f) or 0) for f in feats] for r in com]))
    # 社区定数 → 官标度（pde 同款 PCHIP 转换），避免标度污染
    yc = np.array([community_to_official(float(r["difficulty"])) for r in com])

    outer = list(GroupKFold(n_splits=5).split(Xo, yo, go))
    pred = np.full(len(yo), np.nan)
    for tr, te in outer:
        # 阶段1：社区预训练（学习相对难度排序，输出是社区标度）
        pre = GradientBoostingRegressor(n_estimators=args.pre_n,
                                        learning_rate=args.pre_lr, max_depth=3,
                                        subsample=0.85, min_samples_leaf=20,
                                        random_state=7)
        pre.fit(Xc, yc)
        # 社区预测作为额外特征（不是标签，无标度污染）
        po = pre.predict(Xo).reshape(-1, 1)
        Xtr = np.hstack([Xo[tr], po[tr]])
        Xte = np.hstack([Xo[te], po[te]])
        # 阶段2：官谱微调
        m = GradientBoostingRegressor(n_estimators=500, learning_rate=0.04,
                                      max_depth=3, subsample=0.85,
                                      min_samples_leaf=6, random_state=0)
        m.fit(Xtr, yo[tr])
        pred[te] = m.predict(Xte)

    err = np.abs(pred - yo)
    mae = float(err.mean())
    print("\n[transfer strict nested] MAE %.4f" % mae, flush=True)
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
    with io.open(os.path.join(ROOT, "logs", "transfer-nested.json"), "w",
                 encoding="utf-8") as f:
        json.dump({"mae": mae, "delta_ci": [lo, hi], "n_community": len(com),
                   "min_diff": args.min_diff, "pre_n": args.pre_n},
                  f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
