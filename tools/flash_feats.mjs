#!/usr/bin/env node
/* tools/flash_feats.mjs —— flash_load 的只读原型（不改 engine.js）
 *
 * 为什么只读
 * ----------
 * flash_load 需要「每个音符所在时刻的流速」，而 engine.js 只统计了
 * speed 事件的数量，没有逐音符 speed。要进引擎必须改 loadChart 解析器 ——
 * 那是引擎级改动，先做原型验证有没有用，再决定要不要进。
 *
 * 定义（对齐 pde-src/rating/features.py）
 * --------------------------------------
 *   fall        = 2 / speed          屏高/秒 → 下落到屏底所需秒数
 *   flash_load  = mean( max(exp(-fall/0.35) - base, 0) ) / (1 - base)
 *   base        = exp(-0.8/0.35)     「正常速度」的基线，扣掉它只留真正的闪现
 *
 * 单位换算
 * --------
 * pde-src 的 OFFICIAL_Y_TO_NORM = 1.2（1 Y = 0.6 H，归一化 y 跨 2 = 1 H）。
 * 我们直接用 RPE 的 speed 值 × 1.2 得到「屏高/秒」。
 *
 * 对齐方式
 * --------
 * 音符与 speedEvents 都在 **beat 空间**对齐：
 *   · engine.js 的音符带 `beat`（tripleBeats 结果，浮点拍）
 *   · speedEvents 的 startTime/endTime 是 [beatInt, num, den]
 * 区间内线性插值，区间外保持端点值。不做 easing 曲线（RPE 的 easingType 只在
 * 少数谱上用，先忽略；若有效再补）。
 *
 * 输出 tmp/flash/feats.jsonl：{id, n, dur, flash:{...}}
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const SAMPLE = path.join(ROOT, 'tmp', 'read-sample');
const OUT = path.join(ROOT, 'tmp', 'flash');

const engine = await import('../phm-web/public/js/engine.js');
const ids = JSON.parse(fs.readFileSync(path.join(SAMPLE, 'ids.json'), 'utf8'));
console.log(`待处理 ${ids.length} 张`);

const Y_TO_H = 1.2;              /* 1 Y = 0.6 H；归一化 y 跨 2 = 1 H */
const BASE_FALL = 0.8;           /* 「正常可读」的下落时间基线（秒） */
const TAU_LIST = [0.35, 0.15];   /* 衰减常数：宽松 / 陡峭（pde-src 试过两套） */

/** [beatInt, num, den] → 浮点拍 */
const beats = t => (Array.isArray(t) ? t[0] + (t[1] || 0) / (t[2] || 1) : Number(t) || 0);

/** 在 beat 空间按事件线性插值取 speed（倍率） */
function speedAt(events, beat) {
  if (!events.length) return 1.0;
  let prev = null;
  for (const e of events) {
    const b0 = beats(e.startTime);
    const b1 = beats(e.endTime);
    if (beat < b0) {
      return prev ? prev.end : (e.start ?? 1.0);
    }
    if (beat >= b0 && beat <= b1) {
      const s0 = e.start ?? 1.0, s1 = e.end ?? s0;
      const span = b1 - b0;
      if (span <= 1e-9) return s0;
      const k = (beat - b0) / span;
      return s0 + (s1 - s0) * k;
    }
    prev = e;
  }
  return prev ? (prev.end ?? 1.0) : 1.0;
}

const r4 = v => Math.round(v * 10000) / 10000;
const lines = [];
let ok = 0, fail = 0;

for (const id of ids) {
  const p = path.join(SAMPLE, id, 'chart.json');
  if (!fs.existsSync(p)) { fail++; continue; }
  try {
    const txt = fs.readFileSync(p, 'utf8');
    if (engine.isPecText(txt)) { fail++; continue; }   /* PEC 无 speed 事件，跳过 */
    const j = JSON.parse(txt);
    const r = engine.loadChart(j);
    const notes = r.real;
    if (notes.length < 20) { fail++; continue; }

    const jl = j.judgeLineList || [];
    /* 缓存每条线的 speed 事件
       ⚠ RPE 的 speedEvents 在 line.eventLayers[i].speedEvents 里，**不在线对象上**。
         这是 engine.js:320 附近的既有约定（它也是遍历 eventLayers 取 speedEvents 的）。 */
    const evCache = new Map();
    const evOf = li => {
      if (evCache.has(li)) return evCache.get(li);
      const ln = jl[li] || {};
      const out = [];
      for (const layer of (ln.eventLayers || [])) {
        if (!layer || typeof layer !== 'object') continue;
        for (const e of (layer.speedEvents || [])) out.push(e);
      }
      /* 兼容少数把 speedEvents 直接挂在线上或顶层的写法 */
      if (!out.length && Array.isArray(ln.speedEvents)) out.push(...ln.speedEvents);
      if (!out.length && Array.isArray(j.speedEvents)) out.push(...j.speedEvents);
      out.sort((a, b) => beats(a.startTime) - beats(b.startTime));
      evCache.set(li, out);
      return out;
    };

    /* 逐音符取 speed */
    const speeds = new Array(notes.length);
    const press = [];
    for (let i = 0; i < notes.length; i++) {
      const n = notes[i];
      const beat = (n.beat != null) ? n.beat : 0;
      const sp = speedAt(evOf(n.line | 0), beat) * Y_TO_H;
      speeds[i] = Math.min(Math.max(sp, 0.0), 50.0);
      if (n.type === 1 || n.type === 2) press.push(i);
    }
    if (press.length < 10) { fail++; continue; }

    const f = {};
    /* 流速统计 */
    const spPress = press.map(i => speeds[i]);
    spPress.sort((a, b) => a - b);
    const qp = q => spPress[Math.min(spPress.length - 1, Math.floor(spPress.length * q))];
    f.speed_mean = r4(spPress.reduce((s, v) => s + v, 0) / spPress.length);
    f.speed_median = r4(qp(0.5));
    f.speed_p90 = r4(qp(0.9));
    f.speed_p90_over_mean = r4((f.speed_p90 + 0.5) / (f.speed_mean + 0.5));
    /* 吞吐量：密度 × 流速 */
    f.throughput_p90 = r4(f.speed_p90 * (press.length / Math.max(r.dur, 1e-3)));

    /* flash_load 两套核 */
    for (const tau of TAU_LIST) {
      const base = Math.exp(-BASE_FALL / tau);
      let acc = 0;
      for (const i of press) {
        const fall = 2.0 / Math.max(speeds[i], 0.05);
        acc += Math.max(Math.exp(-fall / tau) - base, 0.0);
      }
      f[`flash_load_${tau}`] = r4(acc / press.length / (1 - base));
    }
    /* 只对 Hold 头 */
    const holdIdx = press.filter(i => notes[i].type === 2);
    if (holdIdx.length >= 5) {
      const tau = 0.35, base = Math.exp(-BASE_FALL / tau);
      let acc = 0;
      for (const i of holdIdx) {
        const fall = 2.0 / Math.max(speeds[i], 0.05);
        acc += Math.max(Math.exp(-fall / tau) - base, 0.0);
      }
      f.flash_hold_load = r4(acc / holdIdx.length / (1 - base));
    } else {
      f.flash_hold_load = 0;
    }

    lines.push(JSON.stringify({ id, n: notes.length, dur: r4(r.dur), flash: f }));
    ok++;
  } catch (e) {
    fail++;
    if (fail <= 3) console.log(`  ${id}: ${String(e.message || e).slice(0, 70)}`);
  }
  if ((ok + fail) % 400 === 0) console.log(`  已处理 ${ok + fail} …`);
}

fs.mkdirSync(OUT, { recursive: true });
fs.writeFileSync(path.join(OUT, 'feats.jsonl'), lines.join('\n') + '\n');
console.log(`成功 ${ok} / 失败 ${fail} → ${path.join(OUT, 'feats.jsonl')}`);
if (lines.length) {
  const probe = JSON.parse(lines[0]).flash;
  console.log('样例：' + Object.entries(probe).map(([k, v]) => `${k}=${v}`).join(' · '));
}
