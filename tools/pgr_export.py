#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phigros 官谱批量导出 —— 从 APK 一次导出全部歌曲为 Phira 可读的 .pez

流程（每个歌曲）：
  catalog → chart bundle (TextAsset) + music bundle (AudioClip) + illustration bundle (Texture2D)
  → ffmpeg 转 ogg → 组 info.yml → 每难度一个 .pez

输出：
  <out>/pez/<song> [<LV>].pez    下载后导入 Phira 即用
  <out>/meta/info.tsv            曲目元数据（原样）
  <out>/meta/difficulty.tsv      定数（原样）
  <out>/meta/manifest.json       统计

复用 tools/pgr_assets.py 的 audio_to_wav / transcode / write_png / build_pez / make_info_yml。
"""
import argparse
import io
import json
import os
import shutil
import sys
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed

from UnityPy import Environment
from UnityPy.enums import ClassIDType

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from extract_pgr import build_table          # noqa: E402
import pgr_assets as pa                      # noqa: E402

WANTED = (ClassIDType.TextAsset, ClassIDType.AudioClip,
          ClassIDType.Sprite, ClassIDType.Texture2D)


def load_tsv(path):
    out = {}
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            p = line.rstrip("\n").split("\t")
            if p and p[0]:
                out[p[0]] = p
    return out


def extract_from_bundle(zf, bundle, need_name=None):
    """打开 bundle，返回 {('TextAsset'|'AudioClip'|'Texture2D', name): value}。"""
    path = "assets/aa/Android/%s" % bundle
    env = Environment()
    env.load_file(io.BytesIO(zf.read(path)))
    out = {}
    for o in env.objects:
        if o.type not in WANTED:
            continue
        try:
            d = o.read()
        except Exception:
            continue
        name = getattr(d, "m_Name", None) or "<unnamed>"
        if need_name and name != need_name:
            continue
        if o.type == ClassIDType.TextAsset:
            data = d.script
            if isinstance(data, memoryview):
                data = data.tobytes()
            elif isinstance(data, str):
                data = data.encode("utf-8")
            out[("TextAsset", name)] = data
        elif o.type == ClassIDType.AudioClip:
            data = d.m_AudioData
            if isinstance(data, memoryview):
                data = data.tobytes()
            out[("AudioClip", name)] = (bytes(data), d)
        else:
            out[(o.type.name, name)] = d
    return out


def one_song(apk, out_dir, prefix, keys, info_tsv, diff_tsv, codec="ogg"):
    """处理一首歌，返回 (ok_pez, fail_list)。"""
    sid = prefix[:-2] if prefix.endswith(".0") else prefix
    pez_dir = os.path.join(out_dir, "pez")
    os.makedirs(pez_dir, exist_ok=True)
    zf = zipfile.ZipFile(apk)
    try:
        tmp = tempfile.mkdtemp(prefix="pgr_")
        try:
            charts, music, pic = {}, None, None
            # 谱面
            for lv, (bundle, logical) in sorted(keys["charts"].items()):
                items = extract_from_bundle(zf, bundle, need_name="Chart_" + lv)
                data = items.get(("TextAsset", "Chart_" + lv))
                if data:
                    p = os.path.join(tmp, "chart_%s.json" % lv)
                    with open(p, "wb") as f:
                        f.write(data)
                    charts[lv] = p
            # 音乐
            if keys.get("music"):
                items = extract_from_bundle(zf, keys["music"])
                clip = next((v[1] for k, v in items.items()
                             if k[0] == "AudioClip"), None)
                if clip is not None:
                    wav = pa.audio_to_wav(clip)
                    raw = os.path.join(tmp, "music.wav")
                    with open(raw, "wb") as f:
                        f.write(wav)
                    music = pa.transcode(raw, codec)
            # 曲绘（优先低清）
            for logical, bhash in (("IllustrationLowRes.jpg", keys.get("ill_low")),
                                   ("Illustration.jpg", keys.get("ill"))):
                if not bhash:
                    continue
                try:
                    items = extract_from_bundle(zf, bhash)
                    tex = next((v for k, v in items.items()
                                if k[0] == "Texture2D"), None)
                    if tex is not None:
                        p = os.path.join(tmp, "Illustration.png")
                        pa.write_png(tex, p)
                        pic = p
                        break
                except Exception:
                    continue

            info = {"name": sid, "composer": "", "illustrator": "",
                    "charters": [], "diff": []}
            if sid in info_tsv:
                r = info_tsv[sid]
                # info.tsv: sid name composer illustrator charter...
                if len(r) >= 4:
                    info["name"], info["composer"], info["illustrator"] = r[1], r[2], r[3]
                    info["charters"] = r[4:]
            if sid in diff_tsv:
                info["diff"] = diff_tsv[sid][1:]

            ok = 0
            for lv, chart_path in charts.items():
                files = [(chart_path, "chart.json")]
                if music:
                    files.append((music, "music" + os.path.splitext(music)[1]))
                if pic:
                    files.append((pic, "Illustration.png"))
                yml = pa.make_info_yml(info, lv, music or "music.ogg",
                                       pic or "")
                pez = os.path.join(pez_dir, "%s [%s].pez" % (sid, lv))
                pa.build_pez(pez, yml, files)
                ok += 1
            return ok, sid, len(charts), bool(music), bool(pic)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    finally:
        zf.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apk", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--info-dir", default=None, help="含 info.tsv/difficulty.tsv 的目录")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--codec", default="ogg", choices=["ogg", "mp3"])
    ap.add_argument("--only", default="", help="只处理某些歌（逗号分隔，调试）")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    out = os.path.abspath(args.out)
    info_dir = args.info_dir or os.path.join(out, "info")
    info_tsv = load_tsv(os.path.join(info_dir, "info.tsv"))
    diff_tsv = load_tsv(os.path.join(info_dir, "difficulty.tsv"))
    print("[init] info %d · difficulty %d" % (len(info_tsv), len(diff_tsv)), flush=True)

    apk = os.path.abspath(args.apk)
    with zipfile.ZipFile(apk) as z:
        table = dict(build_table("assets/aa/catalog.json", z))
    print("[catalog] %d keys" % len(table), flush=True)

    songs = {}
    for k, v in table.items():
        if not isinstance(k, str) or "/" not in k:
            continue
        prefix, tail = k.rsplit("/", 1)
        # 不过滤 .0 后缀：Introduction / Random.SobremSilentroom.1~6 合法
        s = songs.setdefault(prefix, {"charts": {}})
        if tail.startswith("Chart_") and tail.endswith(".json"):
            s["charts"][tail[6:-5]] = (v, k)
        elif tail == "music.wav":
            s["music"] = v
        elif tail == "IllustrationLowRes.jpg":
            s["ill_low"] = v
        elif tail == "Illustration.jpg":
            s["ill"] = v

    # ⚠ 不能只收 .0 结尾：Introduction 与 Random.SobremSilentroom.1~6
    #   的前缀不带 .0，旧版数据里也是合法歌曲（2026-12-15 实测，共 7 首）。
    prefixes = sorted(p for p in songs if songs[p]["charts"])
    if args.only:
        want = set(x.strip() for x in args.only.split(",") if x.strip())
        prefixes = [p for p in prefixes if p[:-2] in want or p in want]
    if args.limit:
        prefixes = prefixes[:args.limit]
    print("[songs] %d 首待导出" % len(prefixes), flush=True)

    ok_total = 0
    done = 0
    fails = []
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(one_song, apk, out, p, songs[p], info_tsv, diff_tsv,
                          args.codec): p for p in prefixes}
        for fut in as_completed(futs):
            p = futs[fut]
            try:
                ok, sid, n, has_m, has_i = fut.result()
                ok_total += ok
                done += 1
                if done % 20 == 0 or done == len(prefixes):
                    print("  [%d/%d] pez=%d  (%s: %d 难度, 音乐=%s, 曲绘=%s)"
                          % (done, len(prefixes), ok_total, sid, n, has_m, has_i),
                          flush=True)
                if not has_m:
                    fails.append((sid, "no music"))
            except Exception as e:  # noqa: BLE001
                done += 1
                fails.append((p, "%s: %s" % (type(e).__name__, str(e)[:80])))
                print("  [fail] %s: %s" % (p, e), flush=True)

    os.makedirs(os.path.join(out, "meta"), exist_ok=True)
    for f in ("info.tsv", "difficulty.tsv"):
        src = os.path.join(info_dir, f)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(out, "meta", f))
    with open(os.path.join(out, "meta", "manifest.json"), "w", encoding="utf-8") as f:
        json.dump({"songs": len(prefixes), "pez": ok_total, "fails": fails[:50]},
                  f, ensure_ascii=False, indent=1)

    print("[done] %d 首 → %d 个 .pez · 异常 %d" % (len(prefixes), ok_total, len(fails)),
          flush=True)
    if fails[:5]:
        print("  fails:", fails[:5], flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
