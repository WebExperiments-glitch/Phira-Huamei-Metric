# flash_load 有效：b 的 ρ 0.655 → 0.715（+0.059）

> 2026-12-06 · 补最后一个「有理论依据但没测」的特征
> 结论：**flash_load 单独 +0.029，与读谱特征叠加后 +0.059，且与已有特征几乎不冗余（ρ=0.377）。
> 这是目前对 b 最有效的一次特征补充。**

---

## 一、实现了什么（只读原型，未改引擎）

### 1.1 flash_load 的定义（对齐 pde-src）

```
fall        = 2 / speed                     屏高/秒 → 下落到屏底所需秒数
flash_load  = mean( max(exp(-fall/τ) - base, 0) ) / (1 - base)
base        = exp(-0.8/τ)                   「正常可读」基线，扣掉它只留真正的闪现
τ           = 0.35（宽松）/ 0.15（陡峭），两套都产出
```

含义：**流速越快，音符从屏幕外进入的可读时间越短 → 读谱压力越大。**

### 1.2 踩到的坑（记录）

**第一次实现全部返回 speed=1.0、flash_load=0。**

原因：RPE 的 `speedEvents` **不在判定线对象上，而在 `judgeLineList[i].eventLayers[j].speedEvents`**。
`engine.js:320` 附近的注释写得清清楚楚（它也是遍历 eventLayers 取的），
但我按「speedEvents 应该在 line 上」的直觉写了 —— 典型「想当然」错误（项目已知坑之一）。

修正后：`speed_mean` 中位 **12.0**（p10 10.75 / p90 13.46），符合 Phigros 玩家常用速度。

### 1.3 单位与对齐

| 项 | 处理 |
|---|---|
| 单位 | RPE speed × **1.2** = 屏高/秒（`1 Y = 0.6 H`，pde-src 的 `OFFICIAL_Y_TO_NORM`） |
| 时间对齐 | 音符与 speedEvents 都在 **beat 空间**（音符带 `beat` 字段） |
| 插值 | 事件区间内线性，区间外取端点值 |
| 未处理 | RPE 的 `easingType` 曲线（少数谱用），PEC 格式无 speed 事件（跳过 232 张） |

样本：**1,653 张**（有 speed 信息的谱）。

### 1.4 一个必须说清的弱点

`flash_load_0.35` 的中位是 0.576，但 **SD 只有 0.046**（p10–p90 只差 0.077）。

原因：大部分谱的流速集中在 10–13，区分度天然小。
**它能贡献信号，但不会是大头。**

---

## 二、四组对照

同一批 **1,478 张**（读谱特征 + flash 都有），Ridge(α=3)，GroupKFold(5) by charter。

| 组合 | → b ρ | Δb | → 定数 ρ |
|---|---:|---:|---:|
| 1. 基线 57 维 | 0.6551 | — | 0.7628 |
| 2. **+ flash（9 维）** | **0.6842** | **+0.0292** | 0.7657 |
| 3. + 读谱（40 维） | 0.6911 | +0.0360 | 0.7618 |
| 4. **+ 读谱 + flash** | **0.7145** | **+0.0594** | 0.7602 |

### 三个观察

**1. 两者几乎线性叠加**（+0.029 + 0.036 ≈ +0.059）
说明它们捕捉的是不同维度，不互相替代。

**2. 对定数依然无增益**（0.7628 → 0.7602，略降）
又一次印证：定数已在天花板附近，任何新特征都加不上去。

**3. flash_load 不冗余**

| flash 特征 | 与已有特征最相关者 | ρ |
|---|---|---:|
| `flash_load_0.35` | `real_core_notes_per_second` | **0.377** |
| `flash_load_0.15` | `real_core_notes_per_second` | 0.391 |
| `speed_p90` | `real_core_notes_per_second` | 0.363 |

**相关只有 0.38，远低于密度类特征之间的共线程度（0.8+）。**
这正是「补上不存在的信息」的特征。

---

## 三、这条曲线现在长什么样

把三轮补特征的进展排在一起（注意样本在变，只能看趋势）：

| 阶段 | b 的 ρ |
|---|---:|
| 初始 57 维 | 0.655 |
| + 读谱 40 维 | 0.691 |
| + 读谱 + flash | **0.715** |

**累计 +0.06。**

而人类定数始终在 0.76 附近不动 —— **这就是两个天花板的区别**：
- 定数：0.78 左右，来自标注不一致，加特征无效
- b：从 0.655 爬到 0.715，**还有空间**

---

## 四、flash_load 该不该进引擎

### 支持

- 它是目前唯一「对 b 有明确增益且不与已有特征冗余」的新维度
- pde-src 的作者也认为它重要（列为两套核做对比）

### 反对

- **必须改 `loadChart`**：要解析 `eventLayers[].speedEvents` 并做逐音符插值
- 引擎已 899 行（上限 900），必须先拆模块
- 改完要重建金标、重算全站缓存
- **而 b 目前还没成为产品目标**（产品仍是预测定数）

### 我的建议：**先不进**

理由：b 的 ρ 从 0.655 到 0.715 这个改进，**只在「产品决定用 b 当目标」时才有意义**。

现在产品预测的是定数，而 flash_load 对定数 **零增益**（甚至略降）。

**所以正确顺序是**：
1. 先决策「产品用定数还是 b」
2. 若用 b，再改引擎加 flash_load
3. 若仍用定数，这 9 维就留在离线实验里

---

## 五、诚实的边界

1. **样本 1,478 张**（flash 需 speed 信息，PEC 格式 232 张被排除）。
2. **flash 方差小**（SD 0.046），信号弱但真实。
3. **只读原型**：`easingType` 曲线未实现，非匀速变速谱的 speed 会有偏差。
4. **显著性已检验（配对 bootstrap，重采样谱面 4,000 次）**：
   ```
   +flash  vs 基线   Δρ +0.0292  95%CI [+0.0145, +0.0439]  显著提升
   +两者   vs 基线   Δρ +0.0594  95%CI [+0.0397, +0.0795]  显著提升
   ```
   两条 CI 都不跨 0 —— 按项目硬约束 4，可以写「显著提升」。
5. **同批数据上试了多组**，存在选择性偏差；且 bootstrap 只反映谱面抽样变异，
   不覆盖「选特征」这一步的搜索偏差。

---

## 六、一句话

> **flash_load 是第一个「有理论依据、不与已有特征冗余、且实测有效」的新特征。**
> b 从 0.655 到 0.715，累计 +0.06。
>
> 但它对**定数零增益**——所以它值不值得进引擎，
> **取决于你要的是哪个难度。**
>
> 这已经不是技术问题了。

---

## 附：复现

```bash
# 1) 解包（约 5.7 GB，用完删）
python - <<'PY'
import tarfile,io,json,os
ids=set(json.load(io.open('tmp/read-sample/ids.json',encoding='utf-8')))
out='tmp/read-sample'; t=tarfile.open('data/charts-archive.tar.gz')
for m in t:
    if not m.name.endswith('/chart.json'): continue
    cid=os.path.basename(os.path.dirname(m.name))
    if cid in ids:
        d=os.path.join(out,cid); os.makedirs(d,exist_ok=True)
        open(os.path.join(d,'chart.json'),'wb').write(t.extractfile(m).read())
PY

# 2) 提 flash（只读，不改 engine.js）
node tools/flash_feats.mjs

# 3) 四组对照
PY="C:/Users/30500/.workbuddy/binaries/python/envs/default/Scripts/python.exe"
$PY tools/test_flash.py
```
