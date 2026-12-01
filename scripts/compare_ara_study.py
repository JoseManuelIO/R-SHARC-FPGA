#!/usr/bin/env python3
"""Summarize matched Ara software variants and the longer fixed-calendar run."""
import argparse
import csv
import json
from pathlib import Path

from compare_ara_precision import compare, load_run, same_environment
from run_closed_loop import comparison_cartpole, require, write_json


def compare_variants(scalar, dot_axpy, full, clock_hz):
    require(clock_hz > 0, "Clock must be positive")
    entries = [load_run(folder, 2) for folder in (scalar, dot_axpy, full)]
    for (run, _), (variant, rvv, colblock) in zip(entries,
            (("scalar-unroll", False, 0), ("unroll", True, 0), ("unroll", True, 1)), strict=True):
        require(run["profile"] == "min" and run["variant"] == variant and run["rvv"] == rvv
                and run["colblock"] == colblock and run["slsqp_unroll"] == 1 and run["memory64"] == 1,
                "Ablation requires scalar / DOT-AXPY / full RVV, all unrolled, memory64, minimal probes")
    same_environment(entries)
    for _, rows in entries[1:]:
        require(comparison_cartpole(rows, entries[0][1])["all_available_math_fields_exact"],
                "Different mathematical workload across variants; inspect captures before attributing speedup")
    results = []
    for k in range(2):
        a, b, c = (entry[1][k]["cycles"] for entry in entries)
        results.append(dict(k=k, scalar_cycles=a, dot_axpy_cycles=b, full_cycles=c,
                            dot_axpy_reduction_percent=100*(1-b/a),
                            colblock_additional_reduction_percent=100*(1-c/b),
                            full_speedup_vs_scalar=a/c, full_time_ms=1000*c/clock_hz))
    a, b, c = (sum(row["cycles"] for row in rows) for _, rows in entries)
    return dict(status="PASS", math_exact_between_runs=True, clock_hz=clock_hz, steps=results,
                scalar_cycles_total=a, dot_axpy_cycles_total=b, full_cycles_total=c,
                dot_axpy_reduction_percent=100*(1-b/a),
                colblock_additional_reduction_percent=100*(1-c/b), full_speedup_vs_scalar=a/c,
                note="Same Ara hardware, unrolling, memory64 and minimal boundary. Effects are conditional on this configuration; do not add reduction percentages.")


def summarize_long(folder, clock_hz):
    require(clock_hz > 0, "Clock must be positive")
    run, rows = load_run(folder)
    require(run["profile"] == "min" and run["variant"] == "unroll" and run["colblock"] == 1
            and run["memory64"] == run["slsqp_unroll"] == 1, "Expected optimized minimal long run")
    budget = clock_hz * run["sample_period_s"]
    steps = [dict(k=r["k"], cycles=r["cycles"], time_ms=1000*r["cycles"]/clock_hz,
                  over_budget=r["cycles"] > budget, solver_status=r["solver_status"],
                  is_feasible=r["is_feasible"]) for r in rows]
    return dict(status="PASS", clock_hz=clock_hz, cycle_budget=budget, steps=steps,
                max_observed_step=max(steps, key=lambda r:r["cycles"]),
                min_observed_cycles=min(r["cycles"] for r in rows),
                mean_observed_cycles=sum(r["cycles"] for r in rows)/len(rows),
                over_budget_steps=[r["k"] for r in steps if r["over_budget"]],
                solver_error_steps=[r["k"] for r in rows if r["solver_status"] < 0],
                infeasible_steps=[r["k"] for r in rows if not r["is_feasible"]],
                note="Observed maximum for this trajectory only, not a WCET bound. Clock is a reporting assumption; plant uses fixed calendar without delay feedback.")


def save_report(out, name, report):
    write_json(out / f"{name}.json", report)
    with (out / f"{name}.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(report["steps"][0]))
        writer.writeheader(); writer.writerows(report["steps"])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("results", type=Path)
    p.add_argument("--suite", choices=("short", "long", "all"), default="all")
    p.add_argument("--clock-hz", type=int, default=625000000)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    if args.suite in ("short", "all"):
        save_report(args.out, "profiling", compare(args.results/"rvv-min", args.results/"rvv-detail", args.clock_hz))
        save_report(args.out, "variants", compare_variants(args.results/"scalar-min",
                    args.results/"rvv-no-colblock-min", args.results/"rvv-min", args.clock_hz))
    if args.suite in ("long", "all"):
        save_report(args.out, "long", summarize_long(args.results/"rvv-long-min", args.clock_hz))
    print(json.dumps(dict(status="PASS", reports=str(args.out)), indent=2))


if __name__ == "__main__":
    main()
