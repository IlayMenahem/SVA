#!/usr/bin/env python3.12
"""Generate the unbounded JasperGold harness of riscv-formal for one core.

Usage:
    python3.12 gen_harness.py --core ibex --rvf-src <riscv-formal checkout> --out <dir>

The stock ``checks/genchecks.py`` runs on a temporary copy of the checkout with
``cores/<core>/checks.cfg`` from this directory. Each generated ``.sby`` becomes
``<out>/instances/<name>/`` with ``defines.sv``, the top file ``<name>.sv`` (genchecks' top
followed by includes of the wrapper and core), any other ``[file ...]`` section, and
``setup.tcl``. Hand-written testbenches of the core (imem, dmem, complete) are added the same
way. ``<out>`` also receives ``common.tcl`` and every file of ``cores/<core>/`` except
``checks.cfg``, plus ``instances.json``.

Instances whose property group is not applicable to the core
(``data/riscv-formal-hard-checks.md``) are left out. Nothing here talks to Jasper.

Raises:
    SystemExit: unknown core, a check without a property group, or a source patch that no
    longer applies to the checkout.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent

MULDIV_GROUP = 1
CSR_GROUP = 6
BUS_GROUP = 8
COMPLETE_ILL_GROUP = 9
INSN_BASE_GROUP = 10
INSN_COMPRESSED_GROUP = 11
INSN_BITMANIP_GROUP = 12
FAULT_GROUP = 15
CSR_ILL_CONST_GROUP = 16
IMEM_DMEM_GROUP = 17
BUS_IO_GROUP = 18

GROUP_BY_CHECK: dict[str, int] = {
    "liveness": 2,
    "reg": 3,
    "causal": 4,
    "causal_mem": 4,
    "causal_io": 4,
    "pc_fwd": 5,
    "pc_bwd": 5,
    "unique": 7,
    "bus_imem": BUS_GROUP,
    "bus_dmem": BUS_GROUP,
    "bus_imem_fault": BUS_GROUP,
    "bus_dmem_fault": BUS_GROUP,
    "complete": COMPLETE_ILL_GROUP,
    "ill": COMPLETE_ILL_GROUP,
    "hang": 13,
    "cover": 14,
    "fault": FAULT_GROUP,
    "imem": IMEM_DMEM_GROUP,
    "dmem": IMEM_DMEM_GROUP,
}

GROUP_BY_PREFIX: tuple[tuple[str, int], ...] = (
    ("csrw_", CSR_GROUP),
    ("csrc_any_", CSR_GROUP),
    ("csrc_hpm_", CSR_GROUP),
    ("csrc_inc_", CSR_GROUP),
    ("csrc_zero_", CSR_GROUP),
    ("csrc_upcnt_", CSR_GROUP),
    ("csr_ill_", CSR_ILL_CONST_GROUP),
    ("csrc_const_", CSR_ILL_CONST_GROUP),
    ("bus_dmem_io_", BUS_IO_GROUP),
)

# Jasper's parser rejects two stock checker files; the patched copy in the instance directory
# shadows the stock file (semantics unchanged).
CHECKER_PATCHES: dict[str, tuple[tuple[str, str], ...]] = {
    "rvfi_hang_check.sv": (
        (
            "rvfi_insn[(channel_idx+1)*`RISCV_FORMAL_ILEN-1 : channel_idx*`RISCV_FORMAL_ILEN]",
            "rvfi_insn[channel_idx*`RISCV_FORMAL_ILEN +: `RISCV_FORMAL_ILEN]",
        ),
    ),
    "rvfi_fault_check.sv": (("\t\t\t\telse begin end\n", ""),),
}

# Unbounded property for checks whose stock assertion is only meaningful with a bounded
# `check` cycle (a free `check` right after reset trivially falsifies it).
LIVE_ASSERTS: dict[str, tuple[tuple[str, str], ...]] = {
    "liveness": (
        (
            "live_next_insn",
            (
                "@(posedge clock) disable iff (checker_inst.reset) "
                "trig |-> s_eventually checker_inst.found_next_insn"
            ),
        ),
    ),
    "hang": (
        (
            "live_retire",
            (
                "@(posedge clock) disable iff (checker_inst.reset) "
                "1'b1 |-> s_eventually checker_inst.okay"
            ),
        ),
    ),
}

# Extra premises (premises.sv) per check: the stock checkers assume a single check cycle after
# the trigger, and a proof of the unbounded form also needs the order or counter not to wrap.
PREMISES: dict[str, tuple[str, ...]] = {
    "unique": ("check_after_trig", "order_nowrap"),
    "csrc_any": ("check_once", "csr_no_trap"),
    "csrc_zero": ("check_once",),
    "csrc_inc": ("check_once", "csr_no_trap", "csr_monotonic", "counter_nowrap"),
    "csrc_upcnt": ("check_once", "csr_no_trap", "counter_nowrap", "counter_enabled"),
}

PREMISE_BINDS: dict[str, str] = {
    "check_once": (
        "bind rvfi_testbench rvf_check_once rvf_p_check_once "
        "(.clock(clock), .reset(checker_inst.reset), .check(check));"
    ),
    "check_after_trig": (
        "bind rvfi_testbench rvf_check_after_trig rvf_p_check_after_trig "
        "(.clock(clock), .reset(checker_inst.reset), .check(check), .trig(trig));"
    ),
    "order_nowrap": (
        "bind rvfi_testbench rvf_order_nowrap rvf_p_order_nowrap "
        "(.clock(clock), .order(rvfi_order[63:0]));"
    ),
    "csr_monotonic": (
        "bind rvfi_testbench rvf_csr_monotonic #(.WIDTH(`RISCV_FORMAL_XLEN)) rvf_p_csr_monotonic "
        "(.clock(clock), .reset(checker_inst.reset), "
        ".write(checker_inst.csr_write_valid && checker_inst.csr_insn_under_test), "
        ".wdata(checker_inst.csr_insn_wdata), .rdata(checker_inst.csr_insn_rdata));"
    ),
    "csr_no_trap": (
        "bind rvfi_testbench rvf_csr_no_trap rvf_p_csr_no_trap "
        "(.clock(clock), .reset(checker_inst.reset), "
        ".csr_insn(checker_inst.csr_insn_valid && checker_inst.csr_insn_under_test), "
        ".trap(rvfi_trap[0]));"
    ),
    "counter_enabled": (
        "bind rvfi_testbench rvf_assume_condition rvf_p_counter_enabled "
        "(.clock(clock), .condition({enabled}));"
    ),
    "counter_nowrap": (
        "bind rvfi_testbench rvf_counter_nowrap #(.WIDTH(`RISCV_FORMAL_XLEN)) rvf_p_counter_nowrap "
        "(.clock(clock), .counter({counter}));"
    ),
}

CSRC_NAME = re.compile(r"^csrc_[a-z]+_(\w+?)_ch\d+$")

RAND_CONST = re.compile(r"`rvformal_rand_const_reg\s*(?:\[[^\]]*\])?\s*(\w+)\s*;")
SECTION = re.compile(r"^\[(.*)\]$")
FILE_SECTION = re.compile(r"file (.+)$")
INCLUDE = re.compile(r'`include "([^"]+)"')
CHANNEL_SUFFIX = re.compile(r"_ch\d+$")
ISA_FILE = re.compile(r"isa_rv(32|64)(\w*)\.txt$")

SETUP_TCL = """# generated by gen_harness.py: analyze, elaborate, clock, reset, rigid (no prove)
set rvf_core {core}
set rvf_inst {name}
set rvf_group {group}
set rvf_top {top}
set rvf_clock {clock}
set rvf_reset {reset}
set rvf_rigid {{{rigid}}}
set rvf_target_kind {kind}
set rvf_live {{{live}}}
set rvf_home $::env(RVF_HARNESS)
source $rvf_home/common.tcl
"""

TESTBENCH_DEFINES = (
    "`define RISCV_FORMAL\n`define RISCV_FORMAL_NRET 1\n`define RISCV_FORMAL_XLEN 32\n"
    "`define RISCV_FORMAL_ILEN 32\n`define RISCV_FORMAL_ALIGNED_MEM\n"
)

PICORV32_TESTBENCH_PATCHES: tuple[tuple[str, str], ...] = (
    ("\tinput clk,\n", "\tinput clk,\n\tinput reset,\n"),
    ("\treg resetn = 0;\n", "\twire resetn = !reset;\n"),
    ("\talways @(posedge clk)\n\t\tresetn <= 1;\n", ""),
)


@dataclass(frozen=True)
class Testbench:
    """A core's hand-written testbench (not produced by genchecks).

    Attributes:
        name: instance name, also the check name used for its group.
        source: testbench path relative to the riscv-formal checkout.
        includes: files included after defines.sv, in order; the testbench is written as
            ``<name>_tb.sv`` and must appear here under that name.
        defines: contents of defines.sv before the final include of rvfi_macros.vh.
        clock: clock input of the testbench.
        patches: (old, new) replacements applied to the testbench; each must match.
    """

    name: str
    source: str
    includes: tuple[str, ...]
    defines: str
    clock: str
    patches: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class CoreSpec:
    """How the generic harness is specialised to one core.

    Attributes:
        name: directory name under ``cores/`` here and in the riscv-formal checkout.
        unit_includes: files included at the end of every genchecks top file (wrapper, core).
        excluded_groups: property groups not applicable to the core.
        testbenches: hand-written testbench instances.
        counters: low XLEN bits of each counter CSR under test, as an expression in the scope of
            rvfi_testbench (for the counter_nowrap premise).
        counter_enables: per counter CSR, an expression that is true while the counter is not
            inhibited (counter_enabled premise; omitted for cores without mcountinhibit).
    """

    name: str
    unit_includes: tuple[str, ...]
    excluded_groups: frozenset[int]
    testbenches: tuple[Testbench, ...]
    counters: dict[str, str]
    counter_enables: dict[str, str]


@dataclass(frozen=True)
class Instance:
    """One generated harness instance, as recorded in instances.json."""

    name: str
    group: int
    checker: str
    rigid: tuple[str, ...]
    target_kind: str
    live: tuple[tuple[str, str], ...]
    top: str
    clock: str
    premises: tuple[str, ...]


@dataclass(frozen=True)
class InsnClasses:
    """Instruction names (without the ``insn_`` prefix) per extension class."""

    muldiv: frozenset[str]
    bitmanip: frozenset[str]


def picorv32_testbench(name: str, source: str, includes: tuple[str, ...]) -> Testbench:
    """A PicoRV32 testbench whose reset becomes an input (Jasper ignores initial values)."""
    complete_ports = (
        ("\tinput  [31:0] mem_rdata,\n\n);", "\tinput  [31:0] mem_rdata\n);"),
    )
    trailing_comma_fix = complete_ports if name == "complete" else ()
    return Testbench(
        name=name,
        source=source,
        includes=includes,
        defines=TESTBENCH_DEFINES
        + "`define RISCV_FORMAL_COMPRESSED\n`define DEBUGNETS\n",
        clock="clk",
        patches=PICORV32_TESTBENCH_PATCHES + trailing_comma_fix,
    )


CORES: dict[str, CoreSpec] = {
    "nerv": CoreSpec(
        name="nerv",
        unit_includes=("wrapper.sv", "nerv.sv"),
        excluded_groups=frozenset({MULDIV_GROUP, INSN_COMPRESSED_GROUP}),
        counters={
            csr: f"wrapper.uut.csr_{csr}_value"
            for csr in ("mcycle", "minstret", "mhpmcounter5")
        },
        counter_enables={},
        testbenches=(
            Testbench(
                name="imem",
                source="cores/nerv/imemcheck.sv",
                includes=("rvfi_imem_check.sv", "imem_tb.sv", "nerv.sv"),
                defines=TESTBENCH_DEFINES
                + "`define NERV_RVFI\n`define NERV_FAIRNESS\n",
                clock="clock",
                patches=(
                    (
                        "module testbench (\n\tinput         clock,\n",
                        "module testbench (\n\tinput         clock,\n\tinput         reset,\n",
                    ),
                    (
                        "\treg reset = 1;\n\talways @(posedge clock)\n\t\treset <= 0;\n",
                        "",
                    ),
                ),
            ),
        ),
    ),
    "ibex": CoreSpec(
        name="ibex",
        unit_includes=("wrapper.sv",),
        excluded_groups=frozenset({INSN_BITMANIP_GROUP}),
        testbenches=(),
        counters={
            csr: f"wrapper.uut.u_ibex_core.cs_registers_i.mhpmcounter[{index}][31:0]"
            for csr, index in (("mcycle", 0), ("minstret", 2), ("mhpmcounter3", 3))
        },
        counter_enables={
            csr: f"!wrapper.uut.u_ibex_core.cs_registers_i.mcountinhibit[{index}]"
            for csr, index in (("mcycle", 0), ("minstret", 2), ("mhpmcounter3", 3))
        },
    ),
    "picorv32": CoreSpec(
        name="picorv32",
        unit_includes=("wrapper.sv", "picorv32.v"),
        excluded_groups=frozenset(
            {
                CSR_GROUP,
                CSR_ILL_CONST_GROUP,
                BUS_GROUP,
                BUS_IO_GROUP,
                INSN_BITMANIP_GROUP,
                FAULT_GROUP,
            }
        ),
        testbenches=(
            picorv32_testbench(
                "imem",
                "cores/picorv32/imemcheck.sv",
                ("rvfi_imem_check.sv", "imem_tb.sv", "picorv32.v"),
            ),
            picorv32_testbench(
                "dmem",
                "cores/picorv32/dmemcheck.sv",
                ("rvfi_dmem_check.sv", "dmem_tb.sv", "picorv32.v"),
            ),
            picorv32_testbench(
                "complete",
                "cores/picorv32/complete.sv",
                ("@isa_rv32ic", "complete_tb.sv", "picorv32.v"),
            ),
        ),
        counters={},
        counter_enables={},
    ),
}


def isa_insns(rvf_src: Path, pattern: str) -> frozenset[str]:
    """Union of the instruction lists ``insns/isa_<pattern>.txt`` of the checkout."""
    files = sorted((rvf_src / "insns").glob(f"isa_{pattern}.txt"))
    return frozenset(
        line.strip() for f in files for line in f.read_text().splitlines() if line
    )


def load_insn_classes(rvf_src: Path) -> InsnClasses:
    """Classify instructions by the ISA lists of the checkout.

    M instructions are those of rv32im/rv64im not in rv32i/rv64i; bitmanip instructions those
    of any rv32iZ*/rv64iZ* and rv32ib/rv64ib list not in rv32i/rv64i.
    """
    base = isa_insns(rvf_src, "rv32i") | isa_insns(rvf_src, "rv64i")
    muldiv = isa_insns(rvf_src, "rv32im") | isa_insns(rvf_src, "rv64im")
    bitmanip = (
        isa_insns(rvf_src, "rv32iZ*")
        | isa_insns(rvf_src, "rv64iZ*")
        | isa_insns(rvf_src, "rv32ib")
        | isa_insns(rvf_src, "rv64ib")
    )
    return InsnClasses(muldiv=muldiv - base, bitmanip=bitmanip - base)


def group_of(name: str, classes: InsnClasses) -> int:
    """Property group number (data/riscv-formal-hard-checks.md) of an instance name.

    Example: ``group_of("insn_mulh_ch0", classes) == 1``.
    """
    base = CHANNEL_SUFFIX.sub("", name)
    if base.startswith("insn_"):
        insn = base.removeprefix("insn_")
        if insn.startswith("c_"):
            return INSN_COMPRESSED_GROUP
        if insn in classes.muldiv:
            return MULDIV_GROUP
        if insn in classes.bitmanip:
            return INSN_BITMANIP_GROUP
        return INSN_BASE_GROUP
    if base in GROUP_BY_CHECK:
        return GROUP_BY_CHECK[base]
    for prefix, group in GROUP_BY_PREFIX:
        if base.startswith(prefix):
            return group
    raise SystemExit(f"no property group for {name}")


def sby_sections(text: str) -> dict[str, str]:
    """Sections of an .sby file, keyed by the text inside the brackets."""
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        match = SECTION.match(line)
        if match:
            current = sections.setdefault(match.group(1), [])
        elif current is not None:
            current.append(line)

    return {key: "\n".join(lines).strip("\n") + "\n" for key, lines in sections.items()}


def patched(text: str, patches: tuple[tuple[str, str], ...], what: str) -> str:
    """Apply (old, new) replacements; every old string must occur in the text."""
    for old, new in patches:
        if old not in text:
            raise SystemExit(f"patch for {what} does not apply: {old!r}")
        text = text.replace(old, new)

    return text


def includes_text(files: tuple[str, ...]) -> str:
    """One `include line per file."""
    return "".join(f'`include "{f}"\n' for f in files)


def rigid_signals(checker_text: str) -> tuple[str, ...]:
    """Hierarchical names of the checker's anyconst registers."""
    return tuple(f"checker_inst.{reg}" for reg in RAND_CONST.findall(checker_text))


def run_genchecks(rvf_src: Path, core: str, work: Path) -> list[Path]:
    """Run the stock genchecks.py on a copy of the checkout; return the generated .sby files."""
    checkout = work / "riscv-formal"
    shutil.copytree(rvf_src, checkout, ignore=shutil.ignore_patterns(".git"))
    core_dir = checkout / "cores" / core
    core_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(HERE / "cores" / core / "checks.cfg", core_dir / "checks.cfg")
    subprocess.run(
        [sys.executable, str(checkout / "checks" / "genchecks.py")],
        cwd=core_dir,
        check=True,
        stdout=subprocess.DEVNULL,
    )

    return sorted((core_dir / "checks").glob("*.sby"))


def premise_binds(name: str, spec: CoreSpec) -> tuple[tuple[str, ...], str]:
    """The premises of an instance and the SystemVerilog that binds them (empty if none).

    Raises:
        SystemExit: a counter premise for a CSR without a counter expression in the core spec.
    """
    base = CHANNEL_SUFFIX.sub("", name)
    premises = next(
        (
            p
            for check, p in PREMISES.items()
            if base == check or base.startswith(f"{check}_")
        ),
        (),
    )
    if not premises:
        return (), ""
    csr_match = CSRC_NAME.match(name)
    csr = csr_match.group(1) if csr_match else ""
    if "counter_nowrap" in premises and csr not in spec.counters:
        raise SystemExit(f"{spec.name}: no counter expression for {csr} ({name})")
    if csr not in spec.counter_enables:
        premises = tuple(p for p in premises if p != "counter_enabled")
    binds = [
        PREMISE_BINDS[p]
        .replace("{counter}", spec.counters.get(csr, ""))
        .replace("{enabled}", spec.counter_enables.get(csr, ""))
        for p in premises
    ]

    return premises, includes_text(("premises.sv",)) + "\n".join(binds) + "\n"


def write_setup(directory: Path, core: str, instance: Instance) -> None:
    """Write the instance's setup.tcl."""
    live = " ".join(f"{{{name}}} {{{expr}}}" for name, expr in instance.live)
    directory.joinpath("setup.tcl").write_text(
        SETUP_TCL.format(
            core=core,
            name=instance.name,
            group=instance.group,
            top=instance.top,
            clock=instance.clock,
            reset="reset",
            rigid=" ".join(instance.rigid),
            kind=instance.target_kind,
            live=live,
        )
    )


def genchecks_instance(
    sby: Path, spec: CoreSpec, rvf_src: Path, classes: InsnClasses, inst_root: Path
) -> Instance | None:
    """Translate one generated .sby into an instance directory, or None if not applicable."""
    name = sby.stem
    group = group_of(name, classes)
    if group in spec.excluded_groups:
        return None

    sections = sby_sections(sby.read_text())
    directory = inst_root / name
    directory.mkdir(parents=True)
    files = {
        match.group(1): body
        for key, body in sections.items()
        if (match := FILE_SECTION.match(key))
    }
    top_text = files.pop(f"{name}.sv")
    for file_name, body in files.items():
        directory.joinpath(file_name).write_text(body)
    premises, binds = premise_binds(name, spec)
    directory.joinpath(f"{name}.sv").write_text(
        top_text + includes_text(spec.unit_includes) + binds
    )

    checker = next(i for i in INCLUDE.findall(top_text) if i.endswith("_check.sv"))
    checker_text = (rvf_src / "checks" / checker).read_text()
    if checker in CHECKER_PATCHES:
        patched_text = patched(checker_text, CHECKER_PATCHES[checker], checker)
        directory.joinpath(checker).write_text(patched_text)

    live = LIVE_ASSERTS.get(CHANNEL_SUFFIX.sub("", name), ())
    is_cover = sections["options"].startswith("mode cover") or name == "cover"
    instance = Instance(
        name=name,
        group=group,
        checker=checker,
        rigid=rigid_signals(checker_text),
        target_kind="cover" if is_cover and not live else "assert",
        live=live,
        top="rvfi_testbench",
        clock="clock",
        premises=premises,
    )
    write_setup(directory, spec.name, instance)

    return instance


def expand_includes(includes: tuple[str, ...], rvf_src: Path) -> tuple[str, ...]:
    """Expand ``@isa_<name>`` into the ISA model and every instruction model it uses."""
    expanded: list[str] = []
    for include in includes:
        if include.startswith("@"):
            isa = include.removeprefix("@")
            insns = (rvf_src / "insns" / f"{isa}.txt").read_text().split()
            expanded += [f"insn_{insn}.v" for insn in insns] + [f"{isa}.v"]
        else:
            expanded.append(include)

    return tuple(expanded)


def testbench_instance(
    bench: Testbench, spec: CoreSpec, rvf_src: Path, inst_root: Path
) -> Instance | None:
    """Write a hand-written testbench instance, or None if its group is not applicable."""
    group = GROUP_BY_CHECK[bench.name]
    if group in spec.excluded_groups:
        return None

    directory = inst_root / bench.name
    directory.mkdir(parents=True)
    text = patched((rvf_src / bench.source).read_text(), bench.patches, bench.source)
    directory.joinpath(f"{bench.name}_tb.sv").write_text(text)
    directory.joinpath("defines.sv").write_text(
        bench.defines + '`include "rvfi_macros.vh"\n'
    )
    includes = ("defines.sv", *expand_includes(bench.includes, rvf_src))
    directory.joinpath(f"{bench.name}.sv").write_text(includes_text(includes))

    checker = next((i for i in bench.includes if i.endswith("_check.sv")), "")
    checker_text = (rvf_src / "checks" / checker).read_text() if checker else ""
    instance = Instance(
        name=bench.name,
        group=group,
        checker=checker,
        rigid=rigid_signals(checker_text),
        target_kind="assert",
        live=(),
        top="testbench",
        clock=bench.clock,
        premises=(),
    )
    write_setup(directory, spec.name, instance)

    return instance


def copy_core_files(core: str, out: Path) -> None:
    """Copy common.tcl, premises.sv and the core's files (except checks.cfg) into the harness root."""
    for shared in ("common.tcl", "premises.sv"):
        shutil.copy(HERE / shared, out / shared)
    for source in (HERE / "cores" / core).iterdir():
        if source.name != "checks.cfg":
            shutil.copy(source, out / source.name)


def generate(core: str, rvf_src: Path, out: Path) -> list[Instance]:
    """Regenerate ``out`` for one core; return the instances written."""
    if core not in CORES:
        raise SystemExit(f"unknown core {core}; known: {', '.join(CORES)}")

    spec = CORES[core]
    classes = load_insn_classes(rvf_src)
    if out.exists():
        shutil.rmtree(out)
    inst_root = out / "instances"
    inst_root.mkdir(parents=True)
    copy_core_files(core, out)

    with tempfile.TemporaryDirectory() as tmp:
        sbys = run_genchecks(rvf_src, core, Path(tmp))
        generated = [
            genchecks_instance(s, spec, rvf_src, classes, inst_root) for s in sbys
        ]
    benches = [
        testbench_instance(b, spec, rvf_src, inst_root) for b in spec.testbenches
    ]
    instances = [i for i in generated + benches if i is not None]

    index = {
        i.name: {
            "group": i.group,
            "checker": i.checker,
            "rigid": list(i.rigid),
            "target_kind": i.target_kind,
            "live": [name for name, _ in i.live],
            "top": i.top,
            "premises": list(i.premises),
        }
        for i in instances
    }
    out.joinpath("instances.json").write_text(
        json.dumps(index, indent=1, sort_keys=True) + "\n"
    )

    return instances


def main() -> None:
    """Parse the command line and generate one core's harness."""
    parser = argparse.ArgumentParser(
        description="Generate one core's riscv-formal Jasper harness"
    )
    parser.add_argument("--core", required=True, choices=sorted(CORES))
    parser.add_argument(
        "--rvf-src", required=True, type=Path, help="riscv-formal checkout"
    )
    parser.add_argument(
        "--out", required=True, type=Path, help="harness directory to (re)write"
    )
    args = parser.parse_args()

    instances = generate(args.core, args.rvf_src.resolve(), args.out)
    groups = sorted({i.group for i in instances})
    print(f"{args.core}: {len(instances)} instances, groups {groups}")


if __name__ == "__main__":
    main()
