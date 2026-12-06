#!/usr/bin/env node
/* tools/read_feats.mjs —— 「读谱 / 手感」类特征（借自 pde-src，但只取不依赖 speed 的）
 *
 * 为什么需要这一批
 * ----------------
 * 2026-12-06 的对照实验发现：同一套 57 维特征，预测人类定数 ρ=0.776，
 * 预测客观难度 b 只有 0.663。结论是**特征缺了「读谱/手感」这一半**。
 *
 * pde-src（phigros_difficulty_estimator_re）的 111 维里有这些，我们全没有：
 *   多时间尺度密度、瞬时爆发锐度、多判定线击打、判定线分布熵、
 *   长条期间的按键复合、类型切换负荷、左右手不平衡、x 抖动、轮指
 *
 * ⚠ 不实现 flash_load：它需要每个音符的流速（2/speed），
 *   而 engine.js 只统计了 speed 事件的数量，没有逐音符的 speed。
 *   要补它必须先改解析器 —— 那是引擎级改动，先不动。
 *
 * 输出 tmp/read-feats/feats.jsonl：
 *   {id, n, dur, feats:{...}}
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const SAMPLE = path.join(ROOT, 'tmp', 'read-sample');
const OUT = path.join(ROOT, 'tmp', 'read-feats');

const engine = await import('../phm-web/public/js/engine.js');

const ids = JSON.parse(fs.readFileSync(path.join(SAMPLE, 'ids.json'), 'utf8'));
console.log(`待处理 ${ids.length} 张`);

const DENSITY_HALVES = [0.25, 0.5, 1, 2, 4, 8];
const ML_WINDOWS = [0.10, 0.20];

function densityCurve(times, duration, half) {
  const step = Math.min(Math.max(half / 4, 0.02), 0.25);
  const nGrid = Math.max(1, Math.ceil(duration / step) + 1);
  const curve = new Float64Array(nGrid);
  let lo = 0, hi = 0;
  for (let g = 0; g < nGrid; g++) {
    const t0 = g * step - half, t1 = g * step + half;
    while (lo < times.length && times[lo] < t0) lo++;
    hi = Math.max(hi, lo);
    while (hi < times.length && times[hi] <= t1) hi++;
    curve[g] = (hi - lo) / (2 * half);
  }
  return curve;
}

function statsOf(curve) {
  if (!curve.length) return { max: 0, mean: 0, p90: 0, p99: 0 };
  const a = Array.from(curve).sort((x, y) => x - y);
  const q = p => a[Math.min(a.length - 1, Math.floor(a.length * p))];
  const mean = a.reduce((s, v) => s + v, 0) / a.length;
  return { max: a[a.length - 1], mean, p90: q(0.9), p99: q(0.99) };
}

const r3 = v => Math.round(v * 1000) / 1000;
const lines = [];
let ok = 0, fail = 0;

for (const id of ids) {
  const p = path.join(SAMPLE, id, 'chart.json');
  if (!fs.existsSync(p)) { fail++; continue; }
  try {
    const txt = fs.readFileSync(p, 'utf8');
    const r = engine.isPecText(txt) ? engine.parsePec(txt) : engine.loadChart(JSON.parse(txt));
    const notes = r.real;
    if (notes.length < 20) { fail++; continue; }

    const dur = Math.max(r.dur, 1e-3);
    const ts = notes.map(n => n.sec);
    const xs = notes.map(n => n.x);
    const ty = notes.map(n => n.type);
    const ln = notes.map(n => n.line | 0);
    const f = {};

    /* ── 1. 多时间尺度密度（press 口径：Tap+Hold）── */
    const pressIdx = [];
    for (let i = 0; i < notes.length; i++) if (ty[i] === 1 || ty[i] === 2) pressIdx.push(i);
    const pt = pressIdx.map(i => ts[i]);
    if (pt.length > 5) {
      const curves = {};
      for (const h of DENSITY_HALVES) {
        const c = densityCurve(pt, dur, h);
        curves[h] = c;
        const s = statsOf(c);
        f[`d${h}_max`] = r3(s.max);
        f[`d${h}_p90`] = r3(s.p90);
        f[`d${h}_peak_ratio`] = r3(s.max / Math.max(s.mean, 1e-9));
      }
      f.peak_sharpness = r3((f['d0.5_max'] + 0.1) / (f['d8_p90'] + 0.1));
      const c1 = curves[1];
      if (c1 && c1.length) {
        const mean1 = f['d1_max'] > 0 ? statsOf(c1).mean : 0;
        let above = 0, rest = 0;
        for (const v of c1) { if (v > mean1) above++; if (v < 0.5 * mean1) rest++; }
        f.sustain_frac = r3(above / c1.length);
        f.rest_ratio = r3(rest / c1.length);
        // 前后段趋势
        const q = Math.max(1, Math.floor(c1.length / 4));
        const head = Array.from(c1.slice(0, q)).reduce((s, v) => s + v, 0) / q;
        const tail = Array.from(c1.slice(-q)).reduce((s, v) => s + v, 0) / q;
        f.trend_late_early = r3((tail + 0.1) / (head + 0.1));
      }
    }

    /* ── 2. 多判定线击打（ml*）── */
    const nPress = pt.length;
    for (const W of ML_WINDOWS) {
      let flagged = 0;
      let lo = 0;
      for (let i = 0; i < nPress; i++) {
        while (pt[i] - pt[lo] > W) lo++;
        const set = new Set();
        for (let k = lo; k <= i; k++) set.add(ln[pressIdx[k]]);
        if (set.size >= 2) flagged++;
      }
      f[`ml${W}_note_frac`] = r3(flagged / Math.max(nPress, 1));
      f[`ml${W}_notes`] = flagged;
    }

    /* ── 3. 判定线分布 ── */
    {
      const cnt = new Map();
      for (const i of pressIdx) cnt.set(ln[i], (cnt.get(ln[i]) || 0) + 1);
      const tot = pressIdx.length || 1;
      let ent = 0, maxShare = 0;
      for (const v of cnt.values()) {
        const s = v / tot;
        ent -= s * Math.log(s);
        if (s > maxShare) maxShare = s;
      }
      f.line_count = cnt.size;
      f.line_entropy = r3(ent);
      f.off_main_line_frac = r3(1 - maxShare);
      let cross = 0;
      for (let i = 1; i < pressIdx.length; i++) if (ln[pressIdx[i]] !== ln[pressIdx[i - 1]]) cross++;
      f.line_cross_rate = r3(cross / Math.max(pressIdx.length - 1, 1));
    }

    /* ── 4. 长条期间的按键复合 ── */
    {
      let wsum = 0, acc = 0, nHold = 0;
      for (const i of pressIdx) {
        if (ty[i] !== 2) continue;
        nHold++;
        const end = notes[i].hold != null ? notes[i].hold : ts[i];
        const span = Math.max(end - ts[i], 0);
        let inside = 0;
        for (let k = 0; k < pt.length; k++) if (pt[k] > ts[i] && pt[k] < end) inside++;
        acc += inside * span;
        wsum += span;
      }
      f.hold_combo = r3(wsum > 0 ? acc / wsum : 0);
      f.hold_frac = r3(nHold / Math.max(pressIdx.length, 1));
    }

    /* ── 5. 类型切换（tap/hold → drag/flick）── */
    {
      const POS = t => t === 1 || t === 2;
      const NEG = t => t === 3 || t === 4;
      let flickW = 0, dragW = 0;
      for (let i = 1; i < notes.length; i++) {
        if (!POS(ty[i - 1]) || !NEG(ty[i])) continue;
        const gap = ts[i] - ts[i - 1];
        if (gap <= 1e-6) continue;
        const decay = Math.exp(-Math.min(gap, 10) / 0.30);
        if (ty[i] === 4) flickW += decay; else dragW += decay;
      }
      f.type_switch_load = r3((flickW + 0.05 * dragW) / dur);
      f.type_switch_flick_rate = r3(flickW / dur);
    }

    /* ── 6. 左右手不平衡 + x 抖动 + 轮指 ── */
    {
      let leftW = 0;
      for (const x of xs) leftW += (1 - Math.min(Math.max(x, -1), 1)) / 2;
      f.hand_left_frac = r3(leftW / xs.length);
      f.hand_balance = r3(Math.abs(f.hand_left_frac - 0.5) * 2);

      // x 的二阶差分 / dt = 抖动
      if (xs.length > 3) {
        let jag = 0, n = 0;
        for (let i = 2; i < xs.length; i++) {
          const dt = Math.max(ts[i] - ts[i - 1], 0.01);
          const second = xs[i] - 2 * xs[i - 1] + xs[i - 2];
          jag += Math.abs(second) / dt;
          n++;
        }
        f.x_jagged_mean = r3(n ? jag / n : 0);
      }

      // 轮指：相邻位移的符号反转（连续 x 上，"跨越中线"的加权频率）
      let alt = 0, wsum = 0;
      for (let i = 1; i < xs.length; i++) {
        const dt = ts[i] - ts[i - 1];
        if (dt <= 1e-6) continue;
        const w = Math.exp(-Math.min(dt, 5) / 0.15);
        // 两个连续位移方向是否相反
        if (i >= 2) {
          const d1 = xs[i - 1] - xs[i - 2], d2 = xs[i] - xs[i - 1];
          if (d1 * d2 < 0) alt += w;
        }
        wsum += w;
      }
      f.alternation = r3(wsum > 0 ? alt / wsum : 0);

      f.frac_drag = r3(ty.filter(t => t === 3).length / ty.length);
      f.frac_flick = r3(ty.filter(t => t === 4).length / ty.length);
    }

    lines.push(JSON.stringify({ id, n: notes.length, dur: r3(dur), feats: f }));
    ok++;
  } catch (e) {
    fail++;
    if (fail <= 3) console.log(`  ${id}: ${String(e.message || e).slice(0, 60)}`);
  }
  if ((ok + fail) % 400 === 0) console.log(`  已处理 ${ok + fail} …`);
}

fs.mkdirSync(OUT, { recursive: true });
fs.writeFileSync(path.join(OUT, 'feats.jsonl'), lines.join('\n') + '\n');
console.log(`成功 ${ok} / 失败 ${fail} → ${path.join(OUT, 'feats.jsonl')}`);
if (lines.length) {
  const probe = JSON.parse(lines[0]).feats;
  console.log(`新特征 ${Object.keys(probe).length} 个，样例：`);
  console.log('  ' + Object.entries(probe).slice(0, 8).map(([k, v]) => `${k}=${v}`).join(' · '));
}
