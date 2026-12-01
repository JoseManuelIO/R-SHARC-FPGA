#!/usr/bin/env python3
"""Run CartPole on CVA6 + Ara and collect region counters."""
import argparse
import csv
from fractions import Fraction
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace

sys.dont_write_bytecode = True
from run_closed_loop import (checked_capture, decode_cartpole, execute_pair, python_environment,
                             require, sha, write_json)

ROOT = Path(__file__).resolve().parents[1]
REFERENCE_STEPS = 2
RAM_BASE = 0x80000000
PRELOAD_SIZE = 0x200000
HEAP_END = 0x80FC0000
RAM_END = 0x81000000
SCHEMA = 4
EVENT_IDS = ("1", "2", "10", "14", "15", "22")
REGIONS = ("lsq", "h12", "dot_scalar", "axpy_scalar", "model_jac",
           "dot_rvv", "axpy_rvv", "colblock")
DETAIL_REGIONS = REGIONS + ("colblock_accum", "colblock_update")
PROFILE_PREFIX = "RSHARC_ARA_PROFILE_V1 "


def load_reference(archive, steps=REFERENCE_STEPS, reference=None):
    manifest = json.loads((archive / "manifest.json").read_text())
    path = archive / "referencias/F2-x86/capture.json"
    require(sha(path) == manifest["archivos_sha256"][str(path.relative_to(archive))],
            "Archived reference hash mismatch")
    for src in ("src/dynamics/cartpole.py", "src/dynamics/base.py", "src/cartpole/config.json"):
        reference_source = archive / "planta" / Path(src).name
        require(sha(ROOT / src) == sha(reference_source),
                f"Plant source differs from x86 reference: {src}")
    rules = manifest["cartpole"]["umbrales"]
    archived = decode_cartpole(path, REFERENCE_STEPS)
    if reference is not None:
        rows = checked_capture(reference, steps, "cartpole")
        require(compare_rows(rows[:REFERENCE_STEPS], archived, rules)["status"] == "PASS",
                "Extended reference disagrees with the archived first two steps")
        return reference.resolve(), rows, rules
    require(steps == REFERENCE_STEPS, "More than two fixed-calendar steps require --reference from a current x86 run")
    return path, archived, rules


def variant_settings(variant, colblock=None):
    rvv = variant not in ("baseline", "scalar-unroll")
    unroll = variant in ("unroll", "scalar-unroll")
    colblock = int(rvv) if colblock is None else colblock
    require(colblock in (0, 1) and (not colblock or rvv), "COLBLOCK requires RVV")
    name = f"rvv-{variant}" if rvv else variant
    if rvv and not colblock:
        name += "-no-colblock"
    return rvv, int(unroll), colblock, name


def compare_rows(rows, reference, rules):
    maxima = dict.fromkeys(rules["max_abs"], 0.0)
    failures = []
    for actual, expected in zip(rows, reference, strict=True):
        for field in rules["identicos"]:
            if actual[field] != expected[field]:
                failures.append(dict(k=actual["k"], field=field,
                                     actual=actual[field], expected=expected[field]))
        for field, limit in rules["max_abs"].items():
            got, want = actual[field], expected[field]
            if got is None or want is None:
                if got != want:
                    failures.append(dict(k=actual["k"], field=field, actual=got, expected=want))
                continue
            if isinstance(want, list):
                error = max(abs(a - b) for a, b in zip(got, want, strict=True))
            else:
                error = abs(got - want)
            maxima[field] = max(maxima[field], error)
            if error > limit:
                failures.append(dict(k=actual["k"], field=field, error=error, limit=limit))
    return dict(status="FAIL" if failures else "PASS", max_abs=maxima,
                limits=rules["max_abs"], exact_fields=rules["identicos"], failures=failures)


def check_elf(elf, prefix, variant, memory64, steps, profile="none", colblock=None):
    record = (elf.parent / "build-manifest.txt").read_text()
    rvv, unroll, colblock, _ = variant_settings(variant, colblock)
    build_variant = f"rvv-{variant}" if rvv else variant
    settings = dict(line.split("=", 1) for line in record.splitlines() if "=" in line)
    required = dict(variant=build_variant, SLSQP_UNROLL=str(unroll), steps=str(steps),
                    CARTPOLE_RVV=str(int(rvv)), CARTPOLE_COLBLOCK=str(colblock),
                    CARTPOLE_MEMORY64=str(memory64), profile_regions="off" if profile == "min" else "rvv",
                    region_schema=str(SCHEMA if profile == "none" else 5), profile_group="A")
    if profile != "none":
        required.update(ara_profile=profile, boundary="ara-34bd3bc-vlenb-fence")
    require(all(settings.get(key) == value for key, value in required.items()),
            "ELF build options do not match the requested variant")
    digest = sha(elf)
    require(any(line.split() == [digest, str(elf)] for line in record.splitlines()),
            "ELF hash differs from the compilation manifest")
    headers = subprocess.check_output([f"{prefix}-readelf", "-hAlW", elf], text=True)
    arch = re.search(r'Tag_RISCV_arch: "(rv64[^"]+)"', headers)
    require(arch and "double-float ABI" in headers, "Expected RV64 with LP64D")
    if rvv:
        require(re.search(r"_v1p0(?:_|$)", arch[1]), "Expected RVV 1.0")
    else:
        require(not re.search(r"_(?:v\d|zve|zvl)", arch[1]), "Expected a scalar baseline ELF")
    entry = re.search(r"Entry point address:\s*(0x[0-9a-f]+)", headers)
    require(entry and int(entry[1], 16) == RAM_BASE, "Unexpected ELF entry address")
    symtab = subprocess.check_output([f"{prefix}-nm", "-S", elf], text=True)

    def symbol(name):
        match = re.search(rf"^([0-9a-f]+)(?: ([0-9a-f]+))? \w {re.escape(name)}$", symtab, re.M)
        require(match is not None, f"Missing ELF symbol {name}")
        return int(match[1], 16), int(match[2] or "0", 16)

    mailbox, mailbox_size = symbol("rsharc_cartpole_mailbox")
    bss_start, bss_end = (symbol(n)[0] for n in ("__bss_start", "__bss_end"))
    heap_start, heap_end = (symbol(n)[0] for n in ("__heap_start", "__heap_end"))
    require(mailbox_size == 256 and mailbox % 64 == 0 and
            RAM_BASE <= bss_start <= mailbox < mailbox + mailbox_size <= bss_end <= heap_start < heap_end,
            "Invalid mailbox or heap layout")
    require(heap_end == symbol("__stack_bottom")[0] == HEAP_END and
            symbol("__stack_top")[0] == RAM_END, "Invalid stack layout")
    load_ends = []
    for line in headers.splitlines():
        fields = line.split()
        if fields[:1] != ["LOAD"]:
            continue
        va, pa, filesz, memsz = (int(n, 16) for n in fields[2:6])
        require(va == pa and 0 <= filesz <= memsz and
                RAM_BASE <= pa < pa + memsz <= heap_start, "Invalid ELF load segment")
        if filesz:
            require(pa + memsz <= RAM_BASE + PRELOAD_SIZE, "ELF exceeds Ara's 2 MiB preload window")
            load_ends.append(pa + memsz)
    require(load_ends, "Missing file-backed ELF load segment")
    return dict(mailbox=hex(mailbox), heap_capacity=heap_end - heap_start,
                preload_bytes=max(load_ends) - RAM_BASE, isa=arch[1], elf_sha256=digest)


def read_profiles(log, mode="none"):
    profiles = []
    for line in log.splitlines():
        if not line.startswith(PROFILE_PREFIX):
            continue
        profile = json.loads(line[len(PROFILE_PREFIX):])
        require(profile["schema"] == (SCHEMA if mode == "none" else 5) and profile["k"] == len(profiles),
                "Invalid profile schema or step")
        regions = () if mode == "min" else DETAIL_REGIONS if mode == "detail" else REGIONS
        require(set(profile["events"]) == (set() if mode == "min" else set(EVENT_IDS)) and set(profile["regions"]) == set(regions),
                "Missing or unexpected counters")
        if mode != "none":
            require(profile.get("mode") == mode and profile["cycles"] > 0, "Invalid precision mode/cycles")
            require(profile["instret"] is None if mode == "min" else profile["instret"] > 0,
                    "Invalid instruction counter availability")
        if mode == "detail":
            r = profile["regions"]
            require(r["colblock_accum"]["calls"] == r["colblock_update"]["calls"] > 0,
                    "Missing or unequal COLBLOCK block samples")
            require(r["colblock_accum"]["cycles"] + r["colblock_update"]["cycles"] <= r["colblock"]["cycles"],
                    "COLBLOCK children exceed parent interval")
        profiles.append(profile)
    return profiles


def save_profiles(out, profiles):
    write_json(out / "counters.json", dict(schema=profiles[0]["schema"], steps=profiles))
    with (out / "counters.csv").open("w", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(("step", "region", "calls", "cycles", "instret"))
        for step in profiles:
            k = step["k"]
            writer.writerow((k, "mpc", 1, step["cycles"], step["instret"]))
            for name in step["regions"]:
                region = step["regions"][name]
                writer.writerow((k, name, region["calls"], region["cycles"], region["instret"]))


def check_runner(ara, profile="none"):
    output = ara / ("hardware/build/verilator-cartpole-rvv" if profile == "none" else
                    "hardware/build/verilator-cartpole-precision")
    if profile != "none":
        expected = "34bd3bc152421b4601a7bf3d6e8e91ffb545c99e"
        require((output / "ara-commit.txt").read_text().strip() == expected,
                "Precision runner requires the audited Ara revision")
        require(subprocess.check_output(["git", "-C", str(ara), "rev-parse", "HEAD"], text=True).strip() == expected,
                "Ara revision changed since runner build")
        subprocess.run(["git", "-C", str(ara), "diff", "--quiet", "HEAD", "--", "hardware/src", "Bender.lock"], check=True)
    runner = output / "Vara_tb_verilator"
    require(runner.is_file() and os.access(runner, os.X_OK) and shutil.which("stdbuf"),
            "Build the Ara runner with scripts/build_cartpole_ara_runner.sh")
    for line in (output / "cartpole-rvv.sha256").read_text().splitlines():
        expected, path = line.split(maxsplit=1)
        require(sha(path) == expected, f"Ara runner or source changed: {path}")
    require(PROFILE_PREFIX.encode() in runner.read_bytes(), "Missing RVV profile bridge in runner")
    return runner


def delay_summary(rows, clock_hz, period):
    states = [rows[0]["x_start"]]
    sample = 0
    missed = []
    budget = clock_hz * period
    for row in rows:
        delay = Fraction(row["cycles"], clock_hz)
        end = row["sample_end"]
        require(row["sample_start"] == sample and end > sample and
                row["missed_samples"] == end - sample - 1 and
                row["delay_s"] == float(delay) and
                row["t_apply"] == float(sample * period + delay) and
                row["t_start"] == float(sample * period) and row["t_end"] == float(end * period),
                f"Invalid delay calendar at step {row['k']}")
        if row["cycles"] > budget:
            missed.append(row["k"])
        states += [row["x_at_apply"], *(entry["x"] for entry in row["samples"])]
        sample = end
    return dict(clock_hz=clock_hz, sample_period_s=float(period),
                cycle_budget_per_sample=int(budget) if budget.denominator == 1 else float(budget),
                completed_solves=len(rows), final_plant_time_s=rows[-1]["t_end"],
                missed_samples=sum(row["missed_samples"] for row in rows),
                solves_over_budget=missed,
                min_delay_s=min(row["delay_s"] for row in rows),
                max_delay_s=max(row["delay_s"] for row in rows),
                max_abs_sampled_theta_rad=max(abs(x[1]) for x in states),
                max_abs_sampled_cart_position_m=max(abs(x[0]) for x in states),
                final_state=rows[-1]["x_end"],
                solver_error_steps=[row["k"] for row in rows if row["solver_status"] < 0],
                infeasible_steps=[row["k"] for row in rows if not row["is_feasible"]])


def run(args):
    require(args.timeout > 0 and 0 <= args.max_cycles <= 2**31 - 1, "Invalid simulation limits")
    require(1 <= args.steps <= 64, "Steps must be between 1 and 64")
    delayed = args.clock_hz is not None
    rvv, unroll, colblock, build_variant = variant_settings(args.variant, args.colblock)
    require(args.profile == "none" or not delayed,
            "Precision studies use fixed calendar; clock conversion belongs to the report")
    require(args.profile != "detail" or (args.variant == "unroll" and colblock == 1 and args.steps == 2),
            "Detailed precision profiling uses two steps with unrolled RVV and COLBLOCK")
    if delayed:
        require(args.clock_hz > 0, "Invalid target clock frequency")
    memory64 = int(rvv) if args.memory64 is None else args.memory64
    suffix = "" if memory64 else "-no-memory64"
    require(args.profile == "none" or memory64 == 1, "Precision comparison requires memory64=1")
    profile_suffix = "profiled" if args.profile == "none" else f"precision-{args.profile}"
    build = ROOT / "build" / f"ara-cartpole-{build_variant}-{profile_suffix}{suffix}"
    elf = build / "ara" / str(args.steps) / "cartpole.elf"
    layout = check_elf(elf, args.riscv_prefix, args.variant, memory64, args.steps, args.profile, colblock)
    runner = check_runner(args.ara_root.resolve(), args.profile)
    if not delayed:
        ref_path, reference, rules = load_reference(args.archive, args.steps, args.reference)
    config = json.loads((ROOT / "src/cartpole/config.json").read_text())
    period = Fraction(str(config["system_parameters"]["sample_time"]))
    require(period > 0, "Invalid sample period")
    deps = python_environment()
    env = os.environ.copy()
    lib = str(args.ara_root.resolve() / "install/llvm20/usr/lib/x86_64-linux-gnu")
    env["LD_LIBRARY_PATH"] = lib + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    env.update(MPC_MAILBOX_ADDRESS=layout["mailbox"], MPC_STEPS=str(args.steps),
               MPC_IO_TIMEOUT_MS="60000", MPC_REGION_SCHEMA=str(SCHEMA if args.profile == "none" else 5))
    if args.profile != "none":
        env["MPC_PRECISION_MODE"] = "1" if args.profile == "min" else "2"
    command = ["stdbuf", "-oL", "-eL", str(runner), "-c", str(args.max_cycles), "-l", f"ram,{elf},elf"]
    if args.preflight:
        completed = subprocess.run([runner, "-l", "list"], env=env, capture_output=True, text=True)
        memory_range = f"LMA range [{RAM_BASE:#x}, {RAM_BASE + PRELOAD_SIZE - 1:#x}]"
        require(completed.returncode in (0, 1) and "'ram' (64bits)" in completed.stdout
                and memory_range in completed.stdout,
                f"Ara did not report the expected preload range: {completed.stdout}{completed.stderr}")
        if not delayed:
            require(compare_rows(reference, reference, rules)["status"] == "PASS", "Invalid reference rules")
        print(json.dumps(dict(status="READY", variant=args.variant, rvv=rvv, colblock=colblock, slsqp_unroll=unroll,
                              memory64=memory64, profile=args.profile, layout=layout,
                              steps=args.steps, clock_hz=args.clock_hz, sample_period_s=float(period),
                              command=command, reference=None if delayed else str(ref_path),
                              python_environment=deps), indent=2))
        return

    require(args.out is not None, "--out is required for a simulation")
    out = args.out.resolve()
    plant_command = [sys.executable, "-B", str(ROOT / "scripts/run_closed_loop.py"),
                     "plant", "--controller", "cartpole", "--steps", str(args.steps), "--out", str(out)]
    manifest = dict(status="RUNNING", variant=args.variant, rvv=rvv, colblock=colblock, slsqp_unroll=unroll,
                    memory64=memory64, profile=args.profile,
                    mode="ara-verilator", steps=args.steps, max_cycles=args.max_cycles,
                    command=command, plant_command=plant_command, layout=layout,
                    runner_sha256=sha(runner), timeout_seconds=args.timeout,
                    python_environment=deps, sample_period_s=float(period),
                    instruction_trace="discarded" if args.discard_instruction_trace else "saved",
                    control_calendar="fixed sample time; previous force applied during each interval")
    if delayed:
        plant_command.extend(["--clock-hz", str(args.clock_hz)])
        manifest.update(clock_hz=args.clock_hz,
                        comparison_status="NOT_APPLICABLE",
                        control_calendar="sample when idle; hold previous force until calculateControl "
                                         "cycles / clock_hz; apply immediately; skip busy samples",
                        plant_sources_sha256={p: sha(ROOT / p) for p in
                                              ("scripts/run_closed_loop.py", "src/cartpole/config.json",
                                               "src/dynamics/cartpole.py", "src/dynamics/base.py")})
    else:
        manifest.update(reference=str(ref_path), reference_sha256=sha(ref_path))
    out.mkdir(parents=True, exist_ok=False)
    # Preserve the actual binary, flags and compiler command lines, not just paths.
    for source in (elf, elf.parent / "build-manifest.txt", build / "cartpole" / str(args.steps) / "build-config.txt",
                   build / "nlopt/compile_commands.json"):
        shutil.copy2(source, out / source.name)
    manifest["build_manifest_sha256"] = sha(out / "build-manifest.txt")
    manifest["measurement"] = ("mcycle only; no internal probes; instret=0 in capture means unavailable"
                               if args.profile == "min" else "instrumented; cycles/instructions by region; global group A HPM")
    if args.discard_instruction_trace:
        # This CVA6 opens the trace unconditionally. Redirect only this run's file.
        (out / "trace_hart_0.dasm").symlink_to("/dev/null")
    write_json(out / "run.json", manifest)
    print(f"RUNNING {args.variant} {out}", flush=True)
    started = time.monotonic()
    try:
        execute_pair(command, SimpleNamespace(mode="verilator", timeout=args.timeout), env, out, manifest)
        log = (out / "console.log").read_text()
        require("RSHARC_MPC_CHANNEL_V1 controller=cartpole backend=ara-dpi" in log and
                log.count("*** SUCCESS *** (tohost = 0)") == 1, "Ara completion marker missing")
        capture = out / "capture.json"
        rows = decode_cartpole(capture, args.steps)
        profiles = read_profiles(log, args.profile)
        require(len(profiles) == args.steps, "Expected a profile for every step")
        for row, profile in zip(rows, profiles, strict=True):
            instruction_ok = (row["instret"] == 0 and profile["instret"] is None) if args.profile == "min" else (
                row["instret"] == profile["instret"] > 0)
            require(row["cycles"] == profile["cycles"] > 0 and instruction_ok and
                    row["heap_capacity"] == layout["heap_capacity"], "Counter or heap mismatch")
        save_profiles(out, profiles)
        manifest.update(execution_status="PASS", captured_steps=len(profiles), capture_sha256=sha(capture))
        manifest.update(solver_error_steps=[r["k"] for r in rows if r["solver_status"] < 0],
                        infeasible_steps=[r["k"] for r in rows if not r["is_feasible"]])
        if delayed:
            write_json(out / "delay-summary.json", delay_summary(rows, args.clock_hz, period))
        else:
            comparison = compare_rows(rows, reference, rules)
            write_json(out / "comparison.json", comparison)
            manifest["comparison_status"] = comparison["status"]
            require(comparison["status"] == "PASS", "Numerical comparison failed. See comparison.json")
        manifest["status"] = "PASS"
        print(f"PASS {args.variant} {out}", flush=True)
    except BaseException as error:
        manifest.update(status="FAIL", error=str(error))
        raise
    finally:
        manifest["host_seconds"] = time.monotonic() - started
        pending = out / "run.json.tmp"
        write_json(pending, manifest)
        pending.replace(out / "run.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", required=True, choices=("baseline", "scalar-unroll", "no-unroll", "unroll"))
    parser.add_argument("--colblock", type=int, choices=(0, 1), help="default: enabled only for RVV")
    parser.add_argument("--profile", choices=("none", "min", "detail"), default="none")
    parser.add_argument("--memory64", type=int, choices=(0, 1), help="default: 0 for baseline, 1 for RVV")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--steps", type=int, default=REFERENCE_STEPS)
    parser.add_argument("--clock-hz", type=int, help="convert MPC cycles into plant delay at this clock")
    parser.add_argument("--discard-instruction-trace", action="store_true")
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--timeout", type=int, default=28800, help="wall timeout in seconds")
    parser.add_argument("--max-cycles", type=int, default=1000000000, help="Verilator cycle cap; 0 disables it")
    parser.add_argument("--ara-root", type=Path, default=ROOT.parent / "ara-34bd3bc")
    parser.add_argument("--archive", type=Path, default=Path.home() / "plans/Implementacion_Ara_T01")
    parser.add_argument("--reference", type=Path, help="current x86 capture, required for fixed-calendar runs longer than two steps")
    parser.add_argument("--riscv-prefix", default=os.environ.get("RISCV_PREFIX", str(
        ROOT.parent / "R-SHARC-embedded-acc/compiles/toolchains/riscv64-unknown-elf-medany/bin/riscv64-unknown-elf")))
    try:
        run(parser.parse_args())
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"ARA_CARTPOLE_ERROR: {error}\n")


if __name__ == "__main__":
    main()
