// Classify 16M pixels with a model JSON in Node, the way engine.js classify() does
// (feature vector per pixel + predictProba). Usage: node tests/bench.js [model.json] [pixels]
'use strict';
const fs = require('node:fs');
const path = require('node:path');
require(path.join(__dirname, '..', 'engine.js'));
const B = globalThis.BurnScan;
const file = process.argv[2] || path.join(__dirname, '..', 'model.json');
const N = +(process.argv[3] || 16e6);
const raw = JSON.parse(fs.readFileSync(file, 'utf8'));
const m = raw.model && raw.X ? raw.model : raw; // a test fixture wraps the model
B.prepareModel(m);
// realistic-ish NBR inputs: a pool of 65,536 random pre/post NBR pairs, cycled
const P = 1 << 16, preN = new Float32Array(P), postN = new Float32Array(P), pre2 = new Float32Array(P), post2 = new Float32Array(P);
let seed = 1;
const rnd = () => ((seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff);
for (let i = 0; i < P; i++) {
  preN[i] = 0.2 + 0.6 * rnd(); postN[i] = preN[i] - (rnd() < 0.3 ? 0.6 * rnd() : 0.1 * (rnd() - 0.5));
  pre2[i] = 0.1 + 0.3 * rnd(); post2[i] = pre2[i] - 0.2 * (rnd() - 0.3);
}
const pre = { nbr: preN, nbr2: pre2 }, post = { nbr: postN, nbr2: post2 };
const t0 = process.hrtime.bigint();
let burned = 0;
// same per-pixel path as engine.js classify(): scratch buffers, no allocation
const codes = m.features.map((k) => B.FEATURE_CODES.indexOf(k));
const all = new Float64Array(4), x = new Float64Array(codes.length), thr = m.threshold ?? 0.5;
for (let i = 0; i < N; i++) {
  const k = i & (P - 1);
  const a = pre.nbr[k], b = post.nbr[k];
  all[0] = a - b; all[1] = b; all[2] = a; all[3] = pre.nbr2[k] - post.nbr2[k];
  for (let j = 0; j < codes.length; j++) x[j] = all[codes[j]];
  if (B.predictProba(m, x) >= thr) burned++;
}
const s = Number(process.hrtime.bigint() - t0) / 1e9;
const kb = Buffer.byteLength(JSON.stringify(m)) / 1e6; // compact model JSON, as shipped
console.log(`${path.basename(file)} (${m.type}${m.trees ? `, ${m.trees.length} trees` : ''}, ${kb.toFixed(2)} MB): ` +
  `${(N / 1e6).toFixed(0)}M pixels in ${s.toFixed(1)} s (${(N / s / 1e6).toFixed(2)} Mpx/s), burned share ${(burned / N).toFixed(3)}`);
