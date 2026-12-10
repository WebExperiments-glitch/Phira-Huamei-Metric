#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
official_standard.py —— 恢复官方标准，量化社区定数的系统性偏差

使命
----
不是造新尺子，是把 Phigros 官方那把尺子恢复出来：
  官方定数 ≈ f(谱面特征)，官谱上 R²=0.842 / ρ=0.950
然后告诉社区谱：**按官方标准，这张谱应该是多少，你标的是多少，差多少。**

三层验证（缺一不可）
--------------------
1. **A 类真复刻 13 张**（官谱的拷贝）：模型必须预测准。
   这些谱的特征和定数都来自官谱 → 若预测不准，模型不可迁移，整条路作废。
2. **B 类借定数 5 张**（定数抄官谱、谱面自己写）：模型必须指出它们错了。
   例：Grimheart 761 音符（≈官谱 IN 密度）却标 3.0（EZ 值）→ 模型应给 ~14。
3. 全量社区谱：输出「官方标准估计 vs 社区定数」的偏差分布。

⚠ 这是**外推**：官谱定数集中在 1–17，社区谱到 20。必须报外推警告。

用法
----
  python tools/official_standard.py
"""
import io
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OFFICIAL = os.path.join(ROOT, 'data', 'official.jsonl')
COMMUNITY = os.path.join(ROOT, 'data', 'community.jsonl')
CLONES = os.path.join(ROOT, 'tmp', 'official_clones.jsonl')
OUT = os.path.join(ROOT, 'tmp', 'official_standard.jsonl')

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
    print('官谱 %d 张，定数 %.1f~%.1f' % (len(off), yo.min(), yo.max()))

    Xo = X_of(off)
    mu, sd = Xo.mean(axis=0), np.maximum(Xo.std(axis=0), 1e-9)
    Xo_s = (Xo - mu) / sd
    model = Ridge(alpha=3.0).fit(Xo_s, yo)

    # 在官谱自身上的拟合度（对角线，会偏高，仅作参照）
    fit = model.predict(Xo_s)
    r2_fit = 1 - np.sum((yo - fit) ** 2) / np.sum((yo - yo.mean()) ** 2)
    print('官谱自拟合 R²=%.4f（对角线，仅参照）' % r2_fit)

    # 复刻谱分类
    clones = {}
    if os.path.exists(CLONES):
        for l in io.open(CLONES, encoding='utf-8'):
            r = json.loads(l)
            clones[r['id']] = r
    print('复刻谱标注 %d 条' % len(clones))

    Xc = X_of(comm)
    Xc_s = (Xc - mu) / sd
    pred = model.predict(Xc_s)
    declared = np.array([float(r['difficulty']) for r in comm])
    ids = [str(r.get('id') or '') for r in comm]

    # ── 验证 1 & 2 ──
    print('')
    print('【验证 1】A 类真复刻（官谱拷贝）：模型应该预测准')
    print('  %-8s %-24s %7s %7s %7s' % ('id', '名称', '社区', '官标', '差'))
    a_err = []
    for i, cid in enumerate(ids):
        if cid not in clones or not clones[cid]['cls'].startswith('A'):
            continue
        print('  %-8s %-24s %7.1f %7.1f %+7.1f'
              % (cid, str(comm[i].get('name'))[:24], declared[i], pred[i],
                 pred[i] - declared[i]))
        a_err.append(abs(pred[i] - declared[i]))
    if a_err:
        print('  → n=%d  |误差| 中位 %.2f  （越小越可迁移）' % (len(a_err), np.median(a_err)))

    print('')
    print('【验证 2】B 类借定数（抄数不看谱）：模型应该指出错误')
    print('  %-8s %-24s %7s %7s %7s %8s' % ('id', '名称', '社区', '官标', '差', '音符'))
    b_err = []
    for i, cid in enumerate(ids):
        if cid not in clones or not clones[cid]['cls'].startswith('B'):
            continue
        print('  %-8s %-24s %7.1f %7.1f %+7.1f %8d'
              % (cid, str(comm[i].get('name'))[:24], declared[i], pred[i],
                 pred[i] - declared[i], int(float(comm[i].get('notes_real') or 0))))
        b_err.append(abs(pred[i] - declared[i]))
    if b_err:
        print('  → n=%d  |偏差| 中位 %.2f  （越大说明诊断越有效）' % (len(b_err), np.median(b_err)))

    # ── 全量偏差 ──
    dev = pred - declared
    ok = (declared >= 1) & (declared <= 20)
    print('')
    print('【3】全量社区谱：官方标准估计 vs 社区定数')
    print('  ρ(官方标准, 社区定数) = %+.4f' % spearmanr(pred[ok], declared[ok]).correlation)
    print('  偏差(官标−社区): 中位 %+.2f | 均值 %+.2f | p10 %+.2f | p90 %+.2f'
          % (np.median(dev[ok]), dev[ok].mean(),
             np.quantile(dev[ok], .1), np.quantile(dev[ok], .9)))
    for lo, hi, lab in [(0, 0.5, '<0.5'), (.5, 1, '0.5-1'), (1, 2, '1-2'), (2, 9, '>2')]:
        m = (np.abs(dev[ok]) >= lo) & (np.abs(dev[ok]) < hi)
        print('  |偏差| %-6s %5d 张 (%.0f%%)' % (lab, int(m.sum()), 100 * m.mean()))

    print('')
    print('【4】按社区定数分档（正=官方标准更高）')
    print('  %-11s %6s %10s %9s' % ('定数段', 'n', '偏差均值', '偏差中位'))
    for lo, hi in [(1, 10), (10, 12), (12, 14), (14, 15.5), (15.5, 17), (17, 21)]:
        m = (declared >= lo) & (declared < hi)
        if m.sum() >= 30:
            print('  %5.1f-%-5.1f %6d %+10.2f %+9.2f'
                  % (lo, hi, int(m.sum()), dev[m].mean(), np.median(dev[m])))

    print('')
    print('【5】偏差最大的 12 张（候选复核清单）')
    order = np.argsort(-np.abs(dev))
    shown = 0
    for i in order:
        if shown >= 12:
            break
        if not ok[i] or ids[i] in clones:
            continue
        print('  %-8s %-26s 社区 %5.1f  官标 %5.1f  差 %+.1f'
              % (ids[i], str(comm[i].get('name'))[:26],
                 declared[i], pred[i], dev[i]))
        shown += 1

    # 输出
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, 'w', encoding='utf-8') as f:
        for i, cid in enumerate(ids):
            f.write(json.dumps({
                'id': cid, 'name': comm[i].get('name'),
                'declared': float(declared[i]),
                'official_est': round(float(pred[i]), 3),
                'dev': round(float(dev[i]), 3),
                'cls': clones.get(cid, {}).get('cls', ''),
            }, ensure_ascii=False) + '\n')
    print('')
    print('明细 → %s' % OUT)
    print('')
    print('⚠ 外推警告：官谱定数上限 %.1f，社区谱到 %.1f；>17 的预测不可信'
          % (yo.max(), declared.max()))
    return 0


if __name__ == '__main__':
    sys.exit(main())
