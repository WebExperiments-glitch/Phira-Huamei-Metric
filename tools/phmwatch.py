#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
phmwatch —— Phira 档案库巡检器

【为什么是「档案库」而不是「采集器」】
    Phira 的谱面随时下架。一旦 API 返回 404，谱面就永久消失——
    除非我们在此之前存过。所以真正的任务是：
        持续盯着在线清单，抢在消失之前把东西拿下来。

【一次巡检做什么】
    1. 抓全量在线清单（约 328 页 / 9,800 张，并发翻页）
    2. 与上次快照 diff：
        新增 = 本次 − 上次  → 从没见过的谱，必须立即归档
        消失 = 上次 − 本次  → 已下架，标记 retired_at，但存档保留
        仍在 = 交集        → 只更新元数据（定数会被改、档位会被调）
    3. 写生命周期表 lifecycle.jsonl：每张谱的 first_seen / last_seen / retired_at
    4. 快照落盘 snapshots/<时间戳>.jsonl（可回溯任意时刻的在线状态）

【失败分类】（用户要求：必须写清是下架还是别的原因）
    not_found  —— 谱面已下架（永久，不重试）。这是「考古证据」，单独统计。
    network    —— 网络抖动，可重试
    timeout    —— 超时，可重试
    rate_limit —— 被限流，退避后重试
    parse      —— 返回体异常，需人工看

用法：
    python tools/phmwatch.py inspect                  # 巡检一次，只报告
    python tools/phmwatch.py inspect --download       # 巡检 + 自动下载新增
    python tools/phmwatch.py history                  # 看历史快照
    python tools/phmwatch.py lifecycle --retired      # 看已下架的谱
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import os
import random
import ssl
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API = "https://api.phira.cn/chart"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(compatible; phm-archive/1.0)")
PAGE_SIZE = 30

# 默认校验证书（实测 Phira 证书链正常）；仅在显式环境变量下关闭。
CTX = ssl.create_default_context()
if os.environ.get("PHM_CRAWLER_VERIFY_SSL", "true").lower() in ("0", "false", "no"):
    CTX.check_hostname = False
    CTX.verify_mode = ssl.CERT_NONE


def now_iso():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def classify(exc) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 404:
            return "not_found"
        if exc.code == 403:
            return "forbidden"
        if exc.code in (429, 503):
            return "rate_limit"
        return "http_%d" % exc.code
    name = type(exc).__name__
    if "Timeout" in name or "timeout" in name:
        return "timeout"
    if "SSL" in name or "Certificate" in name:
        return "ssl"
    if "JSONDecode" in name:
        return "parse"
    return "network"


def fetch_page(page: int, retries: int = 4):
    """取一页。返回 (results, count, err)。"""
    url = "%s?page=%d&pageNum=%d&order=-created" % (API, page, PAGE_SIZE)
    last = "unknown"
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30, context=CTX) as r:
                d = json.loads(r.read().decode("utf-8"))
            return d.get("results") or [], int(d.get("count") or 0), None
        except Exception as e:  # noqa: BLE001
            last = classify(e)
            if last in ("not_found", "forbidden", "parse"):
                break
            if attempt < retries - 1:
                time.sleep(min(1.2 * (2 ** attempt), 20) + random.uniform(0, 0.6))
    return None, 0, last


def crawl_online(workers: int = 24):
    """抓全量在线清单。返回 (rows, count, failures)。"""
    rows, failures = [], []
    first, total, err = fetch_page(1)
    if err:
        raise RuntimeError("首页取不到：%s" % err)
    rows.extend(first)
    pages = (total + PAGE_SIZE - 1) // PAGE_SIZE
    print("[watch] 在线 %d 张 / %d 页" % (total, pages), flush=True)

    done = 1
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fetch_page, p): p for p in range(2, pages + 1)}
        for fut in as_completed(futs):
            p = futs[fut]
            res, _, e = fut.result()
            done += 1
            if e:
                failures.append((p, e))
            else:
                rows.extend(res)
            if done % 40 == 0:
                print("  %d/%d 页  %d 条  %d 失败"
                      % (done - 1, pages, len(rows), len(failures)), flush=True)
    return rows, total, failures


def latest_snapshot(snapdir: str):
    if not os.path.isdir(snapdir):
        return None, None
    files = sorted(f for f in os.listdir(snapdir) if f.endswith(".jsonl"))
    if not files:
        return None, None
    p = os.path.join(snapdir, files[-1])
    rows = []
    for line in io.open(p, encoding="utf-8"):
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return p, rows


def load_lifecycle(path: str):
    data = {}
    if os.path.exists(path):
        for line in io.open(path, encoding="utf-8"):
            try:
                d = json.loads(line)
                data[int(d["id"])] = d
            except (json.JSONDecodeError, KeyError, ValueError):
                continue
    return data


def write_lifecycle(path: str, data: dict):
    tmp = path + ".tmp"
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as f:
        for cid in sorted(data):
            f.write(json.dumps(data[cid], ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def cmd_inspect(args):
    base = args.out
    snapdir = os.path.join(base, "meta", "snapshots")
    os.makedirs(snapdir, exist_ok=True)
    life_path = os.path.join(base, "meta", "lifecycle.jsonl")

    t0 = time.time()
    rows, total, failures = crawl_online(args.workers)
    el = time.time() - t0
    if failures:
        print("[warn] %d 页失败：" % len(failures), failures[:5], flush=True)

    # 先读上一个快照（必须在写本次快照之前，否则会读到刚写的、diff 永远为 0）
    prev_path, prev_rows = latest_snapshot(snapdir)
    prev = {}
    if prev_rows:
        prev = {int(r["id"]): r for r in prev_rows if r.get("id") is not None}

    # 写本次快照
    stamp = dt.datetime.now().strftime("%Y%m%dT%H%M%S")
    snap_path = os.path.join(snapdir, stamp + ".jsonl")
    with io.open(snap_path, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("[watch] 抓取 %d 条（API count=%d）%.1fs → %s"
          % (len(rows), total, el, os.path.basename(snap_path)), flush=True)

    cur = {int(r["id"]): r for r in rows if r.get("id") is not None}

    added = sorted(set(cur) - set(prev)) if prev else []
    gone = sorted(set(prev) - set(cur)) if prev else []

    # 元数据变更（定数/档位/谱师）
    changed = []
    if prev:
        for cid in set(cur) & set(prev):
            a, b = cur[cid], prev[cid]
            if (a.get("difficulty") != b.get("difficulty")
                    or a.get("level") != b.get("level")
                    or a.get("charter") != b.get("charter")):
                changed.append((cid, b.get("difficulty"), a.get("difficulty")))

    # 生命周期
    life = load_lifecycle(life_path)
    ts = now_iso()
    for cid, r in cur.items():
        e = life.get(cid) or {"id": cid, "first_seen": ts, "retired_at": None,
                              "seen_days": 0, "name": r.get("name")}
        e["last_seen"] = ts
        e["seen_days"] = int(e.get("seen_days", 0)) + 1
        e["difficulty"] = r.get("difficulty")
        e["level"] = r.get("level")
        e["charter"] = r.get("charter")
        e["name"] = r.get("name")
        e["retired_at"] = None
        life[cid] = e
    for cid in gone:
        if cid in life:
            life[cid]["retired_at"] = ts
    write_lifecycle(life_path, life)

    # 报告
    print()
    print("═" * 52)
    print("  本次在线        %d" % len(cur))
    if prev:
        print("  上次在线        %d" % len(prev))
        print("  新增（需归档）  %d" % len(added))
        print("  已下架（存档留）%d" % len(gone))
        print("  元数据变更      %d" % len(changed))
        if added:
            print("    新增样例:", added[:8])
        if changed[:5]:
            print("    变更样例:", changed[:5])
    else:
        print("  首次巡检，无基线可比")
    retired_total = sum(1 for v in life.values() if v.get("retired_at"))
    print("  累计已下架      %d（有存档）" % retired_total)
    print("═" * 52)

    # 可选：自动下载新增
    if args.download and added:
        ids_file = os.path.join(base, "logs", "new-ids.txt")
        os.makedirs(os.path.dirname(ids_file), exist_ok=True)
        with io.open(ids_file, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(str(i) for i in added) + "\n")
        print("\n[download] 新增 %d 张 → %s" % (len(added), ids_file))
        print("  运行： phmfetch crawl --ids \"%s\" --out \"%s\" --workers 300 --ramp"
              % (ids_file, base))
    return 0


def cmd_history(args):
    snapdir = os.path.join(args.out, "meta", "snapshots")
    if not os.path.isdir(snapdir):
        print("还没有快照")
        return 0
    files = sorted(f for f in os.listdir(snapdir) if f.endswith(".jsonl"))
    print("共 %d 个快照：" % len(files))
    for f in files[-12:]:
        p = os.path.join(snapdir, f)
        n = sum(1 for _ in io.open(p, encoding="utf-8"))
        print("  %s  %5d 张  %.1f KB"
              % (f.replace(".jsonl", ""), n, os.path.getsize(p) / 1024))
    return 0


def cmd_lifecycle(args):
    path = os.path.join(args.out, "meta", "lifecycle.jsonl")
    if not os.path.exists(path):
        print("还没有生命周期数据")
        return 0
    rows = [json.loads(l) for l in io.open(path, encoding="utf-8") if l.strip()]
    retired = [r for r in rows if r.get("retired_at")]
    print("总计 %d 张 · 已下架 %d 张 · 仍在 %d 张"
          % (len(rows), len(retired), len(rows) - len(retired)))
    if args.retired:
        print("\n已下架清单（按定数排序）：")
        retired.sort(key=lambda r: -(r.get("difficulty") or 0))
        for r in retired[:30]:
            print("  %-8s %-6s %-28s 下架于 %s"
                  % (r["id"], r.get("difficulty"), (r.get("name") or "")[:28],
                     (r.get("retired_at") or "")[:10]))
    return 0


def main():
    ap = argparse.ArgumentParser(description="Phira 档案库巡检器")
    ap.add_argument("--out", default=r"G:\PHM-DATA", help="档案库根目录")
    sub = ap.add_subparsers(dest="cmd")

    def add_out(p):
        # 让 --out 放在子命令前后都能用（argparse 默认只认父级）
        p.add_argument("--out", default=None, help="档案库根目录")

    p = sub.add_parser("inspect", help="巡检一次")
    add_out(p)
    p.add_argument("--download", action="store_true", help="生成新增清单")
    p.add_argument("--workers", type=int, default=24)
    p.set_defaults(fn=cmd_inspect)

    p = sub.add_parser("history", help="看历史快照")
    add_out(p)
    p.set_defaults(fn=cmd_history)

    p = sub.add_parser("lifecycle", help="看生命周期")
    add_out(p)
    p.add_argument("--retired", action="store_true", help="列出已下架")
    p.set_defaults(fn=cmd_lifecycle)

    args = ap.parse_args()
    # 子命令级 --out 会覆盖父级（同名字段，argparse 以后出现的为准）
    if getattr(args, "out", None):
        pass
    else:
        args.out = r"G:\PHM-DATA"
    if not getattr(args, "fn", None):
        ap.print_help()
        return 0
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
