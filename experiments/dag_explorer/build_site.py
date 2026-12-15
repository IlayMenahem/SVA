"""Build the interactive proof-DAG explorer.

Merges proof ledgers, short labels, k-induction sweep results, reasoned k
values, minimized DAGs (``minimize.py``) and the design files in each target's
cone of influence (``design_cone.py``) into one JSON object, adds the layout of
every drawing (``layout_search.js``, cached), embeds it in ``template.html`` and writes two
pages from the same content: a standalone ``dag-explorer.html`` and the
Artifact variant ``dag-explorer-data/artifact.html``.

Usage::

    /opt/homebrew/bin/python3.12 build_site.py [--manifest instances.json] [--out-dir RUN]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

Json = dict[str, Any]

HERE = Path(__file__).resolve().parent
DEFAULT_KMAX = 10
DATA_DIR_NAME = "dag-explorer-data"
STANDALONE_NAME = "dag-explorer.html"
ARTIFACT_NAME = "artifact.html"
LAYOUT_CACHE_NAME = "layouts-cache.json"
LOGIC_PLACEHOLDER = "@@LOGIC@@"
DATA_PLACEHOLDER = "@@DATA@@"
HEAD_END = "</style>"
VARIANT_SUFFIX = re.compile(r"_v\d+$")
SWEEP_SOURCES = ("measured", "implied")
REASONED_SOURCE = {"jasper-checked": "checked", "reasoned-only": "reasoned"}
INFINITE = "inf"
MAX_SAFE_INTEGER = 2**53 - 1
STANDALONE_HEAD = (
    '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
    '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
)
COVERAGE_KEYS = ("measured", "reasoned", "unresolved", "missing")
MINIMIZED_DIR = "minimized"
TIMED_SCOPE = "timed"
TIMED_DIR = "induction"
MINIMIZED_SCOPES = ("rewire", "declared", TIMED_DIR)
MINIMIZED_STATUS = "minimized"
MINIMAL_KEYS = (
    "scope",
    "status",
    "lemmas_before",
    "lemmas_after",
    "edges_before",
    "edges_after",
    "removed",
    "unsupported",
    "all_supports",
    "incomplete",
)
TIMED_KEYS = (
    "scope",
    "status",
    "lemmas_before",
    "lemmas_after",
    "edges_before",
    "edges_after",
    "removed",
    "budget",
    "depths",
    "unsettled",
    "limits",
    "needs",
)
ONE_INDUCTIVE = 1
EXPLANATION_KEYS = ("asserts", "why")
DESIGN_DIR = "design"
DESIGN_FILES_DIR = "files"
SHOWN_PREFIXES = ("rvf/src/", "rvf/", "data/custom/lrgmin-hard/")
SOURCE_KEY_CHARS = 12


def read_json(path: Path) -> Any | None:
    """Return the parsed JSON file at ``path``, or None when it does not exist.

    Raises ``ValueError`` naming the file when it holds invalid JSON.
    """
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ValueError(f"{path}: invalid JSON ({error})") from error


def resolve_run_dir(run_dir: str, manifest_path: Path) -> Path:
    """Resolve the manifest's ``run_dir``.

    An absolute path is used as is. A relative path is looked up in each
    ancestor of the manifest's directory, so the manifest can live anywhere in
    the repository. Raises ``FileNotFoundError`` when no ancestor holds it.
    """
    candidate = Path(run_dir)
    if candidate.is_absolute():
        return candidate
    for ancestor in manifest_path.resolve().parents:
        if (ancestor / candidate).is_dir():
            return ancestor / candidate
    raise FileNotFoundError(f"run_dir {run_dir!r} not found above {manifest_path}")


def subset_key(ids: list[str] | tuple[str, ...]) -> str:
    """Return the table key of an assumption set: sorted ids joined by commas."""
    return ",".join(sorted(ids))


def pick_label(labels: dict[str, str], node_id: str) -> str | None:
    """Return the short label of ``node_id``, also trying it without a ``_v<n>`` suffix."""
    return labels.get(node_id) or labels.get(VARIANT_SUFFIX.sub("", node_id))


def dedupe(ids: list[str]) -> list[str]:
    """Return ``ids`` without repeats, keeping first occurrences in order."""
    return list(dict.fromkeys(ids))


def build_nodes(
    obligations: list[Json],
    groups: dict[str, str],
    labels: dict[str, str],
    union_groups: bool = False,
) -> list[Json]:
    """Turn ledger obligations into display nodes, collapsing grouped members.

    Args:
        obligations: ledger ``obligations`` entries (``id``, ``statement``,
            ``scope``, ``dependencies``).
        groups: group id -> regular expression selecting the member ids.
        labels: node id -> short label; ids missing here fall back to the
            ledger statement.
        union_groups: a group node depends on everything some member depends
            on, instead of requiring that all members agree.

    Returns:
        Nodes ``{id, label, statement, scope, deps}`` in ledger order. A group
        node also carries ``members`` and sits where its first member was.

    Raises:
        ValueError: a group matches no obligation, or its members disagree on
            their dependencies.
    """
    group_of: dict[str, str] = {}
    members: dict[str, list[Json]] = {group: [] for group in groups}
    for obligation in obligations:
        for group, pattern in groups.items():
            if re.search(pattern, obligation["id"]):
                group_of[obligation["id"]] = group
                members[group].append(obligation)
                break
    for group, found in members.items():
        if not found:
            raise ValueError(f"group {group!r} matches no obligation")

    def canonical(node_id: str) -> str:
        return group_of.get(node_id, node_id)

    def mapped_deps(obligation: Json) -> list[str]:
        own = canonical(obligation["id"])
        return [
            dep
            for dep in dedupe([canonical(d) for d in obligation["dependencies"]])
            if dep != own
        ]

    nodes: list[Json] = []
    emitted: set[str] = set()
    for obligation in obligations:
        node_id = canonical(obligation["id"])
        if node_id in emitted:
            continue
        emitted.add(node_id)
        node: Json = {
            "id": node_id,
            "label": None,
            "statement": obligation["statement"],
            "scope": obligation["scope"],
            "deps": mapped_deps(obligation),
        }
        if node_id in groups:
            dep_lists = [mapped_deps(member) for member in members[node_id]]
            if union_groups:
                node["deps"] = dedupe([dep for deps in dep_lists for dep in deps])
            elif len({tuple(deps) for deps in dep_lists}) > 1:
                raise ValueError(
                    f"group {node_id!r} members disagree on their dependencies"
                )
            node["members"] = [member["id"] for member in members[node_id]]
        node["label"] = pick_label(labels, node_id) or " ".join(
            obligation["statement"].split()
        )
        nodes.append(node)
    return nodes


def reachable_nodes(nodes: list[Json], target: str) -> tuple[list[Json], list[str]]:
    """Split ``nodes`` into those reachable from ``target`` and the omitted ids.

    Raises ``ValueError`` when ``target`` or a dependency is not a node.
    """
    by_id = {node["id"]: node for node in nodes}
    if target not in by_id:
        raise ValueError(f"target {target!r} is not a ledger node")
    seen: set[str] = set()
    stack = [target]
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        if current not in by_id:
            raise ValueError(f"dependency {current!r} is not a ledger node")
        seen.add(current)
        stack.extend(by_id[current]["deps"])
    kept = [node for node in nodes if node["id"] in seen]
    return kept, [node["id"] for node in nodes if node["id"] not in seen]


def explained(node: Json, explanation: Json) -> Json:
    """Return ``node`` with the ``asserts`` and ``why`` texts of its explanation, if any."""
    texts = {key: explanation[key] for key in EXPLANATION_KEYS if explanation.get(key)}

    return {**node, **texts}


def sweep_entry(result: Json, kmax: int) -> Json:
    """Convert one sweep result into a k-table entry."""
    return {
        "k": result["k"],
        "source": result["source"],
        "kmax": kmax,
        "checks": result.get("checks", []),
    }


def group_entry(member_entries: list[Json]) -> Json:
    """Combine member entries into the group entry: the maximum k over members.

    The group is unresolved (k None) when any member is unresolved, and
    ``implied`` when any member is. ``checks`` come from the critical member,
    the one with the largest k (the first unresolved one when there is any).
    """
    unresolved = [entry for entry in member_entries if entry["k"] is None]
    critical = (
        unresolved[0]
        if unresolved
        else max(member_entries, key=lambda entry: entry["k"])
    )
    implied = any(entry["source"] == "implied" for entry in member_entries)
    return {
        "k": None if unresolved else critical["k"],
        "source": "implied" if implied else "measured",
        "kmax": critical["kmax"],
        "checks": critical["checks"],
        "critical": critical["member"],
    }


def merge_sweep(
    nodes: list[Json], all_ids: set[str], results: list[Json], kmax: int
) -> dict[str, dict[str, Json]]:
    """Build node -> assumption-set key -> entry from the sweep results.

    A group node takes, per assumption set, the maximum k over its members; a
    set that some member lacks is left out unless a member is unresolved.

    Raises:
        ValueError: a result names an unknown node, repeats a (node, set) with a
            different k, or uses a source other than measured or implied.
    """
    member_nodes = {
        member: node["id"] for node in nodes for member in node.get("members", [])
    }
    per_node: dict[str, dict[str, Json]] = {}
    for result in results:
        node = result["node"]
        if node not in all_ids and node not in member_nodes:
            raise ValueError(f"sweep result for unknown node {node!r}")
        if result["source"] not in SWEEP_SOURCES:
            raise ValueError(
                f"sweep result for {node!r} has unknown source {result['source']!r}"
            )
        entries = per_node.setdefault(node, {})
        key = subset_key(result["assumed"])
        entry = {**sweep_entry(result, kmax), "member": node}
        if key in entries and entries[key]["k"] != entry["k"]:
            raise ValueError(f"conflicting sweep k for {node!r} assuming [{key}]")
        entries.setdefault(key, entry)

    table: dict[str, dict[str, Json]] = {}
    for node in nodes:
        if "members" not in node:
            table[node["id"]] = {
                key: strip_member(entry)
                for key, entry in per_node.get(node["id"], {}).items()
            }
            continue
        member_tables = [per_node.get(member, {}) for member in node["members"]]
        keys = sorted({key for member_table in member_tables for key in member_table})
        merged: dict[str, Json] = {}
        for key in keys:
            present = [
                member_table[key]
                for member_table in member_tables
                if key in member_table
            ]
            complete = len(present) == len(member_tables)
            if complete or any(entry["k"] is None for entry in present):
                merged[key] = group_entry(present)
        table[node["id"]] = merged
    return table


def strip_member(entry: Json) -> Json:
    """Return ``entry`` without the bookkeeping ``member`` field."""
    return {key: value for key, value in entry.items() if key != "member"}


def apply_reasoned(
    table: dict[str, dict[str, Json]],
    node_ids: set[str],
    entries: list[Json],
    kmax: int,
) -> None:
    """Fill unresolved or missing table cells from reasoned entries, in place.

    A reasoned entry never replaces a measured integer k.

    Raises:
        ValueError: an entry names an unknown node, has an unknown evidence
            kind, or contradicts an integer k already in the table.
    """
    for entry in entries:
        node = entry["node"]
        if node not in node_ids:
            raise ValueError(f"reasoned entry for unknown node {node!r}")
        if any(item not in node_ids for item in entry["assumed"]):
            raise ValueError(f"reasoned entry for {node!r} assumes an unknown node")
        if entry["k"] != INFINITE and (
            not isinstance(entry["k"], int) or isinstance(entry["k"], bool)
        ):
            raise ValueError(
                f"reasoned entry for {node!r} has invalid k {entry['k']!r}"
            )
        display = entry.get("k_display")
        if "k_display" in entry and (
            not isinstance(display, str) or not display.strip()
        ):
            raise ValueError(
                f"reasoned entry for {node!r} has invalid k_display {display!r}"
            )
        if entry["evidence"] not in REASONED_SOURCE:
            raise ValueError(
                f"reasoned entry for {node!r} has unknown evidence {entry['evidence']!r}"
            )
        key = subset_key(entry["assumed"])
        existing = table[node].get(key)
        if existing is not None and existing["k"] is not None:
            if existing["k"] != entry["k"]:
                raise ValueError(
                    f"reasoned k={entry['k']} contradicts {existing['source']} k={existing['k']} "
                    f"for node {node!r} assuming [{key}]"
                )
            continue
        table[node][key] = {
            "k": entry["k"],
            "source": REASONED_SOURCE[entry["evidence"]],
            "kmax": existing["kmax"] if existing else kmax,
            "checks": existing["checks"] if existing else [],
            "argument": entry["argument"],
            "evidence": entry["evidence"],
            "jasper_runs": entry.get("jasper_runs", []),
            **({"k_display": display} if display else {}),
        }


def read_minimized(data_dir: Path, instance_id: str) -> Json | None:
    """Return the ``minimize.py`` report of an instance, or None when there is none.

    A report with a minimal DAG is preferred over one without. Among those the rewire
    scope is preferred over the declared one, and both over the timed one
    (``minimize.py --scope timed``, every induction depth kept).
    """
    documents = [
        dict(document)
        for scope in MINIMIZED_SCOPES
        for document in [
            read_json(data_dir / MINIMIZED_DIR / scope / f"{instance_id}.json")
        ]
        if document is not None
    ]
    minimized = [
        document for document in documents if document["status"] == MINIMIZED_STATUS
    ]

    return next(iter(minimized or documents), None)


def minimal_dag(document: Json, node_ids: set[str]) -> Json:
    """Convert a ``minimize.py`` report into the ``minimal`` object of an instance.

    Returns the report's scope, status and counts. A minimized report also gives
    ``removed`` and ``supports`` (kept node id -> the lemmas it assumes); any
    other report gives ``unsupported``. A rewire report also carries
    ``all_supports`` (node id -> every minimal support) and ``incomplete`` (the
    nodes whose search hit a timeout). A timed report carries ``budget`` (the
    settings of its sweep), ``depths`` (node id -> ``minimize.depth_finding``)
    and ``unsettled`` (the nodes that keep their declared lemmas because their
    check does not end in time) instead.

    Raises:
        ValueError: the minimal DAG uses a node outside ``node_ids``.
    """
    keys = TIMED_KEYS if document["scope"] == TIMED_SCOPE else MINIMAL_KEYS
    minimal: Json = {key: document[key] for key in keys if key in document}
    if document["status"] != MINIMIZED_STATUS:
        return minimal
    supports: dict[str, list[str]] = {
        entry["id"]: sorted(entry["support"]) for entry in document["nodes"]
    }
    used = set(supports).union(*supports.values())
    if not used <= node_ids:
        raise ValueError(
            f"minimal DAG of {document['instance']} uses nodes that are not drawn: "
            f"{sorted(used - node_ids)}"
        )

    return {**minimal, "supports": supports}


def apply_minimal(
    table: dict[str, dict[str, Json]], supports: dict[str, list[str]], kmax: int
) -> None:
    """Record k = 1 for every support of the minimal DAG that the table leaves open, in place.

    Raises ``ValueError`` when the table holds another k for a support.
    """
    for node, support in supports.items():
        key = subset_key(support)
        existing = table[node].get(key)
        if existing is None or existing["k"] is None:
            table[node][key] = {
                "k": ONE_INDUCTIVE,
                "source": "measured",
                "kmax": kmax,
                "checks": [],
            }
        elif existing["k"] != ONE_INDUCTIVE:
            raise ValueError(
                f"minimal DAG assumes [{key}] for node {node!r}, "
                f"but its {existing['source']} k is {existing['k']}"
            )


def shown_path(path: str) -> str:
    """Return a path of a benchmark tree without the tree's own leading directories.

    >>> shown_path("rvf/src/ibex/rtl/ibex_core.sv"), shown_path("rvf/harness/wrapper.sv")
    ('ibex/rtl/ibex_core.sv', 'harness/wrapper.sv')
    """
    prefix = next((p for p in SHOWN_PREFIXES if path.startswith(p)), "")

    return path[len(prefix) :]


def read_design(data_dir: Path, instance_id: str) -> list[Json] | None:
    """Return the design files in the cone of influence of an instance's target, or None.

    Each file is ``{path, text, cone, property}``: its path without the tree's leading
    directories, its text, and the line ranges ``[first, last]`` in the cone and of the target
    property. Files declaring the property come first, the rest by path.

    Raises ``FileNotFoundError`` when a file named by ``design/<instance>.json`` was not copied.
    """
    document = read_json(data_dir / DESIGN_DIR / f"{instance_id}.json")
    if document is None:
        return None
    files = [
        {
            "path": shown_path(entry["path"]),
            "text": (
                data_dir / DESIGN_DIR / DESIGN_FILES_DIR / entry["path"]
            ).read_text(encoding="utf-8"),
            "cone": entry["cone"],
            "property": entry["property"],
        }
        for entry in document["files"]
    ]

    return sorted(files, key=lambda entry: (not entry["property"], entry["path"]))


def pool_sources(data: Json) -> Json:
    """Return ``data`` with every design file text moved into ``data["sources"]``.

    A file keeps ``source``, the key of its text: a prefix of the text's SHA-256, so instances
    that share a file embed it once.
    """
    sources: dict[str, str] = {}

    def pooled(entry: Json) -> Json:
        key = hashlib.sha256(entry["text"].encode()).hexdigest()[:SOURCE_KEY_CHARS]
        sources[key] = entry["text"]
        return {**{k: v for k, v in entry.items() if k != "text"}, "source": key}

    tasks = [
        {
            **task,
            "instances": [
                {**instance, "design": [pooled(entry) for entry in instance["design"]]}
                if "design" in instance
                else instance
                for instance in task["instances"]
            ],
        }
        for task in data["tasks"]
    ]

    return {**data, "tasks": tasks, "sources": sources}


def encode_k(k: Any) -> Any:
    """Return ``k`` in embeddable form: integers above 2^53 become decimal strings.

    JavaScript reads JSON numbers as doubles, so only integers up to
    ``MAX_SAFE_INTEGER`` stay numbers. ``None`` and ``"inf"`` pass through.
    """
    if isinstance(k, int) and not isinstance(k, bool) and k > MAX_SAFE_INTEGER:
        return str(k)
    return k


def encode_table(table: dict[str, dict[str, Json]]) -> dict[str, dict[str, Json]]:
    """Return the non-empty part of ``table`` with every k passed through ``encode_k``."""
    return {
        node: {key: {**cell, "k": encode_k(cell["k"])} for key, cell in cells.items()}
        for node, cells in table.items()
        if cells
    }


def coverage(nodes: list[Json], table: dict[str, dict[str, Json]]) -> dict[str, int]:
    """Count every (node, subset of its dependencies) pair by how its k is known.

    Returns counts under ``measured`` (sweep integer k, including implied),
    ``reasoned``, ``unresolved`` (sweep k above kmax with no reasoned value),
    ``missing`` and ``total``.
    """
    counts = {key: 0 for key in COVERAGE_KEYS}
    for node in nodes:
        deps = set(node["deps"])
        known = 0
        for key, entry in table[node["id"]].items():
            if not set(key.split(",") if key else []) <= deps:
                continue
            known += 1
            if entry["source"] in ("checked", "reasoned"):
                counts["reasoned"] += 1
            elif entry["k"] is None:
                counts["unresolved"] += 1
            else:
                counts["measured"] += 1
        counts["missing"] += 2 ** len(deps) - known
    counts["total"] = sum(counts[key] for key in COVERAGE_KEYS)
    return counts


def build_instance(
    spec: Json,
    run_dir: Path,
    data_dir: Path,
    task_labels: Json,
    reasoned: list[Json],
    with_minimal: bool = True,
) -> Json:
    """Merge one manifest instance with its ledger, labels and k data.

    ``with_minimal`` also merges the instance's minimized DAG, when one exists.
    The task's ``outline`` (proof steps) and ``explanations`` (node id ->
    ``asserts`` and ``why``) are attached; the instance may override both.

    Raises ``FileNotFoundError`` when the ledger is missing and ``ValueError``
    on inconsistent data (see ``merge_sweep``, ``apply_reasoned``,
    ``minimal_dag`` and ``apply_minimal``).
    """
    ledger = read_json(run_dir / spec["ledger"])
    if ledger is None:
        raise FileNotFoundError(f"ledger {run_dir / spec['ledger']} not found")
    structure_only = bool(spec.get("structure_only"))
    all_nodes = build_nodes(
        ledger["obligations"],
        spec.get("groups", {}),
        {**task_labels.get("labels", {}), **spec.get("labels", {})},
        union_groups=structure_only,
    )
    nodes, omitted = reachable_nodes(all_nodes, ledger["target"])
    node_ids = {node["id"] for node in nodes}
    explanations = {
        **task_labels.get("explanations", {}),
        **spec.get("explanations", {}),
    }
    nodes = [explained(node, explanations.get(node["id"], {})) for node in nodes]

    kind = read_json(data_dir / "kind" / f"{spec['id']}.json")
    if kind is not None and kind.get("instance", spec["id"]) != spec["id"]:
        raise ValueError(
            f"kind file for {spec['id']} declares instance {kind['instance']!r}"
        )
    kmax = kind.get("kmax", DEFAULT_KMAX) if kind else DEFAULT_KMAX
    table = merge_sweep(
        nodes, node_ids | set(omitted), kind["results"] if kind else [], kmax
    )
    apply_reasoned(
        table,
        node_ids,
        [entry for entry in reasoned if entry["instance"] == spec["id"]],
        kmax,
    )
    minimized = read_minimized(data_dir, spec["id"]) if with_minimal else None
    minimal = minimal_dag(minimized, node_ids) if minimized else None
    if minimal and minimal["scope"] != TIMED_SCOPE:
        apply_minimal(table, minimal.get("supports", {}), kmax)

    instance: Json = {
        "id": spec["id"],
        "label": spec["label"],
        "target": ledger["target"],
        "nodes": nodes,
        "omitted": omitted,
        "kmax": kmax,
        "k": encode_table(table),
        "coverage": coverage(nodes, table),
    }
    if "env" in spec:
        instance["env"] = spec["env"]
    if minimal:
        instance["minimal"] = minimal
    if structure_only and not (minimal and "depths" in minimal):
        instance["structure_only"] = True
    outline = spec.get("outline") or task_labels.get("outline")
    if outline:
        instance["outline"] = outline
    design = read_design(data_dir, spec["id"])
    if design is not None:
        instance["design"] = design
    return instance


def check_reasoned_instances(task: str, reasoned: list[Json], known: set[str]) -> None:
    """Raise ``ValueError`` when a reasoned entry names an instance outside the manifest."""
    unknown = {entry["instance"] for entry in reasoned} - known
    if unknown:
        raise ValueError(
            f"reasoned/{task}.json names unknown instances {sorted(unknown)}"
        )


def build_data(
    manifest: Json,
    run_dir: Path,
    data_dir: Path,
    labels: Json,
    with_minimal: bool = True,
) -> Json:
    """Merge all manifest instances into the embedded data object.

    Returns ``{"tasks": [{"id", "title"?, "instances": [...]}]}`` with tasks in
    manifest order. ``with_minimal`` adds each instance's minimized DAG.
    """
    by_task: dict[str, list[Json]] = {}
    for spec in manifest["instances"]:
        by_task.setdefault(spec["task"], []).append(spec)
    tasks: list[Json] = []
    for task, specs in by_task.items():
        task_labels = labels.get(task, {})
        reasoned = read_json(data_dir / "reasoned" / f"{task}.json") or []
        check_reasoned_instances(task, reasoned, {spec["id"] for spec in specs})
        task_data: Json = {
            "id": task,
            "instances": [
                build_instance(
                    spec, run_dir, data_dir, task_labels, reasoned, with_minimal
                )
                for spec in specs
            ],
        }
        if task_labels.get("title"):
            task_data["title"] = task_labels["title"]
        if manifest.get("suite"):
            task_data["suite"] = manifest["suite"]
        tasks.append(task_data)
    return {"tasks": tasks}


def default_manifests() -> list[Path]:
    """Return ``instances.json`` followed by the ``instances-*.json`` files next to it."""
    others = sorted(HERE.glob("instances-*.json"), key=lambda path: path.stem)

    return [HERE / "instances.json", *others]


def build_all(
    manifests: list[Path], out_dir: Path | None, data_dir: Path | None, labels: Json
) -> tuple[Path, Json]:
    """Merge several manifests (one per run) into one data object.

    Args:
        manifests: manifest paths; their tasks appear in this order.
        out_dir: output directory, or None for the first manifest's run_dir.
        data_dir: k data of a single manifest, or None for each run's own
            ``dag-explorer-data`` (``out_dir``'s with one manifest and ``out_dir``).
        labels: task id -> labels, explanations, outline and title.

    Returns:
        The output directory and ``{"tasks": [...], "sources": {...}}`` (``pool_sources``).

    Raises:
        FileNotFoundError: a manifest, run directory or ledger is missing.
        ValueError: inconsistent data, a task or instance id used twice, or
            ``data_dir`` given with several manifests.
    """
    if data_dir is not None and len(manifests) > 1:
        raise ValueError("--data-dir needs a single manifest")
    tasks: list[Json] = []
    first_run: Path | None = None
    for path in manifests:
        manifest = read_json(path)
        if manifest is None:
            raise FileNotFoundError(f"manifest {path} not found")
        run_dir = resolve_run_dir(manifest["run_dir"], path)
        first_run = first_run or run_dir
        single_out = out_dir if len(manifests) == 1 else None
        run_data = data_dir or (single_out or run_dir) / DATA_DIR_NAME
        tasks.extend(build_data(manifest, run_dir, run_data, labels)["tasks"])
    task_ids = [task["id"] for task in tasks]
    instance_ids = [instance["id"] for task in tasks for instance in task["instances"]]
    for kind, ids in (("task", task_ids), ("instance", instance_ids)):
        repeated = sorted({name for name in ids if ids.count(name) > 1})
        if repeated:
            raise ValueError(f"{kind} ids used more than once: {repeated}")
    assert first_run is not None

    return out_dir or first_run, pool_sources({"tasks": tasks})


def coverage_report(data: Json) -> str:
    """Format one coverage line per instance plus a total line."""
    lines = []
    totals = {key: 0 for key in (*COVERAGE_KEYS, "total")}
    for task in data["tasks"]:
        for instance in task["instances"]:
            counts = instance["coverage"]
            totals = {key: totals[key] + counts[key] for key in totals}
            lines.append(format_coverage(instance["id"], counts))
    lines.append(format_coverage("TOTAL", totals))
    return "\n".join(lines)


def format_coverage(name: str, counts: dict[str, int]) -> str:
    """Format one coverage line."""
    return (
        f"{name:<22} measured {counts['measured']:>4}  reasoned {counts['reasoned']:>4}  "
        f"unresolved {counts['unresolved']:>4}  missing {counts['missing']:>4}  (of {counts['total']})"
    )


def script_safe_json(data: Json) -> str:
    """Serialise ``data`` for a ``<script type="application/json">`` block."""
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    for char, escape in (
        ("<", "\\u003c"),
        (">", "\\u003e"),
        ("&", "\\u0026"),
        (" ", "\\u2028"),
        (" ", "\\u2029"),
    ):
        text = text.replace(char, escape)
    return text


def search_layouts(tasks: list[Json], cache: Path, script: Path) -> Json:
    """Layering and row order of every drawing, from ``layout_search.js``.

    Args:
        tasks: the page's tasks.
        cache: the search's cache file; drawings found there are not searched again.
        script: ``layout_search.js``.

    Returns:
        ``DagLogic.layoutKey`` -> hint, or ``{}`` without Node.js (the page then
        lays out each DAG with its quicker search).

    Raises:
        RuntimeError: the search failed.
    """
    node = shutil.which("node")
    if node is None:
        print("warning: node not found; the page lays out the DAGs itself", file=sys.stderr)
        return {}
    done = subprocess.run(
        [node, str(script), str(cache)],
        input=json.dumps({"tasks": tasks}),
        capture_output=True,
        text=True,
        check=False,
    )
    sys.stderr.write(done.stderr)
    if done.returncode != 0:
        raise RuntimeError(f"layout search failed with status {done.returncode}")
    return json.loads(done.stdout)


def fill_template(template: str, logic: str, data: Json) -> str:
    """Return the Artifact page: the template with logic and data inlined."""
    if LOGIC_PLACEHOLDER not in template or DATA_PLACEHOLDER not in template:
        raise ValueError("template lacks the logic or data placeholder")
    return template.replace(LOGIC_PLACEHOLDER, logic).replace(
        DATA_PLACEHOLDER, script_safe_json(data)
    )


def standalone_page(artifact: str) -> str:
    """Wrap the Artifact page (title, meta, style, body content) into a full document."""
    head_end = artifact.index(HEAD_END) + len(HEAD_END)
    return f"{STANDALONE_HEAD}{artifact[:head_end]}\n</head>\n<body>\n{artifact[head_end:].strip()}\n</body>\n</html>\n"


def parse_args(argv: list[str]) -> argparse.Namespace:
    """Parse the command line."""
    parser = argparse.ArgumentParser(description="Build the proof-DAG explorer pages.")
    parser.add_argument(
        "--manifest",
        type=Path,
        nargs="+",
        default=None,
        help="one manifest per run; default: instances.json, then instances-*.json",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="default: the first manifest's run_dir",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="input data (kind/, reasoned/, minimized/) of a single manifest; "
        "default: each manifest's RUN/dag-explorer-data, or OUT/dag-explorer-data "
        "with --out-dir and one manifest",
    )
    parser.add_argument("--labels", type=Path, default=HERE / "labels.json")
    parser.add_argument("--template", type=Path, default=HERE / "template.html")
    parser.add_argument("--logic", type=Path, default=HERE / "dag_logic.js")
    parser.add_argument(
        "--layout-cache",
        type=Path,
        default=None,
        help=f"cache of the layout search; default: OUT/{DATA_DIR_NAME}/{LAYOUT_CACHE_NAME}",
    )
    parser.add_argument(
        "--no-layout-search",
        action="store_true",
        help="leave the layout to the page's quicker search",
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    """Build both pages and print the coverage summary. Returns the exit status."""
    args = parse_args(argv)
    paths = args.manifest or default_manifests()
    labels = read_json(args.labels) or {}
    try:
        out_dir, data = build_all(paths, args.out_dir, args.data_dir, labels)
    except (ValueError, FileNotFoundError) as error:
        print(f"build failed: {error}", file=sys.stderr)
        return 1
    if not args.no_layout_search:
        cache = args.layout_cache or out_dir / DATA_DIR_NAME / LAYOUT_CACHE_NAME
        try:
            data["layouts"] = search_layouts(data["tasks"], cache, args.logic.parent / "layout_search.js")
        except RuntimeError as error:
            print(f"build failed: {error}", file=sys.stderr)
            return 1
    artifact = fill_template(
        args.template.read_text(encoding="utf-8"),
        args.logic.read_text(encoding="utf-8"),
        data,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    artifact_dir = out_dir / DATA_DIR_NAME
    artifact_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / STANDALONE_NAME).write_text(standalone_page(artifact), encoding="utf-8")
    (artifact_dir / ARTIFACT_NAME).write_text(artifact, encoding="utf-8")
    print(coverage_report(data))
    print(f"wrote {out_dir / STANDALONE_NAME}\nwrote {artifact_dir / ARTIFACT_NAME}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
