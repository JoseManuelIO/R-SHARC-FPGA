// Derived from hardware/tb/verilator/ara_tb.cpp.
// Copyright 2021 ETH Zurich and University of Bologna.
// SPDX-License-Identifier: SHL-0.51
#include "ara_bridge.hpp"
#include "verilated_toplevel.h"
#include "verilator_memutil.h"

#include <csignal>
#include <iostream>
#include <memory>

int main(int argc, char** argv) {
  auto tb = std::make_unique<ara_tb_verilator>();
  VerilatorMemUtil memutil;
  auto& sim = VerilatorSimCtrl::GetInstance();
  sim.SetTop(tb.get(), &tb->clk_i, &tb->rst_ni, VerilatorSimCtrlFlags::ResetPolarityNegative);
  // RVV CartPole ELF includes C++ runtime/unwind tables and exceeds 1 MiB.
  // The SRAM is 16 MiB; reserve 2 MiB for ELF preload while keeping the same base.
  MemAreaLoc preload{.base = ara_cartpole::ram_base, .size = ara_cartpole::preload_size};
  memutil.RegisterMemoryArea("ram", ara_cartpole::ram_scope, 64 * NR_LANES / 2, &preload);
  sim.RegisterExtension(&memutil);
  sim.SetInitialResetDelay(5);
  sim.SetResetDuration(5);
  bool exit_app = false;
  const int rc = sim.ParseCommandArgs(argc, argv, exit_app);
  if (exit_app) return rc;

  try {
    static_assert(NR_LANES == 2, "DPI adapter assumes 64-bit SRAM words");
    std::signal(SIGPIPE, SIG_IGN);
    ara_cartpole::PipeChannel bridge(sim, tb->rst_ni, tb->dut().exit_o);
    sim.RegisterExtension(&bridge);
    sim.RunSimulation();
    if (bridge.failed()) return 90;
    const std::uint64_t eoc = bridge.eoc();
    if (eoc >> 1) return static_cast<int>(eoc >> 1);
    if (!(eoc & 1) || !sim.WasSimulationSuccessful() || !bridge.complete()) {
      std::cerr << "MPC_CHANNEL_ERROR: simulation ended before the full exchange and EOC\n";
      return 91;
    }
    return 0;
  } catch (const std::exception& error) {
    std::cerr << "MPC_CHANNEL_ERROR: " << error.what() << '\n';
    return 90;
  }
}
