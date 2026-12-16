#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""社区谱 → pde 120 维特征（从容错恢复的 chart.json 目录）"""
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
    ap.add_argument("--charts", default="G:/phm-charts-raw")
    ap.add_argument("--community", default="data/community.jsonl")
    ap.add_argument("--out", default="D:/community-pde-feats.jsonl")
    ap.add_argument("--workers", type=int, default=1)
    args = ap.parse_args()

    label = {}
    for line in io.open(os.path.join(ROOT, args.community), encoding="utf-8"):
        try:
            d = json.loads(line)
            y = float(d.get("difficulty") or 0)
            if 0 < y <= 20:
                label[str(d["id"])] = (y, d)
        except (json.JSONDecodeError, KeyError, ValueError):
            pass
    print("[labels]", len(label), flush=True)

    files = glob.glob(os.path.join(args.charts, "*", "chart.json"))
    print("[charts]", len(files), flush=True)

    out = []
    t0 = time.time()
    for i, p in enumerate(files, 1):
        cid = os.path.basename(os.path.dirname(p))
        if cid not in label:
            continue
        y, meta = label[cid]
        try:
            f = extract(load_chart(p))
        except Exception:
            continue
        row = {"id": int(cid), "song_id": "community_" + cid,
               "difficulty": y, "charter": meta.get("charter")}
        row.update(f)
        out.append(row)
        if i % 1000 == 0:
            print("  %d/%d  %.0fs  ok=%d" % (i, len(files),
                                             time.time() - t0, len(out)), flush=True)

    with io.open(args.out, "w", encoding="utf-8", newline="\n") as fp:
        for r in out:
            fp.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("[done] %d 张 · %.0fs → %s" % (len(out), time.time() - t0, args.out),
          flush=True)


if __name__ == "__main__":
    main()
