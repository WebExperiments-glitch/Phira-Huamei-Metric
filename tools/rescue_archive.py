#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""容错解压 charts-archive.tar.gz：gzip 截断时保留已完整读出的成员。"""
import gzip
import io
import os
import tarfile

SRC = r"D:/自研AI 生成谱面/data/charts-archive.tar.gz"
DST = r"G:/phm-charts-raw"


def main():
    os.makedirs(DST, exist_ok=True)
    raw = open(SRC, "rb")
    gz = gzip.GzipFile(fileobj=raw)
    n = 0
    err = None
    while True:
        try:
            with tarfile.open(fileobj=gz, mode="r|") as tf:
                for m in tf:
                    if not m.isfile():
                        continue
                    try:
                        f = tf.extractfile(m)
                        if f is None:
                            continue
                        data = f.read()
                        p = os.path.join(DST, m.name.replace("\\", "/").lstrip("./"))
                        os.makedirs(os.path.dirname(p), exist_ok=True)
                        with open(p, "wb") as out:
                            out.write(data)
                        n += 1
                        if n % 2000 == 0:
                            print("  %d files" % n, flush=True)
                    except Exception:
                        continue
            break
        except (EOFError, OSError, tarfile.TarError) as e:
            err = e
            break
    print("[done] %d files recovered; err=%s" %
          (n, str(err)[:100] if err else "none"), flush=True)


if __name__ == "__main__":
    main()
