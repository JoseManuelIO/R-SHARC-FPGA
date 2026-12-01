#!/usr/bin/env bash
# Spike validates CSR accessibility/VS setup, not Ara timing or completion semantics.
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$root"
prefix="${RISCV_PREFIX:-riscv64-unknown-elf}"
spike="${SPIKE:-spike}"
out="$root/build/ara-precision-check/scalar-boundary"
mkdir -p "$out"
"$prefix-gcc" -march=rv64gc -mabi=lp64d -mcmodel=medany -O2 -Isrc/common \
  -DRSHARC_ARA_PROFILE=1 -c tests/ara_precision/scalar_boundary.c -o "$out/main.o"
"$prefix-g++" -march=rv64gc -mabi=lp64d -mcmodel=medany -O2 -nostdlib -static \
  -DRSHARC_ARA_ENABLE_VECTOR=1 -Wl,--gc-sections -Wl,-T,src/baremetal/linker.ld \
  src/ara/start.S src/baremetal/runtime.cpp "$out/main.o" -o "$out/check.elf"
"$spike" --isa=rv64gcv_zicntr_zvl256b --priv=m -m0x80000000:0x10000000 "$out/check.elf"
printf '%s\n' 'SCALAR_ARA_BOUNDARY PASS (functional only)'
