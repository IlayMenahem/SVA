'use strict';

/**
 * Build-time layout search for the proof-DAG explorer.
 *
 * Reads the page data (`{tasks: [...]}`) on stdin and writes, as JSON on
 * stdout, a `DagLogic.searchLayout` hint for every drawing the page can show:
 * each instance as proved, and with a minimal DAG also the minimal DAG over
 * the full one and the minimal DAG alone. Keys are `DagLogic.layoutKey`.
 *
 * Usage: node layout_search.js CACHE.json < data.json > layouts.json
 * CACHE.json keeps earlier results by key (`{version, layouts}`), so only new
 * drawings are searched.
 */
const fs = require('fs');
const path = require('path');
const DagLogic = require('./dag_logic.js');

/** Raise when `searchLayout` changes, so that older cached results are searched again. */
const SEARCH_VERSION = 1;

/** Every drawing of the page: `[nodes, target]` pairs. */
function drawings(tasks) {
  const result = [];
  for (const instance of tasks.flatMap((task) => task.instances)) {
    result.push([instance.nodes, instance.target]);
    if (!DagLogic.hasMinimal(instance)) continue;
    result.push([DagLogic.minimalDrawing(instance), instance.target]);
    result.push([DagLogic.minimalOnlyDrawing(instance), instance.target]);
  }
  return result;
}

function main() {
  const cachePath = process.argv[2];
  if (!cachePath) {
    process.stderr.write('usage: node layout_search.js CACHE.json < data.json > layouts.json\n');
    return 2;
  }
  const data = JSON.parse(fs.readFileSync(0, 'utf8'));
  const stored = fs.existsSync(cachePath) ? JSON.parse(fs.readFileSync(cachePath, 'utf8')) : {};
  const cache = stored.version === SEARCH_VERSION ? stored.layouts : {};
  const layouts = {};
  for (const [nodes, target] of drawings(data.tasks)) {
    const key = DagLogic.layoutKey(nodes, target);
    if (layouts[key]) continue;
    if (!cache[key]) {
      const started = Date.now();
      cache[key] = DagLogic.searchLayout(nodes, target);
      const { crossings, dummies } = cache[key];
      process.stderr.write(`layout ${target} of ${nodes.length} nodes: ${crossings} crossings, ${dummies} dummies, ${Date.now() - started} ms\n`);
      fs.mkdirSync(path.dirname(path.resolve(cachePath)), { recursive: true });
      fs.writeFileSync(cachePath, JSON.stringify({ version: SEARCH_VERSION, layouts: cache }));
    }
    const { layers, rows } = cache[key];
    layouts[key] = { layers, rows };
  }
  process.stdout.write(JSON.stringify(layouts));
  return 0;
}

process.exitCode = main();
