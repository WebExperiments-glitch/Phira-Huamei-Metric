#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""选一个「社区标准人」当社区尺子的锚点谱师。

用户判据（2026-12-16）：
  1. 谱子多（作品数）
  2. 质量高（玩家评分 rating）
  3. 玩的人多（ratingCount）
  4. 来 Phira 早（最早作品的 created）

⚠ 这是「选人」，不是「算难度模型」。文档依据：
  docs/结果/游戏设计-谱师神灯.md（笔迹真实，AUC 0.711）
  docs/结果/ge8谱师-个人尺子可用.md（≥8 张个人尺子可用）
  docs/结果/三把尺子-终裁与产品骨架.md（社区排序 ρ=0.768）

不删任何数据，只输出候选排名。
"""
import argparse
import collections
import datetime as dt
import io
import json
import os
import statistics

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def pct_rank(values):
    """返回 {值: 百分位 0~1}，允许并列取平均秩。"""
    order = sorted(values)
    n = len(order)
    out = {}
    i = 0
    while i < n:
        j = i
        while j < n and order[j] == order[i]:
            j += 1
        rank = (i + j - 1) / 2 / max(1, n - 1) if n > 1 else 1.0
        out[order[i]] = rank
        i = j
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-charts", type=int, default=8)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    # community 是特征+评分真源
    comm = []
    for line in io.open(os.path.join(ROOT, "data", "community.jsonl"), encoding="utf-8"):
        try:
            comm.append(json.loads(line))
        except json.JSONDecodeError:
            pass

    # charts.jsonl 有 created（上传时间）
    created = {}
    cp = os.path.join(ROOT, "data", "crawl", "charts.jsonl")
    if os.path.exists(cp):
        for line in io.open(cp, encoding="utf-8"):
            try:
                d = json.loads(line)
                created[int(d["id"])] = d.get("created")
            except (json.JSONDecodeError, KeyError, ValueError):
                pass

    # 按谱师聚合
    g = collections.defaultdict(list)
    for r in comm:
        c = (r.get("charter") or "").strip()
        if c:
            g[c].append(r)

    pool = {c: rs for c, rs in g.items() if len(rs) >= args.min_charts}
    print("[pool] 谱师总数 %d · 作品≥%d 的 %d 人" %
          (len(g), args.min_charts, len(pool)))

    rows = []
    for c, rs in pool.items():
        ratings = [num(r.get("rating")) for r in rs if num(r.get("rating")) > 0]
        counts = [num(r.get("ratingCount")) for r in rs]
        dates = sorted(
            created.get(int(r["id"])) or r.get("fetched_at") or ""
            for r in rs if created.get(int(r["id"])) or r.get("fetched_at")
        )
        first = dates[0][:10] if dates else ""
        # 质量：评分中位（不是均值，防刷）；玩家数：总 ratingCount
        rows.append({
            "charter": c,
            "n": len(rs),
            "rating_med": statistics.median(ratings) if ratings else 0,
            "rating_mean": statistics.mean(ratings) if ratings else 0,
            "players_total": int(sum(counts)),
            "players_med": statistics.median(counts) if counts else 0,
            "first_date": first,
            "n_rated": len(ratings),
        })

    # 四项百分位：作品数、评分中位、玩家总数、时间早（日期越早分越高）
    for key in ("n", "rating_med", "players_total"):
        pr = pct_rank([r[key] for r in rows])
        for r in rows:
            r[key + "_pct"] = pr[r[key]]
    dates = [r["first_date"] for r in rows if r["first_date"]]
    date_pr = pct_rank(dates)
    for r in rows:
        # 早 = 1 - 晚的百分位
        r["early_pct"] = 1 - date_pr.get(r["first_date"], 0.5) if r["first_date"] else 0.5

    # 加权：作品 0.25 / 质量 0.3 / 热度 0.3 / 早 0.15
    for r in rows:
        r["score"] = round(
            0.25 * r["n_pct"] + 0.30 * r["rating_med_pct"] +
            0.30 * r["players_total_pct"] + 0.15 * r["early_pct"], 4)
    rows.sort(key=lambda r: -r["score"])

    print()
    print("%-4s %-20s %5s %7s %8s %10s %11s %7s" %
          ("#", "谱师", "作品", "评分中位", "玩家总数", "首个上传", "早", "综合"))
    for i, r in enumerate(rows[:25], 1):
        print("%-4d %-20s %5d %7.3f %8d %10s %11.2f %7.4f" %
              (i, r["charter"][:20], r["n"], r["rating_med"],
               r["players_total"], r["first_date"], r["early_pct"], r["score"]))

    if args.out:
        with io.open(args.out, "w", encoding="utf-8", newline="\n") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print("\n[saved]", args.out)


if __name__ == "__main__":
    main()
