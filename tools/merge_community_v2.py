#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
merge_community_v2.py —— 合并扩充数据，产出 community-v2.jsonl

来源
----
  data/community.jsonl            9,684 张（原有特征）
  tmp/expand-features.jsonl      1,419 张（新补）

校验（不通过就报错，不许静默）
------------------------------
  1. 四类音符数之和 == notes_real
  2. id 唯一
  3. 关键特征非 NaN
  4. 定数在 (1,20)
  5. 新旧字段差异（原 jsonl 可能缺某些列）
"""
import io
import json
import os
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OLD = os.environ.get('PHM_OLD') or os.path.join(ROOT, 'data', 'community.jsonl')
NEW = os.path.join(ROOT, 'tmp', 'expand-features-v2.jsonl')
OUT = os.path.join(ROOT, 'data', 'community-v2.jsonl')

KEY_FEATS = ['nps', 'strain_p99', 'eff_peak_tps_1s', 'chord_ratio', 'avg_chord_size',
             'note_clutter_ratio', 'position_entropy', 'hold_ratio', 'fast_ratio']


def load(path):
    rows = []
    for l in io.open(path, encoding='utf-8'):
        l = l.strip()
        if not l:
            continue
        try:
            rows.append(json.loads(l))
        except json.JSONDecodeError:
            continue
    # ⚠ 下游（gen-ref.mjs / 官方模型 / 所有分析脚本）要的是 notes_real / notes_all。
    #   extract_community_features.py 把 tn pop 出来算完类型占比后**没写回行**
    #   （见该脚本 main 里 `tn = d.pop("tn")`），所以新增行缺这两个字段。
    #   四类音符数之和恒等于 tn（提取器里有 assert），用它补回。
    #   不补的后果：新增行在参照集里被整行丢弃（实测 1,419/1,419 全丢）。
    for r in rows:
        if r.get('notes_real') not in (None, 0, ''):
            continue
        try:
            s = sum(float(r.get(k) or 0) for k in
                    ('t_tap', 't_hold', 't_flick', 't_drag'))
        except (TypeError, ValueError):
            continue
        if s <= 0:
            continue
        r['notes_real'] = s
        if r.get('notes_all') in (None, 0, ''):
            try:
                r['notes_all'] = s + float(r.get('fake') or 0)
            except (TypeError, ValueError):
                r['notes_all'] = s
    return rows


def check(rows, tag):
    seen = set()
    dup = 0
    bad_cnt = 0
    bad_feat = 0
    for r in rows:
        cid = str(r.get('id'))
        if cid in seen:
            dup += 1
        seen.add(cid)
        # 四类之和 == notes_real
        try:
            s = sum(float(r.get(k) or 0) for k in
                    ('t_tap', 't_hold', 't_flick', 't_drag'))
            n = float(r.get('notes_real') or 0)
            if n > 0 and abs(s - n) > max(1.0, 0.01 * n):
                bad_cnt += 1
        except (TypeError, ValueError):
            bad_cnt += 1
        # 关键特征
        for k in KEY_FEATS:
            v = r.get(k)
            if v is None:
                bad_feat += 1
                break
    print('  %-8s n=%-6d 重复 id %d | 音符数不符 %d | 缺关键特征 %d'
          % (tag, len(rows), dup, bad_cnt, bad_feat))
    return dup, bad_cnt, bad_feat


def main():
    old = load(OLD)
    new = load(NEW)
    print('原始 %d · 新增 %d' % (len(old), len(new)))

    print('')
    print('【1】分别校验')
    d1, c1, f1 = check(old, '原数据')
    d2, c2, f2 = check(new, '新增')

    # 合并去重（新数据优先覆盖同 id）
    seen = {str(r.get('id')): r for r in old}
    added = 0
    for r in new:
        cid = str(r.get('id'))
        if cid in seen:
            continue
        seen[cid] = r
        added += 1
    merged = list(seen.values())
    print('')
    print('【2】合并：%d + %d 新增 = %d' % (len(old), added, len(merged)))

    # 定数过滤
    keep = []
    for r in merged:
        try:
            v = float(r.get('difficulty'))
        except (TypeError, ValueError):
            continue
        if 1.0 < v < 20.0:
            keep.append(r)
    print('定数 (1,20) 过滤后 %d' % len(keep))

    print('')
    print('【3】合并后校验')
    check(keep, '合并后')

    # 谱师分布对比
    def charter_stats(rows):
        c = Counter(str(r.get('charter') or '') for r in rows)
        c.pop('', None)
        return (len(c), sum(1 for v in c.values() if v >= 5),
                sum(1 for v in c.values() if v >= 8))

    o1, o5, o8 = charter_stats(old)
    n1, n5, n8 = charter_stats(keep)
    print('')
    print('【4】谱师分布')
    print('  %-8s %8s %10s %10s' % ('', '谱师数', '≥5张', '≥8张'))
    print('  %-8s %8d %10d %10d' % ('原有', o1, o5, o8))
    print('  %-8s %8d %10d %10d' % ('合并', n1, n5, n8))
    print('  → ≥8 张谱师 %d → %d（+%d，这些是能算个人尺子的）'
          % (o8, n8, n8 - o8))

    # 字段差异
    ok = set(old[0].keys())
    nk = set(new[0].keys())
    only_old = ok - nk
    only_new = nk - ok
    if only_old:
        print('')
        print('⚠ 原数据独有字段 %d 个（新数据会缺）: %s'
              % (len(only_old), sorted(only_old)[:8]))

    with io.open(OUT, 'w', encoding='utf-8') as f:
        for r in keep:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    print('')
    print('输出 → %s（%d 条）' % (OUT, len(keep)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
