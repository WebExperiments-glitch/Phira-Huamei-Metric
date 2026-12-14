#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验档案库里 source.pez 的完整性（zip CRC + 谱面本体存在）。"""
import io
import json
import os
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor

ROOT = sys.argv[1] if len(sys.argv) > 1 else r"G:\PHM-DATA\charts"


def check(cid):
    p = os.path.join(ROOT, cid, "source.pez")
    if not os.path.exists(p):
        return cid, "no_file", 0
    try:
        with zipfile.ZipFile(p) as z:
            bad = z.testzip()
            if bad:
                return cid, "crc:" + bad[:30], os.path.getsize(p)
            names = z.namelist()
            # ⚠ 不能只认 .json：Phira 同时存在 RPE(.json) 和 PEC(.pec) 两种谱面格式。
            # 早期项目就把 PEC 误判成空谱，丢了 1.4 万个音符 —— 此处别重蹈覆辙。
            has_chart = any(n.lower().endswith((".json", ".pec", ".yml", ".yaml"))
                            and not n.lower().startswith("info")
                            for n in names)
            # 音频格式不止 mp3：实测还有 flac / ogg / oga（如 1454/5569/83744）
            AUDIO_EXT = (".mp3", ".ogg", ".oga", ".wav", ".flac", ".m4a", ".aac")
            has_mp3 = any(n.lower().endswith(AUDIO_EXT) for n in names)
            if not has_chart:
                return cid, "no_chart", os.path.getsize(p)
            if not has_mp3:
                return cid, "no_audio", os.path.getsize(p)
        return cid, "ok", os.path.getsize(p)
    except Exception as e:  # noqa: BLE001
        return cid, "badzip:" + type(e).__name__, os.path.getsize(p)


def main():
    ids = [d for d in os.listdir(ROOT) if d.isdigit() and
           os.path.exists(os.path.join(ROOT, d, "source.pez"))]
    print("待校验 %d 张" % len(ids))
    stats = {}
    bad = []
    total = 0
    with ThreadPoolExecutor(max_workers=16) as ex:
        for cid, st, size in ex.map(check, ids):
            stats[st] = stats.get(st, 0) + 1
            total += size
            if st != "ok":
                bad.append((cid, st))
    print("结果:", dict(stats))
    print("总体积 %.2f GB" % (total / 1e9))
    if bad:
        print("异常样例:", bad[:12])
        with io.open(r"G:\PHM-DATA\logs\archive-bad.txt", "w", encoding="utf-8") as f:
            for cid, st in bad:
                f.write("%s\t%s\n" % (cid, st))
        print("完整清单 → G:/PHM-DATA/logs/archive-bad.txt")
    return 0


if __name__ == "__main__":
    sys.exit(main())
