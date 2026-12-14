"""
phm_crawler.cli —— 命令行入口

  python -m phm_crawler status
  python -m phm_crawler charts --ids <file> [--workers 48] [--resume]
  python -m phm_crawler charts --retry-errors not_found      # 只重跑某类错误
  python -m phm_crawler charts --retry-all-failed
  python -m phm_crawler selftest                             # 自检（开源用户第一步）
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import os
import signal
import sys
import time

from .checkpoint import for_task
from .config import Config
from .http import Session
from .tasks import task_chart

STATE = {"ok": 0, "skip": 0, "fail": 0, "bytes": 0}
STOP = False


def _handler(sig, frame):
    global STOP
    STOP = True
    print("\n[interrupt] 保存进度中…", flush=True)


def _counter(kind, nbytes=0):
    STATE[kind] += 1
    STATE["bytes"] += nbytes


def cmd_status(cfg: Config, args):
    for task in ("charts", "meta", "scores"):
        cp = for_task(cfg, task)
        if not cp.rows:
            continue
        s = cp.summary()
        print("[%s] total=%d states=%s" % (task, s["total"], s["states"]))
        if s["errors"]:
            top = sorted(s["errors"].items(), key=lambda x: -x[1])[:8]
            print("  errors:", dict(top))
        print("  bytes: %.2f GB" % (s["bytes"] / 1024**3))
    return 0


def cmd_selftest(cfg: Config, args):
    """不依赖外网的自检：配置 / checkpoint / 错误分类 / HTTP 层。"""
    from .errors import classify

    print("[selftest] config:", cfg.base_url, "workers=", cfg.workers)
    cp = for_task(cfg, "selftest")
    cp.put("1", "ok", "", 123)
    cp.flush()
    assert cp.done("1") and cp.summary()["total"] == 1
    print("[selftest] checkpoint OK")
    assert classify(Exception("x")) == "unknown"
    print("[selftest] error classify OK")
    s = Session(cfg)
    assert s.current_workers == cfg.workers
    print("[selftest] session OK")
    os.remove(cp.path)
    print("[selftest] 全部通过")
    return 0


def cmd_charts(cfg: Config, args):
    cp = for_task(cfg, "charts")
    ids = []
    if args.ids and os.path.exists(args.ids):
        with open(args.ids, encoding="utf-8") as f:
            ids = [ln.strip() for ln in f if ln.strip().isdigit()]

    if args.retry_all_failed:
        ids = cp.errors()
    elif args.retry_errors:
        ids = cp.errors(args.retry_errors)

    before = len(ids)
    if args.resume and not (args.retry_all_failed or args.retry_errors):
        ids = [x for x in ids if not cp.done(x)]
    print("[charts] %d → %d 待处理  workers=%d  out=%s"
          % (before, len(ids), cfg.workers, cfg.out_dir), flush=True)
    if not ids:
        return 0

    sess = Session(cfg)
    t0 = time.time()
    done = 0

    with cf.ThreadPoolExecutor(max_workers=cfg.workers) as ex:
        futs = {ex.submit(task_chart, cid, sess, cfg, cp, _counter): cid for cid in ids}
        for fut in cf.as_completed(futs):
            done += 1
            try:
                fut.result()
            except Exception as e:  # noqa: BLE001
                print("  [unexpected]", futs[fut], type(e).__name__, e, flush=True)
            if done % 100 == 0 or done == len(ids):
                el = max(time.time() - t0, 0.01)
                rate = done / el
                eta = (len(ids) - done) / max(rate, 0.01) / 60
                print("  %d/%d ok=%d skip=%d fail=%d  %.1f张/s  %.2fGB  剩%.1f分"
                      % (done, len(ids), STATE["ok"], STATE["skip"], STATE["fail"],
                         rate, STATE["bytes"] / 1024**3, eta), flush=True)
                cp.flush()
                if STOP:
                    sess.stop = True
    cp.flush()
    print("[done] ok=%d skip=%d fail=%d  %.2f GB  %.1fs"
          % (STATE["ok"], STATE["skip"], STATE["fail"],
             STATE["bytes"] / 1024**3, time.time() - t0), flush=True)
    return 0


def main(argv=None):
    signal.signal(signal.SIGINT, _handler)
    cfg = Config.from_env()
    ap = argparse.ArgumentParser(prog="phm-crawler",
                                 description="Phira 全量数据采集（健壮版 / 开源）")
    sub = ap.add_subparsers(dest="cmd")

    def _add_common(p):
        p.add_argument("--workers", type=int, default=None)
        p.add_argument("--out", default=None)
        p.add_argument("--retries", type=int, default=None)
        p.add_argument("--rate", type=float, default=None)

    _add_common(ap)   # 全局参数（放子命令前）

    p = sub.add_parser("status", help="查看断点状态")
    _add_common(p)
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("selftest", help="自检（不联网）")
    _add_common(p)
    p.set_defaults(fn=cmd_selftest)

    p = sub.add_parser("charts", help="下载谱面文件")
    _add_common(p)
    p.add_argument("--ids", default=None)
    p.add_argument("--resume", action="store_true", default=True)
    p.add_argument("--retry-errors", default="")
    p.add_argument("--retry-all-failed", action="store_true")
    p.set_defaults(fn=cmd_charts)

    args = ap.parse_args(argv)
    if args.workers is not None:
        cfg.workers = args.workers
    if args.out is not None:
        cfg.out_dir = args.out
    if args.retries is not None:
        cfg.retries = args.retries
    if args.rate is not None:
        cfg.rate_per_sec = args.rate
    if getattr(args, "fn", None) is None:
        ap.print_help()
        return 0
    return args.fn(cfg, args)


if __name__ == "__main__":
    sys.exit(main())
