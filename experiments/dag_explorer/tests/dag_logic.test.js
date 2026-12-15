'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const L = require('../dag_logic.js');

const fifo = (k = {}) => ({
  target: 'target',
  kmax: 10,
  k,
  nodes: [
    { id: 'target', deps: ['s_size', 's_ptr', 'd_k'] },
    { id: 's_size', deps: [] },
    { id: 's_bound', deps: [] },
    { id: 's_ptr', deps: [] },
    { id: 's_occ_dut', deps: ['s_bound', 's_ptr'] },
    { id: 's_occ_ref', deps: ['s_bound', 's_ptr'] },
    { id: 'd_k', deps: ['s_bound', 's_occ_dut', 's_occ_ref', 's_ptr'] },
  ],
});

const sorted = (set) => [...set].sort();

test('subsetKey sorts and joins', () => {
  assert.equal(L.subsetKey(['b', 'a', 'L_x']), 'L_x,a,b');
  assert.equal(L.subsetKey([]), '');
});

test('all lemmas are on when nothing is switched off', () => {
  const { off } = L.computeOff(fifo().nodes, 'target', new Set());
  assert.equal(off.size, 0);
});

test('fifo_ref: switching off d_k turns s_occ_*, s_bound off; s_ptr and s_size stay on', () => {
  const { off, unused, switchedOff } = L.computeOff(fifo().nodes, 'target', new Set(['d_k']));
  assert.deepEqual(sorted(off), ['d_k', 's_bound', 's_occ_dut', 's_occ_ref']);
  assert.deepEqual(sorted(unused), ['s_bound', 's_occ_dut', 's_occ_ref']);
  assert.deepEqual(sorted(switchedOff), ['d_k']);
  assert.ok(!off.has('s_ptr') && !off.has('s_size'));
});

test('a lemma stays on while any parent is on', () => {
  const { off } = L.computeOff(fifo().nodes, 'target', new Set(['s_occ_dut', 's_occ_ref']));
  assert.ok(!off.has('s_bound'), 's_bound is still assumed by d_k');
  assert.deepEqual(sorted(off), ['s_occ_dut', 's_occ_ref']);
});

test('the target cannot be switched off', () => {
  const { off } = L.computeOff(fifo().nodes, 'target', new Set(['target']));
  assert.ok(!off.has('target'));
});

test('a user-off lemma with all parents off counts as switched off, not unused', () => {
  const { unused, switchedOff } = L.computeOff(fifo().nodes, 'target', new Set(['d_k', 's_bound']));
  assert.ok(switchedOff.has('s_bound') && !unused.has('s_bound'));
});

test('cycles are rejected', () => {
  const nodes = [{ id: 't', deps: ['a'] }, { id: 'a', deps: ['b'] }, { id: 'b', deps: ['a'] }];
  assert.throws(() => L.computeLayers(nodes, 't'), /cycle/);
});

test('assumption set is the sorted ON dependencies', () => {
  const nodes = fifo().nodes;
  const { off } = L.computeOff(nodes, 'target', new Set(['d_k']));
  assert.deepEqual(L.assumptionSet(nodes[0], off), ['s_ptr', 's_size']);
});

test('k is looked up by node and assumption set; absent data is unknown', () => {
  const table = { target: { 's_ptr,s_size': { k: 3, source: 'measured', kmax: 10 } } };
  assert.equal(L.lookupK(table, 'target', 's_ptr,s_size').k, 3);
  assert.equal(L.lookupK(table, 'target', 'nope').source, 'unknown');
  assert.equal(L.lookupK(undefined, 'target', '').source, 'unknown');
});

test('describeK covers every provenance', () => {
  const form = (entry) => {
    const info = L.describeK(entry);
    return [info.kind, info.provenance];
  };
  assert.deepEqual(form({ k: 2, source: 'measured' }), ['confirmed', 'confirmed']);
  assert.deepEqual(form({ k: 2, source: 'implied' }), ['confirmed', 'confirmed']);
  assert.deepEqual(form({ k: 4, source: 'checked' }), ['confirmed', 'confirmed']);
  assert.deepEqual(form({ k: 4, source: 'reasoned' }), ['argued', 'argued']);
  assert.deepEqual(form({ k: 'inf', source: 'checked' }), ['inf', 'argued'], 'inf is by argument even when Jasper-checked');
  assert.deepEqual(form({ k: 'inf', source: 'reasoned' }), ['inf', 'argued']);
  assert.deepEqual(form({ k: 'inf', source: 'measured' }), ['inf', 'argued']);
  assert.equal(L.describeK({ k: 4, source: 'checked' }).source, 'checked', 'the data source is kept for the details panel');
  assert.deepEqual(form({ k: null, source: 'measured', kmax: 10 }), ['unresolved', 'none']);
  assert.deepEqual(form({ source: 'unknown' }), ['unknown', 'none']);
  const unresolved = L.describeK({ k: null, source: 'measured', kmax: 10 });
  assert.equal(unresolved.text, '> 10');
  assert.equal(unresolved.kind, 'unresolved');
  const inf = L.describeK({ k: 'inf', source: 'checked' });
  assert.equal(inf.text, '∞');
  assert.equal(inf.rank, Infinity);
  assert.equal(L.describeK({ source: 'unknown' }).text, '?');
});

test('impliedFrom names the smallest measured subset with the same k', () => {
  const instance = {
    k: {
      t: {
        'a,b,c': { k: 1, source: 'implied' },
        'a,b': { k: 1, source: 'measured' },
        a: { k: 1, source: 'measured' },
        b: { k: 2, source: 'measured' },
        c: { k: 1, source: 'implied' },
        '': { k: 'inf', source: 'reasoned' },
      },
    },
  };
  assert.deepEqual(L.impliedFrom(instance, 't', ['a', 'b', 'c'], 1), ['a']);
  assert.deepEqual(L.impliedFrom(instance, 't', ['a', 'b'], 1), ['a']);
  assert.equal(L.impliedFrom(instance, 't', ['b', 'c'], 1), null, 'implied cells and other k values do not count');
  assert.equal(L.impliedFrom({ k: {} }, 't', ['a'], 1), null);
});

test('computeState looks up each node with its enabled dependencies', () => {
  const k = {
    target: {
      's_ptr,s_size': { k: 5, source: 'measured', kmax: 10 },
      'd_k,s_ptr,s_size': { k: 1, source: 'measured', kmax: 10 },
    },
  };
  const instance = fifo(k);
  const on = L.computeState(instance, new Set());
  assert.equal(on.nodes.get('target').info.text, '1');
  const off = L.computeState(instance, new Set(['d_k']));
  assert.equal(off.nodes.get('target').info.text, '5');
  assert.equal(off.nodes.get('s_bound').off, true);
  assert.equal(off.nodes.get('s_bound').unused, true);
  assert.equal(off.nodes.get('s_ptr').off, false);
  assert.equal(off.nodes.get('s_occ_dut').key, 's_ptr', 'an OFF node is looked up with its ON dependencies');
  assert.equal(off.nodes.get('s_occ_dut').info.kind, 'unknown');
});

test('whatIfToggled lists nodes whose assumption set changes and the direction', () => {
  const k = {
    target: {
      's_ptr,s_size': { k: 5, source: 'measured' },
      'd_k,s_ptr,s_size': { k: 1, source: 'measured' },
    },
  };
  const result = L.whatIfToggled(fifo(k), new Set(), 'd_k');
  const stillOn = result.filter((item) => !item.after.off);
  assert.deepEqual(stillOn.map((item) => item.id), ['target']);
  assert.equal(stillOn[0].change, 'up');
  assert.equal(stillOn[0].before.info.text, '1');
  assert.equal(stillOn[0].after.info.text, '5');
  assert.deepEqual(result.map((item) => item.id).sort(), ['d_k', 's_occ_dut', 's_occ_ref', 'target']);
  assert.equal(L.whatIfToggled(fifo(), new Set(), 'd_k')[0].change, 'unknown');
});

test('layers: target first, dependencies deeper than their parents', () => {
  const layers = L.computeLayers(fifo().nodes, 'target');
  assert.equal(layers.get('target'), 0);
  assert.equal(layers.get('d_k'), 1);
  assert.equal(layers.get('s_size'), 1);
  assert.equal(layers.get('s_occ_dut'), 2);
  assert.equal(layers.get('s_ptr'), 3);
  assert.equal(layers.get('s_bound'), 3);
});

test('layout: no overlaps, edges run upward, long edges are routed', () => {
  const nodes = fifo().nodes;
  const result = L.layout(nodes, 'target', {});
  const boxes = Object.entries(result.nodes);
  assert.equal(boxes.length, nodes.length);
  for (const [a, boxA] of boxes) {
    for (const [b, boxB] of boxes) {
      if (a >= b) continue;
      const apart = boxA.x + boxA.w <= boxB.x || boxB.x + boxB.w <= boxA.x || boxA.y + boxA.h <= boxB.y || boxB.y + boxB.h <= boxA.y;
      assert.ok(apart, `${a} overlaps ${b}`);
    }
  }
  assert.ok(boxes.every(([, box]) => box.x >= 0 && box.x + box.w <= result.width && box.y + box.h <= result.height));
  assert.equal(result.nodes.target.layer, 0);
  assert.ok(result.nodes.target.y < result.nodes.d_k.y);
  assert.equal(result.edges.length, 11);
  for (const edge of result.edges) {
    const first = edge.points[0];
    const last = edge.points[edge.points.length - 1];
    assert.ok(first[1] > last[1], `${edge.from}->${edge.to} points upward`);
    assert.equal(first[1], result.nodes[edge.from].y);
    assert.equal(last[1], result.nodes[edge.to].y + result.nodes[edge.to].h);
  }
  assert.equal(result.order[0], 'target');
});

/** Every drawn segment of a layout, with the index of its edge. */
function segments(result) {
  return result.edges.flatMap((edge, index) => edge.points.slice(1).map((end, i) => ({ index, a: edge.points[i], b: end })));
}

const horizontal = (seg) => seg.a[1] === seg.b[1];

/** Pairs of segments of different edges that cross at a point inside both. */
function crossings(result) {
  const segs = segments(result);
  const inside = (v, p, q) => Math.min(p, q) < v && v < Math.max(p, q);
  let count = 0;
  for (const h of segs.filter(horizontal)) {
    for (const v of segs.filter((seg) => !horizontal(seg))) {
      if (h.index !== v.index && inside(v.a[0], h.a[0], h.b[0]) && inside(h.a[1], v.a[1], v.b[1])) count += 1;
    }
  }
  return count;
}

/** Checks every layout must pass: orthogonal upward edges that avoid all cards and never run on top of each other. */
function assertCleanEdges(result) {
  const boxes = Object.entries(result.nodes);
  for (const seg of segments(result)) {
    const name = `${result.edges[seg.index].from}->${result.edges[seg.index].to}`;
    assert.ok(seg.a[0] === seg.b[0] || seg.a[1] === seg.b[1], `${name} has a diagonal segment`);
    assert.ok(seg.b[1] <= seg.a[1], `${name} runs downward`);
    const [x0, x1] = [Math.min(seg.a[0], seg.b[0]), Math.max(seg.a[0], seg.b[0])];
    const [y0, y1] = [seg.b[1], seg.a[1]];
    for (const [id, box] of boxes) {
      const cuts = x1 > box.x && x0 < box.x + box.w && y1 > box.y && y0 < box.y + box.h;
      assert.ok(!cuts, `${name} cuts the card of ${id}`);
    }
  }
  for (const edge of result.edges) {
    const jogs = segments({ edges: [edge] }).filter((seg) => horizontal(seg) && seg.a[0] !== seg.b[0]);
    assert.ok(jogs.length <= 2, `${edge.from}->${edge.to} has ${jogs.length} jogs`);
  }
  const runs = segments(result).filter(horizontal);
  for (const r of runs) {
    for (const t of runs) {
      if (r.index >= t.index || r.a[1] !== t.a[1]) continue;
      const apart = Math.max(r.a[0], r.b[0]) < Math.min(t.a[0], t.b[0]) || Math.max(t.a[0], t.b[0]) < Math.min(r.a[0], r.b[0]);
      assert.ok(apart, 'two jogs share a track where they overlap');
    }
  }
}

test('layout routes edges around the cards', () => {
  assertCleanEdges(L.layout(fifo().nodes, 'target', {}));
  // Long edges past several rows, with cards of different heights.
  const nodes = [
    { id: 't', deps: ['a', 'b', 'c', 'z'] },
    { id: 'a', deps: ['d', 'e', 'z'] },
    { id: 'b', deps: ['e', 'f'] },
    { id: 'c', deps: ['f', 'g', 'z'] },
    { id: 'd', deps: ['h'] },
    { id: 'e', deps: ['h', 'z'] },
    { id: 'f', deps: ['z'] },
    { id: 'g', deps: ['h', 'z'] },
    { id: 'h', deps: ['z'] },
    { id: 'z', deps: [] },
  ];
  const sizes = Object.fromEntries(nodes.map((node, i) => [node.id, { w: 224, h: 80 + 30 * (i % 3) }]));
  assertCleanEdges(L.layout(nodes, 't', sizes));
});

test('assignTracks separates overlapping jogs so they neither cross needlessly nor share a vertical', () => {
  const [left, right] = [{ from: 0, to: 100 }, { from: 50, to: 150 }];
  assert.equal(L.assignTracks([left, right]), 2);
  assert.ok(right.level < left.level, 'of two rightward jogs the right one turns lower');
  const [a, b] = [{ from: 150, to: 50 }, { from: 100, to: 0 }];
  L.assignTracks([a, b]);
  assert.ok(b.level < a.level, 'of two leftward jogs the left one turns lower');
  const [leaving, arriving] = [{ from: 624, to: 567 }, { from: 537, to: 624 }];
  L.assignTracks([arriving, leaving]);
  assert.ok(leaving.level < arriving.level, 'a jog leaving x = 624 turns below the jog arriving there');
  const apart = [{ from: 0, to: 10 }, { from: 50, to: 60 }];
  assert.equal(L.assignTracks(apart), 1);
  assert.equal(L.assignTracks([]), 0);
});

test('layout draws a planar DAG without crossings', () => {
  assert.equal(crossings(L.layout(fifo().nodes, 'target', {})), 0);
  const nodes = [
    { id: 't', deps: ['a', 'b'] },
    { id: 'a', deps: ['x', 'y'] },
    { id: 'b', deps: ['y', 'x'] },
    { id: 'x', deps: [] },
    { id: 'y', deps: [] },
  ];
  assert.equal(crossings(L.layout(nodes, 't', {})), 0, 'the 4-cycle a-x-b-y needs x and y on different layers');
});

test('layout uses measured sizes and handles a single node', () => {
  const single = L.layout([{ id: 't', deps: [] }], 't', { t: { w: 100, h: 40 } });
  assert.deepEqual(single.nodes.t, { x: 16, y: 16, w: 100, h: 40, layer: 0 });
  assert.deepEqual(single.edges, []);
  const tall = L.layout(fifo().nodes, 'target', { target: { w: 248, h: 200 } });
  assert.ok(tall.nodes.d_k.y >= tall.nodes.target.y + 200);
});

test('layout spreads parallel edges over distinct ports', () => {
  const nodes = [{ id: 't', deps: ['a', 'b', 'c'] }, { id: 'a', deps: [] }, { id: 'b', deps: [] }, { id: 'c', deps: [] }];
  const result = L.layout(nodes, 't', {});
  const ends = result.edges.map((edge) => edge.points[edge.points.length - 1][0]);
  assert.equal(new Set(ends).size, 3);
});

const TWO_512_PLUS_1 = (2n ** 512n + 1n).toString();

test('describeK keeps huge integers exact and compares them as BigInt', () => {
  const huge = L.describeK({ k: TWO_512_PLUS_1, source: 'reasoned' });
  assert.equal(huge.exact, TWO_512_PLUS_1);
  assert.equal(huge.rank, 2n ** 512n + 1n);
  const nearby = L.describeK({ k: (2n ** 512n + 2n).toString(), source: 'reasoned' });
  assert.equal(L.compareRank(huge.rank, nearby.rank), 'up', 'a difference of 1 above 2^53 is still seen');
  assert.equal(L.compareRank(nearby.rank, huge.rank), 'down');
  const doubles = L.describeK({ k: 9007199254740993n.toString(), source: 'reasoned' });
  assert.equal(doubles.exact, '9007199254740993');
});

test('compareRank orders integers below inf and handles unknown', () => {
  const huge = L.describeK({ k: TWO_512_PLUS_1, source: 'reasoned' }).rank;
  const inf = L.describeK({ k: 'inf', source: 'checked' }).rank;
  assert.equal(L.compareRank(huge, inf), 'up');
  assert.equal(L.compareRank(inf, huge), 'down');
  assert.equal(L.compareRank(inf, inf), 'same');
  assert.equal(L.compareRank(huge, huge), 'same');
  assert.equal(L.compareRank(3n, 11n), 'up');
  assert.equal(L.compareRank(null, 3n), 'unknown');
  const unresolved = L.describeK({ k: null, source: 'measured', kmax: 10 }).rank;
  assert.equal(L.compareRank(10n, unresolved), 'up');
});

test('formatting: k_display gets superscripts, long integers a compact exact-prefixed form', () => {
  const shown = L.describeK({ k: TWO_512_PLUS_1, source: 'reasoned', k_display: '2^512 + 1' });
  assert.deepEqual(shown.parts, [
    { t: '2', sup: false },
    { t: '512', sup: true },
    { t: ' + 1', sup: false },
  ]);
  assert.equal(shown.text, '2^512 + 1');
  assert.equal(shown.display, '2^512 + 1');
  assert.deepEqual(L.displayParts('3*2^128 - 98').map((part) => part.t), ['3*2', '128', ' - 98']);
  assert.deepEqual(L.displayParts('2^(n+1)').map((part) => part.t), ['2', '(n+1)']);
  const compact = L.describeK({ k: TWO_512_PLUS_1, source: 'reasoned' });
  assert.equal(compact.text, '≈ 1.34 × 10^154');
  assert.deepEqual(compact.parts[1], { t: '154', sup: true });
  assert.equal(L.describeK({ k: 12345678, source: 'measured' }).text, '≈ 1.23 × 10^7', 'more than 7 digits is compacted');
  assert.equal(L.describeK({ k: 1234567, source: 'measured' }).text, '1234567');
  assert.equal(L.describeK({ k: 7, source: 'measured', k_display: '' }).text, '7', 'empty display is ignored');
});

test('what-if compares huge k exactly', () => {
  const k = {
    target: {
      's_ptr,s_size': { k: 5, source: 'measured' },
      'd_k,s_ptr,s_size': { k: TWO_512_PLUS_1, source: 'reasoned', k_display: '2^512 + 1' },
    },
  };
  const instance = fifo(k);
  const result = L.whatIfToggled(instance, new Set(), 'd_k').filter((item) => !item.after.off);
  assert.equal(result[0].change, 'down', 'dropping d_k lowers the target from 2^512+1 to 5');
  assert.equal(result[0].before.info.text, '2^512 + 1');
  const reverse = L.whatIfToggled(instance, new Set(['d_k']), 'd_k').filter((item) => !item.after.off);
  assert.equal(reverse[0].change, 'up');
});

test('hash ids use only letters, digits and hyphens', () => {
  assert.equal(L.idToHash('lrg_arb_lrg-16'), 'lrg-arb-lrg-16');
  const tasks = [
    { id: 'fifo_ref', instances: [{ id: 'fifo_ref-16' }, { id: 'fifo_ref-64' }] },
    { id: 'dp', instances: [{ id: 'dp' }] },
  ];
  assert.deepEqual(L.parseHash('#fifo-ref-64', tasks), { taskId: 'fifo_ref', instanceId: 'fifo_ref-64' });
  assert.deepEqual(L.parseHash('#fifo-ref', tasks), { taskId: 'fifo_ref', instanceId: 'fifo_ref-16' });
  assert.deepEqual(L.parseHash('#dp', tasks), { taskId: 'dp', instanceId: 'dp' });
  assert.equal(L.parseHash('#nothing', tasks), null);
  assert.equal(L.parseHash('', tasks), null);
});

const minimalFifo = () => ({
  ...fifo({ target: { 'd_k,s_ptr,s_size': { k: 1, source: 'measured', kmax: 10 } } }),
  minimal: {
    status: 'minimized',
    removed: ['s_bound'],
    supports: {
      target: ['d_k', 's_ptr', 's_size'],
      s_size: [],
      s_ptr: [],
      s_occ_dut: [],
      s_occ_ref: [],
      d_k: ['s_occ_dut', 's_occ_ref', 's_ptr'],
    },
  },
});

test('keepsDepth needs a minimized DAG of the timed scope', () => {
  const timed = { ...minimalFifo(), minimal: { ...minimalFifo().minimal, scope: 'timed' } };
  assert.equal(L.keepsDepth(timed), true);
  assert.equal(L.keepsDepth(minimalFifo()), false);
  assert.equal(L.keepsDepth(fifo()), false);
  assert.equal(L.keepsDepth({ ...fifo(), minimal: { scope: 'timed', status: 'not_one_inductive' } }), false);
});

test('checkLimit is the node\'s own limit when it has one, else the budget\'s', () => {
  const timed = (limits) => ({ ...minimalFifo(), minimal: { ...minimalFifo().minimal, scope: 'timed', budget: { kmax: 4, limit_s: 60 }, limits } });
  assert.equal(L.checkLimit(timed({ d_k: 300 }), 'd_k'), 300);
  assert.equal(L.checkLimit(timed({ d_k: 300 }), 'target'), 60);
  assert.equal(L.checkLimit(timed(undefined), 'd_k'), 60);
  assert.equal(L.hasOwnLimit(timed({ d_k: 300 }), 'd_k'), true);
  assert.equal(L.hasOwnLimit(timed({ d_k: 300 }), 'target'), false);
  assert.equal(L.hasOwnLimit(timed(undefined), 'd_k'), false);
  assert.equal(L.hasOwnLimit({ ...minimalFifo(), minimal: { ...minimalFifo().minimal, limits: { d_k: 300 } } }, 'd_k'), false);
});

test('engineNeeds lists the lemmas the checker\'s engines need for a node', () => {
  const timed = (needs) => ({ ...minimalFifo(), minimal: { ...minimalFifo().minimal, scope: 'timed', needs } });
  assert.deepEqual(L.engineNeeds(timed({ d_k: ['s_occ'] }), 'd_k'), ['s_occ']);
  assert.deepEqual(L.engineNeeds(timed({ d_k: ['s_occ'] }), 'target'), []);
  assert.deepEqual(L.engineNeeds(timed(undefined), 'd_k'), []);
  assert.deepEqual(L.engineNeeds({ ...minimalFifo(), minimal: { ...minimalFifo().minimal, needs: { d_k: ['s_occ'] } } }, 'd_k'), []);
});

test('isUnsettled names the nodes that keep the lemmas of their original proof', () => {
  const timed = (unsettled) => ({ ...minimalFifo(), minimal: { ...minimalFifo().minimal, scope: 'timed', unsettled } });
  assert.equal(L.isUnsettled(timed(['d_k']), 'd_k'), true);
  assert.equal(L.isUnsettled(timed(['d_k']), 'target'), false);
  assert.equal(L.isUnsettled(timed(undefined), 'd_k'), false);
  assert.equal(L.isUnsettled({ ...minimalFifo(), minimal: { ...minimalFifo().minimal, unsettled: ['d_k'] } }, 'd_k'), false);
});

const depthFifo = () => ({
  ...fifo(),
  minimal: {
    ...minimalFifo().minimal,
    scope: 'timed',
    budget: { kmax: 4, limit_s: 60 },
    depths: {
      target: { k: 1, passed: [['d_k', 's_ptr']], failed: [['s_ptr', 's_size']], open: [['d_k', 's_size']] },
      d_k: { k: 2, passed: [['s_occ_dut', 's_ptr']], failed: [['s_bound', 's_occ_ref', 's_ptr']], open: [] },
      s_size: { k: 4, passed: [], failed: [[]], open: [], proved: [[]] },
      s_occ_dut: { k: 4, passed: [], failed: [['s_bound', 's_ptr']], open: [], proved: [['s_bound']] },
    },
  },
});

test('depthEntry gives the measured depth under a superset of a passed set', () => {
  const exact = L.depthEntry(depthFifo(), 'd_k', ['s_occ_dut', 's_ptr']);
  assert.deepEqual(exact, { k: 2, source: 'measured', kmax: 2, checks: [], support: ['s_occ_dut', 's_ptr'] });
  const wider = L.depthEntry(depthFifo(), 'd_k', ['s_bound', 's_occ_dut', 's_ptr']);
  assert.equal(wider.k, 2);
  assert.equal(wider.source, 'implied');
});

test('depthEntry is above the depth under a subset of a failed set, and unknown otherwise', () => {
  assert.deepEqual(L.depthEntry(depthFifo(), 'd_k', ['s_occ_ref']), { k: null, source: 'measured', kmax: 2, checks: [] });
  assert.equal(L.depthEntry(depthFifo(), 'd_k', ['s_occ_dut']).source, 'unknown');
  assert.deepEqual(L.depthEntry(depthFifo(), 's_size', []), { k: null, source: 'measured', kmax: 4, checks: [], proved: true });
  assert.equal(L.depthEntry(depthFifo(), 's_ptr', []).source, 'unknown');
});

test('depthEntry marks a set whose check ended without a verdict as open', () => {
  assert.deepEqual(L.depthEntry(depthFifo(), 'target', ['d_k', 's_size']), { source: 'unknown', k: undefined, open: true, kmax: 1 });
  assert.deepEqual(L.depthEntry(depthFifo(), 'target', ['d_k']), { source: 'unknown', k: undefined, open: true, kmax: 1 });
  assert.equal(L.depthEntry(depthFifo(), 'd_k', ['s_occ_dut']).open, undefined);
});

test('depthEntry says whether the own proof of a node above k still ends in time', () => {
  assert.equal(L.depthEntry(depthFifo(), 's_occ_dut', ['s_bound', 's_ptr']).proved, true);
  assert.equal(L.depthEntry(depthFifo(), 's_occ_dut', ['s_ptr']).proved, false);
});

test('whatIfToggled marks a dependent whose check a toggle leaves unfinished', () => {
  const instance = depthFifo();
  const without = (id, dependent) => L.whatIfToggled(instance, new Set(), id).find((entry) => entry.id === dependent);
  const timedOut = without('s_ptr', 'target');
  assert.equal(timedOut.after.info.kind, 'unknown');
  assert.equal(timedOut.open, true);
  assert.equal(timedOut.change, 'unknown');
  const unproved = without('s_bound', 's_occ_dut');
  assert.equal(unproved.change, 'same');
  assert.equal(unproved.open, true);
  const raised = L.whatIfToggled(instance, new Set(['s_ptr']), 'd_k').find((entry) => entry.id === 'target');
  assert.equal(raised.open, false);
});

test('computeState shows measured depths as proved, in the minimal DAG and after a toggle', () => {
  const asProved = L.computeState(depthFifo(), new Set());
  assert.equal(asProved.nodes.get('target').info.text, '1');
  assert.equal(asProved.nodes.get('target').entry.source, 'implied');
  assert.equal(asProved.nodes.get('d_k').info.text, '2');
  assert.equal(asProved.nodes.get('s_size').info.text, '> 4');
  assert.equal(asProved.nodes.get('s_ptr').info.kind, 'unknown');
  const minimal = L.computeState(L.minimalInstance(depthFifo()), new Set());
  assert.equal(minimal.nodes.get('d_k').info.text, '2');
  const toggled = L.computeState(depthFifo(), new Set(['d_k']));
  assert.equal(toggled.nodes.get('target').info.text, '> 1');
  const change = L.whatIfToggled(depthFifo(), new Set(), 'd_k').find((entry) => entry.id === 'target');
  assert.equal(change.change, 'up');
});

test('hasMinimal needs a minimized DAG', () => {
  assert.equal(L.hasMinimal(minimalFifo()), true);
  assert.equal(L.hasMinimal(fifo()), false);
  assert.equal(L.hasMinimal({ ...fifo(), minimal: { status: 'not_one_inductive', unsupported: ['target'] } }), false);
});

test('minimalInstance assumes only the minimal supports and turns removed lemmas off', () => {
  const minimal = L.minimalInstance(minimalFifo());
  const state = L.computeState(minimal, new Set());
  assert.deepEqual(sorted(state.off), ['s_bound']);
  assert.deepEqual(state.nodes.get('d_k').assumed, ['s_occ_dut', 's_occ_ref', 's_ptr']);
  assert.deepEqual(state.nodes.get('s_occ_dut').assumed, []);
  assert.equal(state.nodes.get('target').info.text, '1');
  assert.deepEqual(minimalFifo().nodes[6].deps, ['s_bound', 's_occ_dut', 's_occ_ref', 's_ptr'], 'the full instance is untouched');
});

test('minimalEdge tells kept, dropped and added edges apart', () => {
  const instance = minimalFifo();
  instance.minimal.supports.s_occ_dut = ['s_size'];
  const node = (id) => instance.nodes.find((item) => item.id === id);
  assert.equal(L.minimalEdge(instance, node('d_k'), 's_ptr'), 'kept');
  assert.equal(L.minimalEdge(instance, node('d_k'), 's_bound'), 'dropped');
  assert.equal(L.minimalEdge(instance, node('s_occ_dut'), 's_size'), 'added');
  assert.equal(L.minimalEdge(instance, node('s_bound'), 's_ptr'), 'dropped', 'a removed lemma keeps no edge');
});

test('minimalDrawing is the full DAG when no edge is added', () => {
  const instance = minimalFifo();
  assert.deepEqual(L.minimalDrawing(instance).map((node) => node.deps), instance.nodes.map((node) => node.deps));
});

test('minimalDrawing draws added edges and leaves out dropped edges that would close a cycle', () => {
  const instance = {
    target: 't',
    nodes: [{ id: 't', deps: ['a', 'b'] }, { id: 'a', deps: ['b'] }, { id: 'b', deps: [] }, { id: 'c', deps: [] }],
    minimal: { status: 'minimized', removed: [], supports: { t: ['a', 'b'], a: ['c'], b: ['a'], c: [] } },
  };
  const drawn = L.minimalDrawing(instance);
  assert.deepEqual(drawn.map((node) => node.deps), [['a', 'b'], ['c'], ['a'], []]);
  assert.doesNotThrow(() => L.layout(drawn, 't'));
});

test('supportEntry gives k = 1 above a minimal support, above 1 otherwise, unknown after a timeout', () => {
  const instance = {
    target: 't',
    kmax: 10,
    k: {},
    nodes: [{ id: 't', deps: ['a', 'b', 'c'] }, { id: 'a', deps: [] }, { id: 'b', deps: [] }, { id: 'c', deps: ['a'] }],
    minimal: { status: 'minimized', removed: [], supports: {}, all_supports: { t: [['a', 'b']], a: [[]], c: [] }, incomplete: ['c'] },
  };
  const on = L.computeState(instance, new Set());
  assert.equal(on.nodes.get('t').info.text, '1');
  assert.equal(on.nodes.get('t').entry.source, 'implied');
  assert.deepEqual(on.nodes.get('t').entry.support, ['a', 'b']);
  assert.equal(on.nodes.get('a').entry.source, 'measured');
  assert.equal(on.nodes.get('b').info.kind, 'unknown', 'a node without supports data');
  assert.equal(on.nodes.get('c').info.kind, 'unknown', 'no support found, but the search timed out');
  const off = L.computeState(instance, new Set(['b']));
  assert.equal(off.nodes.get('t').info.kind, 'unresolved');
  assert.equal(off.nodes.get('t').info.text, '> 1');
  const exact = L.computeState(instance, new Set(['c']));
  assert.equal(exact.nodes.get('t').entry.source, 'measured');
});

test('a k table entry wins over the minimal supports', () => {
  const instance = {
    target: 't',
    kmax: 10,
    k: { t: { a: { k: 3, source: 'measured', kmax: 10 } } },
    nodes: [{ id: 't', deps: ['a'] }, { id: 'a', deps: [] }],
    minimal: { status: 'not_one_inductive', all_supports: { t: [], a: [[]] }, incomplete: [] },
  };
  assert.equal(L.computeState(instance, new Set()).nodes.get('t').info.text, '3');
  assert.equal(L.computeState(instance, new Set(['a'])).nodes.get('t').info.text, '> 1');
});

test('minimalOnlyDrawing keeps only the minimal DAG: no removed lemma, no dropped edge', () => {
  const instance = {
    target: 't',
    nodes: [
      { id: 't', deps: ['a', 'b'] },
      { id: 'a', deps: ['c'] },
      { id: 'b', deps: ['c'] },
      { id: 'c', deps: [] },
    ],
    minimal: { status: 'minimized', supports: { t: ['a'], a: ['c'], c: [] }, removed: ['b'] },
  };
  const drawn = L.minimalOnlyDrawing(instance);
  assert.deepEqual(drawn.map((node) => [node.id, node.deps]), [['t', ['a']], ['a', ['c']], ['c', []]]);
  assert.equal(L.layout(drawn, 't').edges.length, 2);
});

test('searchLayout finds a planar drawing and layout follows its hint', () => {
  const nodes = [
    { id: 't', deps: ['a', 'b'] },
    { id: 'a', deps: ['x', 'y'] },
    { id: 'b', deps: ['y', 'x'] },
    { id: 'x', deps: [] },
    { id: 'y', deps: [] },
  ];
  const hint = L.searchLayout(nodes, 't', { iterations: 50, runs: 1 });
  assert.equal(hint.crossings, 0);
  const result = L.layout(nodes, 't', {}, JSON.parse(JSON.stringify(hint)));
  assert.equal(crossings(result), 0);
  for (const [id, layer] of Object.entries(hint.layers)) {
    const same = Object.entries(hint.layers).filter(([, l]) => l === layer).map(([other]) => other);
    for (const other of same) assert.equal(result.nodes[id].y, result.nodes[other].y, `${id} and ${other} share a row`);
  }
  assertCleanEdges(result);
});

test('layout ignores a hint that does not fit the nodes', () => {
  const nodes = fifo().nodes;
  const stale = { layers: { target: 0 }, rows: [['target']] };
  const result = L.layout(nodes, 'target', {}, stale);
  assert.equal(Object.keys(result.nodes).length, nodes.length);
  assertCleanEdges(result);
});
