// Parity tests for the browser model evaluators (engine.js) against scikit-learn / XGBoost.
// Fixtures come from `python train/train.py fixtures` (synthetic models) and
// `python train/train.py final` (the shipped model). Run: node --test tests/
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');

require(path.join(__dirname, '..', 'engine.js')); // sets globalThis.BurnScan
const B = globalThis.BurnScan;
const dir = path.join(__dirname, 'fixtures');
const fixtures = fs.existsSync(dir) ? fs.readdirSync(dir).filter((f) => f.endsWith('.json')) : [];

test('fixtures exist', () => assert.ok(fixtures.length > 0, 'run: python train/train.py fixtures'));

for (const name of fixtures) {
  test(`parity: ${name}`, () => {
    const fx = JSON.parse(fs.readFileSync(path.join(dir, name), 'utf8'));
    const m = fx.model;
    let maxDp = 0, disagree = 0;
    for (let i = 0; i < fx.X.length; i++) {
      const p = B.predictProba(m, fx.X[i]);
      maxDp = Math.max(maxDp, Math.abs(p - fx.p[i]));
      if ((p >= (m.threshold ?? 0.5) ? 1 : 0) !== fx.label[i]) disagree++;
    }
    assert.strictEqual(disagree, 0, `${disagree} of ${fx.X.length} labels disagree`);
    assert.ok(maxDp < 1e-6, `max |dp| = ${maxDp}`);
    console.log(`  ${name}: ${fx.X.length} vectors (${m.type}), 100% label agreement, max |dp| = ${maxDp.toExponential(2)}`);
  });
}

test('model.json loads and validates', () => {
  const m = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'model.json'), 'utf8'));
  B.prepareModel(m);
  const p = B.predictProba(m, m.features.map(() => 0.1));
  assert.ok(p >= 0 && p <= 1);
});

test('invalid models are rejected', () => {
  assert.throws(() => B.prepareModel({ type: 'svm', features: ['dNBR'] }), /unknown model type/);
  assert.throws(() => B.prepareModel({ type: 'random_forest', features: ['dNBR'], trees: [] }), /missing "trees"/);
  assert.throws(() => B.prepareModel({ type: 'random_forest', features: ['dNBR'], trees: [{ feature: [0, -1, -1], threshold: [0, 0, 0], left: [0, -1, -1], right: [2, -1, -1], value: [0, 1, 0] }] }), /bad child index/);
  assert.throws(() => B.prepareModel({ type: 'gradient_boosted_trees', features: ['dNBR'], trees: [{ feature: [-1], threshold: [0], left: [-1], right: [-1], value: [0.1] }] }), /base_margin/);
});
