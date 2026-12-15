#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""上传 charts 分卷到魔搭 dataset 仓库（可断点续传：远端已有的卷跳过）。

⚠ 实测：单连接 PUT 只有 ~1.6 MB/s；卷内文件大，必须**多卷并发**。
   (314MB 的 scores 上传走 upload_folder 多线程 → 7 MB/s)

用法：
  python tools/upload_modelscope_volumes.py \
      --dir D:/phm-ms-charts-volumes --workers 6
"""
import argparse
import json
import os
import re
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

from modelscope_hub import HubApi

REPO = "jfjijiogkijijg/phm-archive"
PRINT_LOCK = threading.Lock()


def token():
    p = os.path.expanduser("~/.modelscope/credentials/cookies")
    b = open(p, "rb").read().decode("utf-8", "replace")
    m = re.search(r"ms-[A-Za-z0-9_-]{20,}", b)
    if not m:
        raise RuntimeError("找不到 ms- token")
    return m.group(0)


def log(*a):
    with PRINT_LOCK:
        print(*a, flush=True)


def remote_files(repo, prefix):
    """用 tree API 列远端 charts/ 下的文件，返回 {name: size}（分页取全）。"""
    out = {}
    page = 1
    while True:
        u = ("https://modelscope.cn/api/v1/datasets/%s/repo/tree"
             "?Revision=master&Root=%s&PageSize=200&PageNumber=%d"
             % (repo, prefix, page))
        req = urllib.request.Request(u, headers={"User-Agent": "phm-upload/1.0"})
        d = json.loads(urllib.request.urlopen(req, timeout=30).read())
        data = d.get("Data") or {}
        files = data.get("Files") or []
        for f in files:
            out[f.get("Name")] = f.get("Size")
        total = int(data.get("TotalCount") or 0)
        if len(files) < 200 or page * 200 >= total:
            break
        page += 1
    return out


def upload_one(repo, prefix, name, path, progress, retries=4):
    """一个线程：独立 HubApi（不共享 requests.Session）+ upload_file。

    重试两类可恢复错误（实测 2026-12-15）：
      - 429 commit lock busy（并发提交撞锁）→ 退避后重提；blob 已传，重试只是 commit
      - ConnectionReset 10054（长连接被掐）→ 从头重传
    """
    size = os.path.getsize(path)
    rel = "%s/%s" % (prefix, name)
    last = None
    for attempt in range(retries):
        try:
            api = HubApi(token=token())
            t0 = time.time()
            api.upload_file(
                repo, repo_type="dataset",
                path_or_fileobj=path, path_in_repo=rel,
                commit_message="Add %s (charts volumes)" % name,
            )
            el = time.time() - t0
            progress.append((name, size, el))
            log("  [ok] %s %.2f GB  %.0fs  %.1f MB/s (attempt %d)"
                % (name, size / 1e9, el, size / 1e6 / max(el, 1e-9), attempt + 1))
            return
        except Exception as e:  # noqa: BLE001
            last = e
            if attempt < retries - 1:
                wait = 5 * (attempt + 1)
                log("  [retry %d/%d] %s: %s: %s（%ds 后重试）"
                    % (attempt + 1, retries, name, type(e).__name__,
                       str(e)[:120], wait))
                time.sleep(wait)
    raise last


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--repo", default=REPO)
    ap.add_argument("--path-prefix", default="charts")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--only", default="", help="只传某些文件名（逗号分隔，调试用）")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    have = remote_files(args.repo, args.path_prefix)
    log("[upload] 远端 %s/ 已有 %d 文件" % (args.path_prefix, len(have)))

    names = sorted(f for f in os.listdir(args.dir)
                   if f.endswith((".tar.zst", ".tsv")) and not f.startswith("."))
    if args.only:
        want = {x.strip() for x in args.only.split(",") if x.strip()}
        names = [n for n in names if n in want]
    # 大卷先传（并行更均衡）；index.tsv 先传（让 index 先到位）
    order = sorted(names, key=lambda n: (not n.endswith(".tsv"),
                                         -os.path.getsize(os.path.join(args.dir, n))))
    todo = [n for n in order if n not in have]
    skip = [n for n in order if n in have]
    log("[upload] 本地 %d 个，待传 %d，跳过 %d（并发 %d）"
        % (len(names), len(todo), len(skip), args.workers))
    if args.dry_run:
        log("[dry-run] 将上传:", todo[:6], "...")
        return 0

    t_all = time.time()
    done = 0
    fail = []
    progress = []
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(upload_one, args.repo, args.path_prefix, n,
                          os.path.join(args.dir, n), progress): n for n in todo}
        for fut in as_completed(futs):
            n = futs[fut]
            try:
                fut.result()
                done += 1
                mb = sum(p[1] for p in progress) / 1e6
                el = time.time() - t_all
                log("[%d/%d] 总 %.2f GB  %.1f MB/s  %.1f 分钟"
                    % (done, len(todo), mb / 1000, mb / max(el, 1e-9), el / 60))
            except Exception as e:  # noqa: BLE001
                fail.append((n, str(e)[:200]))
                log("  [FAIL] %s: %s: %s" % (n, type(e).__name__, str(e)[:200]))

    log("[done] 成功 %d / %d，失败 %d，%.1f 分钟"
        % (done, len(todo), len(fail), (time.time() - t_all) / 60))
    if fail:
        log("[fail]", fail[:5])
    return 0 if not fail else 1


if __name__ == "__main__":
    sys.exit(main())
