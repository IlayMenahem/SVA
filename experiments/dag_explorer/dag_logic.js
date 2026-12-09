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
 * An instance may carry `minimal`, its smallest 1-inductive DAG:
 * `{status: 'minimized', supports: {node id: [lemma ids]}, removed, ...}`.
 */
const DagLogic = (() => {
  const NODE_W = 224;
  const DEFAULT_NODE_H = 96;
  const DUMMY_W = 14;
  const GAP_X = 24;
  const GAP_Y = 64;
  const PAD = 16;
  const ORDER_SWEEPS = 6;
  const PLACE_ROUNDS = 4;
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
    const nodes = new Map();
    for (const node of instance.nodes) {
      const assumed = assumptionSet(node, off);
      const key = subsetKey(assumed);
      const found = lookupK(instance.k, node.id, key);
      const entry = found.source === 'unknown' ? supportEntry(instance, node.id, assumed) : found;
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

  /** Copy of `userOff` with `nodeId` flipped. */
  function toggled(userOff, nodeId) {
    const next = new Set(userOff);
    if (next.has(nodeId)) next.delete(nodeId);
    else next.add(nodeId);
    return next;
  }

  /**
   * Nodes whose assumption set would change if `nodeId` were flipped.
   * @returns {Array<{id: string, before: object, after: object, change: string}>}
   *   `change` is up, down, same or unknown (compared by rank).
   */
  function whatIfToggled(instance, userOff, nodeId) {
    const before = computeState(instance, userOff);
    const after = computeState(instance, toggled(userOff, nodeId));
    const result = [];
    for (const [id, item] of before.nodes) {
      const next = after.nodes.get(id);
      if (item.key === next.key) continue;
      result.push({ id, before: item, after: next, change: compareRank(item.info.rank, next.info.rank) });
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

  /** Least-squares positions for a row of centres, keeping at least `gaps[i]` between neighbours. */
  function placeRow(desired, gaps) {
    const offsets = [0];
    gaps.forEach((gap, i) => offsets.push(offsets[i] + gap));
    const blocks = [];
    desired.forEach((value, i) => {
      blocks.push({ sum: value - offsets[i], count: 1 });
      while (blocks.length > 1) {
        const last = blocks[blocks.length - 1];
        const prev = blocks[blocks.length - 2];
        if (prev.sum / prev.count <= last.sum / last.count) break;
        blocks.splice(blocks.length - 2, 2, { sum: prev.sum + last.sum, count: prev.count + last.count });
      }
    });
    const positions = [];
    for (const block of blocks) {
      for (let i = 0; i < block.count; i += 1) positions.push(block.sum / block.count + offsets[positions.length]);
    }
    return positions;
  }

  const mean = (values) => values.reduce((a, b) => a + b, 0) / values.length;

  /** Build the layer items: real nodes plus one dummy per layer an edge skips. */
  function buildItems(nodes, targetId, sizes) {
    const layerOf = computeLayers(nodes, targetId);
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
          items.set(id, { id, real: false, w: DUMMY_W, h: 0, layer: l, up: [], down: [] });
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

  /** Order each row to cut crossings, by repeated barycentre sweeps. */
  function orderRows(items) {
    const depth = Math.max(...[...items.values()].map((item) => item.layer));
    const rows = Array.from({ length: depth + 1 }, () => []);
    items.forEach((item) => rows[item.layer].push(item.id));
    const indexIn = (row) => new Map(row.map((id, i) => [id, i]));
    const reorder = (l, neighbours) => {
      const position = indexIn(rows[l + neighbours.step]);
      const current = indexIn(rows[l]);
      const key = (id) => {
        const near = items.get(id)[neighbours.side];
        return near.length ? mean(near.map((n) => position.get(n))) : current.get(id);
      };
      rows[l] = rows[l].map((id) => [id, key(id)]).sort((a, b) => a[1] - b[1]).map((pair) => pair[0]);
    };
    for (let sweep = 0; sweep < ORDER_SWEEPS; sweep += 1) {
      for (let l = 1; l <= depth; l += 1) reorder(l, { side: 'up', step: -1 });
      for (let l = depth - 1; l >= 0; l -= 1) reorder(l, { side: 'down', step: 1 });
    }
    return rows;
  }

  /** Assign each item a horizontal centre; rows are ordered and never overlap. */
  function placeColumns(items, rows) {
    const gapsOf = (row) => row.slice(1).map((id, i) => (items.get(row[i]).w + items.get(id).w) / 2 + GAP_X);
    const centre = new Map();
    for (const row of rows) {
      const spread = placeRow(row.map(() => 0), gapsOf(row));
      const shift = mean(spread);
      row.forEach((id, i) => centre.set(id, spread[i] - shift));
    }
    const settle = (l, side) => {
      const row = rows[l];
      const desired = row.map((id) => {
        const near = items.get(id)[side];
        return near.length ? mean(near.map((n) => centre.get(n))) : centre.get(id);
      });
      placeRow(desired, gapsOf(row)).forEach((x, i) => centre.set(row[i], x));
    };
    for (let round = 0; round < PLACE_ROUNDS; round += 1) {
      for (let l = 1; l < rows.length; l += 1) settle(l, 'up');
      for (let l = rows.length - 2; l >= 0; l -= 1) settle(l, 'down');
    }
    return centre;
  }

  /** Evenly spread attachment points of several edges along one side of a node. */
  function portX(node, index, count) {
    return node.x + (node.w * (index + 1)) / (count + 1);
  }

  /**
   * Layered layout, target at the top, lemmas below, long edges routed through
   * dummy items so they avoid the cards in between.
   * @param {Array} nodes nodes with `id` and `deps`
   * @param {string} targetId
   * @param {Object<string, {w: number, h: number}>} sizes measured card sizes
   * @returns {{width: number, height: number, nodes: Object, edges: Array, order: string[]}}
   *   `nodes[id]` is `{x, y, w, h, layer}` (top-left corner); each edge is
   *   `{from, to, points}` running from the lemma's top to the parent's bottom.
   */
  function layout(nodes, targetId, sizes = {}) {
    const { items, chains } = buildItems(nodes, targetId, sizes);
    const rows = orderRows(items);
    const centre = placeColumns(items, rows);
    const left = Math.min(...[...items.values()].map((item) => centre.get(item.id) - item.w / 2));
    const dx = PAD - left;

    const rowHeight = rows.map((row) => Math.max(...row.map((id) => items.get(id).h)));
    const rowTop = [PAD];
    rowHeight.forEach((h, l) => rowTop.push(rowTop[l] + h + GAP_Y));

    const placed = {};
    const centreOf = {};
    for (const item of items.values()) {
      const x = centre.get(item.id) + dx - item.w / 2;
      centreOf[item.id] = x + item.w / 2;
      if (item.real) placed[item.id] = { x, y: rowTop[item.layer], w: item.w, h: item.h, layer: item.layer };
    }
    const layerMid = (l) => rowTop[l] + rowHeight[l] / 2;

    const incoming = new Map();
    const outgoing = new Map();
    chains.forEach((chain, index) => {
      const lower = chain.chain[chain.chain.length - 2];
      const upper = chain.chain[1];
      (incoming.get(chain.to) || incoming.set(chain.to, []).get(chain.to)).push({ index, near: centreOf[lower] });
      (outgoing.get(chain.from) || outgoing.set(chain.from, []).get(chain.from)).push({ index, near: centreOf[upper] });
    });
    const bottomPort = new Map();
    const topPort = new Map();
    const assign = (groups, ports) => {
      for (const [id, list] of groups) {
        list.sort((a, b) => a.near - b.near);
        list.forEach((entry, i) => ports.set(entry.index, portX(placed[id], i, list.length)));
      }
    };
    assign(incoming, bottomPort);
    assign(outgoing, topPort);

    const edges = chains.map((chain, index) => {
      const child = placed[chain.from];
      const parent = placed[chain.to];
      const middle = chain.chain.slice(1, -1).map((id) => [centreOf[id], layerMid(items.get(id).layer)]);
      return {
        from: chain.from,
        to: chain.to,
        points: [[topPort.get(index), child.y], ...middle, [bottomPort.get(index), parent.y + parent.h]],
      };
    });
    const order = Object.keys(placed).sort((a, b) => placed[a].layer - placed[b].layer || placed[a].x - placed[b].x);
    const width = Math.max(...Object.values(placed).map((n) => n.x + n.w)) + PAD;
    return { width, height: rowTop[rowTop.length - 1] - GAP_Y + PAD, nodes: placed, edges, order };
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
    minimalSupport,
    minimalInstance,
    minimalEdge,
    minimalDrawing,
    toggled,
    whatIfToggled,
    compareRank,
    computeLayers,
    placeRow,
    layout,
    idToHash,
    parseHash,
  };
})();

if (typeof module !== 'undefined' && module.exports) module.exports = DagLogic;
