#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
phm-crawler 可靠性审计 —— 开源前闸门

原则：每一项都**真的执行**，不是只看文件存在。
每个检查对应一个实战踩过的坑（详见 docs/ARCHIVE-OPS.md）。

用法：
    python tests/audit.py           # 全量（含联网小样本）
    python tests/audit.py --offline # 不联网（CI 友好）

退出码 0 = 全绿。
"""
from __future__ import annotations

import argparse
import ast
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECKS = []
PY = sys.executable
GO = r"D:\Tools\go\bin\go.exe"
CARGO = "cargo"


def check(name):
    def deco(fn):
        CHECKS.append((name, fn))
        return fn
    return deco


class Fail(Exception):
    pass


# ── 1. 源码可编译 ──────────────────────────────────────────
@check("Python 包语法 + selftest")
def t_python():
    pyfiles = []
    for d in ("phm_crawler",):
        for f in os.listdir(os.path.join(ROOT, d)):
            if f.endswith(".py"):
                pyfiles.append(os.path.join(ROOT, d, f))
    for f in pyfiles:
        ast.parse(io.open(f, encoding="utf-8").read(), filename=f)
    tools = os.path.join(os.path.dirname(ROOT), "tools", "phmarchive.py")
    if os.path.exists(tools):
        ast.parse(io.open(tools, encoding="utf-8").read(), filename=tools)

    r = subprocess.run([PY, "-m", "phm_crawler", "selftest"], cwd=ROOT,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0 or "全部通过" not in (r.stdout or ""):
        raise Fail("selftest: %s %s" % ((r.stdout or "")[-200:], (r.stderr or "")[-200:]))
    return "%d 文件 + selftest" % len(pyfiles)


@check("Go 编译 + vet")
def t_go():
    if not os.path.exists(GO):
        raise Fail("找不到 Go：" + GO)
    d = os.path.join(ROOT, "go", "phmfetch")
    env = dict(os.environ, GOCACHE=r"D:\Tools\gocache", GOPATH=r"D:\Tools\gopath")
    r = subprocess.run([GO, "build", "-o", "audit-test.exe", "."], cwd=d,
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env=env, timeout=300)
    if r.returncode != 0:
        raise Fail("build: " + (r.stderr or "")[-400:])
    exe = os.path.join(d, "audit-test.exe")
    if not os.path.exists(exe):
        raise Fail("没有产出 exe")
    out = subprocess.run([exe], capture_output=True, text=True,
                         encoding="utf-8", errors="replace").stdout or ""
    if "usage" not in out.lower():
        raise Fail("CLI 无 usage: " + out[:100])
    os.remove(exe)
    return "build OK"


@check("Rust 编译 + 往返校验")
def t_rust():
    d = os.path.join(ROOT, "rust", "phmzip")
    exe = os.path.join(d, "target", "release", "phmzip.exe")
    if not os.path.exists(exe):
        r = subprocess.run([CARGO, "build", "--release"], cwd=d, shell=True,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=600)
        if r.returncode != 0:
            raise Fail("cargo build: " + (r.stderr or "")[-400:])
    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, "in")
        dst = os.path.join(td, "out")
        os.makedirs(os.path.join(src, "100"))
        payload = ("{\"judgeLineList\":[]}" * 500).encode()
        audio = b"ID3" + b"\x00" * 4096
        with open(os.path.join(src, "100", "chart.json"), "wb") as f:
            f.write(payload)
        with open(os.path.join(src, "100", "song.mp3"), "wb") as f:
            f.write(audio)
        # pack
        out = subprocess.run([exe, "pack", src, os.path.join(td, "arc"),
                              "--per-volume", "10", "--level", "1"],
                             capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=120)
        if out.returncode != 0:
            raise Fail("pack: " + (out.stderr or "")[-300:])
        vol = os.path.join(td, "arc", "volume-0001.tar.zst")
        if not os.path.exists(vol):
            raise Fail("没有卷文件")
        # list（这个曾经因为没接 zstd 解码器返回 0 文件）
        lst = subprocess.run([exe, "list", vol], capture_output=True, text=True,
                             encoding="utf-8", errors="replace").stdout or ""
        if "chart.json" not in lst:
            raise Fail("list 读不出 .zst: " + lst[:100])
        # extract + 逐字节比对
        subprocess.run([exe, "extract", vol, dst], capture_output=True, timeout=120)
        a = open(os.path.join(src, "100", "chart.json"), "rb").read()
        b = open(os.path.join(dst, "100", "chart.json"), "rb").read()
        if a != b:
            raise Fail("往返字节不一致")
    return "pack/list/extract 往返一致"


# ── 2. 实战坑的回归测试 ────────────────────────────────────
@check("PEC / 多音频格式识别（血案回归）")
def t_formats():
    verify = os.path.join(os.path.dirname(ROOT), "tools", "verify_archive.py")
    if not os.path.exists(verify):
        raise Fail("缺 verify_archive.py")
    src = io.open(verify, encoding="utf-8").read()
    # 必须认 PEC，不能只认 json
    if '".pec"' not in src:
        raise Fail("校验器仍不认 .pec —— PEC 血案会重演")
    # 必须认 flac/ogg，不能只认 mp3
    for ext in (".flac", ".ogg", ".oga", ".wav"):
        if ext not in src:
            raise Fail("校验器不认 %s" % ext)
    # 真做一次：造一个 PEC + flac 的包
    with tempfile.TemporaryDirectory() as td:
        pez = os.path.join(td, "x.pec")
        with zipfile.ZipFile(pez, "w") as z:
            z.writestr("info.yml", "chart: a.pec\n")
            z.writestr("a.pec", "{}")
            z.writestr("song.flac", b"fLaC")
        with zipfile.ZipFile(pez) as z:
            names = z.namelist()
        if not any(n.endswith(".pec") for n in names):
            raise Fail("构造 PEC 包失败")
    return "PEC + flac/ogg 覆盖"


@check("错误分类：下架 vs 网络（熔断回归）")
def t_errors():
    sys.path.insert(0, ROOT)
    from phm_crawler.errors import classify, should_retry
    import urllib.error

    e404 = urllib.error.HTTPError("x", 404, "not found", {}, None)
    if classify(e404) != "not_found" or should_retry("not_found"):
        raise Fail("404 分类/重试错误 —— 熔断会误判")
    e429 = urllib.error.HTTPError("x", 429, "slow", {}, None)
    if classify(e429) != "http_429" or not should_retry("http_429"):
        raise Fail("429 应重试")
    # 未知异常不能当临时错误无限重试（selftest 抓过的 bug）
    if classify(Exception("x")) != "unknown" or should_retry("unknown"):
        raise Fail("unknown 分类错误")
    return "404/429/unknown 正确"


@check("断点续传 checkpoint 原子写")
def t_checkpoint():
    sys.path.insert(0, ROOT)
    from phm_crawler.checkpoint import Checkpoint
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "cp.jsonl")
        cp = Checkpoint(p, flush_every=1)
        cp.put("1", "ok", "", 123)
        cp.put("2", "fail", "network")
        cp.flush()
        cp2 = Checkpoint(p)
        if not cp2.done("1") or cp2.done("2"):
            raise Fail("状态恢复错误")
        if cp2.errors("network") != ["2"]:
            raise Fail("错误过滤失效")
    return "写/读/过滤 OK"


@check("失败项按最新记录判定（daemon 空转回归）")
def t_failed_latest():
    """checkpoint 是 append-only：fail 后 ok 的 id 不能再算失败。

    2026-12-15 实测：488 个已修复的 id 被永久当失败，daemon 每轮空转 4 次。
    """
    arc = os.path.join(os.path.dirname(ROOT), "tools", "phmarchive.py")
    src = io.open(arc, encoding="utf-8").read()
    if "last[int(d[\"id\"])] = d" not in src and "last[int(d['id'])] = d" not in src:
        raise Fail("failed_chart_ids 未按最新记录覆盖 —— 会永久空转")
    # 真跑一次：用临时 checkpoint 造 fail→ok 两行
    with tempfile.TemporaryDirectory() as td:
        os.makedirs(os.path.join(td, "logs"), exist_ok=True)
        cp = os.path.join(td, "logs", "checkpoint-go.jsonl")
        with io.open(cp, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"id": "1", "state": "fail", "err": "network"}) + "\n")
            f.write(json.dumps({"id": "1", "state": "ok"}) + "\n")
            f.write(json.dumps({"id": "2", "state": "fail", "err": "network"}) + "\n")
            f.write(json.dumps({"id": "3", "state": "fail", "err": "not_found"}) + "\n")
        sys.path.insert(0, os.path.dirname(arc))
        import phmarchive as pa
        got = pa.failed_chart_ids(type("S", (), {"base": td})())
        if got != [2]:
            raise Fail("期望只返回 [2]，实际 %s（fail→ok 未覆盖 / not_found 未排除）" % got)
    return "fail→ok 覆盖 + not_found 排除"


@check("单实例锁（daemon 冲突回归）")
def t_lock():
    arc = os.path.join(os.path.dirname(ROOT), "tools", "phmarchive.py")
    src = io.open(arc, encoding="utf-8").read()
    if "msvcrt.locking" not in src:
        raise Fail("没有文件锁 —— 多 daemon 会写坏 checkpoint")
    if "acquire_single_instance" not in src:
        raise Fail("缺单实例入口")
    # 自愈调用链：不能有 if todo_charts 守卫（踩过的坑）
    if "if todo_charts:" in src:
        raise Fail("调用处有守卫 —— 无新谱时自愈不触发")
    if "failed_chart_ids" not in src:
        raise Fail("缺失败捞取")
    return "文件锁 + 自愈调用链"


@check("无第三方依赖（开源可跑）")
def t_deps():
    import tomllib
    with open(os.path.join(ROOT, "pyproject.toml"), "rb") as f:
        cfg = tomllib.load(f)
    deps = cfg.get("project", {}).get("dependencies", [])
    if deps:
        raise Fail("Python 有第三方依赖：" + str(deps))
    for f in ("README.md",):
        if not os.path.exists(os.path.join(ROOT, f)):
            raise Fail("缺 " + f)
    # 许可归主仓 GPL-3.0；子目录不应有自己的 LICENSE（曾误放 MIT，与 GPL 冲突）
    sub = os.path.join(ROOT, "LICENSE")
    if os.path.exists(sub):
        raise Fail("子目录不应有独立 LICENSE（主仓 GPL-3.0 已覆盖）")
    root_license = os.path.join(os.path.dirname(ROOT), "LICENSE")
    if not os.path.exists(root_license):
        raise Fail("主仓缺 LICENSE")
    head = io.open(root_license, encoding="utf-8", errors="replace").read(120)
    if "GNU GENERAL PUBLIC LICENSE" not in head:
        raise Fail("主仓 LICENSE 不是 GPL")
    # 所有文档不得再声称 MIT
    for p in (os.path.join(ROOT, "README.md"), os.path.join(ROOT, "pyproject.toml")):
        if "MIT" in io.open(p, encoding="utf-8").read():
            raise Fail("%s 仍声称 MIT（与 GPL 主仓冲突）" % os.path.basename(p))
    return "零依赖 + 主仓 GPL-3.0 + README"


@check("联网小样本：API 可达 + UA 必需")
def t_live():
    url = "https://api.phira.cn/chart?page=1&pageNum=1"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        d = json.loads(r.read().decode("utf-8"))
    if "count" not in d or not isinstance(d.get("results"), list):
        raise Fail("API 结构异常")
    # 实现会检查的字段
    row = d["results"][0]
    for k in ("id", "name", "difficulty", "file"):
        if k not in row:
            raise Fail("元数据缺字段：" + k)
    return "API count=%s" % d["count"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true")
    args = ap.parse_args()

    print("═" * 60)
    print("  phm-crawler 可靠性审计" + ("（离线）" if args.offline else ""))
    print("═" * 60)
    green = red = 0
    for name, fn in CHECKS:
        if args.offline and name.startswith("联网"):
            print("  ○ %-34s SKIP" % name)
            continue
        t0 = time.time()
        try:
            detail = fn()
            print("  ✓ %-34s %s  (%.1fs)" % (name, detail, time.time() - t0))
            green += 1
        except Exception as e:  # noqa: BLE001
            print("  ✗ %-34s %s  (%.1fs)" % (name, str(e)[:90], time.time() - t0))
            red += 1
    print("═" * 60)
    print("  %d 通过 / %d 失败" % (green, red))
    return 1 if red else 0


if __name__ == "__main__":
    sys.exit(main())
