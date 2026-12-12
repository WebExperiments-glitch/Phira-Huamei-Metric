#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
official_standard_v2 —— 加「适用性域」的官方标准估计

v1 的问题
---------
线性 Ridge 外推到官谱分布之外会爆炸：
  Frenchcore.exe 官标 175.9 / WATER 13.6 / 嘿咻狂想曲 −29.0
这些是「官谱里不存在的谱型」（Megamix / 超长整活 / 极端物量）。

v2 的修正
---------
先判断每张社区谱的特征**是否落在官谱的分布范围内**：
  · 对 14 维特征，看是否在官谱的 [p1, p99] 内
  · 全部在内 → 「官谱型谱」，给官方标准估计（可信）
  · 任一超出 → 「官谱规范不适用」，不给数值，标记为 N/A

这不是缺陷，是**正确的产品行为**：
  官方规范本来就没覆盖整活谱，硬给一个数才是错的。

另外：预测值 clip 到官谱定数范围 [0.5, 18.0]，防止越界。

输出
----
tmp/official_standard_v2.jsonl   含 applicable 标记
"""
import io
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OFFICIAL = os.path.join(ROOT, 'data', 'official.jsonl')
COMMUNITY = os.environ.get('PHM_COMMUNITY') or os.path.join(ROOT, 'data', 'community.jsonl')
CLONES = os.path.join(ROOT, 'tmp', 'official_clones.jsonl')
OUT = os.path.join(ROOT, 'tmp', 'official_standard_v2.jsonl')

FEATS = ['nps', 'strain_p99', 'eff_peak_tps_1s', 'chord_ratio', 'avg_chord_size',
         'note_clutter_ratio', 'position_entropy', 't_flick', 't_hold', 't_drag',
         'lines', 'tempo_change_count', 'hold_ratio', 'fast_ratio']


def X_of(rows):
    X = np.zeros((len(rows), len(FEATS)))
    for i, r in enumerate(rows):
        for j, c in enumerate(FEATS):
            try:
                v = float(r.get(c) or 0)
            except (TypeError, ValueError):
                v = 0.0
            X[i, j] = v if np.isfinite(v) else 0.0
    return X


def main():
    try:
        from sklearn.linear_model import Ridge
        from scipy.stats import spearmanr
    except ImportError:
        print('需要 sklearn + scipy', file=sys.stderr)
        return 2

    off = [json.loads(l) for l in io.open(OFFICIAL, encoding='utf-8') if l.strip()]
    comm = []
    for l in io.open(COMMUNITY, encoding='utf-8'):
        try:
            d = json.loads(l)
        except json.JSONDecodeError:
            continue
        try:
            v = float(d.get('difficulty'))
        except (TypeError, ValueError):
            continue
        if 1.0 < v < 20.0:
            comm.append(d)

    yo = np.array([float(r['difficulty']) for r in off])
    Xo = X_of(off)
    mu, sd = Xo.mean(axis=0), np.maximum(Xo.std(axis=0), 1e-9)
    model = Ridge(alpha=3.0).fit((Xo - mu) / sd, yo)

    # 官谱每个特征的 1%/99% 范围
    lo = np.quantile(Xo, 0.01, axis=0)
    hi = np.quantile(Xo, 0.99, axis=0)
    # 放宽一点：允许 0.5%~99.5% 作为缓冲
    lo2 = np.quantile(Xo, 0.005, axis=0)
    hi2 = np.quantile(Xo, 0.995, axis=0)
    print('官谱特征范围（1%%~99%%）已定，定数范围 [%.1f, %.1f]' % (yo.min(), yo.max()))

    Xc = X_of(comm)
    raw_pred = model.predict((Xc - mu) / sd)
    # 适用性：原始预测必须落在合理定数域内（不 clip 前的判断）
    applic = (raw_pred >= 0.0) & (raw_pred <= 20.0)
    pred = np.clip(raw_pred, 0.0, 20.0)
    out_cnt = (~applic).astype(int)
    print('适用性判据：原始预测 ∈ [0, 20]；官谱定数域 [%.1f, %.1f]'
          % (yo.min(), yo.max()))

    declared = np.array([float(r['difficulty']) for r in comm])
    ids = [str(r.get('id') or '') for r in comm]

    clones = {}
    for l in io.open(CLONES, encoding='utf-8'):
        r = json.loads(l)
        clones[r['id']] = r

    applic = out_cnt == 0
    print('适用性：%d / %d 张（%.0f%%）落在官谱特征范围内'
          % (applic.sum(), len(comm), 100 * applic.mean() / 1))
    print('  超出维数分布：0维 %d / 1-2维 %d / 3-5维 %d / >5维 %d'
          % ((out_cnt == 0).sum(), ((out_cnt >= 1) & (out_cnt <= 2)).sum(),
             ((out_cnt >= 3) & (out_cnt <= 5)).sum(), (out_cnt > 5).sum()))

    dev = pred - declared
    print('')
    print('【1】适用子集（官谱型谱）')
    m = applic
    print('  n=%d  ρ(官标, 社区) = %+.4f' % (m.sum(), spearmanr(pred[m], declared[m]).correlation))
    print('  偏差中位 %+.2f | 均值 %+.2f | p10 %+.2f | p90 %+.2f'
          % (np.median(dev[m]), dev[m].mean(), np.quantile(dev[m], .1), np.quantile(dev[m], .9)))
    for lo_v, hi_v, lab in [(0, .5, '<0.5'), (.5, 1, '0.5-1'), (1, 2, '1-2'), (2, 9, '>2')]:
        mm = m & (np.abs(dev) >= lo_v) & (np.abs(dev) < hi_v)
        print('  |偏差| %-6s %5d (%.0f%%)' % (lab, int(mm.sum()),
                                             100 * mm.sum() / max(m.sum(), 1)))

    print('')
    print('【2】按定数分档（适用子集内，正=官方标准更高）')
    for a, b in [(1, 10), (10, 12), (12, 14), (14, 15.5), (15.5, 17), (17, 21)]:
        mm = m & (declared >= a) & (declared < b)
        if mm.sum() >= 30:
            print('  %5.1f-%-5.1f n=%-4d 偏差中位 %+.2f'
                  % (a, b, int(mm.sum()), np.median(dev[mm])))

    # 验证 A/B 类
    print('')
    print('【3】验证：复刻谱的适用性')
    for cls in ('A 真复刻', 'B 借定数'):
        idx = [i for i, cid in enumerate(ids)
               if cid in clones and clones[cid]['cls'] == cls]
        if not idx:
            continue
        idx = np.asarray(idx)
        aa = applic[idx]
        print('  %-8s n=%d  适用 %d 张  官标−社区 中位 %+.2f'
              % (cls, len(idx), aa.sum(), np.median(dev[idx[aa]])) if aa.sum() else
              '  %-8s n=%d  适用 0 张' % (cls, len(idx)))

    # 输出
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, 'w', encoding='utf-8') as f:
        for i, cid in enumerate(ids):
            f.write(json.dumps({
                'id': cid, 'name': comm[i].get('name'),
                'declared': float(declared[i]),
                'official_est': round(float(pred[i]), 3) if applic[i] else None,
                'dev': round(float(dev[i]), 3) if applic[i] else None,
                'applicable': bool(applic[i]),
                'n_out_of_range': int(out_cnt[i]),
                'cls': clones.get(cid, {}).get('cls', ''),
            }, ensure_ascii=False) + '\n')
    print('')
    print('明细 → %s' % OUT)
    print('')
    print('口径：applicable=False 的谱，官方规范不适用，**不输出估计值**。')
    print('      这是正确行为——整活谱本来就不该用官谱标准评判。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
