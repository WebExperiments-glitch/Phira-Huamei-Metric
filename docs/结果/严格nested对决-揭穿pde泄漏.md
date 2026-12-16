# 严格 nested OOF：pde 的 0.511 含校准泄漏，而它确实比我们强

> 2026-12-16 · 用户「完全超过他们，不惜一切代价」的第一次实测回报
> **先说实话：之前我们说「我们 0.5958 优于 pde 0.69」是错的——两个数字都含校准泄漏。
> 严格口径下 pde 的特征比我们强 0.197 级，CI 不跨 0。**

---

## 一、发现了什么

### 1. pde 的 0.511 不可信

`_research/pde-src/rating/train.py:146-154`（竞品源码逐行）：

```python
pred = np.zeros(len(index['official']))
for train_idx, test_idx in GroupKFold(n_splits=5).split(Xo, y_official, g_official):
    ...
    pred[test_idx] = ...predict(Xo[test_idx])
calib_full = fit_calibration(pred, y_official)       # ← 用全部官谱标签拟合 isotonic
official_report = score(y_official, calib_full(pred)) # ← 同一批标签上评分
```

**isotonic 在预测上拟合、在同一批标签上评分**——测试折的真值参与了校准。
它自报的「官谱 5 折 MAE 0.511 / 0.69」都不是严格泛化误差。

### 2. 我们自己的 0.5958 也含同样的泄漏

`tools/ab_iso_calibration.py`：

```python
cal = fit_iso(pg, y)          # 全部 OOF 预测 + 全部 y
out['C'] = evalp('C', cal(pg))  # 同一批评分
```

**所以之前「我们 0.5958 < pde 0.69 ⇒ 我们更强」的比较无效。**
这是必须承认的错误，已作废。

---

## 二、严格 nested 对决（校准绝不碰测试折）

口径：
- 外层 `GroupKFold(by song)` 5 折 → 测试折标签**从不进入任何拟合**
- 内层 4 折（只用外层训练折）拟合 GBR + isotonic → 校准外层测试折预测
- 配对 bootstrap 3,000 次给 ΔMAE 的 95% CI（AGENTS.md 硬约束 4）

```
特征来源                  维数     MAE
─────────────────────────────────────
我们（official.jsonl）      54     0.8376
pde（竞品特征器实跑）       120     0.6405
合并                       173     0.6349

配对 bootstrap：
  pde − 我们     Δ−0.1970  CI[−0.2434,−0.1495]  显著（pde 更强）
  合并 − 我们    Δ−0.2026  CI[−0.2418,−0.1639]  显著
  合并 − pde     Δ−0.0056  CI[−0.0320,+0.0206]  不显著（只是追平）
```

**判定：他们真的强，强 0.197 级，CI 跨不过 0。** 合并特征也只追平，不够。

---

## 三、强在哪：不是模型，是特征

用 pde 源码的特征器对 1,057 张官谱实跑（`_research/pde-src/rating/features.py`），
得到 120 维。特征重要性（GBR 全量拟合）：

```
fast_frac           0.6205  ← 连续快速段占比（我们没有这个口径）
d0.25_max           0.0859  ← 0.25s 密度核峰值
throughput_p90      0.0858  ← 屏幕高度/秒 吞吐
d0.5_p99            0.0324
hand_right_peak     0.0272
...
top10 累计 92.6%
```

但只用 top10 特征 MAE **0.7547**，远不如全 120 维的 0.6405
（fast_frac 单维 1.0038、top5 0.8450）。
**⇒ pde 的强势是 120 维集体贡献，没有「补一个关键特征」的捷径。**

我们缺的整块：
- 6 档密度核（0.25/0.5/1/2/4/8s，×max/p90/p99/peak_ratio）= 24 维
- `pressure_load`（事件边界精确积分，非采样）
- `flash_load`（下落时间 2/流速）
- 多线击打 `ml0.1/ml0.2` = 14 维
- 尾杀 `finale_*` = 5 维
- 手部/位移/流速/节奏的连续分位数口径

---

## 四、我们真正的胜负手：数据

```
pde 训练量：官谱 1,037 + 高手表 269 ≈ 1,204 张
我们档案：data/charts-archive.tar.gz  1.2 GB / 11,709 张原始 chart.json
         data/community.jsonl        10,923 张带定数
         scores/                     9,832 张 / 6,053 万条成绩
```

**8.7 倍谱面 + 独有的行为数据。** pde 赢在把每张谱拆成 120 个玩家可理解的量；
我们用同样的特征口径 + 10 倍数据，才有资格谈"完全超过"。

---

## 五、下一步（正在做）

1. ✅ 官谱 1,037 张 → pde 120 维（7 分钟，已落盘）
2. ✅ 严格 nested 对决，确认差距 0.197 级、CI 不跨 0
3. 🔄 解压 11,709 张社区谱原始文件（39 GB → G 盘，进行中）
4. ⬜ 社区谱 → pde 120 维特征（预计约 60–90 分钟）
5. ⬜ 官谱 + 10,923 社区谱联合训练，严格 nested 对决 pde
6. ⬜ 配对 bootstrap 验证 ΔMAE 显著为负，才算"超过"
7. ⬜ 高难段 17+ 留出验证（pde 自报 0.39，须同口径才可比）

**判据钉死**：严格 nested 口径下 MAE < 0.6405 且配对 CI 不跨 0。
低于 pde 自报的 0.511 但不能严格复现，不算超过。

---

## 六、复现

```bash
python tools/extract_pde_features.py --out D:/official-pde-feats.jsonl
python tools/nested_oof_challenge.py          # 揭穿 0.511 泄漏
python tools/nested_showdown.py               # 三方严格对决
```

数据：`logs/nested-oof.json`、`logs/nested-showdown.json`。
