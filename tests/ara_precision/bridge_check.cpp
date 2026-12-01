// Exercise the real bridge with simulated SRAM and actual POSIX pipes, without RTL.
#include "ara_bridge.hpp"
#include <cassert>
#include <cstring>
#include <vector>

static std::vector<std::uint64_t> ram(2048);
int simutil_get_mem(int i, svBitVecVal* data) {
    if (i < 0 || static_cast<std::size_t>(i) >= ram.size()) return 0;
    data[0] = ram[i]; data[1] = ram[i] >> 32; return 1;
}
int simutil_set_mem(int i, const svBitVecVal* data) {
    if (i < 0 || static_cast<std::size_t>(i) >= ram.size()) return 0;
    ram[i] = std::uint64_t(data[0]) | (std::uint64_t(data[1]) << 32); return 1;
}
int main(int argc, char** argv) {
    const int mode = argc > 1 ? std::atoi(argv[1]) : 1;
    const bool corrupt = argc > 2;
    int input[2], output[2]; assert(pipe(input) == 0 && pipe(output) == 0);
    setenv("MPC_MAILBOX_ADDRESS", "0x80000000", 1);
    setenv("MPC_REQUEST_FD", std::to_string(input[0]).c_str(), 1);
    setenv("MPC_RESPONSE_FD", std::to_string(output[1]).c_str(), 1);
    setenv("MPC_STEPS", "1", 1); setenv("MPC_IO_TIMEOUT_MS", "1000", 1);
    setenv("MPC_REGION_SCHEMA", "5", 1);
    setenv("MPC_PRECISION_MODE", std::to_string(mode).c_str(), 1);
    VerilatorSimCtrl sim; CData reset = 0; QData exit = 0;
    ara_cartpole::PipeChannel bridge(sim, reset, exit);
    bridge.OnClock(0); reset = 1;
    CartpoleStepInput request{};
    assert(write(input[1], &request, sizeof(request)) == sizeof(request));
    ram[0] = 1; bridge.OnClock(1); assert(!bridge.failed() && ram[0] == 2);
    cva6_ara_profile_packet p{};
    p.schema = 5; p.mode = mode; p.region_count = mode == 2 ? 10 : 0;
    p.global.available = 1; p.global.cycles = 10000; p.global.instret = mode == 2 ? 5000 : 0;
    if (mode == 2) {
        for (int i = 0; i < 6; ++i) { p.event_ids[i] = cva6_profile_event_ids[i]; p.global.events[i] = i+10; }
        for (int i = 0; i < 10; ++i) {
            p.regions[i].available = 1; p.regions[i].cycles = 100; p.regions[i].instret = 50; p.calls[i] = 1;
        }
        p.regions[7].cycles = 300; p.regions[7].instret = 150;
    }
    if (corrupt) p.mode = 99;
    std::memcpy(reinterpret_cast<char*>(ram.data()) + 4096, &p, sizeof(p));
    CartpoleMailbox box{};
    std::memcpy(&box, ram.data(), sizeof(box));
    box.state = 3; box.output.cycles = p.global.cycles; box.output.instret = p.global.instret;
    box.reserved[0] = CVA6_REGION_MAGIC; box.reserved[1] = 0x80001000; box.reserved[2] = sizeof(p);
    std::memcpy(ram.data(), &box, sizeof(box));
    bridge.OnClock(2);
    assert(bridge.failed() == corrupt);
    if (!corrupt) {
        CartpoleStepOutput response{};
        assert(read(output[0], &response, sizeof(response)) == sizeof(response));
        assert(response.cycles == p.global.cycles && response.instret == p.global.instret && bridge.complete());
    }
    close(input[0]); close(input[1]); close(output[0]); close(output[1]);
}
