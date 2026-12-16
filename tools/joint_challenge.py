#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
联合训练：官谱 1,037 + 社区谱 N 张（pde 120 维特征）
严格 nested：外层按歌分组 5 折，测试折标签从不进入任何拟合。
社区定数经 pde 同款 scale.community_to_official 转到官标度。

对决对象：pde 120 维纯官谱训练的 0.6405（严格 nested 实测）。
判据：MAE < 0.6405 且配对 bootstrap CI 不跨 0。
"""
import argparse
import io
import json
import os
import sys

import numpy as np
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.isotonic import IsotonicRegression
from sklearn.model_selection import GroupKFold

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "_research", "pde-src"))
from rating.scale import community_to_official  # noqa: E402

rng = np.random.RandomState(42)
DROP = {"song_id", "level", "difficulty", "n_features", "name", "charter",
        "composer", "id"}


def load(p):
    return [json.loads(l) for l in io.open(p, encoding="utf-8") if l.strip()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--official", default="D:/official-pde-feats.jsonl")
    ap.add_argument("--community", default="D:/community-pde-feats.jsonl")
    ap.add_argument("--max-community", type=int, default=0)
    ap.add_argument("--community-weight", type=float, default=0.5)
    ap.add_argument("--min-difficulty", type=float, default=0.0,
                    help="只保留定数>=阈值的社区谱；community_to_official 只在 >=17.6 才非线性，"
                         "普通社区谱定数不是官标度，混训会污染")
    args = ap.parse_args()

    off = load(args.official)
    com = load(args.community)

    # ⚠ 同歌泄漏：官谱每首歌有 3–4 个难度（EZ/HD/IN/AT），
    #   若把官谱当社区谱加进训练折，测试折同歌的其他难度会泄漏标签。
    #   真正的社区谱用 "community_<id>" 作 song_id，天然不重叠；
    #   这里显式过滤，self-test 时也能保持严格。
    official_songs = set(r["song_id"] for r in off)
    before = len(com)
    com = [r for r in com if r.get("song_id") not in official_songs]
    if before != len(com):
        print("[guard] 排除同歌泄漏 %d 张" % (before - len(com)), flush=True)

    before = len(com)
    com = [r for r in com if float(r.get("difficulty") or 0) >= args.min_difficulty]
    if before != len(com):
        print("[filter] 定数>=%.1f 保留 %d/%d" %
              (args.min_difficulty, len(com), before), flush=True)

    if args.max_community:
        rng.shuffle(com)
        com = com[:args.max_community]
    print("[data] official=%d community=%d" % (len(off), len(com)), flush=True)

    # 对齐特征（取官谱特征名，社区必须有）
    feats = [k for k in off[0]
             if k not in DROP and isinstance(off[0][k], (int, float))]
    # 官谱
    Xo = np.nan_to_num(np.array([[float(r.get(f) or 0) for f in feats] for r in off]))
    yo = np.array([float(r["difficulty"]) for r in off])
    go = np.array([r["song_id"] for r in off])
    # 社区（转官标度）
    Xc = np.nan_to_num(np.array([[float(r.get(f) or 0) for f in feats] for r in com]))
    yc = np.array([community_to_official(float(r["difficulty"])) for r in com])
    print("[scale] community difficulty 中位 %.2f → 官标度中位 %.2f" %
          (np.median([float(r["difficulty"]) for r in com]), np.median(yc)),
          flush=True)

    # 外层只按官谱歌分组；社区谱全量进每次训练折（它们不是测试对象）
    outer = list(GroupKFold(n_splits=5).split(Xo, yo, go))
    pred = np.full(len(yo), np.nan)
    for tr, te in outer:
        Xtr = np.vstack([Xo[tr], Xc])
        ytr = np.concatenate([yo[tr], yc])
        w = np.concatenate([np.ones(len(tr)),
                            np.full(len(com), args.community_weight)])
        m = GradientBoostingRegressor(n_estimators=700, learning_rate=0.03,
                                      max_depth=4, subsample=0.85,
                                      min_samples_leaf=6, random_state=0)
        m.fit(Xtr, ytr, sample_weight=w)
        pred[te] = m.predict(Xo[te])

    err = np.abs(pred - yo)
    mae = float(err.mean())
    print("\n[联合训练 strict nested] n_official=%d n_community=%d w=%.2f" %
          (len(yo), len(com), args.community_weight), flush=True)
    print("  MAE %.4f  (pde 同特征纯官谱 baseline 0.6405)" % mae, flush=True)

    # bootstrap vs baseline 0.6405 的近似（用逐谱误差分布对比固定基线均值）
    # 更严格的是与 pde 逐谱误差配对，需保存其预测；这里先给 Δ 的点估计与 CI
    d = []
    for _ in range(3000):
        i = rng.randint(0, len(err), len(err))
        d.append(err[i].mean() - 0.6405)
    d.sort()
    lo, hi = d[75], d[2925]
    print("  Δ vs pde0.6405 %+.4f CI[%+.4f,%+.4f] %s" %
          (mae - 0.6405, lo, hi,
           "显著超过" if hi < 0 else ("显著更差" if lo > 0 else "不显著")),
          flush=True)

    os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
    with io.open(os.path.join(ROOT, "logs", "joint-training.json"), "w",
                 encoding="utf-8") as f:
        json.dump({"n_official": len(yo), "n_community": len(com),
                   "weight": args.community_weight, "mae": mae,
                   "delta_ci": [lo, hi], "baseline": 0.6405},
                  f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
