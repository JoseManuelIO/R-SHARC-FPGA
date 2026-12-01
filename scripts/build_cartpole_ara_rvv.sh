#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ARA_ROOT="${ARA_ROOT:-$ROOT/../ara-34bd3bc}"
ARA_PORT="${ARA_CARTPOLE_PORT:-$ROOT/src/ara}"
PRECISION="${CARTPOLE_ARA_PROFILE:-none}"
case "$PRECISION" in
  none) regions=rvv; schema=4; profile_suffix=profiled ;;
  min) regions=off; schema=5; profile_suffix=precision-min ;;
  detail) regions=rvv; schema=5; profile_suffix=precision-detail ;;
  *) echo "CARTPOLE_ARA_PROFILE debe ser none, min o detail" >&2; exit 1 ;;
esac
RISCV_PREFIX="${RISCV_PREFIX:-/home/jminiesta/Repositorios/R-SHARC-embedded-acc/compiles/toolchains/riscv64-unknown-elf-medany/bin/riscv64-unknown-elf}"
STEPS="${CARTPOLE_STEPS:-2}"
case "${1:-rvv}" in
  rvv|unroll|no-unroll|scalar-unroll) kind="${1:-rvv}"; default_memory64=1 ;;
  baseline) kind=baseline; default_memory64=0 ;;
  *) echo "Uso: $0 [rvv|unroll|no-unroll|baseline|scalar-unroll]" >&2; exit 1 ;;
esac
MEMORY64="${CARTPOLE_MEMORY64:-$default_memory64}"
case "$MEMORY64" in
  0) MEMORY_SUFFIX=-no-memory64 ;;
  1) MEMORY_SUFFIX= ;;
  *) echo "CARTPOLE_MEMORY64 debe ser 0 o 1" >&2; exit 1 ;;
esac
RAM_BASE=0x80000000
RAM_SIZE=0x01000000
PRELOAD_SIZE=0x00200000

for tool in "${RISCV_PREFIX}-gcc" "${RISCV_PREFIX}-g++" "${RISCV_PREFIX}-readelf" "${RISCV_PREFIX}-objdump" "${RISCV_PREFIX}-nm"; do
  [[ -x "$tool" ]] || { echo "No encuentro la herramienta: $tool" >&2; exit 1; }
done
for source in "$ARA_PORT/start.S" "$ARA_PORT/platform.cpp"; do
  [[ -f "$source" ]] || { echo "No encuentro el soporte Ara: $source" >&2; exit 1; }
done

build_variant() {
  local name="$1" unroll="$2" rvv="$3"
  local colblock="${CARTPOLE_COLBLOCK:-$rvv}" colblock_suffix=
  [[ "$colblock" == 0 || "$colblock" == 1 ]] || { echo "CARTPOLE_COLBLOCK debe ser 0 o 1" >&2; exit 1; }
  [[ "$colblock" == 0 || "$rvv" == 1 ]] || { echo "COLBLOCK requiere RVV" >&2; exit 1; }
  if [[ "$rvv" == 1 && "$colblock" == 0 ]]; then colblock_suffix=-no-colblock; fi
  local build="$ROOT/build/ara-cartpole-$name$colblock_suffix-$profile_suffix$MEMORY_SUFFIX"
  local objects="$build/cartpole/$STEPS/obj"
  local out="$build/ara/$STEPS"
  local nlopt="$build/nlopt/libnlopt.a"
  local common_flags=(-std=c++20 -O2 -DNDEBUG -mabi=lp64d -mcmodel=medany
    -fno-fast-math -ffp-contract=off -ffunction-sections -fdata-sections)
  local isa=rv64gc vector_start=()
  if [[ "$rvv" == 1 ]]; then
    isa=rv64gcv
  fi
  # Even scalar precision runs read vlenb at the common completion boundary.
  # Enable VS on Ara without introducing vector arithmetic in the scalar ELF.
  if [[ "$rvv" == 1 || "$PRECISION" != none ]]; then
    vector_start=(-DRSHARC_ARA_ENABLE_VECTOR=1)
  fi
  local memory_objects=()
  if [[ "$MEMORY64" == 1 ]]; then
    memory_objects+=("$objects/src/baremetal/memory64.o")
  fi

  echo "== Preparando $name (SLSQP_UNROLL=$unroll, MEMORY64=$MEMORY64, STEPS=$STEPS) =="
  make -C "$ROOT" PROFILE=verilator \
    BUILD_DIR="$build" \
    RISCV_PREFIX="$RISCV_PREFIX" CARTPOLE_STEPS="$STEPS" \
    CARTPOLE_PROFILE_GROUP=A CARTPOLE_PROFILE_REGIONS="$regions" CARTPOLE_ARA_PROFILE="$PRECISION" \
    CARTPOLE_RVV="$rvv" CARTPOLE_COLBLOCK="$colblock" CARTPOLE_MEMORY64="$MEMORY64" \
    CARTPOLE_SLSQP_UNROLL="$unroll" cartpole

  mkdir -p "$out/obj"
  "${RISCV_PREFIX}-g++" "${common_flags[@]}" -march="$isa" \
    "${vector_start[@]}" -MMD -MP -c "$ARA_PORT/start.S" \
    -o "$out/obj/ara_start.o"
  "${RISCV_PREFIX}-g++" "${common_flags[@]}" -march=rv64gc -DRSHARC_ENABLE_UNWIND=1 \
    -MMD -MP -c "$ARA_PORT/platform.cpp" -o "$out/obj/ara_platform.o"

  "${RISCV_PREFIX}-g++" -march="$isa" -mabi=lp64d -mcmodel=medany \
    -nostdlib -static -Wl,--gc-sections \
    -Wl,--defsym,RSHARC_RAM_ORIGIN="$RAM_BASE" \
    -Wl,--defsym,RSHARC_RAM_LENGTH="$RAM_SIZE" \
    -Wl,--defsym,RSHARC_STACK_SIZE=0x40000 \
    -Wl,-T,"$ROOT/src/baremetal/linker.ld" -Wl,-Map,"$out/cartpole.map" \
    "$out/obj/ara_start.o" \
    "$objects/src/common/controller.o" \
    "$objects/src/cartpole/NLMPCController.o" \
    "$objects/src/cartpole/main.o" \
    "$objects/src/baremetal/heap.o" \
    "${memory_objects[@]}" \
    "$out/obj/ara_platform.o" \
    -o "$out/cartpole.elf" \
    -Wl,--start-group "$nlopt" -lstdc++ -lsupc++ -lm -lc -lgcc -Wl,--end-group

  local readelf="${RISCV_PREFIX}-readelf" objdump="${RISCV_PREFIX}-objdump" nm="${RISCV_PREFIX}-nm"
  "$readelf" -hA "$out/cartpole.elf" > "$out/elf-header-attributes.txt"
  "$readelf" -lW "$out/cartpole.elf" > "$out/elf-program-headers.txt"
  "$objdump" -d "$out/cartpole.elf" > "$out/cartpole.disassembly.txt"
  "$nm" -u "$out/cartpole.elf" > "$out/undefined-symbols.txt"
  "$nm" -S "$out/cartpole.elf" > "$out/symbols.txt"

  grep -q 'rv64' "$out/elf-header-attributes.txt"
  if [[ "$rvv" == 1 ]]; then
    grep -Eq '\bvsetvli\b|\bvsetivli\b' "$out/cartpole.disassembly.txt"
    grep -Eq '\bvlse64\.v\b|\bvle64\.v\b' "$out/cartpole.disassembly.txt"
    grep -Eq '\bvfredosum\.vs\b' "$out/cartpole.disassembly.txt"
  elif grep -Eq 'Tag_RISCV_arch:.*_(v[0-9]|zve|zvl)' "$out/elf-header-attributes.txt" ||
       grep -Eq '\bvset(i)?vli\b|\bvsetvl\b' "$out/cartpole.disassembly.txt"; then
    echo "La baseline contiene RVV" >&2
    exit 1
  fi
  grep -q 'rsharc_cartpole_mailbox' "$out/symbols.txt"
  grep -Eq ' _start$' "$out/symbols.txt"
  grep -Eq ' rsharc_exit$' "$out/symbols.txt"
  grep -Eq ' rsharc_run_constructors$' "$out/symbols.txt"
  grep -q 'memcpy' "$out/symbols.txt"
  grep -q 'memset' "$out/symbols.txt"
  if grep -Fq '/memory64.o' "$out/cartpole.map"; then
    [[ "$MEMORY64" == 1 ]] || { echo "El ELF enlazó memory64.o con MEMORY64=0" >&2; exit 1; }
  elif [[ "$MEMORY64" == 1 ]]; then
    echo "El ELF no enlazó memory64.o con MEMORY64=1" >&2
    exit 1
  fi
  [[ ! -s "$out/undefined-symbols.txt" ]] || {
    echo "Hay símbolos sin resolver en $out/cartpole.elf" >&2
    cat "$out/undefined-symbols.txt" >&2
    exit 1
  }
  python3 - "$out/elf-program-headers.txt" "$RAM_BASE" "$PRELOAD_SIZE" <<'PY'
import re, sys
text = open(sys.argv[1], encoding="utf-8").read()
base, limit = int(sys.argv[2], 0), int(sys.argv[3], 0)
loads = []
for line in text.splitlines():
    m = re.match(r"\s*LOAD\s+0x[0-9a-fA-F]+\s+0x([0-9a-fA-F]+)\s+0x([0-9a-fA-F]+)\s+0x([0-9a-fA-F]+)\s+0x([0-9a-fA-F]+)", line)
    if m:
        vaddr, paddr, filesz, memsz = (int(x, 16) for x in m.groups())
        loads.append((paddr, memsz))
if not loads:
    raise SystemExit("No se encontraron segmentos PT_LOAD")
for paddr, memsz in loads:
    if paddr < base or paddr + memsz > base + limit:
        raise SystemExit(f"PT_LOAD fuera de la ventana de precarga ({limit:#x} bytes): {paddr:#x}+{memsz:#x}")
print(f"PT_LOAD: {len(loads)} segmentos dentro de la ventana de precarga de {limit:#x} bytes")
PY

  {
    printf 'variant=%s\nSLSQP_UNROLL=%s\nsteps=%s\n' "$name" "$unroll" "$STEPS"
    printf 'CARTPOLE_RVV=%s\nCARTPOLE_COLBLOCK=%s\nCARTPOLE_MEMORY64=%s\n' "$rvv" "$colblock" "$MEMORY64"
    printf 'profile_group=A\nprofile_regions=%s\nregion_schema=%s\nara_profile=%s\n' "$regions" "$schema" "$PRECISION"
    printf 'boundary=%s\n' "$(if [[ "$PRECISION" == none ]]; then echo legacy-fence; else echo ara-34bd3bc-vlenb-fence; fi)"
    printf 'Ara_start=%s\nAra_platform=%s\n' "$ARA_PORT/start.S" "$ARA_PORT/platform.cpp"
    printf 'RAM_base=%s\nRAM_size=%s\npreload_window=%s\n' "$RAM_BASE" "$RAM_SIZE" "$PRELOAD_SIZE"
    printf 'repo_commit=%s\nAra_commit=%s\n' "$(git -C "$ROOT" rev-parse HEAD)" "$(git -C "$ARA_ROOT" rev-parse HEAD 2>/dev/null || echo unavailable-local-build)"
    sha256sum "$ROOT/Makefile" "$ROOT/scripts/patches/nlopt-rvv-dot-axpy.patch" \
      "$ROOT/src/common/cva6_profile.h" "$ROOT/src/cartpole/main.cpp" \
      "$ROOT/src/cartpole/rvv/kernels.h" "$ARA_PORT/start.S" "$ARA_PORT/platform.cpp" \
      "$build/nlopt/compile_commands.json" "$build/cartpole/$STEPS/build-config.txt" "$out/cartpole.elf"
  } > "$out/build-manifest.txt"
  echo "ELF Ara listo: $out/cartpole.elf"
}

if [[ "$kind" == baseline ]]; then
  build_variant baseline 0 0
elif [[ "$kind" == scalar-unroll ]]; then
  build_variant scalar-unroll 1 0
elif [[ "$kind" == unroll ]]; then
  build_variant rvv-unroll 1 1
elif [[ "$kind" == no-unroll ]]; then
  build_variant rvv-no-unroll 0 1
else
  build_variant rvv-no-unroll 0 1
  build_variant rvv-unroll 1 1
fi
