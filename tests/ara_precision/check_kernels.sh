#!/usr/bin/env bash
# Functional equivalence only: Spike cannot validate Ara timing/serialization.
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$root"
prefix="${RISCV_PREFIX:-riscv64-unknown-elf}"
spike="${SPIKE:-spike}"
build="$root/build/ara-cartpole-rvv-unroll-precision-detail"
out="$root/build/ara-precision-check/kernels"
mkdir -p "$out"
flags=(-march=rv64gc -mabi=lp64d -mcmodel=medany -O2 -funroll-loops
       -fno-fast-math -ffp-contract=off -fno-tree-vectorize -mstringop-strategy=scalar
       -ffunction-sections -fdata-sections)
includes=(-I"$build/nlopt" -Iexternal/nlopt/src/api -Iexternal/nlopt/src/util -Isrc/cartpole/rvv -Isrc/common)
profile=(-DRSHARC_ARA_PROFILE=2 -DRSHARC_CVA6_PROFILE_ENABLE=1
         -DRSHARC_CVA6_REGION_MODE=3 -DRSHARC_CVA6_PROFILE_GROUP=1)
"$prefix-gcc" "${flags[@]}" "${includes[@]}" -Iexternal/nlopt/src/algs/slsqp \
  -Dnlopt_slsqp=scalar_nlopt_slsqp -c tests/cartpole_rvv/h12_check.c -o "$out/scalar.o"
"$prefix-gcc" "${flags[@]}" -march=rv64gcv "${includes[@]}" "${profile[@]}" \
  -I"$build/nlopt-src/src/algs/slsqp" -DRSHARC_CARTPOLE_RVV=1 -DRSHARC_CARTPOLE_COLBLOCK=1 \
  -Dnlopt_slsqp=vector_nlopt_slsqp -c tests/cartpole_rvv/h12_check.c -o "$out/vector.o"
"$prefix-gcc" "${flags[@]}" -march=rv64gcv "${includes[@]}" "${profile[@]}" \
  -DRSHARC_CARTPOLE_COLBLOCK=1 -c tests/cartpole_rvv/kernel_check.c -o "$out/check.o"
"$prefix-gcc" "${flags[@]}" "${includes[@]}" "${profile[@]}" \
  -c tests/ara_precision/profile_totals.c -o "$out/totals.o"
"$prefix-g++" "${flags[@]}" -march=rv64gcv -DRSHARC_CARTPOLE_RVV=1 \
  -nostdlib -static -Wl,--gc-sections -Wl,-T,src/baremetal/linker.ld \
  src/baremetal/start.S src/baremetal/runtime.cpp src/baremetal/heap.cpp \
  "$out/check.o" "$out/scalar.o" "$out/vector.o" "$out/totals.o" \
  -o "$out/check.elf" -Wl,--start-group -lm -lc -lgcc -Wl,--end-group
"$spike" --isa=rv64gcv_zicntr_zvl256b --priv=m -m0x80000000:0x10000000 "$out/check.elf"
