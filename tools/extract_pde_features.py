#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
官谱 → pde 风格 120 维特征（同口径 A/B 的第一步）

数据源：_research/pgr/chart/<song>.0/<LV>.json（1,057 张官谱 PGR 格式）
特征器：_research/pde-src/rating/features.py（竞品源码，只读复用）
标的：data/official.jsonl 的 difficulty（按 song_id + level 对齐）

输出：data/official-pde-feats.jsonl（每行 id / song_id / level / difficulty / 120 特征）

⚠ 这是「拿竞品的特征口径 + 我们的数据」做同口径对照，
   不是抄模型——A/B 里模型仍是我们自己训练的。
"""
import argparse
import glob
import io
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "_research", "pde-src"))

from rating.charts import load_chart       # noqa: E402
from rating.features import extract        # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chart-dir", default="_research/pgr/chart")
    ap.add_argument("--official", default="data/official.jsonl")
    ap.add_argument("--out", default="data/official-pde-feats.jsonl")
    args = ap.parse_args()

    # 官谱标签：song_id + level → difficulty
    label = {}
    for line in io.open(os.path.join(ROOT, args.official), encoding="utf-8"):
        try:
            d = json.loads(line)
            label[(d["song_id"], d["level"])] = float(d["difficulty"])
        except (json.JSONDecodeError, KeyError, ValueError):
            pass
    print("[labels]", len(label), flush=True)

    files = sorted(glob.glob(os.path.join(ROOT, args.chart_dir, "*", "*.json")))
    print("[charts]", len(files), flush=True)

    out = []
    t0 = time.time()
    for i, p in enumerate(files, 1):
        song = os.path.basename(os.path.dirname(p))
        # 目录名形如 <song_id>.0，official.jsonl 的 song_id 不带 .0
        sid = song[:-2] if song.endswith(".0") else song
        lv = os.path.splitext(os.path.basename(p))[0]
        key = (sid, lv)
        if key not in label:
            continue
        try:
            chart = load_chart(p)
            feats = extract(chart)
        except Exception as e:  # noqa: BLE001
            if i <= 3:
                print("  [fail]", p, type(e).__name__, str(e)[:80], flush=True)
            continue
        row = {"song_id": sid, "level": lv,
               "difficulty": label[key], "n_features": len(feats)}
        row.update(feats)
        out.append(row)
        if i % 200 == 0:
            print("  %d/%d  %.0fs  ok=%d" % (i, len(files), time.time() - t0,
                                             len(out)), flush=True)

    op = os.path.join(ROOT, args.out)
    os.makedirs(os.path.dirname(op), exist_ok=True)
    with io.open(op, "w", encoding="utf-8", newline="\n") as f:
        for r in out:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("[done] %d 张 · %.0fs → %s" % (len(out), time.time() - t0, op),
          flush=True)
    if out:
        print("  特征数:", out[0]["n_features"], flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
