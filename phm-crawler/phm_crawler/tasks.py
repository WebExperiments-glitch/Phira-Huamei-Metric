"""
phm_crawler.tasks —— 三类采集任务：谱面文件 / 元数据 / 玩家成绩

谱面任务要点：
  - 下载 chart/{id} → 取 file URL → 下载 .pez → 解出 chart.json + info.yml
  - 支持 .pez(zip) / 裸 chart.json / .pec 三种格式
  - 原子落盘：先写 .tmp 再 rename，不会留下半个文件
  - 已存在且非空 → skip（可 --force 覆盖）
"""
from __future__ import annotations

import io
import json
import os
import zipfile

from .errors import classify

CHART_NAMES = ("chart.json", "chart.pec", "chart.yml", "chart.yaml")


def _write_info(d: str, info: dict, chart_file: str):
    path = os.path.join(d, "info.yml")
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return
    lines = [
        "chart: " + os.path.basename(chart_file),
        "name: " + str(info.get("name", "")).replace("\n", " "),
        "difficulty: " + str(info.get("difficulty", 0)),
        "level: " + str(info.get("level", "")),
    ]
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")


def _atomic_write(path: str, data: bytes):
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def save_chart(cid: str, info: dict, blob: bytes, out_dir: str) -> int:
    d = os.path.join(out_dir, "charts", str(cid))
    os.makedirs(d, exist_ok=True)

    if blob[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            names = z.namelist()
            target = None
            yml = [n for n in names if n.split("/")[-1].lower() in ("info.yml", "info.yaml")]
            if yml:
                txt = z.read(yml[0]).decode("utf-8", "replace")
                for line in txt.splitlines():
                    if line.strip().startswith("chart:"):
                        target = line.split(":", 1)[1].strip().strip('"').strip("'")
                        break
            if target not in names:
                hits = [n for n in names if n.split("/")[-1].lower() in CHART_NAMES]
                target = hits[0] if hits else None
            if target is None:
                raise ValueError("no chart file in zip")
            ext = target.rsplit(".", 1)[-1].lower() or "json"
            _atomic_write(os.path.join(d, "chart." + ext), z.read(target))
            if yml:
                _atomic_write(os.path.join(d, "info.yml"), z.read(yml[0]))
            else:
                _write_info(d, info, "chart." + ext)
            return len(blob)

    is_json = blob.lstrip()[:1] == b"{"
    name = "chart.json" if is_json else "chart.pec"
    _atomic_write(os.path.join(d, name), blob)
    _write_info(d, info, name)
    return len(blob)


def chart_done(cid: str, out_dir: str) -> bool:
    d = os.path.join(out_dir, "charts", str(cid))
    if not os.path.isdir(d):
        return False
    for f in os.listdir(d):
        if f.startswith("chart.") and os.path.getsize(os.path.join(d, f)) > 0:
            return True
    return False


def task_chart(cid: str, sess, cfg, cp, counter) -> None:
    """下载单张谱面。所有失败都分类落 checkpoint，不抛异常。"""
    if cp.done(cid) or chart_done(cid, cfg.out_dir):
        cp.put(cid, "skip")
        counter("skip")
        return

    blob, err = sess.get(cfg.base_url + cfg.chart_endpoint + str(cid),
                         timeout=cfg.timeout_meta, retries=cfg.retries)
    if err:
        cp.put(cid, "fail", err)
        counter("fail")
        return
    try:
        info = json.loads(blob)
    except Exception:  # noqa: BLE001
        cp.put(cid, "fail", "parse")
        counter("fail")
        return
    url = info.get("file")
    if not url:
        cp.put(cid, "fail", "no_file")
        counter("fail")
        return

    payload, err2 = sess.get(url, timeout=cfg.timeout_file, retries=cfg.retries)
    if err2:
        cp.put(cid, "fail", err2)
        counter("fail")
        return
    try:
        n = save_chart(cid, info, payload, cfg.out_dir)
        cp.put(cid, "ok", "", n)
        counter("ok", n)
    except Exception as e:  # noqa: BLE001
        cp.put(cid, "fail", classify(e))
        counter("fail")
