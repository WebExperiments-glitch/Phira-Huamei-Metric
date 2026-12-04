#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ensemble_test.py —— 集合预报第一步：量化每张谱的难度不确定性

做什么
------
对每张有足够观测的谱，做 bootstrap（有放回重采样 1000 次），
每次算一个难度代理，得到分布，输出 IQR（四分位距）作为「争议度」。

⚠ 难度代理的选择
----------------
用「通关率」而不是「平均 acc」：
  - 平均 acc 受玩家选择偏差影响（高手打难谱，acc 天然低）
  - 通关率（acc ≥ 阈值）更接近 IRT 的二元结果，对选择偏差更鲁棒
同时报平均 acc 的 IQR 作为对照。

验证三条
--------
1. IQR 是否随观测数按 1/√n 收缩（bootstrap 的基本性质，先确认没写错）
2. IQR 是否与标签质量（1 位 vs ≥4 位小数）相关 —— 这是核心假说
3. IQR 最大的谱是否真的「见仁见智」（输出供人工检查）

用法
----
  python tools/ensemble_test.py
  python tools/ensemble_test.py --pass-acc 0.98 --boot 1000
"""
import argparse
import io
import json
import os
import sys
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MATRIX = os.path.join(ROOT, 'data', 'scores', 'matrix.jsonl')
COMMUNITY = os.path.join(ROOT, 'data', 'community.jsonl')


def load_matrix(max_rows=None):
    by_chart = defaultdict(list)
    n = 0
    with io.open(MATRIX, encoding='utf-8') as f:
        for line in f:
            if max_rows and n >= max_rows:
                break
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            a = d.get('acc')
            if a is None:
                continue
            # 统一成 str：community.jsonl 的 id 是 int，但 load_labels 里转 str 了
            by_chart[str(d['chart'])].append(float(a))
            n += 1
    return by_chart, n


def load_labels():
    out = {}
    with io.open(COMMUNITY, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            cid = str(d.get('id') or d.get('chart_id') or '')
            v = d.get('difficulty')
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            if not (1.0 < v < 20.0):
                continue
            s = str(d.get('difficulty'))
            ndec = len(s.split('.')[1]) if '.' in s else 0
            out[cid] = {'difficulty': v, 'ndec': ndec}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--boot', type=int, default=1000)
    ap.add_argument('--min-obs', type=int, default=30)
    ap.add_argument('--pass-acc', type=float, default=0.98,
                    help='通关阈值：acc >= 该值算一次「通关」')
    ap.add_argument('--max-rows', type=int, default=2000000)
    ap.add_argument('--seed', type=int, default=20261204)
    args = ap.parse_args()

    try:
        from scipy.stats import spearmanr
    except ImportError:
        print('需要 scipy', file=sys.stderr)
        return 2

    by_chart, n_rows = load_matrix(args.max_rows)
    labels = load_labels()
    print('扫描 %d 条观测 / %d 张谱' % (n_rows, len(by_chart)))

    rng = np.random.default_rng(args.seed)
    rows = []
    for cid, accs in by_chart.items():
        if len(accs) < args.min_obs or cid not in labels:
            continue
        a = np.asarray(accs, dtype=float)
        n = len(a)
        idx = rng.integers(0, n, size=(args.boot, n))
        samp = a[idx]
        pass_rate = (samp >= args.pass_acc).mean(axis=1)
        mean_acc = samp.mean(axis=1)
        rows.append({
            'id': cid,
            'n_obs': n,
            'difficulty': labels[cid]['difficulty'],
            'ndec': labels[cid]['ndec'],
            'pass_rate': float((a >= args.pass_acc).mean()),
            'iqr_pass': float(np.quantile(pass_rate, 0.75) - np.quantile(pass_rate, 0.25)),
            'iqr_acc': float(np.quantile(mean_acc, 0.75) - np.quantile(mean_acc, 0.25)),
        })

    print('可用样本 %d 张（≥%d 观测且有定数）' % (len(rows), args.min_obs))
    if len(rows) < 100:
        print('样本不足，无法分析', file=sys.stderr)
        return 1

    n_obs = np.array([r['n_obs'] for r in rows], dtype=float)
    iqr_p = np.array([r['iqr_pass'] for r in rows])
    iqr_a = np.array([r['iqr_acc'] for r in rows])
    diff = np.array([r['difficulty'] for r in rows])
    ndec = np.array([r['ndec'] for r in rows])

    print('\n【验证 1】IQR 是否随观测数收缩（应接近 1/√n）')
    print('  Spearman(IQR_pass, n_obs) = %+.4f' % spearmanr(iqr_p, n_obs).correlation)
    print('  Spearman(IQR_acc , n_obs) = %+.4f' % spearmanr(iqr_a, n_obs).correlation)
    for lo, hi, lab in [(30, 60, '30-59'), (60, 150, '60-149'), (150, 500, '150-499'), (500, 10 ** 9, '500+')]:
        m = (n_obs >= lo) & (n_obs < hi)
        if m.sum() >= 30:
            print('    n_obs %-8s %5d 张  中位 IQR_pass = %.4f'
                  % (lab, int(m.sum()), float(np.median(iqr_p[m]))))

    print('\n【验证 2】IQR 与标签质量的关系（核心假说）')
    for cond, lab in [(ndec == 1, '1位小数(人工)'), (ndec >= 4, '≥4位(聚合)'), (ndec == 0, '整数')]:
        if cond.sum() >= 30:
            print('  %-16s n=%-5d 中位 IQR_pass = %.4f  中位 IQR_acc = %.5f'
                  % (lab, int(cond.sum()), float(np.median(iqr_p[cond])), float(np.median(iqr_a[cond]))))
    if (ndec == 1).sum() >= 30 and (ndec >= 4).sum() >= 30:
        a1, a4 = iqr_p[ndec == 1], iqr_p[ndec >= 4]
        print('  → 人工/聚合 IQR 比 = %.2f 倍' % (np.median(a1) / max(np.median(a4), 1e-9)))

    print('\n【验证 3】IQR 最大的 10 张（人工检查是否真的见仁见智）')
    print('  %-10s %8s %8s %10s %10s' % ('chart', 'n_obs', '定数', '通关率', 'IQR'))
    for r in sorted(rows, key=lambda x: -x['iqr_pass'])[:10]:
        print('  %-10s %8d %8.1f %10.3f %10.4f'
              % (r['id'], r['n_obs'], r['difficulty'], r['pass_rate'], r['iqr_pass']))

    print('\n【参照】IQR 最小的 5 张（应是最「公认」的谱）')
    for r in sorted(rows, key=lambda x: x['iqr_pass'])[:5]:
        print('  %-10s n_obs=%-5d 定数 %.1f  IQR %.4f' % (r['id'], r['n_obs'], r['difficulty'], r['iqr_pass']))

    # 存盘供后续分析
    out = os.path.join(ROOT, 'tmp', 'ensemble_boot.jsonl')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with io.open(out, 'w', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    print('\n结果写入 %s（%d 行）' % (out, len(rows)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
