#!/usr/bin/env python3
"""Prepare/run the four two-step comparisons and the optimized 20-step case."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from run_cartpole_ara_rvv import ROOT, check_elf, load_reference, variant_settings
from run_closed_loop import checked_capture, require, sha, write_json


def study_cases(suite):
    cases = []
    if suite in ("short", "all"):
        cases = [dict(name="rvv-min", variant="unroll", colblock=1, profile="min", steps=2),
                 dict(name="rvv-detail", variant="unroll", colblock=1, profile="detail", steps=2),
                 dict(name="scalar-min", variant="scalar-unroll", colblock=0, profile="min", steps=2),
                 dict(name="rvv-no-colblock-min", variant="unroll", colblock=0, profile="min", steps=2)]
    if suite in ("long", "all"):
        selection = json.loads((ROOT / "scripts/ara_study_cases.json").read_text())
        require(selection["schema"] == 1 and 2 < selection["long_steps"] <= 64
                and selection["long_steps"] > selection["historical_target_k"], "Invalid long case selection")
        cases.append(dict(name="rvv-long-min", variant="unroll", colblock=1,
                          profile="min", steps=selection["long_steps"]))
    return cases


def execute(command, log, env=None):
    print("LOG=" + str(log), flush=True)
    with log.open("w") as output:
        subprocess.run(list(map(str, command)), cwd=ROOT, env=env, stdout=output,
                       stderr=subprocess.STDOUT, check=True)


def prepare_reference(args, out, steps):
    build = ROOT / "build" / f"ara-study-reference-{steps}"
    reference = out / "reference"
    command = ["make", "PROFILE=x86", f"BUILD_DIR={build}", f"CARTPOLE_STEPS={steps}",
               "CARTPOLE_RVV=0", "CARTPOLE_COLBLOCK=0", "CARTPOLE_MEMORY64=0",
               "CARTPOLE_SLSQP_UNROLL=1", "CARTPOLE_ARA_PROFILE=none", "CARTPOLE_PROFILE_REGIONS=off",
               "CARTPOLE_PROFILE_GROUP=A", "cartpole"]
    execute(command, out / "build-reference.log")
    execute([sys.executable, "-B", ROOT / "scripts/run_closed_loop.py", "run", "--controller", "cartpole",
             "--mode", "x86", "--steps", steps, "--elf", build / f"cartpole/{steps}/cartpole.elf",
             "--out", reference, "--timeout", "1800"], out / "reference.log")
    capture = reference / "capture.json"
    checked_capture(capture, steps, "cartpole")
    # Bind the extended reference to the archived plant and the original two-step result.
    load_reference(args.archive, steps, capture)
    return capture


def run(args):
    require(args.clock_hz > 0 and args.short_timeout > 0 and args.long_timeout > 0, "Invalid clock/timeout")
    cases = study_cases(args.suite)
    out = args.out.resolve()
    require(out.is_relative_to(ROOT / "build"), "Study output must be inside this repository's build/")
    out.mkdir(parents=True, exist_ok=False)
    env = os.environ.copy()
    env.update(RISCV_PREFIX=args.riscv_prefix, ARA_ROOT=str(args.ara_root.resolve()))
    manifest = dict(schema=1, status="PREPARING", suite=args.suite, clock_hz_report_only=args.clock_hz,
                    short_timeout_seconds=args.short_timeout, long_timeout_seconds=args.long_timeout,
                    cases=cases, historical_selection=json.loads((ROOT / "scripts/ara_study_cases.json").read_text()),
                    note="Fixed calendar, no delay feedback. Software-only comparison on the same Ara model.")
    path = out / "study.json"
    write_json(path, manifest)
    print("STUDY_DIR=" + str(out), flush=True)
    started = time.monotonic()
    try:
        # Validate dependencies/archive before spending time compiling or simulating.
        load_reference(args.archive)
        if not args.prepare_only:
            execute(["bash", ROOT / "scripts/build_cartpole_ara_runner.sh"], out / "build-runner.log", env)
        for case in cases:
            build_env = env | dict(CARTPOLE_ARA_PROFILE=case["profile"], CARTPOLE_MEMORY64="1",
                                   CARTPOLE_COLBLOCK=str(case["colblock"]), CARTPOLE_STEPS=str(case["steps"]))
            execute(["bash", ROOT / "scripts/build_cartpole_ara_rvv.sh", case["variant"]],
                    out / f"build-{case['name']}.log", build_env)
            _, _, _, name = variant_settings(case["variant"], case["colblock"])
            elf = ROOT / "build" / f"ara-cartpole-{name}-precision-{case['profile']}" / f"ara/{case['steps']}/cartpole.elf"
            case["elf"] = str(elf)
            case["layout"] = check_elf(elf, args.riscv_prefix, case["variant"], 1, case["steps"],
                                       case["profile"], case["colblock"])
        reference = None
        if args.suite in ("long", "all"):
            reference = prepare_reference(args, out, cases[-1]["steps"])
            manifest.update(extended_reference=str(reference), extended_reference_sha256=sha(reference))
        commands = []
        for case in cases:
            long = case["steps"] > 2
            command = [sys.executable, "-B", ROOT / "scripts/run_cartpole_ara_rvv.py",
                       "--variant", case["variant"], "--colblock", case["colblock"],
                       "--memory64", 1, "--profile", case["profile"], "--steps", case["steps"],
                       "--ara-root", args.ara_root.resolve(), "--archive", args.archive.resolve(),
                       "--riscv-prefix", args.riscv_prefix, "--timeout", args.long_timeout if long else args.short_timeout,
                       "--max-cycles", 0 if long else 1000000000, "--discard-instruction-trace",
                       "--out", out / case["name"]]
            if long:
                command += ["--reference", reference]
            command = list(map(str, command))
            case["command"] = command
            commands.append(command)
        write_json(path, manifest)
        if args.prepare_only:
            manifest["status"] = "PREPARED"
            print("PREPARED: ELFs and reference checked; no RTL simulation launched", flush=True)
            return
        # Check all cases before starting the first potentially expensive RTL run.
        for case, command in zip(cases, commands, strict=True):
            execute(command + ["--preflight"], out / f"preflight-{case['name']}.json", env)
        manifest["status"] = "RUNNING"
        for case, command in zip(cases, commands, strict=True):
            case["status"] = "RUNNING"; write_json(path, manifest)
            print("CASE=" + case["name"], flush=True)
            execute(command, out / f"run-{case['name']}.log", env)
            case["status"] = "PASS"; write_json(path, manifest)
            # Preserve the short conclusions before starting the longer RTL run.
            report_suite = "short" if case["name"] == "rvv-no-colblock-min" else "long" if case["steps"] > 2 else None
            if report_suite:
                execute([sys.executable, "-B", ROOT / "scripts/compare_ara_study.py", out,
                         "--suite", report_suite, "--clock-hz", args.clock_hz,
                         "--out", out / f"summary-{report_suite}"], out / f"summary-{report_suite}.log", env)
                manifest[f"{report_suite}_status"] = "PASS"; write_json(path, manifest)
        manifest["status"] = "PASS"
        print("PASS " + str(out), flush=True)
    except BaseException as error:
        manifest.update(status="FAIL", error=str(error))
        for case in cases:
            if case.get("status") == "RUNNING":
                case["status"] = "FAIL"
        raise
    finally:
        manifest["host_seconds"] = time.monotonic() - started
        write_json(path, manifest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("short", "long", "all"), default="all")
    parser.add_argument("--prepare-only", action="store_true", help="build/check ELFs and x86 reference, without RTL runner or simulations")
    parser.add_argument("--out", type=Path, default=ROOT / "build/ara-study" / time.strftime("%Y%m%d-%H%M%S"))
    parser.add_argument("--archive", type=Path, default=Path(os.environ.get("ARA_REFERENCE_ARCHIVE", str(Path.home()/"plans/Implementacion_Ara_T01"))))
    parser.add_argument("--ara-root", type=Path, default=Path(os.environ.get("ARA_ROOT", str(ROOT.parent/"ara-34bd3bc"))))
    parser.add_argument("--riscv-prefix", default=os.environ.get("RISCV_PREFIX", str(ROOT.parent/"R-SHARC-embedded-acc/compiles/toolchains/riscv64-unknown-elf-medany/bin/riscv64-unknown-elf")))
    parser.add_argument("--clock-hz", type=int, default=625000000, help="time conversion in summary only")
    parser.add_argument("--short-timeout", type=int, default=28800, help="wall limit per short run, seconds")
    parser.add_argument("--long-timeout", type=int, default=129600, help="wall limit for long run, seconds (36 hours)")
    args = parser.parse_args()
    try:
        run(args)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"ARA_STUDY_ERROR: {error}\n")


if __name__ == "__main__":
    main()
