# pde 全部源码拆解：0.511 的秘密在哪，我们怎么超过

> 2026-12-13 · 通读 `_research/pde-src`（33 个 .py / 7,422 行）
> 核心 `rating/` 约 2,100 行全部读完
> 结论：**差距不在校准（只值 0.013），在特征数量与特征质量。
> 而且我们的「4 项公式」架构本身就是负担 —— 纯 GBR 比它好 0.033。**

---

## 一、它的完整管线（v13 生产链路）

```
谱面 → 180 个谱面特征 + 7 个输入 = 187 列
     ↓
GBR(n_estimators=700, lr=0.03, depth=4, subsample=0.85, min_samples_leaf=6)
     ↓
isotonic 校准（OOF 上拟合，高斯平滑 → PCHIP，两端线性延伸）
     ↓
有界外推（top-k 超包络量，朝观测最高标签收敛）
     ↓
HighLift（17+ 平滑抬升，18.8 处 +0.25）
     ↓
官谱定数
```

**注意 `unified.py` 的 `Zeros` 类注释**：

> Placeholder for the retired community head (blend weight is pinned to 0)

**社区头已退役、混合权重固定为 0。** 所以 v13 就是单模型 + 校准，没有双模型混合了。

---

## 二、180 维特征的三条设计原则（写在 features.py 开头）

### 原则 1：每个特征都是「玩家能理解的单位」

> Every feature is expressed in a unit a player would recognise
> (notes per second, screen heights per second, ratios).
> **Nothing is a raw counter that changes meaning with chart length.**

### 原则 2：不用手挑阈值

> Nothing is compared against a hand-picked threshold.
> Density is measured with **box kernels of several half-widths**,
> simultaneity with several time radii, hand balance with the continuous
> weight `(1-x)/2` instead of a left/right split.

### 原则 3：统计量用分位数，不用「超过阈值的计数」

> Stats are **quantiles (p50/p90/p99/max) rather than counts above a cutoff**,
> so a single extra note moves the feature by a proportionate amount.

**原则 3 是预测平滑性的根源。** 计数型特征会在阈值附近跳变，分位数不会。

### 特征分组（13 组）

| 组 | 内容 | 我们有没有 |
|---|---|---|
| 密度 6 档 | `d0.25/d0.5/d1/d2/d4/d8` × (max, p90, p99, peak_ratio) = **24 维** | 只有 1 秒一档 |
| 多押 | `ch0.02` × (mean, p95, max, solo, entropy) = 5 维 | 部分 |
| 手部 | `hand_left_frac / hand_balance / hand_imbalance_p95 / left_peak / right_peak` | 缺 |
| 位移 | `jump_mean / jump_close_mean / jump_speed_mean / jump_speed_p95 / alternation / x_jagged` | 部分 |
| 流速 | `speed_mean/p90/log_p90/notes_per_height/throughput` | 部分 |
| **闪现** | `flash_load = exp(-fall/0.35) - base`，`fall = 2/speed` | **缺** |
| Hold | `hold_frac/coverage/combo/len_mean/p90/max` | 部分 |
| 尾杀 | `finale_d0.25/0.5/1_max, finale_chord_max, finale_press_nps` | **缺** |
| **多线击打** | `ml0.1/ml0.2` × (notes, frac, lines, seconds, density) = 12 维 | **缺** |
| **判定线分布** | `line_count / off_main_line_frac / line_entropy / line_cross_rate` | 部分 |
| 类型切换 | `type_switch_load`（flick 权重 1.0、**drag 权重 0.05**） | 缺 |
| 节奏 | `interval_cv / rhythm_regularity / grid_concentration / dt_p10/p25/median / fast_frac` | 部分 |
| **持续压力** | `pressure_load`（精确积分，见下） | **缺** |

---

## 三、三个我认为最值得偷的实现

### 3.1 `pressure_load`：事件边界精确积分，不是采样

```python
pressure_load = ∫ density(t)·1[density(t) > 该谱自身均值] dt / duration
```

- 1 秒中心窗，用 enter/exit 事件边界 + `cumsum` 精确积分
- **除以 duration** 保留「按键/秒」的绝对强度；除以总音符数会退化成占比
- 只在「高于该谱自身均值」的时段积分 → 衡量**持续高压**

### 3.2 外推用 top-k 超出量，不用平均

`extrapolate.py` 的核心注释：

> 平均归一化值（旧设计）会互相抵消：4K 谱在密度上极难但位移小，
> 低位移项会稀释密度信号。**取 top-k 超出量的均值**，
> 只有真正离开包络的维度说话；在多个维度都超出的谱会累积。

### 3.3 五类构成靠「遮挡」实测，不是人设权重

`compose.py`：

```
把该组特征替换成训练中位数（"一张普通的谱"）→ 重新预测 → 分数掉多少 = 该组贡献
```

**加性、可归一化、黑盒可用。** 我们的 PS 用的是固定权重 `0.40/0.30/0.15/0.15`。

---

## 四、决定性实验：差距到底在哪

同口径（GroupKFold by 歌名，5 折，n=1,037，`tools/ab_iso_calibration.py`）：

| 组 | 模型 | MAE | 说明 |
|---|---|---:|---|
| A | Ridge 14 维 | 1.4360 | 最笨基线 |
| F | GBR 15 维（核心 14+level） | 0.6716 | 特征少就是差 |
| **D** | **4 项公式 + GBR 残差（我们）** | **0.6419** | 我们的架构 |
| **B** | **GBR 55 维（无校准）** | **0.6087** | **纯 GBR 打败我们的公式** |
| **C** | **GBR 55 维 + iso 校准** | **0.5958** | 加校准 |
| E | D + iso 校准 | 0.6123 | 公式架构上加校准也追不上 B |

### 差距分解

```
iso 校准纯贡献（C−B）      = +0.0130   ← 几乎可忽略
我们架构上加校准（E−D）    = +0.0297
纯 GBR 打败公式架构（D−B） = +0.0332   ← 公式反而是负担
特征 15→55 维（F−B）       = +0.0629   ← 特征数量最值钱
竞品 0.511 vs 我们最好 0.5958 = 0.0848   ← 只剩「55→180 维 + 222 张高手表」
```

**三条硬结论：**

1. **不要学它的 iso 校准** —— 只值 0.013，投入产出比低
2. **「4 项公式」是负债** —— 纯 GBR 全特征比它好 0.033
3. **特征数量是主要杠杆** —— 15→55 维就换来 0.063

---

## 五、它为什么只有 1,259 张却能到 0.511

| | 它 | 我们 |
|---|---|---|
| 训练量 | 官谱 982 + 高手表 222 = **1,204** | 官谱 1,037 + 社区 10,923 |
| 特征 | **180** | 37（或 55 全数值列） |
| 架构 | 纯 GBR + 校准 | 4 项公式 + GBR 残差 |
| 官谱 OOF MAE | **0.511** | 0.6419（5 折） |

**我们数据是它的 10 倍，精度反而低 0.13。问题不在数据量。**

差距只能来自**特征工程**：它把谱面拆成了 180 个玩家可理解的量，
我们只有 37 个，且大量是占比/计数型（阈值附近跳变）。

---

## 六、超越它的方案（按投入产出排序）

| # | 做什么 | 预期 | 依据 |
|---|---|---|---|
| 1 | **放弃 4 项公式，改纯 GBR** | **+0.033** 立得 | D 0.6419 → B 0.6087 |
| 2 | **加 iso 校准** | +0.013 | C 0.5958 |
| 3 | **补 6 档密度核**（0.25/0.5/2/4/8s） | 大头 | 它 24 维 vs 我们 4 维 |
| 4 | **补 pressure_load** | 中 | 精确积分，非采样 |
| 5 | **补多线击打 ml0.1/ml0.2** | 中 | 判定线玩法特有 |
| 6 | **补 flash_load**（流速→读谱压力） | 中 | 巧妙但独立 |
| 7 | **补尾杀 finale_\*** | 中 | 我们完全没有 |
| 8 | **口径统一**（全 press 时间轴） | 必修 | 我们 `rhythmFeatures(ts)` 用全音符，是已知 bug |
| 9 | **五类构成改遮挡法** | 产品 | 从人设权重变成实测 |

### 我们的真正优势（要守住）

```
样本量：10,923 张 vs 1,259 张（8.7 倍）
标签多样性：社区 + 官谱双源
可审计性：每步有 CI、金标、基线审计、配对 bootstrap
```

**它的 0.511 没有 CI、没有配对检验、校准曲线还用了测试折标签。**
我们用它的架构 + 我们 8.7 倍的样本，天花板应该比 0.511 更高。

---

## 七、必须记住的三条「别踩」

1. **不要直接改 20 维特征的语义**（AGENTS.md 硬约束 3）。新增特征只能**追加**，逐组 A/B。
2. **`speed_p90` 不是难度**，是谱师滚动速度偏好（实测低难谱可超训练 p99 五倍）。它刻意排除。
3. **最难的那一端，负荷与难度几乎不相关**：它实测前 8% 负荷的 31 张谱，相关系数只有 **0.08**
   → 不要再用密度类特征去区分 18+，那一段标签本身饱和了。

---

## 八、一句话

> **它赢在把谱面拆成 180 个玩家能理解的量，并且用分位数而不是计数，
> 所以预测平滑、特征不冗余。**
>
> **它没有更聪明的模型：纯 GBR + 一次单调校准而已。**
>
> **我们的 4 项公式是负债（−0.033），我们的 37 维特征太薄（−0.063），
> 但我们有它 8.7 倍的样本，而且每一步都能审计。**
>
> **先扔掉公式、补 6 档密度核和 pressure_load，这两步就能把它追平；
> 剩下 0.08 的距离，用 8.7 倍样本去填。**
