#!/usr/bin/env python3
"""Compare a matched two-step Ara min/detail pair; never subtract per-probe constants."""
import argparse
import csv
import json
from pathlib import Path

from run_closed_loop import comparison_cartpole, decode_cartpole, require, sha, write_json
from run_cartpole_ara_rvv import read_profiles


def load_run(folder, steps=None):
    """Read a completed, preserved precision run and validate its evidence."""
    run = json.loads((folder / "run.json").read_text())
    require(run["status"] == "PASS" and run["profile"] in ("min", "detail"), "Expected completed precision run")
    require(steps is None or run["steps"] == steps, "Unexpected step count")
    require("clock_hz" not in run, "Latency feedback changes the workload; use fixed calendar")
    require(sha(folder / "capture.json") == run["capture_sha256"], "Capture hash mismatch")
    require(sha(folder / "cartpole.elf") == run["layout"]["elf_sha256"], "ELF hash mismatch")
    require(sha(folder / "build-manifest.txt") == run["build_manifest_sha256"], "Build manifest hash mismatch")
    rows = decode_cartpole(folder / "capture.json", run["steps"])
    profiles = read_profiles((folder / "console.log").read_text(), run["profile"])
    saved = json.loads((folder / "counters.json").read_text())
    require(saved["schema"] == 5 and len(profiles) == len(rows) and profiles == saved["steps"], "Counter/log mismatch")
    for p, r in zip(profiles, rows, strict=True):
        require(p["cycles"] == r["cycles"] > 0, "Cycle mismatch")
        require((r["instret"] == 0 and p["instret"] is None) if run["profile"] == "min"
                else r["instret"] == p["instret"] > 0, "Instruction counter mismatch")
    return run, rows


def same_environment(entries):
    for key in ("runner_sha256", "python_environment", "reference_sha256", "control_calendar", "sample_period_s"):
        require(all(r[0][key] == entries[0][0][key] for r in entries), f"Different {key}")


def compare(minimum, detailed, clock_hz):
    require(clock_hz > 0, "Clock must be positive")
    entries = []
    for folder, mode in ((minimum, "min"), (detailed, "detail")):
        run, rows = load_run(folder, 2)
        require(run["profile"] == mode,
                f"Expected completed two-step {mode} run")
        require(run["variant"] == "unroll" and run["rvv"] and run["memory64"] == 1
                and run.get("colblock", 1) == 1 and run.get("slsqp_unroll", 1) == 1,
                "Both runs must use RVV, COLBLOCK, unrolling and memory64")
        entries.append((run, rows))
    a, b = entries
    same_environment(entries)
    math = comparison_cartpole(a[1], b[1])
    require(math["all_available_math_fields_exact"],
            f"Different mathematical workload: {math['first_exact_differences']}")
    result = []
    for left, right in zip(a[1], b[1], strict=True):
        c0, c1 = left["cycles"], right["cycles"]
        require(c0 > 0 and c1 > 0, "Invalid cycles")
        result.append(dict(k=left["k"], min_cycles=c0, detail_cycles=c1,
                           delta_cycles=c1-c0, perturbation_percent=100*(c1/c0-1),
                           min_time_ms=1000*c0/clock_hz, detail_time_ms=1000*c1/clock_hz))
    c0=sum(r["min_cycles"] for r in result); c1=sum(r["detail_cycles"] for r in result)
    return dict(status="PASS", math_exact_between_runs=True, clock_hz=clock_hz, steps=result,
                min_cycles_total=c0, detail_cycles_total=c1,
                perturbation_percent_total=100*(c1/c0-1),
                note="Includes serialization, compiler/layout and probe effects. Minimal still includes two cycle reads and the common completion boundary. Do not subtract a constant from each region.")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("minimum", type=Path); p.add_argument("detailed", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--clock-hz", type=int, default=625000000, help="report conversion only; no plant feedback")
    args=p.parse_args()
    report=compare(args.minimum,args.detailed,args.clock_hz)
    args.out.mkdir(parents=True,exist_ok=False)
    write_json(args.out/"comparison.json",report)
    with (args.out/"comparison.csv").open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(report["steps"][0]));w.writeheader();w.writerows(report["steps"])
    print(json.dumps(report,indent=2))


if __name__ == "__main__":
    main()
