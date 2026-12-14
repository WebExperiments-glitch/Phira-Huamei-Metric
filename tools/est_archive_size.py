#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用 HEAD 请求估算全量存档容量（不发正文，只取 Content-Length）。"""
import io
import json
import random
import ssl
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor

IDS = sys.argv[1] if len(sys.argv) > 1 else r"D:\自研AI 生成谱面\data\missing-chart-ids.txt"
N = int(sys.argv[2]) if len(sys.argv) > 2 else 200

CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}


def one(cid):
    try:
        req = urllib.request.Request("https://api.phira.cn/chart/" + str(cid), headers=UA)
        d = json.loads(urllib.request.urlopen(req, timeout=20, context=CTX).read())
        url = d.get("file")
        if not url:
            return None
        req2 = urllib.request.Request(url, headers=UA, method="HEAD")
        with urllib.request.urlopen(req2, timeout=30, context=CTX) as r:
            n = int(r.headers.get("Content-Length") or 0)
        return (cid, n, d.get("difficulty"), d.get("level"))
    except Exception:
        return None


def main():
    ids = [ln.strip() for ln in io.open(IDS, encoding="utf-8") if ln.strip().isdigit()]
    random.seed(20261214)
    sample = random.sample(ids, min(N, len(ids)))
    out = []
    with ThreadPoolExecutor(max_workers=48) as ex:
        for r in ex.map(one, sample):
            if r:
                out.append(r)
    if not out:
        print("全部失败")
        return 1
    sizes = sorted(x[1] for x in out)
    n = len(sizes)
    mean = sum(sizes) / n
    med = sizes[n // 2]
    p90 = sizes[int(n * 0.9)]
    print("样本 %d / %d" % (n, len(sample)))
    print("平均 %.2f MB · 中位 %.2f MB · p90 %.2f MB · 最大 %.1f MB"
          % (mean / 1e6, med / 1e6, p90 / 1e6, sizes[-1] / 1e6))
    for total in (9819, 11771, 14044):
        print("  %5d 张 → %.1f GB" % (total, mean * total / 1e9))
    # 分难度看
    from collections import defaultdict
    buck = defaultdict(list)
    for _, sz, diff, lv in out:
        b = "未知" if not diff else ("<14" if diff < 14 else "14-16" if diff < 16 else "16-17" if diff < 17 else "17+")
        buck[b].append(sz)
    print("\n按难度:")
    for k in sorted(buck, key=lambda x: -len(buck[x])):
        v = buck[k]
        print("  %-5s n=%-4d 平均 %.2f MB" % (k, len(v), sum(v) / len(v) / 1e6))
    return 0


if __name__ == "__main__":
    sys.exit(main())
