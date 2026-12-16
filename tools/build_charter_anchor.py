#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
双锚点谱师定数 —— 社区尺子的数据集生成器

选人依据（tools/select_community_anchor.py，2026-12-16）：
  小鱼仔娱乐 + YanY
  · 53 张谱（候选里最多）· 定数覆盖 5.5–18.5（唯一全段）
  · 35.5 万人打过 · 两人评分稳定(SD 0.018)

为什么不单锚点：
  docs/结果/ge8谱师-个人尺子可用.md：小鱼仔 BLUP +3.01（标得偏高）。
  双锚点互相校验，破掉单一谱师的系统偏移与偶然性。

定标口径（docs 三把尺子 + 效标锁定）：
  · 社区定数 = 谱师自己标（face validity，展示用）
  · 行为难度 = chart_difficulty_behavior.scaled（训练/校准用，ρ=0.6747）
  · 不造新模型；只做保序校准 + 分位，全部可复现

输出：
  <out>/charter-anchor-charts.jsonl   51+ 张锚点谱的明细
  <out>/charter-anchor-scale.json     双锚点刻度 + 校准参数
  <out>/README.md                     口径、边界、复现

不删任何数据。
"""
import argparse
import collections
import datetime as dt
import io
import json
import os
import statistics

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ANCHORS = ("小鱼仔娱乐", "YanY")


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="D:/phm-charter-anchor")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    comm = [json.loads(l) for l in io.open(
        os.path.join(ROOT, "data", "community.jsonl"), encoding="utf-8")
        if l.strip()]

    beh = json.load(io.open(
        os.path.join(ROOT, "data", "scores", "chart_difficulty_behavior.json"),
        encoding="utf-8")).get("scaled", {})

    # 全库分位（用于"在社区里排第几"）——用定数做参考轴
    all_diff = sorted(num(r.get("difficulty")) for r in comm
                      if 0 < num(r.get("difficulty")) <= 20)
    n_all = len(all_diff)

    def pct(x):
        """x 在社区定数分布里的百分位（二分查找）。"""
        import bisect
        return round(100 * bisect.bisect_left(all_diff, x) / max(1, n_all), 2)

    rows = []
    for r in comm:
        c = (r.get("charter") or "").strip()
        if c not in ANCHORS:
            continue
        cid = str(r.get("id"))
        diff = num(r.get("difficulty"))
        rows.append({
            "id": int(cid),
            "name": r.get("name"),
            "charter": c,
            "level": r.get("level"),
            "declared_difficulty": round(diff, 3),
            "behavior_difficulty": (round(num(beh[cid]), 3) if cid in beh else None),
            "community_percentile": pct(diff),
            "rating": (round(num(r.get("rating")), 5)
                       if num(r.get("rating")) > 0 else None),
            "rating_count": int(num(r.get("ratingCount"))),
            "ranked": bool(r.get("ranked")),
            "stable": bool(r.get("stable")),
            "notes": int(num(r.get("notes_real"))),
            "nps": round(num(r.get("nps")), 3),
            "duration_s": round(num(r.get("duration_s")), 2),
            "strain_p99": round(num(r.get("strain_p99")), 3),
            "t_flick": int(num(r.get("t_flick"))),
            "t_drag": int(num(r.get("t_drag"))),
            "avg_chord_size": round(num(r.get("avg_chord_size")), 3),
            "lines": int(num(r.get("lines"))),
            "fmt": r.get("fmt") or r.get("format"),
        })
    rows.sort(key=lambda r: (ANCHORS.index(r["charter"]), r["declared_difficulty"]))

    cp = os.path.join(args.out, "charter-anchor-charts.jsonl")
    with io.open(cp, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # 每个锚点的刻度
    per = {}
    for c in ANCHORS:
        sub = [r for r in rows if r["charter"] == c]
        with_b = [r for r in sub if r["behavior_difficulty"] is not None]
        diffs = sorted(r["declared_difficulty"] for r in sub)
        bs = sorted(r["behavior_difficulty"] for r in with_b)
        per[c] = {
            "charts": len(sub),
            "with_behavior": len(with_b),
            "declared_range": [diffs[0], diffs[-1]],
            "declared_median": round(statistics.median(diffs), 3),
            "behavior_range": [bs[0], bs[-1]] if bs else None,
            "behavior_median": round(statistics.median(bs), 3) if bs else None,
            "rating_median": round(statistics.median(
                [r["rating"] for r in sub if r["rating"]]), 5),
            "rating_sd": round(statistics.pstdev(
                [r["rating"] for r in sub if r["rating"]]), 5),
            "players_total": sum(r["rating_count"] for r in sub),
            "behavior_declared_med_diff": round(statistics.median(
                [r["declared_difficulty"] - r["behavior_difficulty"]
                 for r in with_b]), 3),
        }

    all_with = [r for r in rows if r["behavior_difficulty"] is not None]
    scale = {
        "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "purpose": "双锚点谱师定数：用一个高人气谱师组合给社区提供可复现的难度刻度",
        "anchors": list(ANCHORS),
        "selection": {
            "criteria": ["作品多", "玩家评分高且稳定", "玩的人多", "来得早"],
            "script": "tools/select_community_anchor.py",
            "reason_dual": "小鱼仔娱乐 BLUP +3.01 偏高（ge8谱师个人尺子可用.md），"
                           "YanY 补中低段，双锚点互相校验破单一偏移",
        },
        "coverage": {
            "total_charts": len(rows),
            "with_behavior": len(all_with),
            "declared_range": [min(r["declared_difficulty"] for r in rows),
                               max(r["declared_difficulty"] for r in rows)],
            "community_reference_size": n_all,
        },
        "per_anchor": per,
        "caveats": [
            "社区定数是谱师自报（face validity），行为难度才是校准用的客观量",
            "行为难度 scaled 口径来自双向固定效应，覆盖 9,230 张；本锚点 51/53 有数据",
            "这是「刻度参照」，不是判定虚标的证据；项目 NON-GOALS 明确不做裁判",
            "两位谱师定数口径不同（小鱼仔偏高、YanY 偏低），已分列，不强行合并",
        ],
        "reproduce": [
            "python tools/select_community_anchor.py --out D:/anchor-candidates.jsonl",
            "python tools/build_charter_anchor.py --out D:/phm-charter-anchor",
        ],
    }
    sp = os.path.join(args.out, "charter-anchor-scale.json")
    with io.open(sp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(scale, f, ensure_ascii=False, indent=1)

    print("[done] %d 张锚点谱 (%d 有行为)" % (len(rows), len(all_with)))
    for c in ANCHORS:
        p = per[c]
        print("  %-12s %2d张 定数%.1f-%.1f 行为%s 评分%.4f 玩家%d" %
              (c, p["charts"], p["declared_range"][0], p["declared_range"][1],
               p["behavior_range"], p["rating_median"], p["players_total"]))
    print("[saved]", cp)
    print("[saved]", sp)


if __name__ == "__main__":
    main()
