#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""搭建 pde 完整训练所需的数据目录（用我们的官谱 + 高难社区谱）。"""
import csv
import io
import json
import os
import shutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = r"G:/phm-pde-data"
RAW = r"G:/phm-charts-raw"


def main():
    for d in ("chart", "info", "phira/json_unranked_4star",
              "phira/json", "test_charts"):
        os.makedirs(os.path.join(BASE, d), exist_ok=True)

    # 官谱
    src = os.path.join(ROOT, "_research", "pgr", "chart")
    n = 0
    for song in os.listdir(src):
        sd = os.path.join(src, song)
        if not os.path.isdir(sd):
            continue
        dst = os.path.join(BASE, "chart", song)
        os.makedirs(dst, exist_ok=True)
        for f in os.listdir(sd):
            if f.endswith(".json"):
                shutil.copy2(os.path.join(sd, f), os.path.join(dst, f))
                n += 1
    print("[official]", n, flush=True)

    # difficulty.tsv
    table = {}
    for line in io.open(os.path.join(ROOT, "data", "official.jsonl"), encoding="utf-8"):
        d = json.loads(line)
        table.setdefault(d["song_id"], {})[d["level"]] = d["difficulty"]
    with io.open(os.path.join(BASE, "info", "difficulty.tsv"), "w",
                 encoding="utf-8", newline="\n") as f:
        for sid, lv in table.items():
            vals = [lv.get(k, 0) for k in ("EZ", "HD", "IN", "AT")]
            f.write("\t".join([sid] + [str(v) for v in vals]) + "\n")
    print("[tsv]", len(table), flush=True)

    # 高难社区谱（>=17.6，pde 标度锚点起点）
    comm = [json.loads(l) for l in io.open(
        r"D:/community-pde-feats.jsonl", encoding="utf-8") if l.strip()]
    sel = [r for r in comm if float(r.get("difficulty") or 0) >= 17.6]
    cp = os.path.join(BASE, "phira", "v130d_manifest17plus_predictions.csv")
    n = 0
    with io.open(cp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "diff(高手表)", "name", "role"])
        for r in sel:
            cid = str(r["id"])
            s = os.path.join(RAW, cid, "chart.json")
            if not os.path.exists(s):
                continue
            shutil.copy2(s, os.path.join(
                BASE, "phira", "json_unranked_4star", cid + ".json"))
            w.writerow([cid, r["difficulty"], r.get("name") or "", "train"])
            n += 1
    print("[community]", n, "/", len(sel), flush=True)

    with io.open(os.path.join(BASE, "phira", "ranked_compare.csv"), "w",
                 encoding="utf-8-sig", newline="") as f:
        f.write("id,diff,name\n")


if __name__ == "__main__":
    main()
