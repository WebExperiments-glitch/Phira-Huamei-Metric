#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
phmarchive —— Phira 数字档案库守护进程

【核心认知】
    Phira 的谱面和它的玩家成绩是**同一条命**：
        谱面下架 → /record/query/<id> 也返回 404 → 成绩永久消失。
    所以抢的不是"文件"，是"这一张谱存在过的全部痕迹"。

【全天候循环】
    每一轮：
      ① 巡检     抓在线清单，diff 出 新增 / 下架 / 元数据变更
      ② 抢谱面   新增 → 调 Go 下载器（300 并发，可配 600）
      ③ 抢成绩   新增 → 全量爬（新谱成绩最少，优先拿全）
      ④ 补增量   老谱 → 只查 count，涨了才爬新增页（省 99% 请求）

【为什么老谱不能每轮全查】
    9,800 张 × 一次 count 请求 = 5 分钟，每轮都做没意义。
    分层：
      hot   最近 14 天上传 → 每轮查
      warm  14~90 天        → 每 6 轮查一次
      cold  90 天以上        → 每 48 轮查一次
    这样单轮成本从 5 分钟降到 40 秒。

【增量语义】（用户要求：没有的存，有的跳过）
    谱面：source.pez 存在且非空 → skip（文件不变）
    成绩：count 比上次多 → 只爬新增页；没变 → skip
    下架：not_found → 标记 retired_at，存档保留，不再重试

用法：
    python tools/phmarchive.py once            # 跑一轮
    python tools/phmarchive.py daemon          # 常驻（默认 10 分钟一轮）
    python tools/phmarchive.py daemon --interval 300 --workers 600
    python tools/phmarchive.py status
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import os
import random
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

try:
    import msvcrt  # Windows 单实例锁
except ImportError:
    msvcrt = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API = "https://api.phira.cn"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(compatible; phm-archive/1.0)")
PAGE_SIZE = 30
# 单张谱内部的翻页并发。总并发 ≈ score_workers × SCORE_PAGE_WORKERS。
# 实测：48 × 6 = 288 请求并发，Phira 稳定；再往上开始出 network 错误。
SCORE_PAGE_WORKERS = 6
GOPHER = os.path.join(ROOT, "phm-crawler", "go", "phmfetch", "phmfetch.exe")

# 默认校验证书。实测 api.phira.cn / phira.5wyxi.com 证书链正常，
# 无需关闭校验；仅当环境证书链异常时显式设 PHM_CRAWLER_VERIFY_SSL=false。
CTX = ssl.create_default_context()
if os.environ.get("PHM_CRAWLER_VERIFY_SSL", "true").lower() in ("0", "false", "no"):
    CTX.check_hostname = False
    CTX.verify_mode = ssl.CERT_NONE

LOCK = threading.Lock()
STOP = threading.Event()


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
    n = type(exc).__name__
    if "Timeout" in n or "timeout" in n:
        return "timeout"
    if "SSL" in n or "Certificate" in n:
        return "ssl"
    if "JSONDecode" in n:
        return "parse"
    return "network"


def api(path: str, timeout: int = 30, retries: int = 4):
    """返回 (data, err)。"""
    last = "unknown"
    for attempt in range(retries):
        try:
            req = urllib.request.Request(API + path, headers={
                "User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
                return json.loads(r.read().decode("utf-8")), None
        except Exception as e:  # noqa: BLE001
            last = classify(e)
            if last in ("not_found", "forbidden", "parse"):
                break
            if attempt < retries - 1:
                time.sleep(min(1.2 * (2 ** attempt), 15) + random.uniform(0, 0.5))
    return None, last


# ── 状态文件 ────────────────────────────────────────────────
class State:
    """档案库的全部可变状态，集中一处，原子落盘。"""

    def __init__(self, base: str):
        self.base = base
        self.dir = os.path.join(base, "meta")
        os.makedirs(self.dir, exist_ok=True)
        os.makedirs(os.path.join(base, "logs"), exist_ok=True)
        self.snapdir = os.path.join(self.dir, "snapshots")
        os.makedirs(self.snapdir, exist_ok=True)
        self.lifecycle_path = os.path.join(self.dir, "lifecycle.jsonl")
        self.score_progress_path = os.path.join(self.dir, "score-progress.jsonl")
        self.round_path = os.path.join(self.dir, "rounds.jsonl")

    @staticmethod
    def _read(path):
        out = {}
        if os.path.exists(path):
            for line in io.open(path, encoding="utf-8"):
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                    out[str(d.get("id"))] = d
                except json.JSONDecodeError:
                    continue
        return out

    @staticmethod
    def _write(path, rows: dict):
        tmp = path + ".tmp"
        with io.open(tmp, "w", encoding="utf-8", newline="\n") as f:
            for k in sorted(rows, key=lambda x: (not x.isdigit(),
                                                 int(x) if x.isdigit() else 0)):
                f.write(json.dumps(rows[k], ensure_ascii=False) + "\n")
        os.replace(tmp, path)

    def lifecycle(self):
        return self._read(self.lifecycle_path)

    def save_lifecycle(self, d):
        self._write(self.lifecycle_path, d)

    def scores(self):
        return self._read(self.score_progress_path)

    def save_scores(self, d):
        self._write(self.score_progress_path, d)

    def latest_snapshot(self):
        if not os.path.isdir(self.snapdir):
            return None, {}
        files = sorted(f for f in os.listdir(self.snapdir) if f.endswith(".jsonl"))
        if not files:
            return None, {}
        p = os.path.join(self.snapdir, files[-1])
        rows = {}
        for line in io.open(p, encoding="utf-8"):
            try:
                d = json.loads(line)
                rows[int(d["id"])] = d
            except (json.JSONDecodeError, KeyError, ValueError):
                continue
        return files[-1], rows

    def save_snapshot(self, rows: dict) -> str:
        stamp = dt.datetime.now().strftime("%Y%m%dT%H%M%S")
        p = os.path.join(self.snapdir, stamp + ".jsonl")
        with io.open(p, "w", encoding="utf-8", newline="\n") as f:
            for cid in sorted(rows):
                f.write(json.dumps(rows[cid], ensure_ascii=False) + "\n")
        return stamp

    def log_round(self, rec: dict):
        with io.open(self.round_path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


# ── ① 巡检 ─────────────────────────────────────────────────
def fetch_page(page: int):
    d, e = api("/chart?page=%d&pageNum=%d&order=-created" % (page, PAGE_SIZE))
    if e:
        return None, e
    return d.get("results") or [], None


def inspect(state: State, workers: int = 24, verbose: bool = True):
    """抓在线清单并与上一快照 diff。返回 (cur, added, gone, changed)。"""
    t0 = time.time()
    first, err = fetch_page(1)
    if err:
        raise RuntimeError("首页失败：" + err)
    # count 从首页响应拿
    d0, _ = api("/chart?page=1&pageNum=1")
    total = int((d0 or {}).get("count") or 0)
    pages = max((total + PAGE_SIZE - 1) // PAGE_SIZE, 1)

    rows = list(first)
    fail_pages = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fetch_page, p): p for p in range(2, pages + 1)}
        for fut in as_completed(futs):
            res, e = fut.result()
            if e:
                fail_pages.append((futs[fut], e))
            else:
                rows.extend(res)

    cur = {int(r["id"]): r for r in rows if r.get("id") is not None}
    prev_name, prev = state.latest_snapshot()
    added = sorted(set(cur) - set(prev)) if prev else []
    gone = sorted(set(prev) - set(cur)) if prev else []

    changed = []
    if prev:
        for cid in set(cur) & set(prev):
            a, b = cur[cid], prev[cid]
            if (a.get("difficulty") != b.get("difficulty")
                    or a.get("level") != b.get("level")
                    or a.get("charter") != b.get("charter")):
                changed.append({"id": cid,
                                "diff_old": b.get("difficulty"),
                                "diff_new": a.get("difficulty")})

    state.save_snapshot(cur)
    el = time.time() - t0
    if verbose:
        print("[inspect] 在线 %d · 新增 %d · 下架 %d · 变更 %d · %d页失败 · %.1fs"
              % (len(cur), len(added), len(gone), len(changed), len(fail_pages), el),
              flush=True)
    return cur, added, gone, changed


# ── ② 抢谱面 ───────────────────────────────────────────────
def fetch_charts(state: State, ids: list, workers: int, verbose=True):
    """下载谱面。**含自愈**：Go 断点里的技术失败自动重试，不问人。"""
    if not ids:
        # 即使没有新增，也捞一次失败项——这是「失败自动爬」的关键
        ids = failed_chart_ids(state)
    if not ids:
        return 0
    ids_file = os.path.join(state.base, "logs", "todo-charts.txt")
    with io.open(ids_file, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(str(i) for i in ids) + "\n")
    if not os.path.exists(GOPHER):
        print("[fetch] 找不到 %s，跳过" % GOPHER, flush=True)
        return
    cmd = [GOPHER, "crawl", "--ids", ids_file, "--out", state.base,
           "--workers", str(workers)]
    if verbose:
        print("[fetch] %d 张 → Go 下载器（%d 并发，含失败自愈）"
              % (len(ids), workers), flush=True)
    # 先正常跑；跑完若仍有技术失败，自动 --retry-failed 再扫一轮（最多 3 轮）
    for attempt in range(4):
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=7200)
        tail = (r.stdout or "").strip().split("\n")[-1:] or [""]
        if verbose:
            print("[fetch] pass%d: %s" % (attempt + 1, tail[0][:110]), flush=True)
        left = failed_chart_ids(state, hard_only=True)
        if not left or attempt == 3:
            break
        if verbose:
            print("[heal] %d 张技术失败，自动重试第 %d 次" % (len(left), attempt + 1),
                  flush=True)
        cmd = [GOPHER, "crawl", "--out", state.base, "--workers",
               str(max(24, workers // 4)), "--retry-failed", "--only-err", "network"]


def failed_chart_ids(state: State, hard_only=False):
    """从 Go checkpoint 读**当前仍失败**的项。not_found 是下架，永久跳过。

    ⚠ checkpoint 是 append-only 日志：同一个 id 可能先 fail(network) 后 ok。
    必须按「最后一条记录」判定，否则已修复的 id 会被永久当作失败反复空转
    （2026-12-15 实测：488 个已 ok 的 id 每轮空转 4 次，ok=0 skip=0）。
    """
    p = os.path.join(state.base, "logs", "checkpoint-go.jsonl")
    last = {}
    if not os.path.exists(p):
        return []
    for line in io.open(p, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
            last[int(d["id"])] = d          # 后写覆盖先写 = 最新状态
        except (json.JSONDecodeError, KeyError, ValueError):
            continue
    out = set()
    for cid, d in last.items():
        err = d.get("err") or ""
        if d.get("state") != "fail":
            continue
        if hard_only and err != "network":
            continue
        if err not in ("not_found", "forbidden"):
            out.add(cid)
    return sorted(out)


# ── ③④ 成绩 ───────────────────────────────────────────────
def chart_score_count(cid: int):
    d, e = api("/record/query/%d?page=1&pageNum=1" % cid, timeout=20)
    if e:
        return None, e
    return int(d.get("count") or 0), None


def crawl_scores_for(cid: int, total: int, crawled: int, out_path: str,
                     page_workers: int = 8):
    """把第 crawled+1 条之后的成绩存下来。

    ⚠ 关键：单张谱可能有 6 万条成绩（2,000 页）。串行翻页一张要十几分钟，
    所以谱内也必须并发。实测 6.3 MB / 张，串行时整体只有 ~150 KB/s。
    返回 (新增条数, err)。
    """
    if total <= crawled:
        return 0, None
    start_page = crawled // PAGE_SIZE + 1
    end_page = (total + PAGE_SIZE - 1) // PAGE_SIZE
    pages = list(range(start_page, end_page + 1))
    if not pages:
        return 0, None

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    got = 0
    err = None
    buf = []

    def fetch(p):
        d, e = api("/record/query/%d?page=%d&pageNum=%d" % (cid, p, PAGE_SIZE),
                   timeout=30)
        if e:
            return p, None, e
        return p, d.get("results") or [], None

    with ThreadPoolExecutor(max_workers=page_workers) as ex:
        futs = {ex.submit(fetch, p): p for p in pages}
        results = {}
        for fut in as_completed(futs):
            if STOP.is_set():
                break
            p, recs, e = fut.result()
            if e:
                err = e
                if e in ("not_found", "forbidden"):
                    break
                continue
            results[p] = recs

    # 按页序写出，保证顺序稳定（便于断点续爬和比对）
    with io.open(out_path, "a", encoding="utf-8", newline="\n") as f:
        for p in sorted(results):
            for r in results[p]:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
                got += 1
    return got, err


def run_round(state: State, workers_dl: int, workers_score: int,
              score_budget: int = 0, verbose=True):
    t0 = time.time()
    rec = {"ts": now_iso()}

    # ① 巡检
    try:
        cur, added, gone, changed = inspect(state, workers=24, verbose=verbose)
    except Exception as e:  # noqa: BLE001
        print("[inspect] 失败：%s" % e, flush=True)
        rec["error"] = str(e)
        state.log_round(rec)
        return rec

    life = state.lifecycle()
    ts = now_iso()
    for cid, r in cur.items():
        e = life.get(str(cid)) or {"id": cid, "first_seen": ts}
        e.update({"last_seen": ts, "name": r.get("name"),
                  "difficulty": r.get("difficulty"), "level": r.get("level"),
                  "charter": r.get("charter"), "retired_at": None})
        life[str(cid)] = e
    for cid in gone:
        if str(cid) in life:
            life[str(cid)]["retired_at"] = ts
    state.save_lifecycle(life)

    # ② 抢谱面（新增 + 之前失败但还活着的）
    todo_charts = [i for i in added if str(i) not in {
        str(k) for k, v in life.items() if v.get("retired_at")}]
    # 注意：即使没有新谱也必须调用 fetch_charts——它内部会捞 checkpoint 里的
    # 技术失败自动重试（「失败自动爬」）。加 if 守卫会让自愈永远不触发（实测踩过）。
    fetch_charts(state, todo_charts, workers_dl, verbose=verbose)

    # ③④ 成绩
    sp = state.scores()
    score_targets = []
    # 新谱优先全量
    for cid in added:
        score_targets.append((cid, 0))          # crawled=0 → 全量
    # 老谱分层增量
    now = time.time()
    # 轮次只算一次（原来写在循环里，9,824 次重读整个文件）
    cur_round = 1
    if os.path.exists(state.round_path):
        with io.open(state.round_path, encoding="utf-8") as f:
            cur_round = sum(1 for _ in f) + 1
    added_set = {str(a) for a in added}
    for cid_str, r in cur.items():
        if cid_str in added_set:
            continue
        created = r.get("created") or ""
        try:
            age_days = (now - dt.datetime.fromisoformat(
                created.replace("Z", "+00:00")).timestamp()) / 86400
        except (ValueError, AttributeError):
            age_days = 999
        pr = sp.get(str(cid_str)) or {}
        last_round = pr.get("round", 0)
        if age_days <= 14:
            every = 1
        elif age_days <= 90:
            every = 6
        else:
            every = 48
        if cur_round - last_round >= every:
            score_targets.append((cid_str, pr.get("crawled", 0)))

    if score_budget:
        score_targets = score_targets[:score_budget]

    got_total = 0
    score_errs = {}
    if score_targets:
        if verbose:
            print("[score] %d 张待查（新谱 %d）" % (len(score_targets), len(added)),
                  flush=True)

        def worker(item):
            cid, crawled = item
            cnt, e = chart_score_count(int(cid) if str(cid).isdigit() else cid)
            if e:
                with LOCK:
                    score_errs[e] = score_errs.get(e, 0) + 1
                return None
            if cnt is None:
                return None
            out = os.path.join(state.base, "scores", "%s.jsonl" % cid)
            # 单谱失败自动重试一次（降并发，避免连续过载）
            n, e2 = crawl_scores_for(int(cid), cnt, crawled, out,
                                     page_workers=SCORE_PAGE_WORKERS)
            if e2 and e2 not in ("not_found", "forbidden"):
                time.sleep(1.5)
                n2, e2 = crawl_scores_for(int(cid), cnt, crawled + n, out,
                                          page_workers=max(2, SCORE_PAGE_WORKERS // 3))
                n += n2
            if e2:
                with LOCK:
                    score_errs[e2] = score_errs.get(e2, 0) + 1
            return (str(cid), cnt, (crawled + n))

        with ThreadPoolExecutor(max_workers=workers_score) as ex:
            for r in ex.map(worker, score_targets):
                if not r:
                    continue
                cid, cnt, done = r
                sp[cid] = {"id": cid, "count": cnt, "crawled": done,
                           "updated": now_iso(), "round": cur_round}
                got_total += 1
                if got_total % 200 == 0:
                    state.save_scores(sp)
                    if verbose:
                        print("  成绩进度 %d/%d" % (got_total, len(score_targets)),
                              flush=True)
        state.save_scores(sp)

    el = time.time() - t0
    rec.update({"online": len(cur), "added": len(added), "gone": len(gone),
                "changed": len(changed), "charts_fetched": len(todo_charts),
                "scores_updated": got_total, "score_errors": score_errs,
                "seconds": round(el, 1)})
    state.log_round(rec)
    if verbose:
        print("[round] 在线%d 新增%d 下架%d 变更%d 谱面%d 成绩%d 错误%s  %.0fs"
              % (len(cur), len(added), len(gone), len(changed),
                 len(todo_charts), got_total, score_errs or "无", el), flush=True)
    return rec


def cmd_once(args):
    st = State(args.out)
    run_round(st, args.workers, args.score_workers, args.score_budget)
    return 0


def acquire_single_instance(base: str):
    """单实例锁：多个 daemon（手动+计划任务）同时跑会写坏 checkpoint 和成绩文件。

    用文件句柄持有锁，进程退出自动释放。os.open 的 O_EXCL 在崩溃时会留死锁，
    所以改用 msvcrt.locking 的独占区（进程死了自动解锁）。
    """
    os.makedirs(base, exist_ok=True)
    lock_path = os.path.join(base, "logs", "daemon.lock")
    f = open(lock_path, "a+b")
    if msvcrt:
        try:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            f.close()
            return None
    return f


def cmd_daemon(args):
    lock = acquire_single_instance(args.out)
    if lock is None:
        print("[daemon] 已有实例在运行，本次退出（单实例锁）", flush=True)
        return 0
    st = State(args.out)
    print("[daemon] 档案库常驻：每 %ds 一轮，谱面并发 %d，成绩并发 %d"
          % (args.interval, args.workers, args.score_workers), flush=True)
    n = 0
    try:
        while not STOP.is_set():
            n += 1
            print("\n=== 第 %d 轮  %s ===" % (n, now_iso()), flush=True)
            try:
                run_round(st, args.workers, args.score_workers, args.score_budget)
            except Exception as e:  # noqa: BLE001
                print("[daemon] 本轮异常：%s" % e, flush=True)
            for _ in range(args.interval):
                if STOP.is_set():
                    break
                time.sleep(1)
    except KeyboardInterrupt:
        print("\n[daemon] 收到中断，退出", flush=True)
    finally:
        if lock and msvcrt:
            try:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        if lock:
            lock.close()
    return 0


def cmd_status(args):
    st = State(args.out)
    life = st.lifecycle()
    sp = st.scores()
    retired = [v for v in life.values() if v.get("retired_at")]
    print("档案库 %s" % args.out)
    print("  生命周期记录   %d 张" % len(life))
    print("  已下架（有存档）%d 张" % len(retired))
    print("  成绩进度记录   %d 张" % len(sp))
    tot = sum(int(v.get("crawled", 0)) for v in sp.values())
    print("  累计成绩条数   %d" % tot)
    rp = os.path.join(args.out, "meta", "rounds.jsonl")
    if os.path.exists(rp):
        lines = io.open(rp, encoding="utf-8").read().strip().split("\n")
        print("  已完成轮次     %d" % len(lines))
        if lines:
            last = json.loads(lines[-1])
            print("  最近一轮       %s" % json.dumps(last, ensure_ascii=False)[:200])
    return 0


def main():
    ap = argparse.ArgumentParser(description="Phira 数字档案库")
    ap.add_argument("--out", default=r"G:\PHM-DATA")
    sub = ap.add_subparsers(dest="cmd")

    def common(p):
        p.add_argument("--out", default=None)
        p.add_argument("--workers", type=int, default=300, help="谱面下载并发")
        p.add_argument("--score-workers", type=int, default=48, help="成绩并发")
        p.add_argument("--score-budget", type=int, default=0, help="本轮最多处理多少张谱的成绩")

    p = sub.add_parser("once", help="跑一轮")
    common(p)
    p.set_defaults(fn=cmd_once)

    p = sub.add_parser("daemon", help="常驻循环")
    common(p)
    p.add_argument("--interval", type=int, default=600, help="轮询间隔秒")
    p.set_defaults(fn=cmd_daemon)

    p = sub.add_parser("status", help="看状态")
    p.add_argument("--out", default=None)
    p.set_defaults(fn=cmd_status)

    args = ap.parse_args()
    if getattr(args, "out", None) is None:
        args.out = r"G:\PHM-DATA"
    if not getattr(args, "fn", None):
        ap.print_help()
        return 0
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
