#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_compensation.py —— 四技能「可补偿 vs 非补偿」，谁更像真实难度？

为什么值得做
------------
osu-coach 的 Star-Scale IRT 用的是**非补偿**模型：
    「一个音符被击中，当且仅当**没有任何**涉及的技能失败。」
而我们的 `skills.js` 是**归一化后加权平均** —— 一个维度低，可以被另一个维度高抵消。

如果非补偿更符合实际，那我们现在展示的四技能分**结构上就是错的**：
读谱 20 分、手速 90 分的人，加权平均看起来「还行」，
但他一遇到多线谱就崩 —— 而平均分看不出来。

这个实验不需要逐音符数据，只需要：
  1. 每张谱的四技能需求（从 community.jsonl 特征算，用 skills.js 的 ANCHOR）
  2. 客观通关难度 b（已有，sample invariance 0.914）

比较四种组合方式与 b 的相关：
  A. 等权平均      （可补偿，接近现做法）
  B. 取最难项      （非补偿，osu-coach 的思路）
  C. 调和平均      （偏向弱项，介于两者）
  D. 0.5·平均 + 0.5·最难  （折中）

判据
----
若 B 的 ρ 显著高于 A，说明「一项不行就崩」是真的，
现在的加权平均在结构上误导。

用法
----
  python tools/test_compensation.py
"""
import io
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMUNITY = os.path.join(ROOT, 'data', 'community.jsonl')
RASCH = os.path.join(ROOT, 'tmp', 'rasch_b.jsonl')

# 与 phm-web/public/js/skills.js 的 SKILL_DEFS / ANCHOR 保持一致
# ⚠ 改这里必须同步改 skills.js，否则两边口径不一致
ANCHOR = {
    'real_notes_per_second': 15, 'real_core_notes_per_second': 15,
    'strain_p99': 100, 'above_avg_density_mean': 34, 'eff_peak_tps_1s': 8,
    'chord_ratio': 12, 'avg_chord_size': 4, 'multi_finger_3plus_events': 400,
    'chord_size_entropy': 1, 'note_clutter_ratio': 91, 'position_entropy': 7,
    'cross_hand_density': 10, 'jline_move_disp_per_sec': 5,
    'jline_rotate_density': 30, 'pattern_switch_rate': 12,
    'type_switch_per_sec': 12, 'hold_ratio': 1, 'drag_per_sec': 3,
    'stair_speed_max': 60, 'iv_mean': 0.4, 'fast_ratio': 40,
}

SKILLS = {
    'stamina': [('real_notes_per_second', .30), ('real_core_notes_per_second', .20),
                ('strain_p99', .25), ('above_avg_density_mean', .15),
                ('eff_peak_tps_1s', .10)],
    'dexterity': [('chord_ratio', .22), ('avg_chord_size', .18),
                  ('multi_finger_3plus_events', .18), ('chord_size_entropy', .12),
                  ('type_switch_per_sec', .15), ('fast_ratio', .15)],
    'reading': [('note_clutter_ratio', .30), ('position_entropy', .22),
                ('cross_hand_density', .18), ('jline_rotate_density', .12),
                ('jline_move_disp_per_sec', .08), ('pattern_switch_rate', .10)],
    'precision': [('iv_mean', .30), ('stair_speed_max', .25),
                  ('hold_ratio', .20), ('drag_per_sec', .25)],
}


def norm(v, key):
    a = ANCHOR.get(key)
    if a is None or a <= 0:
        return 0.0
    try:
        x = float(v)
    except (TypeError, ValueError):
        return 0.0
    if not np.isfinite(x) or x <= 0:
        return 0.0
    return min(1.0, x / a)


def skill_scores(d):
    out = {}
    for sid, dims in SKILLS.items():
        s = 0.0
        for key, w in dims:
            s += w * norm(d.get(key), key)
        out[sid] = s
    return out


def main():
    try:
        from scipy.stats import spearmanr, pearsonr
    except ImportError:
        print('需要 scipy', file=sys.stderr)
        return 2

    rasch = {}
    with io.open(RASCH, encoding='utf-8') as f:
        for line in f:
            r = json.loads(line)
            rasch[str(r['chart'])] = float(r['b'])

    rows = []
    with io.open(COMMUNITY, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            cid = str(d.get('id') or d.get('chart_id') or '')
            if cid not in rasch:
                continue
            sk = skill_scores(d)
            vals = list(sk.values())
            mean_ = float(np.mean(vals))
            mx = float(np.max(vals))
            harm = float(len(vals) / sum(1.0 / max(v, 1e-3) for v in vals))
            rows.append({'b': rasch[cid], 'mean': mean_, 'max': mx,
                         'harm': harm, 'mix': 0.5 * mean_ + 0.5 * mx,
                         'raw': sk})

    print('样本 %d 张（有四技能且 b 可估）' % len(rows))
    b = np.array([r['b'] for r in rows])
    print('b 范围 %.2f ~ %.2f' % (b.min(), b.max()))

    print('\n四技能的分位（谱面需求，0-1 尺度）：')
    for sid in SKILLS:
        v = np.array([r['raw'][sid] for r in rows])
        print('  %-10s 中位 %.3f  p10 %.3f  p90 %.3f  封顶(≥0.999)占比 %.1f%%'
              % (sid, np.median(v), np.quantile(v, .1), np.quantile(v, .9),
                 100 * (v >= 0.999).mean()))

    print('\n四种组合 vs 客观难度 b：')
    print('  %-26s %10s %10s' % ('组合', 'Spearman ρ', 'Pearson r'))
    print('  ' + '-' * 48)
    for tag, key in [('A 等权平均（可补偿）', 'mean'),
                     ('B 取最难项（非补偿）', 'max'),
                     ('C 调和平均（偏弱项）', 'harm'),
                     ('D 0.5·平均+0.5·最难', 'mix')]:
        v = np.array([r[key] for r in rows])
        print('  %-26s %10.4f %10.4f'
              % (tag, spearmanr(v, b).correlation, pearsonr(v, b)[0]))

    # 配对 bootstrap：B 的 ρ 是否显著高于 A（重采样谱面）
    vA = np.array([r['mean'] for r in rows])
    vB = np.array([r['max'] for r in rows])
    rng = np.random.default_rng(20261206)
    d = []
    n = len(rows)
    for _ in range(4000):
        ix = rng.integers(0, n, n)
        if np.std(b[ix]) < 1e-9:
            continue
        d.append(spearmanr(vB[ix], b[ix]).correlation
                 - spearmanr(vA[ix], b[ix]).correlation)
    d = np.asarray(d)
    lo, hi = np.quantile(d, [0.025, 0.975])
    print('\n配对 bootstrap（B − A）：Δρ %+.4f  95%%CI [%+.4f, %+.4f]  %s'
          % (d.mean(), lo, hi,
             '非补偿显著更好' if lo > 0 else ('显著更差' if hi < 0 else '无显著差异')))

    # 技能封顶情况：一项封顶意味着该技能需求超出参照集上限
    print('\n技能封顶率（≥0.999 视为「顶到锚点」）：')
    for sid in SKILLS:
        v = np.array([r['raw'][sid] for r in rows])
        print('  %-10s %.1f%%' % (sid, 100 * (v >= 0.999).mean()))
    return 0


if __name__ == '__main__':
    sys.exit(main())
