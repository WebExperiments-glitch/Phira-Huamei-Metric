# 世界模型 / RL 做难度评估：文献核查

> 2026-11-29 · 回应「用纯 RL 让它自己去悟」的想法
> 结论：**方向对（模拟玩家），但纯 RL 是上一代思路，文献已转向行为克隆。
> 更关键的是——人类难度标签本身的一致性只有 ICC=0.227，「精确数字」在目标值层面就不成立。**

---

## 一、最直接的一篇（方法几乎就是你想的）

**《A Rapid and Automated Difficulty Evaluation Framework for Rhythm Games via
Persona-Driven Multi-Task Behavioral Cloning》**（IEEE, 2026）

### 它怎么做

```
多任务行为克隆网络 MT-BCN
  ├─ beginner agent → 在密集段落的 **miss rate**   → 量化「认知过载」
  ├─ normal  agent → **timing offset**            → 量化生物力学执行难度
  └─ expert  agent → 同上，阈值不同
        ↓
    融合成 complexity score → 量化成 15 档
```

### 它的成绩

| 指标 | 数值 |
|---|---|
| 内部 45 张谱，对离线代理档位 | **ρ = 0.949** |
| 端到端耗时 | 4.5 秒 |
| **跨游戏零样本**（osu!mania / StepMania，287 张，标签独立于本管线） | **ρ = 0.88–0.98** |
| 中段两两一致率 | 95–100% |

「跨游戏零样本」这一项最有说服力：标签不是自己产的，不存在循环论证。

---

## 二、它为什么不用 RL —— 原文给了两条理由

### 2.1 超人类 agent 对难度评估**天然无效**

> contemporary game artificial intelligence research has **pivoted from the pursuit of
> superhuman reinforcement learning agents toward human-like player modeling**.
> For an automated evaluation system to be practically viable, the underlying agent must
> **not merely execute flawless playthroughs; rather, it must realistically replicate human
> errors, cognitive latencies, and physical bottlenecks**.

**一个打满分的 agent，你无法从「满分」推出「这谱多难」。**

难度只存在于「人类会失败的地方」。纯 RL 优化的方向是「消灭失败」，
和目标函数正好相反。

### 2.2 RL 的奖励工程不稳定

> BC allows neural networks to naturally internalize specific player personas and
> constraints **without the need for complex, often unstable, reward engineering**.

难度评估没有天然的 reward：给分高算好还是算坏？miss 多少扣多少？
这些数字一旦拍定，结果就是在拟合你的拍脑袋。

**BC 绕过了这个问题**：直接用真实玩家行为做监督，不需要设计奖励。

### 2.3 另一篇的旁证

《Assessing Video Game Balance using Autonomous Agents》(arXiv 2304.08699) 发现
PPO agent 的行为「**uncanny for humans**」——人类绝不会那样玩。
即使加了惩罚项，agent 仍然疯狂跳跃攻击。**自主 agent 的行为分布与人类不重合，
用它测出来的「难度」不是人类难度。**

---

## 三、致命的一击：人类标签本身不一致

这篇论文做了一件很少有人做的事 —— **验证人类标注的可靠性**：

> a two-stage human study showed **low inter-rater reliability under chart-based Likert
> scoring (ICC(2, k) = 0.227, five annotators)**
> but **74.1% agreement in a nine-rater pairwise verification of the extreme tiers**

**五个标注者对同一批谱打分，ICC = 0.227。**

按常规判据（ICC < 0.5 为差），这意味着**人类之间对「这张谱多难」几乎没有共识**。
只有「最难的 vs 最简单的」这种极端对比，才有 74.1% 的一致率。

### 这与我们自己的两个独立观测完全吻合

| 来源 | 观察 |
|---|---|
| 本项目 | 官方定数 vs 玩家表现 **r = 0.478（r² = 0.228）**，7,962 张 |
| 本项目 | 谱内 acc SD 0.0104 vs 谱间 0.0192，信噪比 1.85 |
| 该论文 | 人类标注者之间 **ICC = 0.227** |

**三个独立来源指向同一件事：难度标签是低可靠度的测量。**

### 所以「一个精确的数字」这个目标……

不是模型不够好，是**目标值本身没有唯一定义**。

一张 15.3 的谱，让五个谱师独立打分，可能得到 14.5 / 15.2 / 15.8 / 14.9 / 16.1。
你说「精确到小数点后两位」在测量学上意味着什么？

**这正是本项目一直坚持输出「不确定带」而不是点值的理由** —— 不是保守，是诚实。

---

## 四、另一个必须避开的方法论陷阱：循环论证

论文自己承认：

> To address the inherent **circularity of proxy-based validation** …

如果「真值」是另一个模型/代理的输出，那么用模型验证模型就是循环。
他们靠「跨游戏零样本 + 独立标签」破解。

我们同样面临这个问题：`community.jsonl` 的定数来自社区自填，
部分与官方定数同源。**在这种标签上做到 0.44 的 MAE，有多少是拟合噪声？**
—— 这是本次残差诊断里「1–12 段 MAE 4.36」的可能解释之一。

---

## 五、我们有一条它没有的路：行为，而不是评分

### 5.1 osu! 社区的 2015 年做法（纯统计，不看谱面内容）

> A beatmap is rated high when there are low scores by players who are rated high in skill,
> whereas players are rated high when they have high scores in beatmaps that are rated high.
> **The method is completely statistical, and doesn't look into the content of beatmaps.**

这就是 IRT（项目数理统计里的双参数 logistic 模型）的民间版本：
**难度和技能互为约束，用成绩矩阵联合解出来**。

### 5.2 IRT 在难度估计上优于「直接问模型」

《Easy2Hard-Bench》(arXiv 2409.18433) 的对照实验：

| 方法 | 与人类排序的一致率 |
|---|---|
| **IRT（从大量模型表现反推）** | **0.734 – 0.942** |
| GPT-4 直接判断 | 0.597 – 0.836 |

**IRT 反推比「让模型直接说难度」更接近人类共识。**

### 5.3 我们的独特资产

| | MT-BCN 论文 | P.H.M. |
|---|---|---|
| 谱面数 | 45（内部）+ 287（跨游戏） | 9,504 社区 + 1,037 官谱 |
| 人类标注者 | 5（Likert）/ 9（两两） | — |
| **真实成绩** | 无 | **4,300 万条（IRT 已做）** |
| 逐音符判定 | 无 | 有（fork 上报） |

**它靠「模拟玩家」来绕开没有真实数据的问题；我们有真实数据，不需要模拟。**

---

## 六、结论：该做什么、不该做什么

### 不该做

| 方案 | 理由 |
|---|---|
| **纯 RL 训练打谱 agent** | 优化方向与目标相反（消灭失败 ≠ 衡量难度）；奖励工程不稳定；训练成本极高 |
| **追求「精确到小数的数字」** | 目标值可靠性 ICC=0.227，精度超过标签噪声没有意义 |
| **世界模型做潜空间模拟** | 本质等价于 BC，但训练难度高一个量级，收益不明 |

### 该做（按优先级）

1. **把 IRT 实测难度作为主锚**（已在做）
   - 4,300 万条成绩是任何论文都没有的资产
   - 它绕开了「人类打分不一致」这个死结——**用行为定义，不用评分定义**

2. **借鉴 MT-BCN 的「多 persona」思路，落到我们的四项技能上**
   - beginner → 认知过载（对应 `reading` 读谱）
   - expert → 执行难度（对应 `dexterity` 灵活）
   - 这比现在的「四技能打分」更有理论依据

3. **输出区间，不输出点值**
   - 已有「不确定带」继续强化
   - 对 1–12 段直接标注「训练样本仅 5.9%，不可靠」

4. **如果一定要做模拟，做 BC 不做 RL**
   - 但前提是先有 replay 数据（可用 osu!3k 的思路，或我们自己的 hm_plays 逐音符判定）

---

## 七、一句话回答「人类也是这样的」

人类确实是这样学难度的 —— **但人类学的是「相对排序」，不是「绝对数值」**。

- 一个玩家能可靠地说「A 比 B 难」
- 但说不出「A 是 15.3」
- 五个谱师对同一张谱的绝对打分，ICC 只有 0.227

**所以模型的正确目标不是「逼近一个精确数字」，而是「逼近一个稳定的排序」。**
排序是可靠的（论文的两两一致率 74–95%），绝对数值不是。

这也解释了为什么我们的 ρ 能做到 0.82，而 MAE 卡在 0.44 下不去 ——
**前者在测排序，后者在测一个本身就不稳定的量。**

---

## 参考

1. *A Rapid and Automated Difficulty Evaluation Framework for Rhythm Games via
   Persona-Driven Multi-Task Behavioral Cloning*, IEEE, 2026.
   <https://xplorestaging.ieee.org/document/11605932>
2. *Assessing Video Game Balance using Autonomous Agents*, arXiv:2304.08699.
   <https://arxiv.org/html/2304.08699>
3. *Easy2Hard-Bench: Standardized Difficulty Labels for Profiling LLM Performance
   and Generalization*, arXiv:2409.18433. <https://arxiv.org/html/2409.18433>
4. osu! 社区统计方法（2015，Tom Stars / XK Difficulty 的可比尺度）.
   <https://old.ppy.sh/forum/t/329678>
5. *Deep Reinforcement Learning for Rhythm Game Control*（Stanford CS224R, 2025）——
   RL 能学会玩 osu!catch，但论文本身不涉及难度评估，只是证明「能打」与「测难度」是两件事。
6. osu-3k 数据集（3000 replay + 视频 + 元数据），可用于行为建模。
   <https://github.com/catears124/osu-3k>
