#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 Phigros .pez 平铺目录打成 tar.zst 分卷（文件名含中文/空格，避开 shell 引号坑）。"""
import argparse
import io
import os
import subprocess
import tarfile

ZSTD = r"C:\msys64\mingw64\bin\zstd.exe"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--per-volume", type=int, default=500)
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    files = sorted(f for f in os.listdir(args.src) if f.endswith(".pez"))
    print("[pack] %d pez → 每卷 %d" % (len(files), args.per_volume), flush=True)
    vols = 0
    for i in range(0, len(files), args.per_volume):
        vols += 1
        name = "phigros-%04d.tar.zst" % vols
        # zstd 默认给无后缀文件追加 .zst，所以这里去掉的是 ".zst"(4 字符)，
        # 保留 ".tar" —— 旧版写成 [:-5] 会切掉 r，产出 .ta.zst（实测踩过）
        tar = os.path.join(args.out, name[:-4])
        with tarfile.open(tar, "w") as tf:
            for f in files[i:i + args.per_volume]:
                tf.add(os.path.join(args.src, f), arcname="phigros/" + f)
        subprocess.run([ZSTD, "-q", "-f", "-1", tar], check=True)
        print("  %s  %.2f GB" % (name, os.path.getsize(tar + ".zst") / 1e9),
              flush=True)
        os.remove(tar)
    print("[done] %d 卷 → %s" % (vols, args.out), flush=True)


if __name__ == "__main__":
    main()
