'use strict';

/**
 * Pure logic of the proof-DAG explorer: toggle propagation, assumption sets,
 * k lookup, layered layout and hash routing. Nothing here touches
 * the DOM, so `node --test` can exercise it. The build inlines this file into
 * the page; in Node it is loaded with require().
 *
 * A node is `{id, deps: [ids it assumes], ...}`. An instance is
 * `{target, nodes, k, kmax}` where `k` maps node id -> assumption-set key ->
 * `{k, source, ...}`. `userOff` is a Set of lemma ids the reader switched off.
 * An instance may carry `minimal`, its smallest 1-inductive DAG (or, with scope
 * `timed`, its smallest DAG in which every node keeps its induction depth):
 * `{status: 'minimized', supports: {node id: [lemma ids]}, removed, ...}`.
 */
const DagLogic = (() => {
  const NODE_W = 224;
  const DEFAULT_NODE_H = 96;
  const GAP_X = 24;
  const EDGE_GAP = 12;
  const GAP_Y = 64;
  const PAD = 16;
  const ORDER_SWEEPS = 24;
  const ORDER_RESTARTS = 24;
  const ORDER_PATIENCE = 4;
  const SEARCH_RESTARTS = 8;
  const SEARCH_ITERATIONS = 2000;
  const SEARCH_RUNS = 4;
  const ANNEAL_RESTARTS = 4;
  const ANNEAL_START = 2;
  const ANNEAL_END = 0.001;
  const LAYER_EVALUATIONS = 2000;
  const EXTRA_LAYERS = 4;
  const layeringCache = new Map();
  const RELAX_ROUNDS = 20;
  const PULL_ROUNDS = 60;
  // Weight of an edge piece by how many of its two ends are cards: dummy-dummy, dummy-card, card-card.
  const PULL_WEIGHT = [8, 2, 1];
  const PULL_IDLE = 1e-3;
  const TRACK_GAP = 10;
  const SAME_X = 0.5;
  const DEFAULT_KMAX = 10;
  const COMPACT_DIGITS = 7;
  const CONFIRMED_SOURCES = ['measured', 'implied', 'checked'];
  const MANTISSA_DECIMALS = 2;

  /** Key of an assumption set: sorted ids joined by commas ('' for the empty set). */
  function subsetKey(ids) {
    return [...ids].sort().join(',');
  }

  /** Map node id -> ids of the nodes that list it as a dependency. */
  function parentsMap(nodes) {
    const parents = new Map(nodes.map((node) => [node.id, []]));
    for (const node of nodes) {
      for (const dep of node.deps) parents.get(dep).push(node.id);
    }
    return parents;
  }

  /**
   * Work out which nodes are OFF. A lemma is OFF when the reader switched it
   * off, or when every node that assumes it is OFF (then it is unused). The
   * target is always ON.
   * @returns {{off: Set<string>, unused: Set<string>, switchedOff: Set<string>}}
   *   `switchedOff` holds lemmas the reader switched off; `unused` holds OFF
   *   lemmas the reader did not switch off.
   */
  function computeOff(nodes, targetId, userOff) {
    const parents = parentsMap(nodes);
    const memo = new Map();
    const visiting = new Set();
    const isOff = (id) => {
      if (id === targetId) return false;
      if (memo.has(id)) return memo.get(id);
      if (visiting.has(id)) throw new Error(`dependency cycle at ${id}`);
      visiting.add(id);
      const result = userOff.has(id) || parents.get(id).every(isOff);
      visiting.delete(id);
      memo.set(id, result);
      return result;
    };
    const off = new Set();
    const unused = new Set();
    const switchedOff = new Set();
    for (const node of nodes) {
      if (!isOff(node.id)) continue;
      off.add(node.id);
      (userOff.has(node.id) ? switchedOff : unused).add(node.id);
    }
    return { off, unused, switchedOff };
  }

  /** Sorted dependencies of `node` that are not OFF. */
  function assumptionSet(node, off) {
    return node.deps.filter((dep) => !off.has(dep)).sort();
  }

  /** Table entry for (node, assumption set); `{source: 'unknown'}` when absent. */
  function lookupK(table, nodeId, key) {
    const entry = table && table[nodeId] && table[nodeId][key];
    return entry || { source: 'unknown', k: undefined };
  }

  /**
   * Entry for (node, assumption set) from the node's minimal supports
   * (`instance.minimal.all_supports`), for instances without a k table: k = 1
   * when the set contains a minimal support, otherwise above 1. Unknown when
   * the node has no supports data, or when it would be above 1 but the search
   * for its supports hit a timeout.
   */
  function supportEntry(instance, nodeId, assumed) {
    const unknown = { source: 'unknown', k: undefined };
    const minimal = instance.minimal || {};
    const supports = minimal.all_supports && minimal.all_supports[nodeId];
    if (!supports) return unknown;
    const on = new Set(assumed);
    const hit = supports.find((support) => support.every((id) => on.has(id)));
    if (hit) return { k: 1, source: hit.length === assumed.length ? 'measured' : 'implied', kmax: 1, checks: [], support: hit };
    if ((minimal.incomplete || []).includes(nodeId)) return unknown;
    return { k: null, source: 'measured', kmax: 1, checks: [] };
  }

  /**
   * Entry for (node, assumption set) from the depths an induction sweep measured
   * (`instance.minimal.depths`, node id -> `{k, passed, failed, open}`): k when
   * the set contains a `passed` set, above k when a `failed` set contains it,
   * and unknown otherwise or when the node has no measured depth. An unknown
   * entry is `open` when an `open` set contains the set: a check with at least
   * these assumptions ended without a verdict. An entry above k of a node with
   * `proved` sets says in `proved` whether the set contains one, that is,
   * whether the node's own proof still ends in time.
   */
  function depthEntry(instance, nodeId, assumed) {
    const unknown = { source: 'unknown', k: undefined };
    const found = instance.minimal.depths[nodeId];
    if (!found) return unknown;
    const on = new Set(assumed);
    const supported = (sets) => sets.find((support) => support.every((id) => on.has(id)));
    const within = (sets) => sets.some((set) => assumed.every((id) => set.includes(id)));
    const hit = supported(found.passed);
    if (hit) return { k: found.k, source: hit.length === assumed.length ? 'measured' : 'implied', kmax: found.k, checks: [], support: hit };
    if (within(found.failed)) {
      const above = { k: null, source: 'measured', kmax: found.k, checks: [] };
      return found.proved ? { ...above, proved: Boolean(supported(found.proved)) } : above;
    }
    return within(found.open) ? { ...unknown, open: true, kmax: found.k } : unknown;
  }

  /**
   * True when a toggle leaves a node's check unfinished: its k was known and
   * no longer is, or its own proof ended in time and no longer does.
   * @param {object} before the node's state before the toggle (see `computeState`)
   * @param {object} after its state after the toggle
   */
  function leftOpen(before, after) {
    if (before.info.rank !== null && after.info.rank === null) return true;
    return before.entry.proved === true && after.entry.proved === false;
  }

  /** Split a short human form such as `3*2^128 - 98` into text and superscript parts. */
  function displayParts(text) {
    const parts = [];
    let last = 0;
    for (const match of text.matchAll(/\^(\([^)]*\)|-?\d+)/g)) {
      if (match.index > last) parts.push({ t: text.slice(last, match.index), sup: false });
      parts.push({ t: match[1], sup: true });
      last = match.index + match[0].length;
    }
    if (last < text.length) parts.push({ t: text.slice(last), sup: false });
    return parts;
  }

  /** Compact form with the exact leading digits, e.g. `≈ 1.34 × 10^154` (truncated, not rounded). */
  function compactParts(digits) {
    const mantissa = `${digits[0]}.${digits.slice(1, 1 + MANTISSA_DECIMALS)}`;
    return [
      { t: `≈ ${mantissa} × 10`, sup: false },
      { t: String(digits.length - 1), sup: true },
    ];
  }

  /** Plain-text form of display parts, with a caret before each superscript. */
  function partsText(parts) {
    return parts.map((part) => (part.sup ? `^${part.t}` : part.t)).join('');
  }

  /**
   * Describe an entry for display. Integers are kept exact: `entry.k` may be a
   * number or a decimal string, and values are compared as BigInt.
   * @returns {{kind: string, provenance: string, source: string, text: string, parts: Array,
   *   rank: bigint|number|null, exact: string|null, display: string|null}}
   *   `kind` is the badge form: confirmed (source measured, implied or
   *   checked, finite k), argued (source reasoned, finite k), inf (any source),
   *   unresolved or unknown. `provenance` is confirmed, argued or none; inf is
   *   always argued, since Jasper cannot confirm it. `source` keeps the data's own value. `rank` orders values (Infinity for inf, kmax+1
   *   for unresolved, null for unknown). `parts` are `{t, sup}` pieces of the
   *   badge text; `text` is the same with carets. `exact` is the full decimal
   *   value of a finite k; `display` is the entry's `k_display`, if any.
   */
  function describeK(entry, kmax = DEFAULT_KMAX) {
    const plain = (kind, provenance, text, rank) => ({
      kind,
      provenance,
      source: entry.source,
      text,
      parts: [{ t: text, sup: false }],
      rank,
      exact: null,
      display: null,
    });
    if (entry.source === 'unknown') return plain('unknown', 'none', '?', null);
    if (entry.k === 'inf') return plain('inf', 'argued', '∞', Infinity);
    if (entry.k === null || entry.k === undefined) {
      const limit = entry.kmax || kmax;
      return plain('unresolved', 'none', `> ${limit}`, BigInt(limit) + 1n);
    }
    const value = BigInt(entry.k);
    const exact = value.toString();
    const display = typeof entry.k_display === 'string' && entry.k_display ? entry.k_display : null;
    let parts = [{ t: exact, sup: false }];
    if (display) parts = displayParts(display);
    else if (exact.length > COMPACT_DIGITS) parts = compactParts(exact);
    const kind = CONFIRMED_SOURCES.includes(entry.source) ? 'confirmed' : 'argued';
    return { kind, provenance: kind, source: entry.source, text: partsText(parts), parts, rank: value, exact, display };
  }

  /**
   * Full display state of an instance for a set of switched-off lemmas.
   * @returns {{nodes: Map<string, object>, off: Set<string>, unused: Set<string>}}
   *   Per node: `{id, off, unused, switchedOff, assumed, key, entry, info}`.
   */
  function computeState(instance, userOff) {
    const { off, unused, switchedOff } = computeOff(instance.nodes, instance.target, userOff);
    const derivedEntry = keepsDepth(instance) ? depthEntry : supportEntry;
    const nodes = new Map();
    for (const node of instance.nodes) {
      const assumed = assumptionSet(node, off);
      const key = subsetKey(assumed);
      const found = lookupK(instance.k, node.id, key);
      const entry = found.source === 'unknown' ? derivedEntry(instance, node.id, assumed) : found;
      nodes.set(node.id, {
        id: node.id,
        off: off.has(node.id),
        unused: unused.has(node.id),
        switchedOff: switchedOff.has(node.id),
        assumed,
        key,
        entry,
        info: describeK(entry, instance.kmax),
      });
    }
    return { nodes, off, unused };
  }

  /**
   * Smallest measured proper subset of `assumed` with the same finite k as an
   * implied cell, or null when the table holds none. Adding assumptions cannot
   * raise k, so such a subset is what the implied value rests on.
   * @param {object} instance
   * @param {string} nodeId
   * @param {string[]} assumed assumption set of the implied cell
   * @param {number|string} k the implied cell's k
   * @returns {string[]|null} sorted ids of the subset
   */
  function impliedFrom(instance, nodeId, assumed, k) {
    const cells = (instance.k && instance.k[nodeId]) || {};
    const wanted = new Set(assumed);
    let best = null;
    for (const [key, cell] of Object.entries(cells)) {
      if (cell.source !== 'measured' || cell.k === null || cell.k === 'inf' || BigInt(cell.k) !== BigInt(k)) continue;
      const ids = key ? key.split(',') : [];
      if (ids.length >= assumed.length || !ids.every((id) => wanted.has(id))) continue;
      if (best === null || ids.length < best.length) best = ids;
    }
    return best;
  }

  /** True when the instance carries a minimal 1-inductive DAG (`instance.minimal.supports`). */
  function hasMinimal(instance) {
    return Boolean(instance.minimal && instance.minimal.status === 'minimized');
  }

  /**
   * True when the instance's minimal DAG keeps every node's induction depth
   * (`minimize.py --scope timed`): it then carries `budget`, the settings of
   * its sweep, and `depths`, what the sweep measured about each node's
   * induction depth (see `depthEntry`).
   */
  function keepsDepth(instance) {
    return hasMinimal(instance) && instance.minimal.scope === 'timed';
  }

  /**
   * True when the node's check does not end in time even under the lemmas of
   * its original proof (`minimal.unsettled`), so its minimal DAG keeps them all.
   */
  function isUnsettled(instance, nodeId) {
    return keepsDepth(instance) && (instance.minimal.unsettled || []).includes(nodeId);
  }

  /**
   * The time limit in seconds of a node's checks in the depth-kept minimal DAG:
   * its own (`minimal.limits`) when it was swept again with another limit, else
   * the budget's.
   */
  function checkLimit(instance, nodeId) {
    const { limits = {}, budget } = instance.minimal;
    return limits[nodeId] === undefined ? budget.limit_s : limits[nodeId];
  }

  /** True when the node was swept with another time limit than the budget's. */
  function hasOwnLimit(instance, nodeId) {
    return keepsDepth(instance) && (instance.minimal.limits || {})[nodeId] !== undefined;
  }

  /**
   * The lemmas the depth-kept minimal DAG keeps for a node only because the
   * checker's engines do not prove the node without them (`minimal.needs`).
   */
  function engineNeeds(instance, nodeId) {
    return keepsDepth(instance) ? (instance.minimal.needs || {})[nodeId] || [] : [];
  }

  /** Lemmas a node assumes in the minimal DAG; none for a lemma the minimal DAG removes. */
  function minimalSupport(instance, nodeId) {
    return instance.minimal.supports[nodeId] || [];
  }

  /**
   * The instance restricted to its minimal 1-inductive DAG: every node assumes
   * only its minimal support. A removed lemma is assumed by no node, so
   * `computeOff` reports it OFF.
   */
  function minimalInstance(instance) {
    return { ...instance, nodes: instance.nodes.map((node) => ({ ...node, deps: [...minimalSupport(instance, node.id)] })) };
  }

  /**
   * How the minimal DAG treats the edge from lemma `dep` to `node` (a node of
   * the full instance): kept, dropped (in the full DAG only) or added (in the
   * minimal DAG only).
   */
  function minimalEdge(instance, node, dep) {
    if (!minimalSupport(instance, node.id).includes(dep)) return 'dropped';
    return node.deps.includes(dep) ? 'kept' : 'added';
  }

  /**
   * Nodes to draw for the minimal DAG: the edges of the full DAG, so both views
   * share one picture, plus the edges the minimal DAG adds. A dropped edge is
   * left out when it would close a cycle with an added one.
   * @returns {Array} the instance's nodes with `deps` replaced, full-DAG order first
   */
  function minimalDrawing(instance) {
    const drawn = new Map(instance.nodes.map((node) => [node.id, [...minimalSupport(instance, node.id)]]));
    const reaches = (from, to) => from === to || drawn.get(from).some((next) => reaches(next, to));
    for (const node of instance.nodes) {
      for (const dep of node.deps) {
        if (!drawn.get(node.id).includes(dep) && !reaches(dep, node.id)) drawn.get(node.id).push(dep);
      }
    }
    return instance.nodes.map((node) => {
      const deps = drawn.get(node.id);
      return { ...node, deps: [...node.deps.filter((dep) => deps.includes(dep)), ...deps.filter((dep) => !node.deps.includes(dep))] };
    });
  }

  /** Nodes to draw for the minimal DAG alone: the lemmas it keeps, with only its edges. */
  function minimalOnlyDrawing(instance) {
    const removed = new Set(instance.minimal.removed);
    return instance.nodes.filter((node) => !removed.has(node.id)).map((node) => ({ ...node, deps: [...minimalSupport(instance, node.id)] }));
  }

  /** Copy of `userOff` with `nodeId` flipped. */
  function toggled(userOff, nodeId) {
    const next = new Set(userOff);
    if (next.has(nodeId)) next.delete(nodeId);
    else next.add(nodeId);
    return next;
  }

  /**
   * Nodes whose assumption set would change if `nodeId` were flipped.
   * @returns {Array<{id: string, before: object, after: object, change: string, open: boolean}>}
   *   `change` is up, down, same or unknown (compared by rank); `open` is `leftOpen`.
   */
  function whatIfToggled(instance, userOff, nodeId) {
    const before = computeState(instance, userOff);
    const after = computeState(instance, toggled(userOff, nodeId));
    const result = [];
    for (const [id, item] of before.nodes) {
      const next = after.nodes.get(id);
      if (item.key === next.key) continue;
      result.push({ id, before: item, after: next, change: compareRank(item.info.rank, next.info.rank), open: leftOpen(item, next) });
    }
    return result;
  }

  /** 'up' when rank `after` is larger than `before`, 'down' when smaller, 'same', or 'unknown'. Ranks are BigInt, Infinity or null. */
  function compareRank(before, after) {
    if (before === null || after === null) return 'unknown';
    if (after > before) return 'up';
    if (after < before) return 'down';
    return 'same';
  }

  /** Layer of each node: its longest distance from the target (the target is layer 0). */
  function computeLayers(nodes, targetId) {
    const parents = parentsMap(nodes);
    const layer = new Map();
    const visiting = new Set();
    const visit = (id) => {
      if (layer.has(id)) return layer.get(id);
      if (visiting.has(id)) throw new Error(`dependency cycle at ${id}`);
      visiting.add(id);
      const above = parents.get(id);
      let value = 1;
      if (id === targetId) value = 0;
      else if (above.length) value = 1 + Math.max(...above.map(visit));
      visiting.delete(id);
      layer.set(id, value);
      return value;
    };
    nodes.forEach((node) => visit(node.id));
    return layer;
  }

  const mean = (values) => values.reduce((a, b) => a + b, 0) / values.length;

  /**
   * Shorten edges: move each lemma within the layers its parents and lemmas
   * allow, towards the side with more edges, until nothing moves.
   */
  function tightenLayers(nodes, targetId, layerOf) {
    const parents = parentsMap(nodes);
    const layer = new Map(layerOf);
    let moved = true;
    while (moved) {
      moved = false;
      for (const node of nodes) {
        if (node.id === targetId) continue;
        const above = parents.get(node.id);
        const below = node.deps;
        const low = above.length ? 1 + Math.max(...above.map((id) => layer.get(id))) : 1;
        const high = below.length ? Math.min(...below.map((id) => layer.get(id))) - 1 : Infinity;
        let want = layer.get(node.id);
        if (below.length > above.length && Number.isFinite(high)) want = high;
        else if (below.length < above.length) want = low;
        if (want !== layer.get(node.id)) {
          layer.set(node.id, want);
          moved = true;
        }
      }
    }
    return layer;
  }

  /** Build the layer items: real nodes plus one dummy per layer an edge skips. */
  function buildItems(nodes, targetId, sizes, layering) {
    const used = [...new Set(layering.values())].sort((a, b) => a - b);
    const layerOf = new Map([...layering].map(([id, l]) => [id, used.indexOf(l)]));
    const items = new Map();
    for (const node of nodes) {
      const size = sizes[node.id] || {};
      items.set(node.id, {
        id: node.id,
        real: true,
        w: size.w || NODE_W,
        h: size.h || DEFAULT_NODE_H,
        layer: layerOf.get(node.id),
        up: [],
        down: [],
      });
    }
    const chains = [];
    for (const parent of nodes) {
      for (const dep of parent.deps) {
        const chain = [dep];
        for (let l = layerOf.get(dep) - 1; l > layerOf.get(parent.id); l -= 1) {
          const id = `~${dep}>${parent.id}@${l}`;
          items.set(id, { id, real: false, w: 0, h: 0, layer: l, up: [], down: [] });
          chain.push(id);
        }
        chain.push(parent.id);
        for (let i = 0; i + 1 < chain.length; i += 1) {
          items.get(chain[i]).up.push(chain[i + 1]);
          items.get(chain[i + 1]).down.push(chain[i]);
        }
        chains.push({ from: dep, to: parent.id, chain });
      }
    }
    return { items, chains };
  }

  /** Seeded pseudo-random numbers in [0, 1), so a DAG always gets the same layout. */
  function seededRandom(seed) {
    let state = seed >>> 0;
    return () => {
      state = (state + 0x6d2b79f5) >>> 0;
      let t = state;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  /** Crossings between row `l` and row `l + 1` (edges join an item to its `up` neighbours). */
  function rowCrossings(rows, l, items) {
    const upper = new Map(rows[l].map((id, i) => [id, i]));
    const ends = [];
    rows[l + 1].forEach((id, i) => items.get(id).up.forEach((n) => ends.push([i, upper.get(n)])));
    let count = 0;
    for (let a = 0; a < ends.length; a += 1) {
      for (let b = a + 1; b < ends.length; b += 1) {
        if ((ends[a][0] - ends[b][0]) * (ends[a][1] - ends[b][1]) < 0) count += 1;
      }
    }
    return count;
  }

  /** Total edge crossings of a row ordering. */
  function countCrossings(rows, items) {
    let total = 0;
    for (let l = 0; l + 1 < rows.length; l += 1) total += rowCrossings(rows, l, items);
    return total;
  }

  /** Crossings among the edges of `u` and `v` on both sides when `u` stands left of `v`. */
  function pairCrossings(u, v, items, position) {
    let count = 0;
    for (const side of ['up', 'down']) {
      for (const a of items.get(u)[side]) {
        for (const b of items.get(v)[side]) if (position.get(a) > position.get(b)) count += 1;
      }
    }
    return count;
  }

  /** Swap neighbours in every row while a swap removes crossings. */
  function transpose(rows, items) {
    const position = new Map();
    rows.forEach((row) => row.forEach((id, i) => position.set(id, i)));
    let improved = true;
    while (improved) {
      improved = false;
      for (const row of rows) {
        for (let i = 0; i + 1 < row.length; i += 1) {
          const [u, v] = [row[i], row[i + 1]];
          if (pairCrossings(v, u, items, position) < pairCrossings(u, v, items, position)) {
            [row[i], row[i + 1]] = [v, u];
            position.set(v, i);
            position.set(u, i + 1);
            improved = true;
          }
        }
      }
    }
  }

  /**
   * Sifting: move each item of every row to the slot in its row where its
   * edges cross the fewest others, while that removes crossings.
   * @returns {boolean} whether any item moved
   */
  function sift(rows, items) {
    const position = new Map();
    rows.forEach((row) => row.forEach((id, i) => position.set(id, i)));
    let moved = false;
    for (const row of rows) {
      if (row.length < 3) continue;
      for (const v of [...row]) {
        const from = row.indexOf(v);
        const others = row.filter((id) => id !== v);
        const leftOf = others.map((u) => pairCrossings(u, v, items, position));
        const rightOf = others.map((u) => pairCrossings(v, u, items, position));
        // cost[p]: crossings of v's edges when v stands before others[p].
        let cost = rightOf.reduce((a, b) => a + b, 0);
        let best = { slot: 0, cost };
        let current = from === 0 ? cost : null;
        for (let p = 1; p <= others.length; p += 1) {
          cost += leftOf[p - 1] - rightOf[p - 1];
          if (p === from) current = cost;
          if (cost < best.cost) best = { slot: p, cost };
        }
        if (best.cost >= current) continue;
        row.splice(from, 1);
        row.splice(best.slot, 0, v);
        row.forEach((id, i) => position.set(id, i));
        moved = true;
      }
    }
    return moved;
  }

  /** Reorder row `l` by the barycentre (or median) of its neighbours on `side`. */
  function sortRow(rows, l, items, side, useMedian) {
    const near = side === 'up' ? rows[l - 1] : rows[l + 1];
    const position = new Map(near.map((id, i) => [id, i]));
    const keyed = rows[l].map((id, i) => {
      const spots = items.get(id)[side].map((n) => position.get(n)).sort((a, b) => a - b);
      if (!spots.length) return [id, null, i];
      const mid = Math.floor(spots.length / 2);
      const key = useMedian ? (spots.length % 2 ? spots[mid] : (spots[mid - 1] + spots[mid]) / 2) : mean(spots);
      return [id, key, i];
    });
    // Items without neighbours on this side keep their slot; the others are sorted around them.
    const movable = keyed.filter((entry) => entry[1] !== null).sort((a, b) => a[1] - b[1] || a[2] - b[2]);
    let next = 0;
    rows[l] = keyed.map((entry) => (entry[1] === null ? entry[0] : movable[next++][0]));
  }

  /**
   * Order each row to cut crossings: from several starting orders, alternate
   * barycentre or median sweeps with neighbour swaps (and, with `sifting`,
   * `sift`), and keep the ordering with the fewest crossings.
   */
  function orderRows(items, restarts = ORDER_RESTARTS, sifting = false) {
    const depth = Math.max(...[...items.values()].map((item) => item.layer));
    const start = Array.from({ length: depth + 1 }, () => []);
    items.forEach((item) => start[item.layer].push(item.id));
    const random = seededRandom(items.size);
    let best = start.map((row) => [...row]);
    let bestCount = countCrossings(best, items);
    for (let restart = 0; restart < restarts && bestCount > 0; restart += 1) {
      const rows = start.map((row) => [...row]);
      if (restart > 0) {
        for (const row of rows) {
          for (let i = row.length - 1; i > 0; i -= 1) {
            const j = Math.floor(random() * (i + 1));
            [row[i], row[j]] = [row[j], row[i]];
          }
        }
      }
      let stale = 0;
      for (let sweep = 0; sweep < ORDER_SWEEPS && stale < ORDER_PATIENCE; sweep += 1) {
        const useMedian = sweep % 2 === 1;
        for (let l = 1; l <= depth; l += 1) sortRow(rows, l, items, 'up', useMedian);
        for (let l = depth - 1; l >= 0; l -= 1) sortRow(rows, l, items, 'down', useMedian);
        transpose(rows, items);
        if (sifting) while (sift(rows, items)) transpose(rows, items);
        const count = countCrossings(rows, items);
        if (count < bestCount) {
          best = rows.map((row) => [...row]);
          bestCount = count;
          stale = 0;
        } else stale += 1;
        if (bestCount === 0) break;
      }
    }
    return best;
  }

  /**
   * Block of each item (item -> root id): the dummies of one long edge form a
   * block, so the edge runs straight, except where its segment between two
   * rows crosses another long edge's; every card is a block of its own.
   */
  function edgeBlocks(items, rows) {
    const root = new Map([...items.keys()].map((id) => [id, id]));
    const isDummy = (id) => !items.get(id).real;
    for (let l = 1; l < rows.length; l += 1) {
      const pos = new Map(rows[l - 1].map((id, i) => [id, i]));
      const inner = rows[l].filter(isDummy).map((v) => [v, items.get(v).up[0]]).filter(([, u]) => isDummy(u));
      inner.forEach(([v, u], i) => {
        const crossed = inner.some(([, w], j) => j !== i && j < i !== pos.get(w) < pos.get(u));
        if (!crossed) root.set(v, root.get(u));
      });
    }
    return root;
  }

  /** Leftmost centres for blocks: longest path over the row-neighbour separations. */
  function compactBlocks(rows, root, separation) {
    const roots = [...new Set(rows.flat().map((id) => root.get(id)))];
    const next = new Map(roots.map((r) => [r, new Map()]));
    const waiting = new Map(roots.map((r) => [r, 0]));
    for (const row of rows) {
      for (let i = 1; i < row.length; i += 1) {
        const [a, b] = [root.get(row[i - 1]), root.get(row[i])];
        const gap = separation(row[i - 1], row[i]);
        if (!next.get(a).has(b)) waiting.set(b, waiting.get(b) + 1);
        next.get(a).set(b, Math.max(next.get(a).get(b) || 0, gap));
      }
    }
    const x = new Map(roots.map((r) => [r, 0]));
    const queue = roots.filter((r) => waiting.get(r) === 0);
    while (queue.length) {
      const a = queue.shift();
      for (const [b, gap] of next.get(a)) {
        x.set(b, Math.max(x.get(b), x.get(a) + gap));
        waiting.set(b, waiting.get(b) - 1);
        if (!waiting.get(b)) queue.push(b);
      }
    }
    return new Map(rows.flat().map((id) => [id, x.get(root.get(id))]));
  }

  /**
   * Move each group of vertically aligned items, as one piece, towards the mean
   * of its other neighbours, as far as its row neighbours allow.
   */
  function relaxBlocks(items, rows, centre, separation) {
    const slot = new Map();
    rows.forEach((row) => row.forEach((id, i) => slot.set(id, [row, i])));
    for (let round = 0; round < RELAX_ROUNDS; round += 1) {
      const owner = new Map([...items.keys()].map((id) => [id, id]));
      const find = (id) => (owner.get(id) === id ? id : find(owner.get(id)));
      for (const item of items.values()) {
        for (const u of item.up) if (Math.abs(centre.get(u) - centre.get(item.id)) < SAME_X) owner.set(find(u), find(item.id));
      }
      const groups = new Map();
      for (const id of items.keys()) (groups.get(find(id)) || groups.set(find(id), []).get(find(id))).push(id);
      let moved = false;
      for (const group of groups.values()) {
        const inside = new Set(group);
        const outside = group.flatMap((id) => [...items.get(id).up, ...items.get(id).down]).filter((n) => !inside.has(n));
        if (!outside.length) continue;
        let [low, high] = [-Infinity, Infinity];
        for (const id of group) {
          const [row, i] = slot.get(id);
          if (i > 0) low = Math.max(low, centre.get(row[i - 1]) + separation(row[i - 1], id));
          if (i + 1 < row.length) high = Math.min(high, centre.get(row[i + 1]) - separation(id, row[i + 1]));
        }
        const shift = Math.min(high, Math.max(low, mean(outside.map((n) => centre.get(n))))) - centre.get(group[0]);
        if (Math.abs(shift) < SAME_X) continue;
        group.forEach((id) => centre.set(id, centre.get(id) + shift));
        moved = true;
      }
      if (!moved) break;
    }
  }

  /**
   * Positions closest to `desired` (weighted least squares) that keep every
   * constraint `x[right] - x[left] >= gap`: each variable, in an order where
   * every constraint's left side comes first, joins a group of rigidly linked
   * variables whenever it would otherwise break a constraint with that group
   * (the `satisfy` step of Dwyer et al.'s VPSC).
   * @param {string[]} order variables, constraint sources before targets
   * @param {Map<string, Array<{left: string, gap: number}>>} incoming constraints by right side
   * @param {Map<string, number>} desired
   * @param {Map<string, number>} weight
   * @returns {Map<string, number>}
   */
  function project(order, incoming, desired, weight) {
    const groupOf = new Map();
    const offset = new Map();
    const position = (id) => groupOf.get(id).at + offset.get(id);
    for (const v of order) {
      let group = { members: [v], weight: weight.get(v), pull: weight.get(v) * desired.get(v), at: desired.get(v) };
      groupOf.set(v, group);
      offset.set(v, 0);
      for (;;) {
        let worst = null;
        for (const right of group.members) {
          for (const { left, gap } of incoming.get(right) || []) {
            if (groupOf.get(left) === group) continue;
            const violation = position(left) + gap - position(right);
            if (violation > 1e-6 && (!worst || violation > worst.violation)) worst = { left, right, gap, violation };
          }
        }
        if (!worst) break;
        const target = groupOf.get(worst.left);
        const shift = offset.get(worst.left) + worst.gap - offset.get(worst.right);
        for (const id of group.members) {
          offset.set(id, offset.get(id) + shift);
          groupOf.set(id, target);
          target.members.push(id);
          target.weight += weight.get(id);
          target.pull += weight.get(id) * (desired.get(id) - offset.get(id));
        }
        target.at = target.pull / target.weight;
        group = target;
      }
    }
    return new Map(order.map((id) => [id, position(id)]));
  }

  /**
   * Pull each block (see `edgeBlocks`) towards the mean of its neighbours, all
   * at once and as far as row order and separations allow, until nothing
   * moves: a weighted least-squares placement of the edges' horizontal
   * lengths. Long edges weigh more, so they stay straight.
   */
  function pullTogether(items, rows, root, centre, separation) {
    const blocks = [...new Set(rows.flat().map((id) => root.get(id)))];
    const near = new Map(blocks.map((b) => [b, []]));
    for (const item of items.values()) {
      for (const other of item.up) {
        if (root.get(other) === root.get(item.id)) continue;
        const real = Number(item.real) + Number(items.get(other).real);
        const w = PULL_WEIGHT[real];
        near.get(root.get(item.id)).push([root.get(other), w]);
        near.get(root.get(other)).push([root.get(item.id), w]);
      }
    }
    const incoming = new Map();
    const waiting = new Map(blocks.map((b) => [b, 0]));
    const next = new Map(blocks.map((b) => [b, []]));
    for (const row of rows) {
      for (let i = 1; i < row.length; i += 1) {
        const [left, right] = [root.get(row[i - 1]), root.get(row[i])];
        (incoming.get(right) || incoming.set(right, []).get(right)).push({ left, gap: separation(row[i - 1], row[i]) });
        next.get(left).push(right);
        waiting.set(right, waiting.get(right) + 1);
      }
    }
    const order = blocks.filter((b) => waiting.get(b) === 0);
    for (let i = 0; i < order.length; i += 1) {
      for (const b of next.get(order[i])) {
        waiting.set(b, waiting.get(b) - 1);
        if (waiting.get(b) === 0) order.push(b);
      }
    }
    if (order.length !== blocks.length) return;
    let x = new Map(blocks.map((b) => [b, centre.get(b)]));
    for (let round = 0; round < PULL_ROUNDS; round += 1) {
      const desired = new Map();
      const weight = new Map();
      for (const b of blocks) {
        const list = near.get(b);
        const total = list.reduce((sum, [, w]) => sum + w, 0);
        weight.set(b, total || PULL_IDLE);
        desired.set(b, total ? list.reduce((sum, [n, w]) => sum + w * x.get(n), 0) / total : x.get(b));
      }
      const moved = project(order, incoming, desired, weight);
      const change = Math.max(...blocks.map((b) => Math.abs(moved.get(b) - x.get(b))));
      x = moved;
      if (change < SAME_X) break;
    }
    for (const id of items.keys()) centre.set(id, x.get(root.get(id)));
  }

  /**
   * Horizontal centres: blocks packed to the left and to the right, averaged,
   * then pulled towards their neighbours. Long edges stay straight and row
   * neighbours never overlap.
   */
  function placeColumns(items, rows) {
    // Cards keep GAP_X apart; an edge passing a row keeps EDGE_GAP from cards and other edges.
    const separation = (a, b) => (items.get(a).w + items.get(b).w) / 2 + (items.get(a).real && items.get(b).real ? GAP_X : EDGE_GAP);
    const root = edgeBlocks(items, rows);
    const left = compactBlocks(rows, root, separation);
    const right = compactBlocks(rows.map((row) => [...row].reverse()), root, separation);
    // The right packing measures from the right edge; place that edge where the left packing ends.
    const end = Math.max(...left.values());
    const centre = new Map([...items.keys()].map((id) => [id, (left.get(id) + end - right.get(id)) / 2]));
    pullTogether(items, rows, root, centre, separation);
    relaxBlocks(items, rows, centre, separation);
    return centre;
  }

  /**
   * Horizontal track of each jog in one gap between rows. A jog `{from, to}`
   * runs from the lower row's x to the upper row's x; level 0 is the track
   * nearest the lower row. Overlapping jogs get different tracks: among
   * rightward jogs the right one turns lower, among leftward jogs the left
   * one, so jogs that do not cross in the row order do not cross in the
   * drawing; a jog leaving from the x where another arrives turns below it,
   * so their vertical parts never run on top of each other.
   * @returns {number} the number of tracks
   */
  function assignTracks(jogs) {
    const near = (a, b) => Math.abs(a - b) < SAME_X;
    const span = (jog) => [Math.min(jog.from, jog.to), Math.max(jog.from, jog.to)];
    const overlap = (a, b) => span(a)[0] <= span(b)[1] + 1 && span(b)[0] <= span(a)[1] + 1;
    const rightward = (jog) => jog.to > jog.from;
    /** Whether jog `a` must run below jog `b`. */
    const below = (a, b) => {
      if (!overlap(a, b)) return false;
      if (near(a.from, b.to)) return true;
      if (near(b.from, a.to)) return false;
      if (rightward(a) !== rightward(b)) return rightward(a);
      return rightward(a) ? a.from > b.from : a.from < b.from;
    };
    const level = new Map();
    const visit = (jog, path) => {
      if (level.has(jog)) return level.get(jog);
      path.add(jog);
      const under = jogs.filter((other) => other !== jog && !path.has(other) && below(other, jog));
      const value = under.length ? 1 + Math.max(...under.map((other) => visit(other, path))) : 0;
      path.delete(jog);
      level.set(jog, value);
      return value;
    };
    jogs.forEach((jog) => {
      jog.level = visit(jog, new Set());
    });
    return jogs.length ? 1 + Math.max(...jogs.map((jog) => jog.level)) : 0;
  }

  /** Score of a layering: crossings first, then the number of dummies (edge length). */
  function scoreLayering(nodes, targetId, sizes, layerOf, restarts) {
    const built = buildItems(nodes, targetId, sizes, layerOf);
    const rows = orderRows(built.items, restarts);
    const dummies = built.items.size - nodes.length;
    return { ...built, rows, score: countCrossings(rows, built.items) * (built.items.size + 1) + dummies };
  }

  /**
   * Choose layers and row orders with few crossings: start from the longest-path
   * and the tightened layering, then move single lemmas one layer up or down
   * while that lowers the score.
   */
  function bestLayering(nodes, targetId, sizes) {
    const parents = parentsMap(nodes);
    const longest = computeLayers(nodes, targetId);
    let best = null;
    for (const start of [longest, tightenLayers(nodes, targetId, longest)]) {
      const scored = scoreLayering(nodes, targetId, sizes, start, SEARCH_RESTARTS);
      if (!best || scored.score < best.score) best = { ...scored, layerOf: start };
    }
    const maxLayer = Math.max(...longest.values()) + EXTRA_LAYERS;
    let evaluations = 0;
    let improved = true;
    while (improved && evaluations < LAYER_EVALUATIONS && best.score >= best.items.size + 1) {
      improved = false;
      for (const node of nodes) {
        if (node.id === targetId) continue;
        const current = best.layerOf.get(node.id);
        const low = Math.max(1, ...parents.get(node.id).map((id) => best.layerOf.get(id) + 1));
        const high = Math.min(maxLayer, ...node.deps.map((id) => best.layerOf.get(id) - 1));
        for (const next of [current - 1, current + 1]) {
          if (next < low || next > high || evaluations >= LAYER_EVALUATIONS) continue;
          const layerOf = new Map(best.layerOf);
          layerOf.set(node.id, next);
          evaluations += 1;
          const scored = scoreLayering(nodes, targetId, sizes, layerOf, SEARCH_RESTARTS);
          if (scored.score < best.score) {
            best = { ...scored, layerOf };
            improved = true;
            break;
          }
        }
      }
    }
    return best;
  }

  /** Key of a drawing: the target and every node's dependencies, in order. */
  function layoutKey(nodes, targetId) {
    return JSON.stringify([targetId, nodes.map((node) => [node.id, node.deps])]);
  }

  /**
   * Slow, thorough search for the layering and row order with the fewest
   * crossings, then the shortest edges: several runs of simulated annealing
   * over the layer of single lemmas, each from `bestLayering`, then a row
   * ordering with sifting. Meant to run once at build time; `layout` takes its
   * result as a hint.
   * @param {Array} nodes nodes with `id` and `deps`
   * @param {string} targetId
   * @param {{iterations?: number, runs?: number}} options moves tried per run, and runs
   * @returns {{layers: Object<string, number>, rows: string[][], crossings: number, dummies: number}}
   */
  function searchLayout(nodes, targetId, { iterations = SEARCH_ITERATIONS, runs = SEARCH_RUNS } = {}) {
    const parents = parentsMap(nodes);
    const edges = nodes.reduce((sum, node) => sum + node.deps.length, 0);
    const start = bestLayering(nodes, targetId, {});
    const maxLayer = Math.max(...start.layerOf.values()) + EXTRA_LAYERS;
    // Energy in crossings; edge length (dummies) only breaks ties.
    const dummyWeight = 1 / (edges * maxLayer + 1);
    const energy = (layerOf) => {
      const built = buildItems(nodes, targetId, {}, layerOf);
      const rows = orderRows(built.items, ANNEAL_RESTARTS);
      return countCrossings(rows, built.items) + (built.items.size - nodes.length) * dummyWeight;
    };
    const lemmas = nodes.filter((node) => node.id !== targetId);
    let best = { layerOf: start.layerOf, energy: energy(start.layerOf) };
    for (let run = 1; run <= runs && lemmas.length && best.energy >= 1; run += 1) {
      const random = seededRandom(run);
      let current = { layerOf: start.layerOf, energy: energy(start.layerOf) };
      for (let step = 0; step < iterations; step += 1) {
        const temperature = ANNEAL_START * (1 - step / iterations) + ANNEAL_END;
        const node = lemmas[Math.floor(random() * lemmas.length)];
        const low = Math.max(1, ...parents.get(node.id).map((id) => current.layerOf.get(id) + 1));
        const high = Math.min(maxLayer, ...node.deps.map((id) => current.layerOf.get(id) - 1));
        if (high <= low) continue;
        const next = low + Math.floor(random() * (high - low + 1));
        if (next === current.layerOf.get(node.id)) continue;
        const layerOf = new Map(current.layerOf);
        layerOf.set(node.id, next);
        const candidate = { layerOf, energy: energy(layerOf) };
        if (candidate.energy <= current.energy || random() < Math.exp((current.energy - candidate.energy) / temperature)) {
          current = candidate;
          if (candidate.energy < best.energy) best = candidate;
        }
      }
    }
    const built = buildItems(nodes, targetId, {}, best.layerOf);
    const rows = orderRows(built.items, ORDER_RESTARTS, true);
    return {
      layers: Object.fromEntries(best.layerOf),
      rows,
      crossings: countCrossings(rows, built.items),
      dummies: built.items.size - nodes.length,
    };
  }

  /** The hint's row order when it holds exactly the items, each in its own layer; else null. */
  function hintRows(hint, items) {
    if (!hint.rows) return null;
    const seen = new Set();
    for (const [l, row] of hint.rows.entries()) {
      for (const id of row) {
        if (!items.has(id) || items.get(id).layer !== l || seen.has(id)) return null;
        seen.add(id);
      }
    }
    return seen.size === items.size ? hint.rows.map((row) => [...row]) : null;
  }

  /** Evenly spread attachment points of several edges along one side of a node. */
  function portX(node, index, count) {
    return node.x + (node.w * (index + 1)) / (count + 1);
  }

  /**
   * Layered layout, target at the top, lemmas below. Edges are orthogonal:
   * vertical through the rows (long edges through the column of a dummy item,
   * so they never cut a card) with horizontal jogs only in the gaps.
   * @param {Array} nodes nodes with `id` and `deps`
   * @param {string} targetId
   * @param {Object<string, {w: number, h: number}>} sizes measured card sizes
   * @param {{layers: Object<string, number>, rows: string[][]}|null} hint a
   *   `searchLayout` result for these nodes; without one the layering and row
   *   order come from a quicker search
   * @returns {{width: number, height: number, nodes: Object, edges: Array, order: string[]}}
   *   `nodes[id]` is `{x, y, w, h, layer}` (top-left corner); each edge is
   *   `{from, to, points}` running from the lemma's top to the parent's bottom;
   *   consecutive points share an x or a y.
   */
  function layout(nodes, targetId, sizes = {}, hint = null) {
    const key = layoutKey(nodes, targetId);
    const hinted = hint && nodes.every((node) => Number.isInteger(hint.layers[node.id]));
    if (hinted) layeringCache.set(key, new Map(nodes.map((node) => [node.id, hint.layers[node.id]])));
    if (!layeringCache.has(key)) layeringCache.set(key, bestLayering(nodes, targetId, {}).layerOf);
    const { items, chains } = buildItems(nodes, targetId, sizes, layeringCache.get(key));
    const rows = (hinted && hintRows(hint, items)) || orderRows(items);
    const centre = placeColumns(items, rows);
    const left = Math.min(...[...items.values()].map((item) => centre.get(item.id) - item.w / 2));
    const centreOf = new Map([...centre].map(([id, x]) => [id, x + PAD - left]));
    const box = (id) => ({ x: centreOf.get(id) - items.get(id).w / 2, w: items.get(id).w });

    const incoming = new Map();
    const outgoing = new Map();
    chains.forEach((chain, index) => {
      const lower = chain.chain[chain.chain.length - 2];
      const upper = chain.chain[1];
      (incoming.get(chain.to) || incoming.set(chain.to, []).get(chain.to)).push({ index, near: centreOf.get(lower) });
      (outgoing.get(chain.from) || outgoing.set(chain.from, []).get(chain.from)).push({ index, near: centreOf.get(upper) });
    });
    const bottomPort = new Map();
    const topPort = new Map();
    const assign = (groups, ports) => {
      for (const [id, list] of groups) {
        list.sort((a, b) => a.near - b.near);
        list.forEach((entry, i) => ports.set(entry.index, portX(box(id), i, list.length)));
      }
    };
    assign(incoming, bottomPort);
    assign(outgoing, topPort);

    // The x of each edge at every row it passes, and its jogs: one per gap where that x changes.
    const gapJogs = rows.map(() => []);
    const routes = chains.map((chain, index) => {
      const last = chain.chain.length - 1;
      const xs = chain.chain.map((id, i) => (i === 0 ? topPort.get(index) : i === last ? bottomPort.get(index) : centreOf.get(id)));
      const jogs = [];
      for (let i = 0; i < last; i += 1) {
        if (Math.abs(xs[i] - xs[i + 1]) < SAME_X) {
          xs[i + 1] = xs[i];
          continue;
        }
        const jog = { gap: items.get(chain.chain[i]).layer, from: xs[i], to: xs[i + 1] };
        gapJogs[jog.gap].push(jog);
        jogs.push(jog);
      }
      return { xs, jogs };
    });
    const tracks = gapJogs.map(assignTracks);
    const gapHeight = tracks.map((n) => Math.max(GAP_Y, (n + 1) * TRACK_GAP));

    const rowHeight = rows.map((row) => Math.max(...row.map((id) => items.get(id).h)));
    const rowTop = [PAD];
    for (let l = 1; l < rows.length; l += 1) rowTop.push(rowTop[l - 1] + rowHeight[l - 1] + gapHeight[l]);

    const placed = {};
    for (const item of items.values()) {
      if (item.real) placed[item.id] = { x: box(item.id).x, y: rowTop[item.layer], w: item.w, h: item.h, layer: item.layer };
    }

    // Edges are vertical except for horizontal jogs inside the gaps, so they cross a row of cards only in a dummy's column.
    const edges = chains.map((chain, index) => {
      const child = placed[chain.from];
      const parent = placed[chain.to];
      const { xs, jogs } = routes[index];
      const points = [[xs[0], child.y]];
      for (const jog of jogs) {
        const y = rowTop[jog.gap] - ((jog.level + 1) * gapHeight[jog.gap]) / (tracks[jog.gap] + 1);
        points.push([jog.from, y], [jog.to, y]);
      }
      points.push([xs[xs.length - 1], parent.y + parent.h]);
      return { from: chain.from, to: chain.to, points };
    });
    const order = Object.keys(placed).sort((a, b) => placed[a].layer - placed[b].layer || placed[a].x - placed[b].x);
    const width = Math.max(...[...items.keys()].map((id) => box(id).x + box(id).w)) + PAD;
    const height = rowTop[rows.length - 1] + rowHeight[rows.length - 1] + PAD;
    return { width, height, nodes: placed, edges, order };
  }

  /** Location-hash form of an id: letters, digits and hyphens only. */
  function idToHash(id) {
    return id.replace(/_/g, '-');
  }

  /**
   * Resolve a location hash to `{taskId, instanceId}`: an instance id, or a
   * task id (its first instance). Returns null when nothing matches.
   */
  function parseHash(hash, tasks) {
    const raw = hash.replace(/^#/, '');
    if (!raw) return null;
    for (const task of tasks) {
      const instance = task.instances.find((item) => idToHash(item.id) === raw);
      if (instance) return { taskId: task.id, instanceId: instance.id };
    }
    const task = tasks.find((item) => idToHash(item.id) === raw);
    return task ? { taskId: task.id, instanceId: task.instances[0].id } : null;
  }

  return {
    NODE_W,
    subsetKey,
    parentsMap,
    computeOff,
    assumptionSet,
    lookupK,
    supportEntry,
    describeK,
    displayParts,
    compactParts,
    computeState,
    impliedFrom,
    hasMinimal,
    keepsDepth,
    isUnsettled,
    checkLimit,
    hasOwnLimit,
    engineNeeds,
    depthEntry,
    leftOpen,
    minimalSupport,
    minimalInstance,
    minimalEdge,
    minimalDrawing,
    minimalOnlyDrawing,
    toggled,
    whatIfToggled,
    compareRank,
    computeLayers,
    assignTracks,
    layoutKey,
    searchLayout,
    layout,
    idToHash,
    parseHash,
  };
})();

if (typeof module !== 'undefined' && module.exports) module.exports = DagLogic;
