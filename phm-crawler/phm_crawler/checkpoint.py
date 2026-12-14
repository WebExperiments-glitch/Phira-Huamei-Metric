"""
phm_crawler.checkpoint —— 断点续传与进度持久化

设计（参考 Scrapy job dir 与 Scrapfly state file）：
  - 每条记录一行 JSON，原子替换（os.replace），不会写坏
  - 状态：ok / skip / fail，失败带错误码，可单独重试某一类
  - 每 N 条 flush 一次；Ctrl-C 时强制 flush
  - 支持 --resume 跳过已完成，支持 --retry-errors 只重跑失败项
"""
from __future__ import annotations

import datetime as dt
import io
import json
import os
import threading

from .config import Config

LOCK = threading.RLock()


def now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


class Checkpoint:
    def __init__(self, path: str, flush_every: int = 50):
        self.path = path
        self.flush_every = flush_every
        self.rows = {}
        self.dirty = 0
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path):
            for line in io.open(path, encoding="utf-8"):
                try:
                    d = json.loads(line)
                    self.rows[str(d["id"])] = d
                except Exception:  # noqa: BLE001
                    continue

    def done(self, cid) -> bool:
        r = self.rows.get(str(cid))
        return bool(r and r.get("state") in ("ok", "skip"))

    def failed(self, cid) -> bool:
        r = self.rows.get(str(cid))
        return bool(r and r.get("state") == "fail")

    def errors(self, only: str = "") -> list:
        out = []
        for k, v in self.rows.items():
            if v.get("state") == "fail" and (not only or v.get("err") == only):
                out.append(k)
        return sorted(out)

    def put(self, cid, state: str, err: str = "", nbytes: int = 0, attempts: int = 1):
        rec = {"id": str(cid), "state": state, "err": err,
               "bytes": int(nbytes), "ts": now(), "attempts": int(attempts)}
        with LOCK:
            self.rows[str(cid)] = rec
            self.dirty += 1
            if self.dirty >= self.flush_every:
                self._flush_unlocked()

    def flush(self):
        with LOCK:
            self._flush_unlocked()

    def _flush_unlocked(self):
        tmp = self.path + ".tmp"
        with io.open(tmp, "w", encoding="utf-8", newline="\n") as f:
            for k in sorted(self.rows,
                            key=lambda x: (not x.isdigit(), int(x) if x.isdigit() else x)):
                f.write(json.dumps(self.rows[k], ensure_ascii=False) + "\n")
        os.replace(tmp, self.path)
        self.dirty = 0

    def summary(self) -> dict:
        states, errs = {}, {}
        total_bytes = 0
        for d in self.rows.values():
            states[d.get("state", "?")] = states.get(d.get("state", "?"), 0) + 1
            if d.get("err"):
                errs[d["err"]] = errs.get(d["err"], 0) + 1
            total_bytes += d.get("bytes", 0)
        return {"states": states, "errors": errs, "bytes": total_bytes,
                "total": len(self.rows)}


def for_task(cfg: Config, task: str) -> Checkpoint:
    return Checkpoint(os.path.join(cfg.out_dir, "logs", "checkpoint-%s.jsonl" % task),
                      cfg.checkpoint_every)
