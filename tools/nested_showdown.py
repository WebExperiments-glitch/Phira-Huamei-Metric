#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
严格 nested 三方对决：谁的特征真的更强

口径：外层 GroupKFold(by song) 5 折，内层 4 折只在训练折拟合 isotonic。
      测试折标签**从不进入任何拟合**（包括校准）。

三方：
  A 我们的 55 维（data/official.jsonl 数值列）
  B pde 的 120 维（D:/official-pde-feats.jsonl）
  C 合并 A+B（去重同名列）→ 看 1+1 是否 >2

配对 bootstrap（谱面抽样 3000 次）给 ΔMAE 的 95% CI。
CI 不跨 0 才可下结论（AGENTS.md 硬约束 4）。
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
DROP = {"song_id", "name", "composer", "charter", "level", "difficulty",
        "n_features"}


def load(path):
    return [json.loads(l) for l in io.open(path, encoding="utf-8") if l.strip()]


def nested(rows, feats, tag, trees=700, use_iso=True):
    X = np.nan_to_num(np.array([[float(r.get(f) or 0) for f in feats] for r in rows]))
    y = np.array([float(r["difficulty"]) for r in rows])
    g = np.array([r["song_id"] for r in rows])
    outer = list(GroupKFold(n_splits=5).split(X, y, g))
    p = np.full(len(y), np.nan)

    for tr, te in outer:
        m = GradientBoostingRegressor(n_estimators=trees, learning_rate=0.03,
                                      max_depth=4, subsample=0.85,
                                      min_samples_leaf=6, random_state=0)
        m.fit(X[tr], y[tr])
        raw = m.predict(X[te])
        if use_iso:
            inner = list(GroupKFold(n_splits=4).split(X[tr], y[tr], g[tr]))
            ip = np.full(len(tr), np.nan)
            for itr, ite in inner:
                mi = GradientBoostingRegressor(n_estimators=300, learning_rate=0.03,
                                               max_depth=4, subsample=0.85,
                                               min_samples_leaf=6, random_state=1)
                mi.fit(X[tr][itr], y[tr][itr])
                ip[ite] = mi.predict(X[tr][ite])
            iso = IsotonicRegression(out_of_bounds="clip").fit(ip, y[tr])
            lo, hi = float(ip.min()), float(ip.max())
            grid = np.linspace(lo, hi, 257)
            vals = np.clip(iso.predict(grid), -20, 40)
            raw = np.interp(np.clip(raw, lo, hi), grid, vals)
        p[te] = raw

    err = np.abs(p - y)
    print("  %-18s features=%3d  MAE %.4f" % (tag, len(feats), err.mean()),
          flush=True)
    return err


def boot_diff(a, b, label):
    d = []
    for _ in range(3000):
        i = rng.randint(0, len(a), len(a))
        d.append(a[i].mean() - b[i].mean())
    d.sort()
    lo, hi = d[75], d[2925]
    sig = "显著" if lo > 0 or hi < 0 else "不显著"
    print("  %s Δ%+.4f CI[%+.4f,%+.4f] %s" %
          (label, a.mean() - b.mean(), lo, hi, sig), flush=True)
    return [lo, hi]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ours", default="data/official.jsonl")
    ap.add_argument("--pde", default="D:/official-pde-feats.jsonl")
    args = ap.parse_args()

    ours = [json.loads(l) for l in io.open(os.path.join(ROOT, args.ours), encoding="utf-8") if l.strip()]
    pde = load(args.pde)

    # 按 (song_id, level) 对齐；pde 特征里 song_id 可能带 .0 后缀
    def norm_sid(s):
        return s[:-2] if s.endswith(".0") else s
    pmap = {(norm_sid(r["song_id"]), r["level"]): r for r in pde}
    merged = []
    for r in ours:
        k = (r["song_id"], r["level"])
        if k in pmap:
            x = dict(r)
            for f, v in pmap[k].items():
                if f not in x:
                    x[f] = v
            merged.append(x)
    print("[align] ours=%d pde=%d merged=%d" % (len(ours), len(pde), len(merged)), flush=True)

    of = [k for k in ours[0] if k not in DROP and isinstance(ours[0][k], (int, float))]
    pf = [k for k in pde[0] if k not in DROP and isinstance(pde[0][k], (int, float))]
    mf = [k for k in merged[0] if k not in DROP and isinstance(merged[0][k], (int, float))]

    print("\n[nested strict, 5-fold outer by song, 4-fold inner iso]", flush=True)
    e_ours = nested(ours, of, "ours")
    e_pde = nested(pde, pf, "pde")
    e_merge = nested(merged, mf, "merged")

    print("\n[paired bootstrap]", flush=True)
    ci1 = boot_diff(e_pde, e_ours, "pde−ours")
    ci2 = boot_diff(e_merge, e_ours, "merged−ours")
    ci3 = boot_diff(e_merge, e_pde, "merged−pde")

    out = {"n": len(merged), "n_features": {"ours": len(of), "pde": len(pf),
                                            "merged": len(mf)},
           "mae": {"ours": float(e_ours.mean()), "pde": float(e_pde.mean()),
                   "merged": float(e_merge.mean())},
           "ci": {"pde-ours": ci1, "merged-ours": ci2, "merged-pde": ci3}}
    with io.open(os.path.join(ROOT, "logs", "nested-showdown.json"), "w",
                 encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("[saved] logs/nested-showdown.json", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
