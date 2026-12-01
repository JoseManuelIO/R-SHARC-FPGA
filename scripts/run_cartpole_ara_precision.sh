#!/usr/bin/env bash
# Build both ELFs first, then run sequentially on the same runner and plant.
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
python="${PYTHON:-$root/.venv/bin/python}"
out="${1:-$root/build/ara-precision/$(date +%Y%m%d-%H%M%S)}"
mkdir -p "$(dirname -- "$out")"
mkdir -- "$out"
out="$(cd -- "$out" && pwd -P)"
printf 'RESULT_DIR=%s\n' "$out"
bash "$root/scripts/build_cartpole_ara_runner.sh" > "$out/build-runner.log" 2>&1
for profile in min detail; do
  CARTPOLE_ARA_PROFILE="$profile" CARTPOLE_MEMORY64=1 CARTPOLE_STEPS=2 \
    bash "$root/scripts/build_cartpole_ara_rvv.sh" unroll > "$out/build-$profile.log" 2>&1
done
extra=()
if [[ -n "${ARA_ROOT:-}" ]]; then extra+=(--ara-root "$ARA_ROOT"); fi
if [[ -n "${ARA_REFERENCE_ARCHIVE:-}" ]]; then extra+=(--archive "$ARA_REFERENCE_ARCHIVE"); fi
for profile in min detail; do
  "$python" -B "$root/scripts/run_cartpole_ara_rvv.py" --variant unroll --memory64 1 \
    --profile "$profile" --preflight "${extra[@]}" > "$out/preflight-$profile.json"
done
for profile in min detail; do
  "$python" -B "$root/scripts/run_cartpole_ara_rvv.py" --variant unroll --memory64 1 \
    --profile "$profile" --out "$out/$profile" --discard-instruction-trace "${extra[@]}"
done
"$python" -B "$root/scripts/compare_ara_precision.py" "$out/min" "$out/detail" \
  --clock-hz "${REPORT_CLOCK_HZ:-625000000}" --out "$out/comparison"
