#!/usr/bin/env node
/* tools/phys_surprise_seq.mjs —— 把谱面转成「符号序列」，供 n-gram 算意外度
 *
 * 为什么这么做
 * ------------
 * 体质路径（临界功率）已验证饱和在 ρ≈0.74，与纯密度特征共线。
 * 剩下的 26% 秩信息只能来自「认知」：这张谱有多难被**预测**。
 *
 * 预测编码（predictive coding）：大脑不断预测下一个输入，
 * 预测误差就是认知负荷。用一个 n-gram 模型充当"大脑的预测器"，
 * 它惊讶的地方，就是难的地方。
 *
 * 符号怎么定义
 * ------------
 * 每个音符 i（相对前一个）：
 *   dt   = t_i − t_{i−1}        → 离散到全局分位桶（节奏）
 *   dx   = |x_i − x_{i−1}|/跨度 → 离散到全局分位桶（位移）
 *   type = 0(tap) / 1(hold) / 2(drag) / 3(flick)
 *
 * ⚠ 分位桶必须用**全局**分位数，不能按谱单独算 ——
 *   否则每张谱都被"自我归一化"，跨谱可比性就没了。
 *   所以本脚本先扫一遍收集分布，再扫第二遍输出符号。
 *
 * 输出 tmp/phys-sample2/seq.jsonl，每行：
 *   {id, difficulty, charter, dur, n, syms: [...], dt_raw: [...]}
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const SAMPLE = path.join(ROOT, 'tmp', 'phys-sample2');
const OUT = path.join(SAMPLE, 'seq.jsonl');

const engine = await import('../phm-web/public/js/engine.js');
const labels = JSON.parse(fs.readFileSync(path.join(SAMPLE, 'labels.json'), 'utf8'));
const ids = Object.keys(labels);
console.log(`样本 ${ids.length} 张`);

const NBIN = 8;   /* 每维 8 档 → 符号数最多 8*8*4 = 256，2-gram 已足够稀疏 */

function parseChart(id) {
  const p = path.join(SAMPLE, id, 'chart.json');
  const txt = fs.readFileSync(p, 'utf8');
  return engine.isPecText(txt) ? engine.parsePec(txt) : engine.loadChart(JSON.parse(txt));
}

/* ── 第一遍：收集 (dt, dx) 的全局分布 ──
   ⚠ 只缓存精简数组（sec/x/type），不缓存完整谱面对象 ——
      1300 张 × 数千音符的完整对象会吃掉几百 MB。 */
const allDT = [], allDX = [];
const cache = new Map();

for (const id of ids) {
  if (!fs.existsSync(path.join(SAMPLE, id, 'chart.json'))) continue;
  let r;
  try { r = parseChart(id); } catch { continue; }
  const notes = r.real;
  if (notes.length < 8) continue;
  const sec = notes.map(n => n.sec), xx = notes.map(n => n.x), ty = notes.map(n => n.type);
  const w = Math.max(Math.max(...xx) - Math.min(...xx), 1e-6);
  cache.set(id, { sec, xx, ty, w, dur: r.dur });
  for (let i = 1; i < sec.length; i++) {
    const dt = sec[i] - sec[i - 1];
    if (dt > 1e-6) allDT.push(dt);
    allDX.push(Math.abs(xx[i] - xx[i - 1]) / w);
  }
}
allDT.sort((a, b) => a - b);
allDX.sort((a, b) => a - b);
const q = (arr, p) => arr[Math.min(arr.length - 1, Math.floor(arr.length * p))];
const dtCuts = Array.from({ length: NBIN - 1 }, (_, k) => q(allDT, (k + 1) / NBIN));
const dxCuts = Array.from({ length: NBIN - 1 }, (_, k) => q(allDX, (k + 1) / NBIN));
const bin = (v, cuts) => { let k = 0; while (k < cuts.length && v >= cuts[k]) k++; return k; };
console.log(`全局 dt 中位 ${q(allDT, 0.5).toFixed(3)}s · 分位切点 ${dtCuts.map(v => v.toFixed(3)).join(',')}`);
console.log(`全局 dx 中位 ${q(allDX, 0.5).toFixed(3)} · 分位切点 ${dxCuts.map(v => v.toFixed(3)).join(',')}`);

/* ── 第二遍：输出符号序列 ── */
const lines = [];
let ok = 0, fail = 0;
for (const id of ids) {
  const c = cache.get(id);
  if (!c) continue;
  try {
    const { sec, xx, ty, w } = c;
    if (sec.length < 8) { fail++; continue; }
    const syms = [];
    const dts = [];
    for (let i = 1; i < sec.length; i++) {
      const dt = Math.max(sec[i] - sec[i - 1], 1e-4);
      const dx = Math.abs(xx[i] - xx[i - 1]) / w;
      /* 符号编码成一个整数：dt 桶(0..7) * 100 + dx 桶(0..7) * 10 + 类型(0..3) */
      const sym = bin(dt, dtCuts) * 100 + bin(dx, dxCuts) * 10 + Math.min(ty[i], 3);
      syms.push(sym);
      dts.push(Math.round(dt * 1000) / 1000);
    }
    lines.push(JSON.stringify({
      id, dur: Math.round(c.dur * 100) / 100, n: sec.length,
      difficulty: labels[id].difficulty, charter: labels[id].charter,
      syms, dts,
    }));
    ok++;
  } catch { fail++; }
}
fs.writeFileSync(OUT, lines.join('\n') + '\n');
console.log(`成功 ${ok} / 失败 ${fail} → ${OUT}`);
