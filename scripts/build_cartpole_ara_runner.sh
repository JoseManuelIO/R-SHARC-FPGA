#!/usr/bin/env bash
set -euo pipefail

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
ara="$(cd -- "${ARA_ROOT:-$root/../ara-34bd3bc}" && pwd -P)"
port="$root/src/ara"
model="$ara/hardware/build/verilator"
output="$ara/hardware/build/verilator-cartpole-precision"
makefile=Vara_tb_verilator.mk

export PATH="$ara/install/host-bin:$ara/install/llvm20/usr/lib/llvm-20/bin:$PATH"
export LD_LIBRARY_PATH="$ara/install/llvm20/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

# The vector CSR boundary depends on this Ara implementation, not just RVV 1.0.
test "$(git -C "$ara" rev-parse HEAD)" = 34bd3bc152421b4601a7bf3d6e8e91ffb545c99e
git -C "$ara" diff --quiet HEAD -- hardware/src Bender.lock

if [[ ! -d "$output" ]]; then
  cp -a --reflink=auto -- "$model" "$output"
fi
python3 - "$root" "$port" "$model/$makefile" "$output/$makefile" <<'PY'
from pathlib import Path
import re
import sys

root, port, source, output = map(Path, sys.argv[1:])
text = source.read_text()
deps = [port / "ara_cartpole_tb.cpp", port / "ara_bridge.hpp",
        root / "src/cartpole/cartpole_channel.hpp", root / "src/common/cva6_profile.h",
        output]
text, count = re.subn(r"^ara_tb\.o: .+$", "ara_tb.o: " + " ".join(map(str, deps)), text, flags=re.M)
if count != 1 or text.count("VM_USER_CFLAGS = ") != 1:
    raise SystemExit("Unexpected Verilator makefile")
flags = f"-std=c++20 -DRSHARC_CVA6_PROFILE_GROUP=1 -I{root}/src/cartpole -I{root}/src/common"
text = text.replace("VM_USER_CFLAGS = ", f"VM_USER_CFLAGS = {flags} ")
if not output.exists() or output.read_text() != text:
    output.write_text(text)
PY
make -j4 -C "$output" -f "$makefile" Vara_tb_verilator OBJCACHE=
sha256sum "$output/Vara_tb_verilator" "$port/ara_cartpole_tb.cpp" "$port/ara_bridge.hpp" \
  "$root/src/common/cva6_profile.h" "$root/src/cartpole/cartpole_channel.hpp" > "$output/cartpole-rvv.sha256"
git -C "$ara" rev-parse HEAD > "$output/ara-commit.txt"
printf 'Runner Ara RVV: %s\n' "$output/Vara_tb_verilator"
