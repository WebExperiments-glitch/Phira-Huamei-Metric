#!/usr/bin/env node
/* tools/phys_power.mjs —— 算每张谱的「运动负荷曲线」（临界功率视角）
 *
 * 为什么这么算
 * ------------
 * 生理学里的临界功率模型：P ≤ CP 可长期维持；P > CP 必然力竭。
 *   单次力竭时间 t = W' / (P − CP)
 * 节奏游戏的对应物不是「按键数」，而是「按键数 × 位移」——
 * 同样 5 键/秒，原地连打和左右横跳的肌肉做功完全不同。
 *
 * ⚠ 功率的定义不唯一，本脚本同时输出三种，后续必须全部报：
 *   A. 纯键数      —— 最朴素，等价于 NPS
 *   B. 键数+位移   —— 位移按屏宽归一化（Δx/2，因为 x∈[-1,1]）
 *   C. 键数×位移   —— 位移作为乘性成本（横跳比原地难，但不是线性）
 *
 * 只看 press 音符（Tap + Hold 的头）：drag/flick 不吃按键，这是
 * pde-src/rating/features.py 的口径，也是本项目引擎的 core 口径。
 *
 * 输出
 * ----
 * tmp/phys-sample/power.jsonl，每行：
 *   {id, dur, n_press, peak: {A,B,C}, excess: {"A@4": ..., "B@5": ...}}
 *
 * excess = Σ max(0, P(t) − CP) · dt，即「超出可持续强度的累计做功」。
 * CP 扫 4..8（键/秒），因为 eff_peak_tps_1s 在数据里饱和于 4–5。
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const SAMPLE = path.join(ROOT, 'tmp', 'phys-sample');
const OUT = path.join(SAMPLE, 'power.jsonl');

const engine = await import('../phm-web/public/js/engine.js');

/* 滑动窗口：1 秒，步长 0.1 秒。窗口太小会抖动，太大抹平爆发。 */
const WIN = 1.0;
const STEP = 0.1;
const CP_LIST = [4, 5, 6, 7, 8];

const labels = JSON.parse(fs.readFileSync(path.join(SAMPLE, 'labels.json'), 'utf8'));
const ids = Object.keys(labels);
console.log(`样本 ${ids.length} 张`);

const lines = [];
let ok = 0, fail = 0;
const fails = [];

for (const id of ids) {
  const p = path.join(SAMPLE, id, 'chart.json');
  if (!fs.existsSync(p)) { fail++; fails.push([id, 'missing']); continue; }
  try {
    const txt = fs.readFileSync(p, 'utf8');
    const r = engine.isPecText(txt) ? engine.parsePec(txt) : engine.loadChart(JSON.parse(txt));

    /* press 音符：Tap(1) + Hold(2) */
    const press = r.real.filter(n => n.type === 1 || n.type === 2);
    if (press.length < 8) { fail++; fails.push([id, 'too-few-notes']); continue; }

    const ts = press.map(n => n.sec);
    const xs = press.map(n => n.x);
    const dur = Math.max(1e-3, r.dur);

    /* 相邻音符的位移成本。
       ⚠ x 是**世界坐标**（实测一张谱是 −578.6 ~ +578.6），不是 [−1,1]。
       所以必须按该谱自身的跨度归一化：Δx / (xMax−xMin)，
       这样「横跨全屏」= 1.0，跨谱才可比。
       （不用固定常数，因为不同谱的宽高比和可用区域不同。） */
    const xMin = Math.min(...xs), xMax = Math.max(...xs);
    const xSpan = Math.max(xMax - xMin, 1e-6);
    const dsp = new Array(press.length).fill(0);
    for (let i = 1; i < press.length; i++) dsp[i] = Math.abs(xs[i] - xs[i - 1]) / xSpan;

    /* 滑动窗口累加 */
    const nWin = Math.max(1, Math.floor((dur - WIN) / STEP) + 1);
    const PA = new Array(nWin).fill(0);   /* 键数 */
    const PB = new Array(nWin).fill(0);   /* 键数 + 位移 */
    const PC = new Array(nWin).fill(0);   /* 键数 × (1+位移) */
    let j0 = 0, j1 = 0;
    for (let w = 0; w < nWin; w++) {
      const t0 = w * STEP, t1 = t0 + WIN;
      while (j0 < ts.length && ts[j0] < t0) j0++;
      j1 = Math.max(j1, j0);
      while (j1 < ts.length && ts[j1] <= t1) j1++;
      let cnt = 0, disp = 0;
      for (let i = j0; i < j1; i++) { cnt++; disp += dsp[i]; }
      PA[w] = cnt / WIN;
      PB[w] = (cnt + disp * 4) / WIN;        /* ×4：一次满屏横跳 ≈ 4 个键的做功 */
      PC[w] = (cnt * (1 + disp)) / WIN;
    }

    const peak = {
      A: Math.max(...PA),
      B: Math.max(...PB),
      C: Math.max(...PC),
    };

    /* 累计超载：Σ max(0, P−CP)·dt */
    const excess = {};
    for (const cp of CP_LIST) {
      for (const [tag, arr] of [['A', PA], ['B', PB], ['C', PC]]) {
        let s = 0;
        for (const v of arr) if (v > cp) s += (v - cp) * STEP;
        excess[`${tag}@${cp}`] = Math.round(s * 1000) / 1000;
      }
    }

    lines.push(JSON.stringify({
      id, dur: Math.round(dur * 100) / 100, n_press: press.length,
      peak, excess,
      difficulty: labels[id].difficulty, charter: labels[id].charter,
    }));
    ok++;
  } catch (e) {
    fail++;
    fails.push([id, String(e.message || e).slice(0, 60)]);
  }
  if ((ok + fail) % 300 === 0) console.log(`  已处理 ${ok + fail} …`);
}

fs.writeFileSync(OUT, lines.join('\n') + '\n');
console.log(`成功 ${ok} / 失败 ${fail} → ${OUT}`);
if (fails.length) for (const [id, m] of fails.slice(0, 5)) console.log(`  ${id}: ${m}`);
